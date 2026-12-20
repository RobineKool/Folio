"""Bounded pure-Wasm steps; effects are authorized and executed outside the guest."""
import multiprocessing
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import Field

from ..adapters.package import canonical, read_json
from ..adapters.schema import APP_VERSION, version
from .errors import ConnectorError
from .schema import Strict, Name, Step, configured, json_size

MAX_INPUT = 12 * 1024 * 1024
MAX_OUTPUT = 10 * 1024 * 1024


class RunContext(Strict):
    connection_id: str = Field(min_length=1,max_length=100)
    account_id: str = Field(min_length=1,max_length=100)
    method: Name
    scopes: list[Name] = Field(min_length=1,max_length=10)
    config: dict = Field(default_factory=dict,max_length=20)


@dataclass(frozen=True)
class Limits:
    # Host-owned ceilings, never copied from package declarations.
    total_seconds: float = 180
    step_seconds: float = 10
    operation_seconds: float = 30
    max_steps: int = 1000
    max_observation_bytes: int = 16 * 1024 * 1024
    fuel: int = 500_000_000  # Accumulated across steps; not replenished each step.

    def __post_init__(self):
        if not (0 < self.step_seconds <= 10 and self.step_seconds <= self.total_seconds <= 300 and
                0 < self.operation_seconds <= 60 and
                0 < self.max_steps <= 1000 and 0 < self.max_observation_bytes <= 16*1024*1024 and
                0 < self.fuel <= 500_000_000):
            raise ValueError('Host budget exceeds protocol ceilings')


@dataclass(frozen=True)
class RunOutput:
    """Acquisition candidate only, not an approved import or a commit token."""
    run_id: str
    package_digest: str
    permissions: str
    result: dict
    receipts: dict
    simulation: bool
    method: str | None = None
    acquired_at: str | None = None
    deadline: float | None = None


def _wasm_step(module_bytes, payload, fuel):
    import wasmtime
    config = wasmtime.Config()
    config.consume_fuel = True
    config.wasm_threads = False
    engine = wasmtime.Engine(config)
    module = wasmtime.Module(engine,module_bytes)
    if module.imports:
        raise ConnectorError('WASM')
    store = wasmtime.Store(engine)
    store.set_limits(memory_size=128*1024*1024,instances=1,memories=1,tables=1,table_elements=10000)
    store.set_fuel(fuel)
    instance = wasmtime.Instance(store,module,[])
    exports = instance.exports(store)
    memory = exports['memory']
    raw = canonical(payload)
    pointer = exports['alloc'](store,len(raw))
    if pointer < 0 or pointer+len(raw) > memory.data_len(store):
        raise ConnectorError('WASM')
    memory.write(store,raw,pointer)
    packed = exports['step'](store,pointer,len(raw)) & ((1<<64)-1)
    start,length = packed>>32,packed&0xffffffff
    if not 0 < length <= MAX_OUTPUT or start+length > memory.data_len(store):
        raise ConnectorError('OUTPUT')
    result = read_json(bytes(memory.read(store,start,start+length)))
    return Step.model_validate(result).model_dump(mode='json'),store.get_fuel()


def _worker(pipe, content, payload, fuel):
    try:
        from ..adapters.limits import process_memory_limit
        memory_job = process_memory_limit()
        import logging
        logging.disable(logging.CRITICAL)
        result, remaining = _wasm_step(content,payload,fuel)
        pipe.send_bytes(canonical({'result':result,'fuel':remaining}))
    except ConnectorError as exc:
        pipe.send_bytes(canonical({'error':exc.code}))
    except BaseException:
        # Traps, validation errors and traceback messages can contain guest data.
        pipe.send_bytes(canonical({'error':'WASM'}))
    finally:
        pipe.close()


def execute_step(content,payload,*,fuel,deadline,cancel):
    try:
        json_size(payload,MAX_INPUT)
    except Exception:
        raise ConnectorError('INPUT') from None
    if cancel.is_set():
        raise ConnectorError('CANCELLED')
    if time.monotonic() >= deadline:
        raise ConnectorError('TIMEOUT')
    ctx = multiprocessing.get_context('spawn')
    parent,child = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_worker,args=(child,content,payload,fuel),daemon=True)
    try:
        process.start()
        child.close()
        while True:
            if cancel.is_set():
                raise ConnectorError('CANCELLED')
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise ConnectorError('TIMEOUT')
            if parent.poll(min(.05,remaining)):
                message = read_json(parent.recv_bytes(MAX_OUTPUT+1024))
                if cancel.is_set():
                    raise ConnectorError('CANCELLED')
                if time.monotonic() >= deadline:
                    raise ConnectorError('TIMEOUT')
                if 'error' in message:
                    raise ConnectorError(message['error'])
                return Step.model_validate(message['result']),message['fuel']
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError('WASM') from None
    finally:
        parent.close()
        child.close()
        if process.pid is not None:
            if process.is_alive():
                process.terminate()
            process.join(timeout=3)
            if process.is_alive():
                process.kill()
                process.join(timeout=3)
            process.close()


def run(package, authorization, context, broker, *, host_version=APP_VERSION,
        cancel=None, progress=None, limits=None):
    limits = limits or Limits()
    cancel = cancel or threading.Event()
    deadline = time.monotonic()+limits.total_seconds
    succeeded=False
    try:
        manifest,files = package.contents()
        config = authorization.check(package,context)
        from .observation import observation_policy, guest_observation
        policy = observation_policy(manifest.methods[context.method], context.scopes)
        available = {'workflow.v1',*broker.capabilities}
        if version(host_version) < version(manifest.min_app) or set(manifest.required_host_capabilities)-available:
            raise ConnectorError('COMPATIBILITY')
        for name in authorization.operations:
            broker.validate(manifest.operations[name])
        if hasattr(broker,'start'):broker.start(deadline=deadline,cancel=cancel)
        run_id = uuid.uuid4().hex
        acquired_at = datetime.now(timezone.utc).isoformat()
        host_context = {**context.model_dump(mode='json'),'config':config,'run_id':run_id,
                        'package_digest':package.digest,'permissions':authorization.permissions,'acquired_at':acquired_at}
        state,event,receipts,total,fuel = {},{'kind':'start'},{},0,limits.fuel
        for _ in range(limits.max_steps):
            if cancel.is_set():
                raise ConnectorError('CANCELLED')
            if time.monotonic() >= deadline:
                raise ConnectorError('TIMEOUT')
            step,fuel = execute_step(files[manifest.entry],{'context':host_context,'event':event,'state':state},
                fuel=fuel,deadline=min(deadline,time.monotonic()+limits.step_seconds),cancel=cancel)
            state = step.state
            if step.progress:
                if step.progress not in manifest.methods[context.method].progress:
                    raise ConnectorError('OUTPUT')
                if progress:
                    progress(step.progress,manifest.methods[context.method].progress[step.progress])
            if step.error:
                raise ConnectorError(step.error.code,start_page=manifest.methods[context.method].start_page)
            if cancel.is_set():
                raise ConnectorError('CANCELLED')
            if time.monotonic() >= deadline:
                raise ConnectorError('TIMEOUT')
            if step.result:
                if {b.scope for b in step.result.batches} != set(context.scopes):
                    raise ConnectorError('AUTHORIZATION')
                if any(ref not in receipts for ref in step.result.identity.evidence):
                    raise ConnectorError('EVIDENCE')
                for batch in [*step.result.history,*step.result.batches]:
                    if batch.timestamp_kind=='retrieved' and batch.as_of.isoformat()!=acquired_at:
                        raise ConnectorError('EVIDENCE')
                    if batch.kind != manifest.scopes[batch.scope].kind:
                        raise ConnectorError('OUTPUT')
                    if any(ref not in receipts for ref in batch.evidence):
                        raise ConnectorError('EVIDENCE')
                    method_proof=manifest.methods[context.method].proof or {}
                    if batch.empty_evidence and method_proof.get('kind') not in ('http_portfolio','browser_portfolio') and (not receipts[batch.empty_evidence]['complete'] or not receipts[batch.empty_evidence]['empty']):
                        raise ConnectorError('EVIDENCE')
                if hasattr(broker,'finish'):broker.finish()
                succeeded=True
                return RunOutput(run_id,package.digest,authorization.permissions,
                                 step.result.model_dump(mode='json'),receipts,broker.simulation,context.method,acquired_at,deadline)
            request = step.request
            from .position_quotes import operations as quote_operations
            if request.operation in quote_operations(manifest.methods[context.method].proof or {}):
                # Quotes are host enrichment after independent inventory proof.
                # A guest cannot select symbols or encode private data in them.
                raise ConnectorError('OPERATION')
            if request.operation not in authorization.operations:
                raise ConnectorError('OPERATION')
            operation = manifest.operations[request.operation]
            try:
                arguments = configured(operation.parameters,request.arguments)
            except Exception:
                raise ConnectorError('OPERATION') from None
            operation_deadline = min(deadline,time.monotonic()+limits.operation_seconds)
            observation = broker.execute(operation,arguments,deadline=operation_deadline,cancel=cancel)
            if cancel.is_set():
                raise ConnectorError('CANCELLED')
            if time.monotonic() >= operation_deadline:
                raise ConnectorError('TIMEOUT')
            json_size(observation.data)
            total += len(canonical(observation.data))
            if total > limits.max_observation_bytes:
                raise ConnectorError('LIMIT')
            ref = 'r'+str(len(receipts)+1)
            receipts[ref] = {'operation':request.operation,'data':observation.data,
                             'complete':observation.complete,'empty':observation.empty,
                             'at':datetime.now(timezone.utc).isoformat()}
            if operation.capability=='http.request':
                receipts[ref]['arguments']=arguments
            if operation.capability=='browser.read':
                # Host-only elapsed-clock evidence, never provided by the guest
                # or inferred from a wall clock that may be adjusted mid-run.
                receipts[ref]['monotonic_ms']=int(time.monotonic()*1000)
            event = {'kind':'observation','receipt':ref,
                     'data':guest_observation(policy, request.operation, observation.data)}
            if 'workflow.observation_time.v1' in manifest.required_host_capabilities:event['observed_at']=receipts[ref]['at']
        raise ConnectorError('LIMIT')
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError('OUTPUT') from None
    finally:
        try:
            broker.close()
        except Exception:
            # Cleanup must not expose a driver exception or hide the original
            # failure. A candidate is not usable if its successful acquisition
            # could not close. Drivers own cancellation and cleanup deadlines.
            if succeeded:raise ConnectorError('BUSY') from None
