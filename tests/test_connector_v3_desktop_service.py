"""Real package/runtime/service with a synthetic UI driver and isolated vault."""
import copy

import pytest

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.models import Schedule
from backend.vault import Vault
from tests.test_connector_v3_usmart import ROOT,SGTree,SyntheticDesktop,capture_with_closed_rows,fast_wasm,package
from tests.test_usmart_desktop import capture,cash_capture


@pytest.fixture
def installed(tmp_path,package,fast_wasm,monkeypatch):
    vault=Vault(tmp_path,test_key=b's'*32);service=ConnectorService(vault,enabled=True)
    p=service.inspect(package.raw);service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account('org.folio.usmart','合成测试账户')['id']
    record=service.catalog()['installed'][0]
    created=[]
    class DriverBroker(SyntheticDesktop):
        simulation=False
        capabilities=SyntheticDesktop.capabilities
        def __init__(self,*,interactive,navigation):
            self.options=(interactive,navigation)
            super().__init__(SGTree(cash_capture(frozen='2.50')))
            self.session.driver.page='home'
            self.session.navigation=navigation;created.append(self)
    monkeypatch.setattr('backend.connector_v3.host.DesktopBroker',DriverBroker)
    yield service,account,record,created
    service.close();vault.db.close()


def configure(installed,method,navigation=True):
    service,account,p,_=installed
    return service.configure(ConnectionBody(adapter_id=p['id'],account_id=account,method=method,
        scopes=p['manifest']['methods'][method]['scopes'],desktop_navigation=navigation,
        accepted_digest=p['active'],accepted_permissions=p['permissions']))['id']


def test_desktop_install_configure_preview_commit_and_independent_tasks(installed):
    service,account,p,created=installed
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):configure(installed,'desktop_stocks',False)
    stocks=configure(installed,'desktop_stocks');cash=configure(installed,'desktop_cash')
    # The synthetic broker models the user's selected starting page.
    from backend.connector_v3.host import DesktopBroker
    def stock_broker():
        broker=DesktopBroker(interactive=True,navigation=True)
        broker.session.driver.page='home'
        return broker
    preview=service.preview(stocks,broker=stock_broker())
    assert service.vault.all('snapshot')==[]
    assert preview['snapshots'][0]['holdings'][0]['symbol']=='SYNTH'
    service.commit(preview['preview_id'])
    service.commit(service.preview(cash)['preview_id'])
    currents=service.vault.all('current')
    assert len(currents)==2 and {c['partition_id'] for c in currents}=={'desktop_us_equities','desktop_usd_cash'}
    assert next(c for c in currents if c['partition_id']=='desktop_usd_cash')['holdings'][0]['value']=='28.00'
    assert all(c['account_id']==account for c in currents)
    assert all(c['verified'] for c in service.connections())
    assert all(b.options==(True,True) for b in created) and all(b.session.closed for b in created)
    service.preview(stocks,broker=stock_broker())  # Repeated preview cannot modify either committed scope.
    assert service.vault.all('current')==currents


def test_only_confirmed_stock_preview_removes_closed_positions(installed):
    from backend.connector_v3.host import DesktopBroker
    service,_,_,_=installed
    stocks=configure(installed,'desktop_stocks');cash=configure(installed,'desktop_cash')
    after=capture_with_closed_rows()
    before=copy.deepcopy(after)
    for row in before['groups']['美股碎股持仓']['rows'][1:]:
        row['cells'][1]='1';row['cells'][6]='24.50'

    def preview(data):
        broker=DesktopBroker(interactive=True,navigation=True)
        broker.session.driver=SGTree(data)
        broker.session.driver.group=1
        return service.preview(stocks,broker=broker)

    service.commit(preview(before)['preview_id'])
    service.commit(service.preview(cash)['preview_id'])
    baseline=service.vault.all('current')
    assert len(next(c for c in baseline if c['partition_id']=='desktop_us_equities')['holdings'])==3
    preview(after)
    service.cancel(stocks)
    assert service.vault.all('current')==baseline
    updated=preview(after)
    assert [h['symbol'] for h in updated['snapshots'][0]['holdings']]==['SYNTH']
    service.commit(updated['preview_id'])
    current={c['partition_id']:c for c in service.vault.all('current')}
    assert [h['symbol'] for h in current['desktop_us_equities']['holdings']]==['SYNTH']
    assert current['desktop_usd_cash']==next(c for c in baseline if c['partition_id']=='desktop_usd_cash')


def test_desktop_schedule_and_automatic_read_are_manual_only(installed):
    service,_,_,created=installed;key=configure(installed,'desktop_cash')
    preview=service.preview(key)
    assert preview['automatic_allowed'] is False
    with pytest.raises(ConnectorError,match='MANUAL_ONLY'):
        service.commit(preview['preview_id'],automatic=True)
    service.commit(preview['preview_id'])
    before=copy.deepcopy(service.vault.all('current'));calls=len(created)
    for mode in ('interval','daily'):
        with pytest.raises(ConnectorError,match='MANUAL_ONLY'):
            service.schedule(key,Schedule(mode=mode,minutes=1),service.connection(key)['revision'])
    with pytest.raises(ConnectorError,match='MANUAL_ONLY'):service.preview(key,automatic=True)
    service.scheduled_run(key)
    assert len(created)==calls and service.vault.all('current')==before
    service.schedule(key,Schedule(mode='off'),service.connection(key)['revision'])


@pytest.mark.parametrize('trigger',['startup','tick','queued'])
def test_existing_desktop_plan_is_paused_without_driver_or_financial_changes(installed,trigger):
    service,_,_,created=installed;key=configure(installed,'desktop_cash')
    service.commit(service.preview(key)['preview_id'])
    kinds=('current','snapshot','override','pnl_override','import_run','secret')
    before={k:copy.deepcopy(service.vault.all(k)) for k in kinds};calls=len(created)
    c=service.connection(key);old=Schedule(mode='interval',minutes=30).model_dump()
    c['schedule']=old;service.vault.put('connector_connection',key,c)
    job=service.vault.get('connector_job',key);job['next_run']='2020-01-01T00:00:00Z';service.vault.put('connector_job',key,job)
    restarted=None
    try:
        if trigger=='startup':restarted=ConnectorService(service.vault,enabled=True)
        elif trigger=='tick':service.tick()
        else:service.scheduled_run(key)
        assert service.connection(key)['schedule']['mode']=='off'
        assert service.connection(key)['pending_schedule']==old
        assert service.connection(key)['verified'] and service.connection(key)['grant']
        assert service.vault.get('connector_job',key)['next_run'] is None
        assert len(created)==calls
        assert all(service.vault.all(k)==v for k,v in before.items())
    finally:
        if restarted:restarted.close()


def test_changed_account_in_desktop_preview_keeps_existing_holdings(installed,monkeypatch):
    service,_,_,_=installed;key=configure(installed,'desktop_cash')
    service.commit(service.preview(key)['preview_id']);before=service.vault.all('current')
    data=cash_capture();data['identity']='99990002'
    class Changed(SyntheticDesktop):
        simulation=False
        def __init__(self,**kwargs):
            super().__init__(SGTree(data));self.session.driver.page='home'
    monkeypatch.setattr('backend.connector_v3.host.DesktopBroker',Changed)
    with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(key)
    assert service.vault.all('current')==before


def test_cancel_and_simulator_cannot_save_partial_desktop_result(installed):
    import threading
    service,_,_,_=installed;key=configure(installed,'desktop_cash')
    cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):service.preview(key,cancel=cancel)
    driver=SGTree(cash_capture());driver.page='home'
    with pytest.raises(ConnectorError,match='EVIDENCE'):service.preview(key,broker=SyntheticDesktop(driver))
    assert service.vault.all('snapshot')==[] and not service.connection(key)['verified']


def test_notice_labels_come_from_manifest_and_preview_never_claims_saved(installed):
    service,_,p,_=installed;key=configure(installed,'desktop_cash');events=[]
    class Notice:
        def __call__(self,kind,**kw):events.append(('start',kind,kw));return self
        def update(self,message):events.append(('progress',message))
        def finish(self,state,message):
            assert state=='ready'
            assert service.vault.get('connector_job',key)['status']=='preview'
            assert not service.vault.all('snapshot')
            events.append((state,message))
        def close(self):pass
    service.feedback=Notice();preview=service.preview(key)
    assert events[0]==('start','现金账户同步',{'platform':p['manifest']['name']})
    assert events[-1][0]=='ready' and '尚未保存' in events[-1][1]
    assert service.vault.all('snapshot')==[]
    service.commit(preview['preview_id'])
    assert service.vault.get('connector_job',key)['status']=='success'
    assert service.vault.all('current') and key not in service.active
    assert not any(event[0]=='success' for event in events)


@pytest.mark.parametrize('method,page',[('desktop_stocks','我的'),('desktop_cash','我的')])
def test_wrong_start_page_survives_service_error_redaction(installed,method,page):
    service,_,_,_=installed;key=configure(installed,method);events=[]
    class Notice:
        def __call__(self,*args,**kwargs):return self
        def update(self,message):pass
        def finish(self,state,message):events.append(message)
        def close(self):pass
    service.feedback=Notice()
    driver=SGTree(cash_capture());driver.page='trade'
    broker=SyntheticDesktop(driver);broker.simulation=False
    with pytest.raises(ConnectorError,match=page) as error:service.preview(key,broker=broker)
    assert error.value.code=='START_PAGE' and not driver.actions
    assert page in service.connections()[0]['state']['message']
    assert page in events[-1] and not service.vault.all('snapshot')


def test_self_signed_new_platform_can_install_and_run_the_same_desktop_capabilities(tmp_path,fast_wasm):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from backend.connector_v3.tooling import load_files
    files=load_files(ROOT);m=read_json(files['manifest.json']);m.update(id='independent.synthetic.desktop',name='合成桌面平台',author='第三方')
    files['manifest.json']=canonical(m);vault=Vault(tmp_path,test_key=b't'*32);service=ConnectorService(vault,enabled=True)
    try:
        p=service.inspect(build_package(files,Ed25519PrivateKey.generate()))
        service.install(p['preview_id'],p['digest'],p['permission_hash']);record=service.catalog()['installed'][0]
        assert not record['official']
        account=service.create_account(m['id'],'合成账户')['id']
        key=configure((service,account,record,[]),'desktop_stocks')
        broker=SyntheticDesktop(SGTree(capture()));broker.simulation=False  # Trusted host fixture only.
        service.commit(service.preview(key,broker=broker)['preview_id'])
        assert service.vault.all('current')[0]['platform_id']==m['id']
    finally:service.close();vault.db.close()
