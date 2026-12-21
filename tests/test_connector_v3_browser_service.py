"""Signed Wasm -> broker -> independent proof -> atomic session/holding commit.

All pages, identities, cookies and keys are synthetic. Windows uses the actual
advertised capabilities; other platforms substitute only the synthetic driver.
"""
import copy
import json
import os
import threading
import time
from datetime import datetime,timezone

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical
from backend.connector_v3 import browser as browser_driver,runtime
from backend.connector_v3.browser import BrowserBroker
from backend.connector_v3.browser_sessions import PREFIX,authority
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.host import HostBroker
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectionBody,ConnectorService
from backend.models import Schedule
from backend.portfolio import dashboard
from backend.vault import Vault
from test_connector_v3 import escape
from test_connector_v3_browser_evidence import AT,expected,manifest as financial_manifest,rows

SUBJECT='SYNTHETIC-ACCOUNT-001'
COOKIE='PRIVATE-SYNTHETIC-SESSION-001'


def storage(value=COOKIE):
    return {'cookies':[{'name':'session','value':value,'domain':'account.example.test','path':'/',
        'expires':-1,'httpOnly':True,'secure':True,'sameSite':'Lax'}],'origins':[]}


def synthetic_manifest(*,public=False):
    m=financial_manifest().model_dump(mode='json')
    m['methods']['web']['proof']['identity_kind']='stable'
    network=m['methods']['web']['browser']['network']
    if not public:
        network['storage_origins']=['https://account.example.test'];network['cookie_domains']=['account.example.test']
        network['rules']['page']['credentials']=True
    return Manifest.model_validate(m)


def sequence_wasm(steps):
    """A pure test guest follows its JSON state; real Wasmtime, no run mocks."""
    segments=[];outcomes=[];markers=[];offset=0
    for phase in range(1,len(steps)):
        marker=canonical({'state':{'phase':phase}})[1:-1]
        markers.append((marker,offset));segments.append(f'(data (i32.const {offset}) "{escape(marker)}")');offset+=len(marker)+1
    offset=max(4096,offset)
    for step in steps:
        raw=canonical(step);outcomes.append((offset,len(raw)))
        segments.append(f'(data (i32.const {offset}) "{escape(raw)}")');offset+=len(raw)+1
    pointer=max(65536,offset)
    pages=(pointer+12*1024*1024+65535)//65536
    branches=[]
    for phase,(marker,start) in enumerate(markers,1):
        out,length=outcomes[phase]
        branches.append(f'''
        (local.set $i (i32.const 0))
        (block $done{phase} (loop $scan{phase}
          (br_if $done{phase} (i32.gt_u (i32.add (local.get $i) (i32.const {len(marker)})) (local.get $len)))
          (local.set $j (i32.const 0))
          (block $mismatch{phase} (loop $match{phase}
            (br_if $mismatch{phase} (i32.ne
              (i32.load8_u (i32.add (local.get $ptr) (i32.add (local.get $i) (local.get $j))))
              (i32.load8_u (i32.add (i32.const {start}) (local.get $j)))))
            (local.set $j (i32.add (local.get $j) (i32.const 1)))
            (if (i32.eq (local.get $j) (i32.const {len(marker)}))
              (then (return (i64.const {(out<<32)|length})) ))
            (br $match{phase})))
          (local.set $i (i32.add (local.get $i) (i32.const 1))) (br $scan{phase})))''')
    out,length=outcomes[0]
    return bytes(wasmtime.wat2wasm(f'''(module
        (memory (export "memory") {pages}) {''.join(segments)}
        (func (export "alloc") (param i32) (result i32) i32.const {pointer})
        (func (export "step") (param $ptr i32) (param $len i32) (result i64)
            (local $i i32) (local $j i32) {''.join(branches)} i64.const {(out<<32)|length}))'''))


def package_files(m):
    gold=expected();gold.identity.kind='stable';gold.identity.value=SUBJECT
    refs=['r'+str(n) for n in (3,4,5,6,8,9,10,11)]
    gold.identity.evidence=refs;gold.batches[0].evidence=refs
    order=['navigate','waiting','identity','summary','inventory','identity','settling','identity','summary','inventory','identity']
    steps=[{'request':{'operation':op},'state':{'phase':i+1}} for i,op in enumerate(order)]
    steps.append({'result':gold.model_dump(mode='json')})
    return {'manifest.json':canonical(m.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        **{path:b'{}' for path in m.tests}}


class SyntheticWorker:
    instances=[]
    fail_close=False
    def __init__(self,*args,storage=None,**kwargs):
        self.initial=copy.deepcopy(storage);self.closed=False;self.calls=[]
        type(self).instances.append(self)
    def start(self):pass
    def execute(self,command,**args):
        self.calls.append(command)
        if command=='storage':return storage()
        op=args['operation'];spec=op['spec'];cap=op['capability']
        if cap=='browser.navigate':return {'navigated':True}
        if cap=='browser.wait':
            time.sleep(spec.get('settle_ms',0)/1000+.005)
            return {'page':'account','ready':True,'document':'d'*32}
        view=spec['view']
        items={'identity':[{'subject':SUBJECT}],
            'summary':[{'total':'125.00','count':'2','daily':'0.10','cumulative':'-1.50','empty':None}],
            'inventory':rows()}[view]
        return {'page':'account','view':view,'document':'d'*32,'items':items}
    def close(self):
        if self.fail_close:raise ConnectorError('BUSY')
        self.closed=True


@pytest.fixture
def setup(tmp_path,monkeypatch):
    # Freeze only the acquisition wall clock for an independent static guest
    # result. Real elapsed deadlines and the signed settling wait remain active.
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    if os.name!='nt':monkeypatch.setattr(HostBroker,'capabilities',HostBroker.capabilities|BrowserBroker.capabilities)
    monkeypatch.setattr(browser_driver,'BrowserWorker',SyntheticWorker)
    SyntheticWorker.instances=[];SyntheticWorker.fail_close=False
    vault=Vault(tmp_path,test_key=b'S'*32);service=ConnectorService(vault,enabled=True)
    m=synthetic_manifest();files=package_files(m);key=Ed25519PrivateKey.generate()
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account(m.id,'合成网页账户')['id']
    body=ConnectionBody(adapter_id=m.id,account_id=account,method='web',scopes=['holdings'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash'],browser_actions=True)
    connection=service.configure(body)['id']
    yield service,connection,key,files,body
    SyntheticWorker.fail_close=False
    service.close();vault.db.close()


def test_signed_wasm_broker_proof_and_commit_keep_session_private_and_rebind_new_identity(setup):
    service,key,_,_,_=setup
    preview=service.preview(key)
    assert SyntheticWorker.instances[-1].closed
    assert service.vault.all('snapshot')==[]
    assert service.vault.get('secret',PREFIX+key)['storage'] is None
    assert preview['snapshots'][0]['summary']['reported_totals']['cumulative']=='-1.50'
    assert preview['browser_session_available'] is True and COOKIE not in json.dumps(preview)
    assert COOKIE not in repr(service.previews[preview['preview_id']]['value']['browser_stage'])
    service.commit(preview['preview_id'],save_browser_session=True)
    # Aggregate verified inventory only. The page-header -1.50 is a separate
    # source measure, not another holding to add to the inventory's -1.50.
    groups=dashboard(service.vault,'CNY')['reported_returns']
    assert len(groups)==2 and sum(g['count'] for g in groups)==2
    amounts={g['cumulative_label']:g['cumulative'] for g in groups}
    assert amounts=={'累计收益(元)':None,'累计浮动盈亏(元)':'-1.50'}
    assert all(g['provider']==preview['snapshots'][0]['summary']['provider'] for g in groups)
    c=service.connection(key);auth=authority(service.load(c['adapter_id']),c)
    record=service.vault.get('secret',PREFIX+key)
    service.browser_sessions.assert_generation(auth,record['generation'])
    assert record['storage']==storage() and c['verified'] and len(service.vault.all('snapshot'))==1
    assert service.connections()[0]['credentials']['browser'] is True
    # A confirmed stable identity now exists; saved browser state follows that
    # account metadata and the service-generated new connection revision.
    service.schedule(key,Schedule(mode='interval',minutes=30),c['revision'])
    automatic=service.preview(key,automatic=True)
    assert SyntheticWorker.instances[-1].initial==storage()
    service.commit(automatic['preview_id'],automatic=True)
    assert service.connections()[0]['credentials']['browser'] is True
    assert COOKIE not in json.dumps(service.connections())


def test_no_checkbox_or_cancel_never_persists_new_session_and_does_not_clear_holdings(setup):
    service,key,_,_,_=setup
    preview=service.preview(key);service.cancel(key)
    with pytest.raises(ConnectorError,match='EXPIRED'):service.commit(preview['preview_id'],save_browser_session=True)
    assert not service.vault.all('snapshot') and service.vault.get('secret',PREFIX+key)['storage'] is None
    preview=service.preview(key);service.commit(preview['preview_id'])
    assert len(service.vault.all('snapshot'))==1
    assert service.vault.get('secret',PREFIX+key)['storage'] is None
    with pytest.raises(ConnectorError,match='LOGIN_REQUIRED'):
        service.schedule(key,Schedule(mode='interval',minutes=30),service.connection(key)['revision'])


class BrowserNotice:
    def __init__(self, service, key):
        self.service, self.key, self.events = service, key, []
        self.starts, self.forbid = [], False

    def __call__(self, kind, **kwargs):
        assert not self.forbid, 'automatic browser reads must not open status windows'
        self.starts.append((kind, kwargs))
        return self

    def close(self):pass

    def update(self, text):
        self.events.append(('progress', text))

    def finish(self, state, text):
        if state == 'ready':
            assert SyntheticWorker.instances[-1].closed
            assert self.service.vault.get('connector_job', self.key)['status'] == 'preview'
        self.events.append((state, text))


def test_manual_browser_notice_reports_closed_preview_and_never_saved(setup):
    service, key, _, _, _ = setup
    notice = service.feedback = BrowserNotice(service, key)
    preview = service.preview(key)
    assert notice.starts == [(service.load(service.connection(key)['adapter_id']).contents()[0].methods['web'].label,
        {'platform': service.load(service.connection(key)['adapter_id']).contents()[0].name, 'source_kind': 'browser'})]
    assert notice.events[-1][0] == 'ready'
    assert '尚未保存' in notice.events[-1][1] and '窗口已关闭' in notice.events[-1][1]
    assert not service.vault.all('snapshot')
    assert COOKIE not in repr(notice.events) and SUBJECT not in repr(notice.events)
    service.commit(preview['preview_id'], save_browser_session=True)
    assert not any(state == 'success' for state, _ in notice.events)
    notice.forbid = True
    service.preview(key, automatic=True)


@pytest.mark.parametrize('failure', ['CANCELLED', 'EVIDENCE', 'BUSY'])
def test_browser_notice_failed_or_cancelled_does_not_claim_window_closed_without_cleanup(setup, monkeypatch, failure):
    from backend.connector_v3 import service as service_module
    service, key, _, _, _ = setup
    notice = service.feedback = BrowserNotice(service, key)
    if failure == 'BUSY':
        SyntheticWorker.fail_close = True
    else:
        def reject(*args, **kwargs):raise ConnectorError(failure)
        monkeypatch.setattr(service_module, 'verify', reject)
    try:
        with pytest.raises(ConnectorError, match=failure):service.preview(key)
        state, text = notice.events[-1]
        assert state == ('cancelled' if failure == 'CANCELLED' else 'error')
        assert '本次未保存' in text and not service.vault.all('snapshot')
        assert ('窗口已关闭' in text) == (failure != 'BUSY')
        if failure == 'BUSY':assert '请关闭仍在显示' in text
        assert not any(state == 'ready' for state, _ in notice.events)
    finally:
        SyntheticWorker.fail_close = False
        for lease in service.browser_sessions.leases:lease.close()


def test_cookie_and_financial_writes_roll_back_together_then_preview_can_retry(setup,monkeypatch):
    service,key,_,_,_=setup;preview=service.preview(key)
    real=service.vault.put
    def fail(kind,ident,value):
        if kind=='secret' and ident==PREFIX+key and value.get('storage') is not None:raise RuntimeError('synthetic failure')
        return real(kind,ident,value)
    monkeypatch.setattr(service.vault,'put',fail)
    with pytest.raises(RuntimeError,match='synthetic failure'):service.commit(preview['preview_id'],save_browser_session=True)
    assert not service.vault.all('snapshot') and not service.connection(key)['verified']
    assert service.vault.get('secret',PREFIX+key)['storage'] is None
    monkeypatch.setattr(service.vault,'put',real)
    service.commit(preview['preview_id'],save_browser_session=True)
    assert len(service.vault.all('snapshot'))==1


@pytest.mark.parametrize('change',['logout','configure','disable','uninstall','generation','account'])
def test_changed_authority_or_account_cannot_commit_staged_login_or_finances(setup,change):
    service,key,_,_,body=setup;preview=service.preview(key);c=service.connection(key)
    if change=='logout':service.logout_browser(key,c['revision'])
    elif change=='configure':service.configure(body.model_copy(update={'expected_revision':c['revision']}),key)
    elif change in ('disable','uninstall'):
        p=service.vault.get('connector_package',c['adapter_id']);service.action(c['adapter_id'],change,p['revision'])
    elif change=='generation':service.browser_sessions.invalidate(key)
    else:
        account=service.vault.get('account',c['account_id']);account['connector_identities']={'account':'different'}
        service.vault.put('account',c['account_id'],account)
    with pytest.raises(ConnectorError):service.commit(preview['preview_id'],save_browser_session=True)
    assert not service.vault.all('snapshot')
    assert not service.vault.get('secret',PREFIX+key,{}).get('storage')


def test_unchecked_browser_actions_rejected_and_failed_close_retains_lease(setup):
    service,key,_,_,body=setup;c=service.connection(key)
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.configure(body.model_copy(update={'browser_actions':False,'expected_revision':c['revision']}),key)
    SyntheticWorker.fail_close=True
    with pytest.raises(ConnectorError,match='BUSY'):service.preview(key)
    assert not service.vault.all('snapshot') and not service.browser_sessions.leases[-1].released
    with pytest.raises(ConnectorError,match='BUSY'):service.preview(key)
    SyntheticWorker.fail_close=False
    service.browser_sessions.leases[-1].close()


def test_logout_requires_revision_and_preserves_finances_while_pausing_plan(setup):
    service,key,_,_,_=setup;p=service.preview(key);service.commit(p['preview_id'],save_browser_session=True)
    c=service.connection(key);service.schedule(key,Schedule(mode='interval',minutes=30),c['revision'])
    with pytest.raises(ConnectorError,match='CONFLICT'):service.logout_browser(key,c['revision'])
    service.logout_browser(key,service.connection(key)['revision'])
    assert service.connection(key)['schedule']['mode']=='off' and not service.connection(key)['verified']
    assert len(service.vault.all('snapshot'))==1 and service.vault.get('secret',PREFIX+key) is None


def test_non_browser_authorization_serialization_keeps_existing_grants_compatible(setup):
    from backend.connector_v3.authorization import Authorization
    from test_connector_v3 import inputs,signed
    grant,_,_=inputs(signed())
    assert 'browser_actions' not in grant.wire()
    assert Authorization(**grant.wire())==grant


def test_repeated_read_reuses_confirmed_cookie_but_invalidates_earlier_staged_preview(setup):
    service,key,_,_,_=setup;p=service.preview(key);service.commit(p['preview_id'],save_browser_session=True)
    first=service.preview(key);old=service.previews[first['preview_id']]['value']['browser_stage']
    first_generation=old.generation
    second=service.preview(key)
    assert old.storage is None and SyntheticWorker.instances[-1].initial==storage()
    assert service.previews[second['preview_id']]['value']['browser_stage'].generation!=first_generation
    with pytest.raises(ConnectorError,match='EXPIRED'):service.commit(first['preview_id'],save_browser_session=True)
    service.commit(second['preview_id'],save_browser_session=True)
    assert service.connections()[0]['credentials']['browser'] is True


def test_staged_material_cleared_by_expiry_shutdown_and_cancel_after_verification(setup,monkeypatch):
    service,key,_,_,_=setup;p=service.preview(key)
    item=service.previews[p['preview_id']];stage=item['value']['browser_stage'];item['expires']=0
    with pytest.raises(ConnectorError,match='EXPIRED'):service.commit(p['preview_id'],save_browser_session=True)
    assert stage.storage is None
    from backend.connector_v3 import service as service_module
    real=service_module.verify
    cancel=threading.Event()
    def completed(*args,**kwargs):
        result=real(*args,**kwargs);cancel.set();return result
    monkeypatch.setattr(service_module,'verify',completed)
    with pytest.raises(ConnectorError,match='CANCELLED'):service.preview(key,cancel=cancel)
    assert not service.vault.all('snapshot')
    monkeypatch.setattr(service_module,'verify',real)
    p=service.preview(key);stage=service.previews[p['preview_id']]['value']['browser_stage']
    service.close();assert stage.storage is None
    with pytest.raises(ConnectorError):service.commit(p['preview_id'],save_browser_session=True)


def test_disconnect_and_shared_platform_data_cleanup_remove_staged_and_saved_login(setup):
    from backend.import_management import RemovalBody,RemovalTarget,removal_plan,remove_imports
    service,key,_,_,_=setup;p=service.preview(key);service.commit(p['preview_id'],save_browser_session=True)
    p=service.preview(key);stage=service.previews[p['preview_id']]['value']['browser_stage']
    ident=service.connection(key)['adapter_id']
    with service.lock,service.vault.transaction():
        plan=removal_plan(service.vault,RemovalTarget(adapter_id=ident))[0]
        remove_imports(service.vault,RemovalBody(adapter_id=ident,revision=plan['revision']))
        service.prune_removed()
    assert stage.storage is None and service.vault.get('secret',PREFIX+key) is None
    assert service.vault.get('connector_connection',key) is None
    assert not service.vault.all('snapshot')


def test_failed_independent_proof_keeps_old_session_and_finances_without_new_stage(setup,monkeypatch):
    from backend.connector_v3 import service as service_module
    service,key,_,_,_=setup;p=service.preview(key);service.commit(p['preview_id'],save_browser_session=True)
    previous=service.vault.all('snapshot')
    def reject(*args,**kwargs):raise ConnectorError('EVIDENCE')
    monkeypatch.setattr(service_module,'verify',reject)
    with pytest.raises(ConnectorError,match='EVIDENCE'):service.preview(key)
    assert service.vault.all('snapshot')==previous
    assert service.vault.get('secret',PREFIX+key)['storage']==storage()
    assert not any(item['kind']=='import' for item in service.previews.values())


def test_login_expiry_during_automatic_read_pauses_and_forgets_session_but_keeps_finances(setup,monkeypatch):
    service,key,_,_,_=setup;p=service.preview(key);service.commit(p['preview_id'],save_browser_session=True)
    c=service.connection(key);service.schedule(key,Schedule(mode='interval',minutes=30),c['revision'])
    previous=service.vault.all('snapshot')
    def expired(*args,**kwargs):raise ConnectorError('LOGIN_REQUIRED')
    monkeypatch.setattr(SyntheticWorker,'execute',expired)
    with pytest.raises(ConnectorError,match='LOGIN_REQUIRED'):service.preview(key,automatic=True)
    assert service.vault.all('snapshot')==previous
    assert service.connection(key)['schedule']['mode']=='off' and not service.connection(key)['verified']
    assert service.vault.get('secret',PREFIX+key) is None
    assert service.vault.get('connector_job',key)['code']=='LOGIN_REQUIRED'


def test_public_browser_needs_no_cookie_consent_and_still_uses_the_same_commit_guards(setup):
    service,key,signing,files,body=setup;m=synthetic_manifest(public=True);m.version='0.2.0'
    files['manifest.json']=canonical(m.model_dump(mode='json'))
    p=service.inspect(build_package(files,signing));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    service.configure(body.model_copy(update={'accepted_digest':p['digest'],'accepted_permissions':p['permission_hash'],
        'expected_revision':service.connection(key)['revision']}),key)
    p=service.preview(key);assert p['browser_session_available'] is False
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.commit(p['preview_id'],save_browser_session=True)
    service.commit(p['preview_id'])
    c=service.connection(key);service.schedule(key,Schedule(mode='interval',minutes=30),c['revision'])
    p=service.preview(key,automatic=True);service.commit(p['preview_id'],automatic=True)
    assert len(service.vault.all('snapshot'))==1
    assert service.vault.get('secret',PREFIX+key)['storage'] is None


def test_browser_endpoint_commit_consent_and_logout_use_generic_routes(setup):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.connector_v3.routes import connector_router
    service,key,_,_,_=setup
    app=FastAPI();app.include_router(connector_router(SimpleNamespace(connectors=service)))
    with TestClient(app) as client:
        preview=client.post('/api/connectors/connections/'+key+'/preview',json={})
        assert preview.status_code==200 and COOKIE not in preview.text
        result=client.post('/api/connectors/commit',json={'preview_id':preview.json()['preview_id'],'save_browser_session':True})
        assert result.status_code==200 and service.connections()[0]['credentials']['browser']
        result=client.post('/api/connectors/connections/'+key+'/logout-browser',json={'revision':service.connection(key)['revision']})
        assert result.status_code==200 and service.vault.get('secret',PREFIX+key) is None


def test_driver_rejects_operations_outside_fixed_grant_before_opening_any_browser(setup):
    service,key,_,_,_=setup;c=service.connection(key);p=service.load(c['adapter_id']);m,_=p.contents()
    driver=BrowserBroker(service.browser_sessions,p,c,interactive=True)
    modified=m.operations['identity'].model_copy(update={'purpose':'Undeclared purpose'})
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):driver.validate(modified)
    assert driver.worker is None and driver.lease is None
    driver.close()


def test_manager_expiry_clears_private_stage_even_without_a_new_preview(setup):
    service,key,_,_,_=setup;p=service.preview(key)
    stage=service.previews[p['preview_id']]['value']['browser_stage'];stage.expires=0
    service.tick();assert stage.storage is None
    with pytest.raises(ConnectorError,match='EXPIRED'):service.commit(p['preview_id'],save_browser_session=True)
    assert not service.vault.all('snapshot')


@pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in actual Edge service test with synthetic HTTPS only')
def test_actual_bounded_edge_signed_wasm_service_preview_commit_and_automatic_reuse(setup,monkeypatch):
    from backend.connector_v3 import browser_process as bounded
    from backend.desktop_feedback import DesktopNotice, NoticeFactory
    service,key,_,_,_=setup
    service.feedback = NoticeFactory('http://127.0.0.1:8799/')
    monkeypatch.setattr(browser_driver,'BrowserWorker',bounded.BrowserWorker)
    monkeypatch.setattr(bounded,'_worker',_service_renderer_worker)
    p=service.preview(key)
    notice=service.feedback.current
    assert isinstance(notice,DesktopNotice) and notice.process.poll() is None
    assert p['snapshots'][0]['summary']['totals']=={'CNY':'125.00'}
    assert COOKIE not in json.dumps(p) and not service.vault.all('snapshot')
    service.commit(p['preview_id'],save_browser_session=True)
    assert service.vault.get('secret',PREFIX+key)['storage']==storage()
    p=service.preview(key,automatic=True)
    assert service.feedback.current is notice  # No second native window for scheduled reads.
    service.commit(p['preview_id'],automatic=True)
    assert service.connections()[0]['credentials']['browser'] is True
    assert len(service.vault.all('snapshot'))==1  # Same independent source result, no duplicate.
    assert all(lease.released for lease in service.browser_sessions.leases)


def _service_renderer_worker(pipe,*arguments):
    """Production worker/Edge/DOM with fake source transport; never user login."""
    import httpx
    from backend.connector_v3 import browser_network,browser_process
    from backend import network as settings
    from backend.adapters import network as shared
    real_client=httpx.Client
    sections=[]
    for row in rows():
        fields=''.join('<span class="'+name+'">'+value+'</span>' for name,value in row.items() if name!='section')
        sections.append('<section id="'+row['section']+'"><div class="row">'+fields+'</div></section>')
    page='''<!doctype html><meta charset="utf-8"><div id="loaded">loaded</div>
    <div id="identity"><span class="subject">'''+SUBJECT+'''</span></div>
    <div id="summary"><span class="total">125.00</span><span class="count">2</span>
    <span class="daily">0.10</span><span class="cumulative">-1.50</span></div>
    <div id="assets">'''+''.join(sections)+'</div>'
    def remote(request):
        assert request.url.host=='93.184.216.34' and request.url.path=='/assets'
        if arguments[3] is False:assert request.headers['cookie']=='session='+COOKIE  # automatic reuse
        return httpx.Response(200,content=page.encode(),headers=[('Content-Type','text/html; charset=utf-8'),
            ('Set-Cookie','session='+COOKIE+'; Path=/; Secure; HttpOnly; SameSite=Lax')])
    browser_network.httpx.Client=lambda **kw:real_client(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False)
    settings.read_system_proxy=lambda:None
    shared.socket.getaddrinfo=lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))]
    original=browser_process.launch_options
    browser_process.launch_options=lambda *a,**kw:{**original(*a,**kw),'headless':True}
    browser_process._worker(pipe,*arguments)
