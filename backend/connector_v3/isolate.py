"""Cancellable host work in bounded processes; only fixed, trusted jobs are allowed."""
import multiprocessing
import time

from ..adapters.package import canonical, read_json
from .errors import ConnectorError

MAX_REPLY = 16 * 1024 * 1024


def _reap(process):
    if process is not None and process.pid is not None:
        if process.is_alive():process.terminate()
        process.join(3)
        if process.is_alive():process.kill();process.join(3)
        process.close()


def _run_worker(pipe,kind,content):
    """One run, one job type. No transport, credentials or callbacks in the VM process."""
    network_session=None
    try:
        from ..adapters.limits import process_memory_limit
        job=process_memory_limit()
        import logging
        logging.disable(logging.CRITICAL)
        expires=time.monotonic()+300
        if kind=='wasm':
            from .runtime import compile_guest,wasm_step,MAX_OUTPUT
            compiled=compile_guest(content)
            reply_limit=MAX_OUTPUT+1024
        elif kind=='http':
            from .http import acquire
            from ..adapters.network import RequestSession
            network_session=RequestSession()
            reply_limit=MAX_REPLY
        else:
            raise ConnectorError('OPERATION')
        # Announce readiness before the first (potentially large) write.
        pipe.send_bytes(b'')
        while time.monotonic()<expires and pipe.poll(max(0,expires-time.monotonic())):
            payload=read_json(pipe.recv_bytes(MAX_REPLY))
            if kind=='wasm':
                result=wasm_step(compiled,**payload)
            else:
                result=acquire(**payload,session=network_session)
            raw=canonical({'result':result})
            if len(raw)>reply_limit:raise ConnectorError('LIMIT')
            pipe.send_bytes(raw)
            del payload,result,raw
    except (EOFError,BrokenPipeError):
        pass
    except BaseException as exc:
        # No exception text, request material, or guest output in diagnostics.
        code=exc.code if isinstance(exc,ConnectorError) else ('WASM' if kind=='wasm' else 'INPUT')
        reason=exc.http_reason if kind=='http' and isinstance(exc,ConnectorError) else ''
        try:pipe.send_bytes(canonical({'error':code,'http_reason':reason}))
        except OSError:pass
    finally:
        pipe.close()
        if network_session is not None:network_session.close()


class RunWorker:
    """Lazy, single-owner process. Never pooled across runs or restarted on failure."""
    def __init__(self,kind,content=None):
        if kind not in ('wasm','http') or (kind=='wasm')!=(content is not None):
            raise ConnectorError('OPERATION')
        self.kind=kind
        self.content=content
        self.pipe=self.process=None
        self.closed=False

    def request(self,kind,payload,*,deadline,cancel):
        if self.closed or kind!=self.kind:raise ConnectorError('OPERATION')
        def check():
            if cancel.is_set():raise ConnectorError('CANCELLED')
            if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        def receive():
            while True:
                check()
                if self.pipe.poll(max(0,min(.05,deadline-time.monotonic()))):
                    data=self.pipe.recv_bytes(MAX_REPLY)
                    check()
                    if not data:return None
                    message=read_json(data)
                    if 'error' in message:
                        raise ConnectorError(message['error'],http_reason=message.get('http_reason',''))
                    return message['result']
        try:
            check()
            raw=canonical(payload)
            if len(raw)>MAX_REPLY:raise ConnectorError('LIMIT')
            if self.process is None:
                ctx=multiprocessing.get_context('spawn')
                self.pipe,child=ctx.Pipe()
                try:
                    self.process=ctx.Process(target=_run_worker,args=(child,self.kind,self.content),daemon=True)
                    self.process.start()
                finally:child.close()
                if receive() is not None:raise ConnectorError('OPERATION')
            check()
            self.pipe.send_bytes(raw)
            return receive()
        except BaseException as exc:
            self.close()
            if isinstance(exc,ConnectorError) or not isinstance(exc,Exception):raise
            raise ConnectorError('WASM' if kind=='wasm' else 'INPUT') from None

    def close(self):
        self.closed=True
        if self.pipe is not None:
            self.pipe.close()
            self.pipe=None
        _reap(self.process)
        self.process=None


def _worker(pipe, kind, payload):
    try:
        from ..adapters.limits import process_memory_limit
        job = process_memory_limit()
        import logging
        logging.disable(logging.CRITICAL)
        if kind == 'extract':
            from .files import extract
            result = extract(**payload)
        elif kind == 'mail':
            from .mailbox import collect
            result = collect(**payload)
        elif kind in ('text_evidence','paged_evidence'):
            if kind=='text_evidence':from .text_evidence import reconstruct
            else:from .paged_evidence import reconstruct
            identity,batch=reconstruct(**payload)
            result={'identity':identity.model_dump(mode='json'),'batch':batch.model_dump(mode='json')}
        elif kind == 'http':
            from .http import acquire
            result = acquire(**payload)
        elif kind == 'browser_evidence':
            from .browser_evidence import reconstruct
            from .schema import Manifest
            import threading
            manifest=Manifest.model_validate(payload.pop('manifest'))
            method=manifest.methods[payload.pop('method')]
            result=reconstruct(manifest=manifest,method=method,**payload,
                deadline=time.monotonic()+30,cancel=threading.Event()).model_dump(mode='json')
        else:
            raise ConnectorError('OPERATION')
        raw = canonical({'result':result})
        if len(raw)>MAX_REPLY:
            raise ConnectorError('LIMIT')
        pipe.send_bytes(raw)
    except ConnectorError as exc:
        pipe.send_bytes(canonical({'error':exc.code,**({'http_reason':exc.http_reason} if exc.http_reason else {})}))
    except BaseException:
        pipe.send_bytes(canonical({'error':'INPUT'}))
    finally:
        pipe.close()


def execute(kind,payload,*,deadline,cancel,worker=None):
    if worker is not None:
        if kind!='http':raise ConnectorError('OPERATION')
        return worker.request(kind,payload,deadline=deadline,cancel=cancel)
    if kind not in ('extract','mail','text_evidence','paged_evidence','http','browser_evidence'):
        raise ConnectorError('OPERATION')
    ctx=multiprocessing.get_context('spawn')
    parent,child=ctx.Pipe(duplex=False)
    process=ctx.Process(target=_worker,args=(child,kind,payload),daemon=True)
    try:
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        process.start();child.close()
        while True:
            if cancel.is_set():raise ConnectorError('CANCELLED')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise ConnectorError('TIMEOUT')
            if parent.poll(min(.05,remaining)):
                message=read_json(parent.recv_bytes(MAX_REPLY))
                if cancel.is_set():raise ConnectorError('CANCELLED')
                if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
                if 'error' in message:raise ConnectorError(message['error'],http_reason=message.get('http_reason',''))
                return message['result']
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError('INPUT') from None
    finally:
        parent.close();child.close()
        _reap(process)
