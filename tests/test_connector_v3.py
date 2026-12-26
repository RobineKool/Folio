"""Protocol 3 foundation: synthetic data/keys only; no live transport or vault."""
import copy
import io
import threading
import time
import zipfile
from pathlib import Path

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from backend.adapters.package import build_package, canonical, read_json
from backend.connector_v3.authorization import Authorization
from backend.connector_v3.broker import Simulator
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import inspect_package, permission_digest
from backend.connector_v3.runtime import Limits, RunContext, execute_step, run
from backend.connector_v3.schema import Batch, ConfigField, Manifest, Result, Step, configured, json_size
from backend.connector_v3.tooling import test_package as replay_tests, load_files, replay

EXAMPLE = Path(__file__).parents[1] / 'backend/connector_v3/examples/paged'


def fixture():
    return read_json((EXAMPLE/'tests/pages.json').read_bytes())


def escape(raw):
    return ''.join('\\%02x' % b for b in raw)


def scripted(first, second=None):
    """A tiny test guest switches on the input event, not Python-side mocks."""
    first,second = canonical(first),canonical(second if second is not None else first)
    marker = b'"kind":"start"'
    # Separate memory regions for constant outcomes and the host input.
    a,b = 4096,4096+len(first)+16
    pointer = max(65536,b+len(second)+16)
    pages = (pointer+12*1024*1024+65535)//65536
    return bytes(wasmtime.wat2wasm(f'''(module
      (memory (export "memory") {pages})
      (data (i32.const 0) "{escape(marker)}")
      (data (i32.const {a}) "{escape(first)}")
      (data (i32.const {b}) "{escape(second)}")
      (func (export "alloc") (param i32) (result i32) i32.const {pointer})
      (func (export "step") (param $ptr i32) (param $len i32) (result i64)
        (local $i i32) (local $j i32)
        (block $done (loop $scan
          (br_if $done (i32.gt_u (i32.add (local.get $i) (i32.const {len(marker)})) (local.get $len)))
          (local.set $j (i32.const 0))
          (block $mismatch (loop $match
            (br_if $mismatch (i32.ne
              (i32.load8_u (i32.add (local.get $ptr) (i32.add (local.get $i) (local.get $j))))
              (i32.load8_u (local.get $j))))
            (local.set $j (i32.add (local.get $j) (i32.const 1)))
            (if (i32.eq (local.get $j) (i32.const {len(marker)}))
              (then (return (i64.const {(a<<32)|len(first)}))))
            (br $match)))
          (local.set $i (i32.add (local.get $i) (i32.const 1))) (br $scan)))
        i64.const {(b<<32)|len(second)}))'''))


def candidate():
    result = copy.deepcopy(fixture()['expected'])
    result['identity']['evidence'] = ['r1']
    result['batches'][0]['evidence'] = ['r1']
    return result


def signed(*, manifest_edit=None, first=None, second=None, wasm=None, key=None):
    manifest = read_json((EXAMPLE/'manifest.json').read_bytes())
    manifest['tests'] = ['tests/synthetic.json']
    if manifest_edit:
        manifest_edit(manifest)
    first = first or {'request':{'operation':'positions','arguments':{'page':1}},'state':{'page':2},'progress':'reading'}
    content = wasm if wasm is not None else scripted(first, second or {'result':candidate(),'progress':'checking'})
    files = {'manifest.json':canonical(manifest),'connector.wasm':content,'tests/synthetic.json':b'{}'}
    return inspect_package(build_package(files,key or Ed25519PrivateKey.generate()))


def inputs(package):
    manifest,_ = package.contents()
    context = RunContext.model_validate(fixture()['context'])
    grant = Authorization.accept(package,accepted_digest=package.digest,
        accepted_permissions=permission_digest(manifest),connection_id=context.connection_id,
        account_id=context.account_id,method=context.method,scopes=context.scopes)
    broker = Simulator(copy.deepcopy(fixture()['transcript'][:1]),frozenset({'http.request'}))
    return grant,context,broker


def assert_run_error(package, code, **kwargs):
    grant,context,broker = inputs(package)
    with pytest.raises(ConnectorError) as err:
        run(package,grant,context,broker,**kwargs)
    assert err.value.code == code
    assert broker.closed
    return broker


def test_signed_third_party_workflow_requests_an_operation_and_produces_a_candidate():
    package = signed(); grant,context,broker = inputs(package)
    progress = []
    output = run(package,grant,context,broker,progress=lambda *v:progress.append(v))
    assert output.result == Result.model_validate(candidate()).model_dump(mode='json')
    assert output.simulation and output.package_digest == package.digest
    assert list(output.receipts) == ['r1'] and len(broker.calls) == 1 and broker.closed
    assert progress == [('reading','读取并核对完整分页'),('checking','核对账户和汇总')]


def test_sdk_rust_example_replays_pages_missing_page_and_identity_change():
    package = inspect_package(build_package(load_files(EXAMPLE),Ed25519PrivateKey.generate()))
    results = replay_tests(package)
    assert results['tests/pages.json'] == {'outcome':'passed','operations':2}
    assert results['tests/missing-page.json']['code'] == 'INCOMPLETE'
    assert results['tests/account-changed.json']['code'] == 'IDENTITY'


def test_sdk_statement_template_preserves_unknown_quantity_and_rejects_incomplete():
    package = inspect_package(build_package(load_files(EXAMPLE.parent/'statement'),Ed25519PrivateKey.generate()))
    results = replay_tests(package)
    assert results['tests/statement.json']['outcome'] == 'passed'
    assert results['tests/incomplete.json']['code'] == 'INCOMPLETE'


def test_sdk_result_depends_on_observed_rows_not_canned_output():
    package = inspect_package(build_package(load_files(EXAMPLE),Ed25519PrivateKey.generate()))
    value = fixture()
    value['transcript'][0]['response']['data']['rows'][0]['quantity'] = '9'
    value['expected']['batches'][0]['holdings'][0]['quantity'] = '9'
    assert replay(package,value)['outcome'] == 'passed'
    value['expected']['batches'][0]['holdings'][0]['quantity'] = '2'
    with pytest.raises(ConnectorError,match='CONNECTOR_TEST'):
        replay(package,value)


@pytest.mark.parametrize('kind',['tamper','traversal','official'])
def test_invalid_archive_and_reserved_publisher_identity_rejected(kind):
    if kind == 'official':
        with pytest.raises(ConnectorError,match='CONNECTOR_PACKAGE'):
            signed(manifest_edit=lambda m:m.update(id='org.folio.forged'))
        return
    original = signed().raw
    with zipfile.ZipFile(io.BytesIO(original)) as z:
        files = {name:z.read(name) for name in z.namelist()}
    if kind == 'tamper':
        files['connector.wasm'] += b'X'
    else:
        files['../escape'] = b'X'
    output = io.BytesIO()
    with zipfile.ZipFile(output,'w') as z:
        for name,value in files.items():z.writestr(name,value)
    with pytest.raises(ConnectorError,match='CONNECTOR_PACKAGE'):
        inspect_package(output.getvalue())


def test_manifest_and_raw_archive_cannot_be_mutated_after_authorization():
    package = signed(); grant,context,broker = inputs(package)
    manifest,_ = package.contents(); manifest.operations['positions'].spec['path']='/other'
    assert package.contents()[0].operations['positions'].spec['path'] == '/v1/positions'
    changed = signed(manifest_edit=lambda m:m.update(version='0.2.0'))
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):
        run(changed,grant,context,broker)
    assert not broker.calls


@pytest.mark.parametrize('field,value',[('account_id','other'),('connection_id','other'),('method','file'),('scopes',['other'])])
def test_cross_account_connection_method_and_scope_are_blocked(field,value):
    package = signed(); grant,context,broker = inputs(package)
    context = context.model_copy(update={field:value})
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):
        run(package,grant,context,broker)
    assert not broker.calls


@pytest.mark.parametrize('field',['accepted_digest','accepted_permissions'])
def test_inspection_consent_requires_exact_package_and_permission_digest(field):
    package = signed(); manifest,_ = package.contents()
    args = dict(accepted_digest=package.digest,accepted_permissions=permission_digest(manifest),
        connection_id='c',account_id='a',method='api',scopes=['holdings'])
    args[field] = '0'*64
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):
        Authorization.accept(package,**args)


def test_desktop_navigation_has_its_own_consent():
    def edit(m):
        m['methods']['api']['kind'] = 'desktop'
        m['operations']['positions']['capability'] = 'desktop.navigate'
        m['required_host_capabilities'] = ['workflow.v1','desktop.navigate']
    package = signed(manifest_edit=edit); manifest,_ = package.contents()
    args = dict(accepted_digest=package.digest,accepted_permissions=permission_digest(manifest),
        connection_id='c',account_id='a',method='api',scopes=['holdings'])
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):
        Authorization.accept(package,**args)
    grant = Authorization.accept(package,**args,desktop_navigation=True)
    assert grant.desktop_navigation


def test_permission_hash_covers_target_parameters_software_and_scope_meaning():
    package = signed(); manifest,_ = package.contents(); original=permission_digest(manifest)
    manifest.version='0.2.0'; manifest.changes='说明'
    assert permission_digest(manifest) == original
    manifest.operations['positions'].spec['path']='/changed'
    assert permission_digest(manifest) != original
    manifest,_=package.contents(); manifest.scopes['holdings'].description='不同资产范围'
    assert permission_digest(manifest) != original


def test_host_version_and_unavailable_capabilities_are_rejected():
    package=signed()
    assert_run_error(package,'COMPATIBILITY',host_version='0.4.0')
    grant,context,broker=inputs(package);broker.capabilities=frozenset()
    with pytest.raises(ConnectorError,match='CONNECTOR_COMPATIBILITY'):
        run(package,grant,context,broker)
    assert not broker.calls


def test_optional_start_page_preserves_existing_grants_and_binds_new_guidance():
    from backend.adapters.package import digest
    manifest,_=signed().contents()
    old=manifest.model_dump(mode='json',exclude={'version','changes','tests','entry','source_url','update_url','credentials'})
    for method in old['methods'].values():
        method.pop('start_page');method.pop('default_scopes');method.pop('browser')
    original=digest(canonical(old))
    assert permission_digest(manifest)==original
    next(iter(manifest.methods.values())).start_page='账户总览'
    assert permission_digest(manifest)!=original


@pytest.mark.parametrize('arguments',[{}, {'page':0},{'page':True},{'page':1,'url':'https://other.example'}])
def test_missing_invalid_and_extra_operation_parameters_are_rejected(arguments):
    package=signed(first={'request':{'operation':'positions','arguments':arguments}})
    broker=assert_run_error(package,'OPERATION')
    assert not broker.calls


def test_undeclared_operation_is_rejected_before_transport():
    package=signed(first={'request':{'operation':'other'}})
    assert not assert_run_error(package,'OPERATION').calls


def test_config_defaults_required_fields_and_types():
    fields={'name':ConfigField(label='账户别名',required=True),'limit':ConfigField(label='页数',type='integer',default=2,minimum=1,maximum=10)}
    assert configured(fields,{'name':'demo'}) == {'name':'demo','limit':2}
    for values in [{},{'name':' '},{'name':'x','limit':True},{'name':'x','secret':'unrequested'}]:
        with pytest.raises(ValueError):configured(fields,values)


def test_forged_receipts_and_empty_inventory_cannot_claim_authority():
    value=candidate();value['batches'][0]['evidence']=['invented']
    assert_run_error(signed(second={'result':value}),'EVIDENCE')
    value=candidate();batch=value['batches'][0];batch['holdings']=[];batch['totals']={'USD':'0'};batch['empty_evidence']='r1'
    assert_run_error(signed(second={'result':value}),'EVIDENCE')
    value['identity']['evidence']=['invented']
    assert_run_error(signed(second={'result':value}),'EVIDENCE')


def test_host_receipt_is_still_only_a_candidate_not_permission_to_clear_real_holdings():
    value=candidate();batch=value['batches'][0];batch['holdings']=[];batch['totals']={'USD':'0'};batch['empty_evidence']='r1'
    package=signed(second={'result':value}); grant,context,broker=inputs(package)
    broker.transcript[0]['response'].update(complete=True,empty=True)
    output=run(package,grant,context,broker)
    assert output.simulation and output.result['batches'][0]['holdings']==[]


@pytest.mark.parametrize('kind',['quantity','value','quantity_value'])
def test_three_quantity_and_value_shapes_preserve_unknowns(kind):
    batch=copy.deepcopy(candidate()['batches'][0]);batch['kind']=kind
    for h in batch['holdings']:
        if kind=='value':h['quantity']=None
        if kind=='quantity':h['value']=None
    if kind=='quantity':batch['totals']={}
    parsed=Batch.model_validate(batch)
    assert parsed.kind==kind
    if kind=='value':assert parsed.holdings[0].quantity is None and parsed.holdings[0].cost is None


@pytest.mark.parametrize('mutation', ['float','future','total','duplicate','unknown_zero','other_account','complete'])
def test_invalid_financial_output_is_rejected(mutation):
    batch=copy.deepcopy(candidate()['batches'][0])
    if mutation=='float':batch['holdings'][0]['value']=60.0
    if mutation=='future':batch['as_of']='2999-01-01T00:00:00Z'
    if mutation=='total':batch['totals']['USD']='101'
    if mutation=='duplicate':batch['holdings'].append(batch['holdings'][0])
    if mutation=='unknown_zero':batch['kind']='value'
    if mutation=='other_account':batch['account_id']='another'
    if mutation=='complete':batch['complete']=True
    with pytest.raises(ValidationError):Batch.model_validate(batch)


def test_raw_guest_errors_and_unregistered_progress_cannot_leak_payloads():
    secret='SYNTHETIC-DO-NOT-LOG'
    package=signed(first={'error':{'code':'IDENTITY','message':secret}})
    with pytest.raises(ConnectorError) as err:
        run(package,*inputs(package))
    assert secret not in str(err.value)
    package=signed(first={'request':{'operation':'positions','arguments':{'page':1}},'progress':'undeclared'})
    assert_run_error(package,'OUTPUT')


def test_wasm_cannot_import_host_functions():
    content=bytes(wasmtime.wat2wasm('(module (import "env" "network" (func)))'))
    assert_run_error(signed(wasm=content),'WASM')


@pytest.mark.parametrize('body,code', [('(loop $spin (br $spin)) i64.const 0','WASM'),('i64.const 9223372036854775807','OUTPUT')])
def test_wasm_loop_and_out_of_bounds_output_are_stopped(body,code):
    content=bytes(wasmtime.wat2wasm(f'(module (memory (export "memory") 256) (func (export "alloc") (param i32) (result i32) i32.const 0) (func (export "step") (param i32 i32) (result i64) {body}))'))
    assert_run_error(signed(wasm=content),code,limits=Limits(fuel=10000))


def test_compute_deadline_and_cancellation_terminate_worker():
    content=bytes(wasmtime.wat2wasm('(module (memory (export "memory") 256) (func (export "alloc") (param i32) (result i32) i32.const 0) (func (export "step") (param i32 i32) (result i64) (loop $spin (br $spin)) i64.const 0))'))
    for code in ['TIMEOUT','CANCELLED']:
        cancel=threading.Event()
        timer=threading.Timer(.08,cancel.set) if code=='CANCELLED' else None
        if timer:timer.start()
        start=time.monotonic()
        try:
            with pytest.raises(ConnectorError) as err:
                execute_step(content,{},fuel=500_000_000,deadline=start+(.02 if code=='TIMEOUT' else 10),cancel=cancel)
            assert err.value.code==code and time.monotonic()-start<5
        finally:
            if timer:timer.cancel()


def test_cancelled_before_run_and_during_progress_never_returns_a_result():
    cancel=threading.Event();cancel.set()
    assert_run_error(signed(),'CANCELLED',cancel=cancel)
    cancel=threading.Event()
    assert_run_error(signed(),'CANCELLED',cancel=cancel,progress=lambda *_:cancel.set())


def test_request_count_and_cumulative_observation_budget():
    request={'request':{'operation':'positions','arguments':{'page':1}}}
    assert_run_error(signed(first=request,second=request),'LIMIT',limits=Limits(max_steps=1))
    assert_run_error(signed(),'LIMIT',limits=Limits(max_observation_bytes=5))


def test_fuel_is_not_replenished_between_steps(monkeypatch):
    from backend.connector_v3 import runtime
    original=runtime.execute_step
    budgets=[]
    def track(*args,**kwargs):
        budgets.append(kwargs['fuel'])
        return original(*args,**kwargs)
    monkeypatch.setattr(runtime,'execute_step',track)
    package=signed();run(package,*inputs(package))
    assert len(budgets)==2 and 0 < budgets[1] < budgets[0]


def test_worker_reuses_compilation_but_resets_guest_memory_and_globals():
    from backend.connector_v3.isolate import RunWorker
    data=canonical({'request':{'operation':'positions','arguments':{'page':1}}})
    content=bytes(wasmtime.wat2wasm(f'''(module
        (memory (export "memory") 2)
        (global $seen (mut i32) (i32.const 0))
        (data (i32.const 100) "{escape(data)}")
        (func (export "alloc") (param i32) (result i32) i32.const 4096)
        (func (export "step") (param i32 i32) (result i64)
          (if (i32.or (global.get $seen) (i32.load (i32.const 0))) (then unreachable))
          (global.set $seen (i32.const 1))
          (i32.store (i32.const 0) (i32.const 1))
          i64.const {(100<<32)|len(data)}))'''))
    worker=RunWorker('wasm',content)
    cancel=threading.Event()
    fuel=500_000
    try:
        for i in range(3):
            step,left=execute_step(content,{},fuel=fuel,deadline=time.monotonic()+10,cancel=cancel,worker=worker)
            assert step.request.operation=='positions' and 0<left<fuel
            fuel=left
            if not i:pid=worker.process.pid
            assert worker.process.pid==pid
        with pytest.raises(ConnectorError,match='OPERATION'):
            worker.request('http',{},deadline=time.monotonic()+10,cancel=cancel)
        cancel.set()
        with pytest.raises(ConnectorError,match='CANCELLED'):
            execute_step(content,{},fuel=fuel,deadline=time.monotonic()+10,cancel=cancel,worker=worker)
        assert worker.closed and worker.process is None and worker.pipe is None
    finally:
        worker.close()


def test_each_workflow_closes_its_own_worker_even_if_the_broker_fails(monkeypatch):
    from backend.connector_v3 import runtime
    original=runtime.execute_step
    workers=[]
    def track(*args,**kwargs):
        workers.append(kwargs['worker'])
        return original(*args,**kwargs)
    monkeypatch.setattr(runtime,'execute_step',track)
    package=signed()
    run(package,*inputs(package))
    assert len(workers)==2 and workers[0] is workers[1] and workers[0].closed
    grant,context,broker=inputs(package)
    def fail(*args,**kwargs):raise ConnectorError('HTTP')
    broker.execute=fail
    with pytest.raises(ConnectorError,match='HTTP'):
        run(package,grant,context,broker)
    assert len(workers)==3 and workers[2] is not workers[0]
    assert workers[2].closed and workers[2].process is None and broker.closed


def test_guest_cannot_redirect_final_result_to_an_unselected_scope():
    value=candidate();value['batches'][0]['scope']='other'
    assert_run_error(signed(second={'result':value}),'AUTHORIZATION')


def test_initial_wasm_memory_cannot_exceed_host_limit():
    content=bytes(wasmtime.wat2wasm('(module (memory (export "memory") 4096))'))
    assert_run_error(signed(wasm=content),'WASM')


def test_host_operation_has_its_own_deadline_and_cannot_return_late_success():
    package=signed();grant,context,broker=inputs(package)
    base=broker.execute
    def slow(*a,**kw):
        assert kw['deadline']-time.monotonic() < .1
        time.sleep(.04)
        return base(*a,**kw)
    broker.execute=slow
    with pytest.raises(ConnectorError,match='CONNECTOR_TIMEOUT'):
        run(package,grant,context,broker,limits=Limits(operation_seconds=.02))


def test_state_depth_size_and_multiple_outcomes_are_rejected():
    with pytest.raises(ValueError):json_size({'large':'x'*20},10)
    value={}
    for _ in range(34):value={'nested':value}
    with pytest.raises(ValueError):json_size(value)
    with pytest.raises(ValidationError):Step.model_validate({'request':{'operation':'x'},'error':{'code':'IDENTITY'}})


def test_simulator_mismatches_do_not_call_external_services():
    package=signed();grant,context,broker=inputs(package)
    broker.transcript[0]['request']['spec']['origin']='http://127.0.0.1:1'
    with pytest.raises(ConnectorError,match='CONNECTOR_TEST'):
        run(package,grant,context,broker)
    assert not broker.calls


def test_guest_cannot_backdate_host_retrieval_timestamp():
    value=candidate();value['batches'][0]['timestamp_kind']='retrieved'
    assert_run_error(signed(second={'result':value}),'EVIDENCE')
