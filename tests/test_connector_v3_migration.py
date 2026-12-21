"""Exercise migration on encrypted synthetic vaults, never the user's database."""
import copy
import hashlib
import shutil

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from backend.adapters.package import build_package,read_signed_archive,digest
from backend.adapters.registry import Registry,permission_hash
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.backup import export_backup,restore_backup
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.desktop import CAPABILITIES
from backend.connector_v3.package import inspect_package
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import load_files
from backend.models import Schedule
from backend.portfolio import latest_snapshots,holding_id,save_snapshot,dashboard
from backend.adapters.legacy_desktop_data import parse_capture,snapshot
from backend.vault import Vault
from tests.test_connector_v3_usmart import ROOT,SGTree,SyntheticDesktop,fast_wasm
from tests.test_connector_v3_usmart_statement import pdf
from tests.test_usmart_desktop import baseline,capture,cash_capture
from tests.test_finance import statement_text
from tests.fixtures.legacy_archives import retain_legacy_archive,legacy_package

IDENT='org.folio.usmart'


@pytest.fixture
def legacy(tmp_path,monkeypatch,fast_wasm):
    key=Ed25519PrivateKey.generate()
    publisher=digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    monkeypatch.setattr('backend.adapters.registry.official_key',lambda:publisher)
    monkeypatch.setattr('backend.adapters.archive_registry.official_key',lambda:publisher)
    monkeypatch.setattr('backend.connector_v3.package.official_key',lambda:publisher)
    vault=Vault(tmp_path/'source',test_key=b'M'*32);registry=Registry(vault)
    oldfiles=read_signed_archive(legacy_package(IDENT))['files']
    old=retain_legacy_archive(vault,build_package(oldfiles,key))
    baseline(vault)
    account=latest_snapshots(vault)[0]['account_id']
    a=vault.get('account',account)
    a['partitions']+=['desktop_us_equities','desktop_usd_cash']
    a['fingerprint']=digest(b'usmart:12345678')
    vault.put('account',account,a)
    for source,scope,partition in [('usmart_desktop','stocks','desktop_us_equities'),('usmart_desktop_cash','cash','desktop_usd_cash')]:
        parsed=parse_capture(cash_capture() if scope=='cash' else capture(),scope=scope)
        snap=snapshot(parsed,'测试账户',account,at='2026-02-01T00:00:00Z')
        save_snapshot(vault,snap)
        vault.put('secret',source,{'account_id':account,'account':'测试账户','identity_hash':parsed['identity_hash']})
        vault.put('config',source,{'expected_account':'测试账户','schedule':Schedule(mode='daily',times=['09:15','18:20'],timezone='Asia/Singapore',catch_up=False).model_dump()})
        vault.put('job',source,{'status':'success','last_success':'2026-02-01T00:00:00Z'})
    vault.put('config','usmart_mail',{'expected_account':'测试账户','username':'synthetic@example.test',
        'mail_provider':'imap','host':'imap.163.com','schedule':Schedule(mode='interval',minutes=75).model_dump()})
    vault.put('secret','mail',{'auth_code':'SYNTHETIC-MAIL','pdf_password':'SYNTHETIC-PDF','licaitong_pdf_password':'OTHER-PDF'})
    vault.put('adapter_connection','old-mail',{'id':'old-mail','adapter_id':IDENT,'account_id':account,
        'partition_id':'holdings','kind':'mail','sender':'statement@mailservice3.usmart.sg','subject':'日结单',
        'schedule':Schedule(mode='interval',minutes=60).model_dump(),'parameters':{},'verified':True,
        'permissions':permission_hash(old['manifest']),'revision':'old-revision'})
    vault.put('secret','adapter:old-mail',{'pdf_password':'SYNTHETIC-PDF'})
    current=next(s for s in latest_snapshots(vault) if s['partition_id']=='desktop_us_equities')
    row=holding_id(current,current['holdings'][0])
    vault.put('override',row,{'snapshot_id':current['id'],'cost':'32','cost_source':'manual'})
    vault.put('pnl_override',row,{'mode':'total_cost','amount':'32','currency':'USD','quantity':'.4',
        'snapshot_id':current['id'],'at':'2026-02-01T00:00:00Z'})
    package=inspect_package(build_package(load_files(ROOT),key))
    service=ConnectorService(vault,enabled=True)
    yield service,package,account,registry,row
    service.close();vault.db.close()


def install(legacy):
    service,p,_,_,_=legacy
    inspected=service.inspect(p.raw)
    service.install(inspected['preview_id'],inspected['digest'],inspected['permission_hash'],migrate_legacy=True)
    return inspected


def test_isolated_copy_pauses_tasks_without_losing_migration_plans(legacy):
    from backend.connector_v3.acceptance import pause_copied_tasks
    service,p,_,_,_=legacy
    pause_copied_tasks(service.vault)
    preview=install(legacy)
    assert preview['migration']['scheduled']==4
    connections=service.vault.all('connector_connection')
    assert all(c['schedule']['mode']=='off' for c in connections)
    plans=[c['pending_schedule'] for c in connections]
    assert sum(p['mode']=='daily' and p['times']==['09:15','18:20'] for p in plans)==2
    assert sorted(p['minutes'] for p in plans if p['mode']=='interval')==[60,75]


@pytest.mark.parametrize('manual',[False,True])
def test_migration_preserves_displayed_source_values_and_returns_despite_cached_quotes(legacy,manual):
    service,_,_,_,row=legacy;v=service.vault
    if not manual:
        v.delete('override',row);v.delete('pnl_override',row)
    v.put('market_data','us_stock:SYNTH',{'quote':{'price':'999','currency':'USD',
        'as_of':'2099-01-01T00:00:00Z','kind':'quote','source':'synthetic'}})
    before=dashboard(v)
    install(legacy)
    after=dashboard(v)
    for key in ('gross','net','liabilities','pnl','cost_pnl'):
        assert after.get(key)==before.get(key)
    fields=('id','symbol','quantity','price','value','cost','pnl_amount','unrealized_percent','reported_returns')
    def financials(state):
        return sorted([{k:h.get(k) for k in fields} for h in state['holdings']],key=lambda h:h['id'])
    assert financials(after)==financials(before)
    assert all(h['valuation_kind']=='source' for h in after['holdings'] if h['method']=='desktop')


def authorize(service,c):
    p=service.vault.get('connector_package',c['adapter_id'])
    body=ConnectionBody(adapter_id=c['adapter_id'],account_id=c['account_id'],method=c['method'],scopes=c['scopes'],
        config=c['config'],accepted_digest=p['active'],accepted_permissions=p['permissions'],
        desktop_navigation=c['kind']=='desktop',expected_revision=c['revision'])
    service.configure(body,c['id'])


def desktop(monkeypatch,data=None):
    class Driver(SyntheticDesktop):
        simulation=False
        capabilities=CAPABILITIES
        def __init__(self,**kw):super().__init__(SGTree(data or cash_capture()))
    monkeypatch.setattr('backend.connector_v3.host.DesktopBroker',Driver)


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
def test_explicit_consent_preserves_values_ids_costs_and_pauses_both_paths(legacy,monkeypatch,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,p,account,registry,row=legacy;v=service.vault
    before=copy.deepcopy(v.all('snapshot'));override=v.get('override',row)
    inspected=service.inspect(p.raw)
    assert inspected['migration']=={'accounts':1,'connections':4,'snapshots':3,'scheduled':4,'previous_version':registry.catalog()['installed'][0]['manifest']['version']}
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.install(inspected['preview_id'],inspected['digest'],inspected['permission_hash'])
    assert v.all('snapshot')==before and not list(v.directory.glob('*connector3*'))
    install(legacy)
    assert {s['id'] for s in v.all('snapshot')}=={s['id'] for s in before}
    for old in before:
        new=v.get('snapshot',old['id'])
        for field in ('as_of','fetched_at','liabilities','account_id','partition_id'):assert new[field]==old[field]
        for a,b in zip(old['holdings'],new['holdings']):
            assert {k:value for k,value in a.items() if k!='market'}=={k:value for k,value in b.items() if k!='market'}
    assert v.get('override',row)==override
    assert v.get('account',account)['platform_id']==IDENT and len(v.all('account'))==1
    assert len(v.all('connector_connection'))==4 and not v.all('adapter_connection')
    assert all(not c['verified'] and c['grant'] is None and c['schedule']['mode']=='off' for c in v.all('connector_connection'))
    for c in v.all('connector_connection'):
        if c['kind']=='desktop':
            assert v.get('connector_job',c['id'])['last_success']=='2026-02-01T00:00:00Z'
            assert v.get('connector_job',c['id'])['status']=='review_required'
    assert v.get('secret','connector:old-mail')=={'pdf_password':'SYNTHETIC-PDF'}
    assert v.get('secret','mail')=={'auth_code':'SYNTHETIC-MAIL','licaitong_pdf_password':'OTHER-PDF'}
    assert not v.get('secret','usmart_desktop') and not v.get('secret','usmart_desktop_cash')
    assert all(v.get('config',s)['schedule']['mode']=='off' for s in ('usmart_desktop','usmart_desktop_cash','usmart_mail'))
    assert not [r for r in registry.catalog()['installed']+registry.catalog()['bundled'] if r['id']==IDENT]
    from backend.adapters.package import AdapterError
    with pytest.raises(AdapterError,match='迁移'):registry.load(IDENT)
    with pytest.raises(AdapterError,match='迁移'):registry.load(IDENT,inactive=True)
    records=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    # On 0.5 the old runtime's upper bound can reject inspection before its
    # migrated-ID guard. Either refusal must preserve the current state.
    with pytest.raises(AdapterError):registry.inspect_official(IDENT)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==records
    assert sum(len(s['holdings']) for s in latest_snapshots(v))==2
    assert sum(float(s['liabilities'].get('USD',0)) for s in latest_snapshots(v))==3


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
@pytest.mark.parametrize('failure',['busy','changed','write','checkpoint'])
def test_migration_conflict_and_failures_preserve_old_records_and_archive(legacy,monkeypatch,failure,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,p,_,registry,_=legacy;v=service.vault
    inspected=service.inspect(p.raw)
    if failure=='busy':service.legacy_busy=lambda _:True
    elif failure=='changed':
        c=v.get('config','usmart_desktop');c['schedule']['minutes']=99;v.put('config','usmart_desktop',c)
    before={k:v.all(k) for k in ('account','snapshot','adapter','adapter_connection','secret','config')}
    original=v.put
    if failure=='write':
        def fail(kind,key,value):
            if kind=='connector_blob':raise RuntimeError('synthetic disk failure')
            return original(kind,key,value)
        monkeypatch.setattr(v,'put',fail)
    if failure=='checkpoint':monkeypatch.setattr(v,'migration_backup',lambda _:(_ for _ in ()).throw(OSError('synthetic checkpoint failure')))
    with pytest.raises((ConnectorError,RuntimeError,OSError)):
        service.install(inspected['preview_id'],inspected['digest'],inspected['permission_hash'],migrate_legacy=True)
    assert {k:v.all(k) for k in before}==before
    assert not v.all('connector_package') and not v.all('connector_connection')
    assert LegacyAdapterMetadata(v).export(IDENT)['digest']==v.get('adapter',IDENT)['active']
    assert inspected['preview_id'] in service.previews


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
def test_checkpoint_is_encrypted_and_can_reopen_original_database(legacy,tmp_path,monkeypatch,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,_,_,registry,_=legacy;v=service.vault
    before=v.all('snapshot')
    install(legacy)
    backup=list(v.directory.glob('before-schema-connector3-*.sqlite3'))
    assert len(backup)==1
    assert b'SYNTHETIC-PDF' not in backup[0].read_bytes()
    restore=tmp_path/'checkpoint';restore.mkdir()
    shutil.copyfile(backup[0],restore/'portfolio.sqlite3')
    restored=Vault(restore,test_key=b'M'*32)
    try:
        assert restored.all('snapshot')==before and not restored.all('connector_package')
        assert LegacyAdapterMetadata(restored).export(IDENT)['digest']==restored.get('adapter',IDENT)['active']
        assert restored.get('config','usmart_desktop')['schedule']['mode']=='daily'
        assert restored.get('secret','mail')['pdf_password']=='SYNTHETIC-PDF'
    finally:restored.db.close()


def test_changed_publisher_is_not_allowed_to_inherit_credentials(legacy):
    service,p,_,_,_=legacy
    record=service.vault.get('adapter',IDENT);record['publisher']='0'*64;service.vault.put('adapter',IDENT,record)
    with pytest.raises(ConnectorError,match='MIGRATION'):service.inspect(p.raw)
    assert not service.vault.all('connector_package')


def test_migrated_desktop_rechecks_identity_and_keeps_plan_manual(legacy,monkeypatch):
    service,_,account,_,row=legacy;install(legacy);v=service.vault
    stocks=next(c for c in service.connections() if c['method']=='desktop_stocks')
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.preview(stocks['id'])
    authorize(service,stocks)
    before=v.all('snapshot')
    changed=cash_capture();changed['identity']='99990002';desktop(monkeypatch,changed)
    with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(stocks['id'])
    assert v.all('snapshot')==before
    desktop(monkeypatch)
    service.commit(service.preview(stocks['id'])['preview_id'])
    c=service.connection(stocks['id'])
    assert c['verified'] and c['schedule']['mode']=='off' and c['pending_schedule']['times']==['09:15','18:20']
    current=next(s for s in latest_snapshots(v) if s['partition_id']=='desktop_us_equities')
    assert holding_id(current,current['holdings'][0])==row
    assert v.get('override',row)['cost']=='32'
    shown=next(h for h in dashboard(v,'USD')['holdings'] if h['symbol']=='SYNTH')
    assert shown['cost_source']=='manual' and str(shown['cost'])=='32'
    plan=Schedule.model_validate(c['pending_schedule'])
    before={kind:copy.deepcopy(v.all(kind)) for kind in ('snapshot','current','override','import_run')}
    with pytest.raises(ConnectorError,match='MANUAL_ONLY'):
        service.schedule(c['id'],plan,c['revision'])
    assert service.connection(c['id'])==c
    service.scheduled_run(c['id'])
    assert {kind:v.all(kind) for kind in before}==before
    preview=service.preview(c['id'])
    assert preview['automatic_allowed'] is False
    service.commit(preview['preview_id'])
    assert service.connection(c['id'])['schedule']['mode']=='off'
    assert v.get('override',row)['cost']=='32'
    assert all(other['schedule']['mode']=='off' for other in service.connections() if other['id']!=c['id'])
    assert set(v.get('account',account)['connector_identities'])=={'client'}


def test_statement_identity_is_distinct_from_client_identity_and_cannot_switch(legacy,monkeypatch):
    service,_,account,_,_=legacy;install(legacy);v=service.vault
    desktop(monkeypatch)
    c=next(c for c in service.connections() if c['method']=='desktop_stocks');authorize(service,c)
    service.commit(service.preview(c['id'])['preview_id'])
    p=v.get('connector_package',IDENT)
    key=service.configure(ConnectionBody(adapter_id=IDENT,account_id=account,method='file',scopes=['holdings'],
        accepted_digest=p['active'],accepted_permissions=p['permissions']))['id']
    service.commit(service.preview(key,data=pdf(statement_text()))['preview_id'])
    assert set(v.get('account',account)['connector_identities'])=={'client','statement'}
    before=v.all('snapshot')
    with pytest.raises(ConnectorError,match='IDENTITY'):
        service.preview(key,data=pdf(statement_text().replace('12345678','87654321')))
    assert v.all('snapshot')==before


def test_backup_restore_keeps_migration_binding_but_not_credentials_or_authority(legacy,tmp_path):
    service,_,account,_,_=legacy;install(legacy);v=service.vault
    blob=export_backup(v,'synthetic-backup-password')
    restored=Vault(tmp_path/'portable',test_key=b'P'*32)
    try:
        restore_backup(restored,blob,'synthetic-backup-password')
        assert not restored.all('secret') and not restored.all('connector_blob')
        assert restored.get('account',account)['connector_identity_constraints']==v.get('account',account)['connector_identity_constraints']
        assert all(c['schedule']['mode']=='off' and c['grant'] is None for c in restored.all('connector_connection'))
        assert {holding_id(s,h) for s in latest_snapshots(restored) for h in s['holdings']}=={holding_id(s,h) for s in latest_snapshots(v) for h in s['holdings']}
        assert not restored.all('connector_package')[0]['installed']
        with pytest.raises(ValueError):Registry(restored).load(IDENT)
    finally:restored.db.close()


def test_custom_statement_partition_and_unapproved_quotes_keep_their_bindings(legacy):
    service,_,account,_,_=legacy;v=service.vault
    a=v.get('account',account);a['partitions'].append('daily_statement');v.put('account',account,a)
    c=v.get('adapter_connection','old-mail');c['partition_id']='daily_statement';v.put('adapter_connection','old-mail',c)
    old=next(s for s in v.all('snapshot') if s['partition_id']=='holdings')
    old['partition_id']='daily_statement'
    for h in old['holdings']:
        h['market']='';h['quote_approved']=False
    v.put('snapshot',old['id'],old);v.delete('meta','indexed')
    before=holding_id(old,old['holdings'][0])
    install(legacy)
    c=service.connection('old-mail');authorize(service,c)
    assert service.connection(c['id'])['partition_map']=={'holdings':'daily_statement'}
    mapped=v.get('snapshot',old['id'])
    assert mapped['summary']['coverage_units']['us_equities']['holdings']==[0]
    assert all(not h['quote_approved'] for h in mapped['holdings'])
    assert holding_id(mapped,mapped['holdings'][0])==before
    assert len([h for s in latest_snapshots(v) for h in s['holdings'] if h['symbol']=='SYNTH'])==1


def test_old_preview_cannot_reinstall_legacy_package_after_migration(legacy):
    service,_,_,registry,_=legacy
    old=LegacyAdapterMetadata(service.vault).export(IDENT)
    # Model an already reviewed installer left pending by the old host, without
    # invoking its retired parser merely to prepare the historical fixture.
    preview=registry.preview('install',{'data':old['raw'],'package':old,
        'expected':service.vault.get('adapter',IDENT)['revision'],'trust_changed':False},
        {'digest':old['digest'],'manifest':old['manifest']})
    install(legacy)
    from backend.adapters.package import AdapterError
    with pytest.raises(AdapterError,match='迁移'):
        registry.install(preview['preview_id'],preview['digest'],permission_hash(preview['manifest']))


def test_legacy_cost_basis_continues_into_new_statement_without_reset(legacy):
    from backend.models import Snapshot
    from tests.test_cost_automation import text_with_activity
    service,_,account,_,_=legacy;v=service.vault
    old=Snapshot(source='usmart',account='测试账户',account_id=account,platform_id='usmart',
        partition_id='holdings',method='statement',as_of='2026-09-07T00:00:00+08:00',
        holdings=[dict(symbol='AAA',name='合成股票',category='stock',currency='USD',quantity='.5',value='50',cost='40')],
        summary={'cost_activity':{'version':1,'complete':True,'reason':'Synthetic evidence','trades':[]}})
    save_snapshot(v,old);install(legacy)
    p=v.get('connector_package',IDENT)
    key=service.configure(ConnectionBody(adapter_id=IDENT,account_id=account,method='file',scopes=['holdings'],
        accepted_digest=p['active'],accepted_permissions=p['permissions']))['id']
    service.commit(service.preview(key,data=pdf(text_with_activity()))['preview_id'])
    rows={h['symbol']:h for h in dashboard(v,'USD')['holdings']}
    assert rows['AAA']['cost']=='40' and rows['AAA']['cost_source']=='statement_trades'
    assert rows['BBB']['cost']=='50.80'


def test_new_optional_scope_never_changes_old_desktop_or_mail_scope(legacy):
    from types import SimpleNamespace
    from backend.connector_v3.migration import prepare
    service,package,*_=legacy
    manifest,files=package.contents()
    manifest=manifest.model_copy(deep=True)
    fixture=SimpleNamespace(publisher=package.publisher,contents=lambda:(manifest,files))
    def mapping():
        drafts=prepare(service.vault, fixture)['drafts']
        return {c['id']:(list(c['scopes']), c['partition_map'], c.get('grant')) for c in drafts}
    original=mapping()
    assert original
    manifest.scopes['future']=manifest.scopes['holdings'].model_copy(deep=True)
    for method in manifest.methods.values():
        method.scopes.insert(0,'future')
    assert mapping()==original
