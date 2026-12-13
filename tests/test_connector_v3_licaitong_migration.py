"""Encrypted synthetic history and the actual package; no personal data/network."""
import copy
import json
import shutil
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from backend.adapters.package import build_package,digest,read_signed_archive
from backend.adapters.registry import Registry,permission_hash
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.backup import export_backup,restore_backup
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import inspect_package
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import load_files
from backend.cost_review import CarryBody,carry_candidates,confirm_carry
from backend.licaitong import parse_pages
from backend.licaitong_web import parse_page,snapshot
from backend.identities import stable
from backend.models import Schedule
from backend.portfolio import dashboard,holding_id,latest_snapshots,save_snapshot
from backend.vault import Vault
from tests.test_connector_v3_licaitong import ROOT,compiled,fast_wasm,documents
from tests.test_connector_v3_paged_evidence import certificate_pdf
from tests.test_licaitong import certificate_pages
from tests.test_licaitong_web import page
from tests.fixtures.legacy_archives import retain_legacy_archive,legacy_package

IDENT='org.folio.licaitong'
KINDS=('account','platform','snapshot','adapter','adapter_connection','secret','config',
    'override','override_history','pnl_override','asset_exclusion','quote_approval','tag_catalog')


@pytest.fixture
def legacy(tmp_path,monkeypatch,fast_wasm):
    key=Ed25519PrivateKey.generate();publisher=digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    monkeypatch.setattr('backend.adapters.registry.official_key',lambda:publisher)
    monkeypatch.setattr('backend.adapters.archive_registry.official_key',lambda:publisher)
    monkeypatch.setattr('backend.connector_v3.package.official_key',lambda:publisher)
    vault=Vault(tmp_path/'original',test_key=b'L'*32);registry=Registry(vault)
    files=read_signed_archive(legacy_package(IDENT))['files']
    old=retain_legacy_archive(vault,build_package(files,key))
    vault.put('settings','general',{'base':'CNY'})
    certificate=parse_pages(certificate_pages(),'synthetic-old-pdf','旧理财通账户')
    save_snapshot(vault,certificate);current=latest_snapshots(vault)[0];account=current['account_id']
    save_snapshot(vault,snapshot(parse_page(page()),'旧理财通账户',account,at='2026-08-31T10:02:03+08:00'))
    current=latest_snapshots(vault)[0];row=holding_id(current,current['holdings'][0])
    vault.put('override',row,{'snapshot_id':current['id'],'cost':'1000','cost_source':'manual','name':'人工名称'})
    vault.put('override_history','synthetic-audit',{'holding':row,'previous':None,'next':vault.get('override',row),
        'at':'2026-09-01T11:00:00+08:00'})
    second=holding_id(current,current['holdings'][1])
    vault.put('pnl_override',second,{'snapshot_id':current['id'],'mode':'total_cost','amount':'80','currency':'CNY',
        'quantity':'100.00','at':'2026-09-01T11:00:00+08:00'})
    vault.put('quote_approval',stable('quote',account,'cn_fund','000001'),
        {'account_id':account,'market':'cn_fund','symbol':'000001'})
    vault.put('tag_catalog','main',{'version':'synthetic-tags','groups':[
        {'id':'a'*32,'name':'人工分组','color':'blue','tags':[{'id':'b'*32,'name':'人工标签'}]}],
        'assignments':{'cnfund:000001':['b'*32]}})
    vault.put('secret','licaitong_web',{'account_id':account,'account':'旧理财通账户',
        'identity_hash':parse_page(page())['identity_hash'],'storage':{'cookies':[{'name':'fake','value':'SYNTHETIC-OLD-COOKIE'}],'origins':[]}})
    for source,plan in [('licaitong_web',Schedule(mode='daily',times=['09:20'],timezone='Asia/Shanghai')),
            ('licaitong_mail',Schedule(mode='interval',minutes=75))]:
        vault.put('config',source,{'expected_account':'旧理财通账户','sender':'forwarded@example.test',
            'subject':'转发资产证明','schedule':plan.model_dump()})
        vault.put('job',source,{'status':'success','last_success':'2026-09-01T11:00:00+08:00'})
    vault.put('config','usmart_mail',{'username':'synthetic@example.test','mail_provider':'imap','host':'imap.163.com',
        'schedule':Schedule().model_dump()})
    vault.put('secret','mail',{'auth_code':'SYNTHETIC-MAIL','pdf_password':'OTHER-PDF','licaitong_pdf_password':'SYNTHETIC-LCT-PDF'})
    for method in ('file_pdf','mail'):
        ident='old-'+method
        vault.put('adapter_connection',ident,{'id':ident,'adapter_id':IDENT,'account_id':account,'partition_id':'holdings',
            'kind':method,'sender':'Licaitong_kf@tencent.com','subject':'腾讯理财通持有明细证明','parameters':{},
            'schedule':Schedule(mode='interval',minutes=60).model_dump(),'verified':True,'revision':'old-revision',
            'permissions':permission_hash(old['manifest'])})
        vault.put('secret','adapter:'+ident,{'pdf_password':'SYNTHETIC-CONNECTION-PDF'})
        vault.put('adapter_job',ident,{'status':'success','last_success':'2026-09-01T11:00:00+08:00'})
    service=ConnectorService(vault,enabled=True);package=inspect_package(build_package(load_files(ROOT),key))
    yield service,package,account,registry,row
    service.close();vault.db.close()


def install(legacy):
    service,package,*_=legacy;p=service.inspect(package.raw)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    return p


def authorize(service,connection):
    package=service.vault.get('connector_package',IDENT)
    return service.configure(ConnectionBody(adapter_id=IDENT,account_id=connection['account_id'],method=connection['method'],
        scopes=connection['scopes'],partition_map=connection['partition_map'],config=connection['config'],
        accepted_digest=package['active'],accepted_permissions=package['permissions'],expected_revision=connection['revision']),connection['id'])


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
def test_migration_preserves_history_values_ids_manual_settings_and_task_plans(legacy,monkeypatch,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,_,account,registry,row=legacy;v=service.vault
    before={k:v.all(k) for k in ('override','override_history','pnl_override','asset_exclusion','quote_approval','tag_catalog')}
    snapshots={s['id']:s for s in v.all('snapshot')};shown=dashboard(v,'CNY')
    preview=install(legacy)
    assert preview['migration']=={'accounts':1,'connections':4,'snapshots':2,'scheduled':4,
        'previous_version':v.get('adapter',IDENT)['manifest']['version']}
    assert {k:v.all(k) for k in before}==before and v.get('account',account)['name']=='旧理财通账户'
    for s in v.all('snapshot'):
        original=snapshots[s['id']]
        for field in ('id','as_of','fetched_at','source_hash','source','method','account_id','liabilities','warnings'):
            assert s[field]==original[field]
        for h,previous in zip(s['holdings'],original['holdings'],strict=True):
            assert {k:x for k,x in h.items() if k!='market'}=={k:x for k,x in previous.items() if k!='market'}
            assert holding_id(s,h)==holding_id(original,previous)
        assert s['summary']['migrated_coverage'] and s['platform_id']==IDENT
        assert (s.get('adapter') or {}).get('protocol')!=3
    after=dashboard(v,'CNY')
    assert after['gross']==shown['gross'] and {h['id'] for h in after['holdings']}=={h['id'] for h in shown['holdings']}
    assert next(h for h in after['holdings'] if h['id']==row)['cost']=='1000'
    assert next(h for h in after['holdings'] if h['id']==row)['custom_tags']==next(h for h in shown['holdings'] if h['id']==row)['custom_tags']
    connections=service.connections();assert len(connections)==4
    assert all(c['schedule']['mode']=='off' and not c['verified'] and c['grant'] is None for c in v.all('connector_connection'))
    assert sorted(c['pending_schedule']['minutes'] for c in connections if c['pending_schedule']['mode']=='interval')==[60,60,75]
    web=next(c for c in connections if c['method']=='web');assert web['pending_schedule']['times']==['09:20']
    mail=next(c for c in connections if c['migration_source']=='licaitong_mail')
    assert mail['config']=={'mail_sender':'forwarded@example.test','mail_subject':'转发资产证明'}
    assert v.get('secret','connector:'+mail['id'])=={'pdf_password':'SYNTHETIC-LCT-PDF'}
    assert v.get('secret','mail')=={'auth_code':'SYNTHETIC-MAIL','pdf_password':'OTHER-PDF'}
    assert v.get('secret','licaitong_web') is None and not v.all('adapter_connection') and not v.all('adapter_job')
    assert not v.all('connector_browser_session') and v.get('platform','licaitong') is None
    assert all(v.get('config',s)['schedule']['mode']=='off' for s in ('licaitong_web','licaitong_mail'))
    assert all(j['status']=='review_required' and j['last_success'] for j in v.all('connector_job'))
    with pytest.raises(ValueError,match='迁移'):registry.load(IDENT)
    public=json.dumps([connections,v.all('connector_job'),v.all('snapshot')],ensure_ascii=False)
    assert all(secret not in public for secret in ('SYNTHETIC-OLD-COOKIE','SYNTHETIC-LCT-PDF','123456789012345678'))


def test_new_certificate_checks_old_digest_before_commit_and_bridges_manual_cost_only_afterward(legacy):
    service,_,account,_,row=legacy;v=service.vault;install(legacy)
    c=service.connection('old-file_pdf')
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.preview(c['id'],data=certificate_pdf(certificate_pages()))
    authorize(service,c);pages=[p.replace('09月01日','09月02日') for p in certificate_pages()]
    before=v.all('snapshot');changed=[p.replace('123456789012345678','123456789012345679') for p in pages]
    with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(c['id'],data=certificate_pdf(changed))
    assert v.all('snapshot')==before and not v.get('account',account).get('connector_identities')
    preview=service.preview(c['id'],data=certificate_pdf(pages));assert v.all('snapshot')==before
    service.commit(preview['preview_id'])
    current=next(h for h in dashboard(v,'CNY')['holdings'] if h['id']==row)
    assert current['cost'] is None and current['quantity']=='2.50'
    candidate=next(c for c in carry_candidates(v,dashboard(v,'CNY')['holdings']) if c['holding_id']==row)
    assert candidate['cost']=='1000'
    assert candidate['previous_snapshot_id']==next(s['id'] for s in before if s['method']=='certificate')
    assert v.get('snapshot',candidate['previous_snapshot_id'])['summary']['account_fingerprint']==digest(b'licaitong:123456789012345678')
    assert set(v.get('account',account)['connector_identities'])=={'certificate'}
    confirm_carry(v,CarryBody(**candidate,confirmed_no_activity=True))
    assert next(h for h in dashboard(v,'CNY')['holdings'] if h['id']==row)['cost_source']=='confirmed_carry'
    assert v.get('snapshot',candidate['previous_snapshot_id']) in before


def test_migrated_mail_restores_only_its_plan_after_reauthorization_and_first_commit(legacy,monkeypatch):
    service,_,account,_,_=legacy;v=service.vault;install(legacy)
    pages=[p.replace('09月01日','09月02日') for p in certificate_pages()]
    documents(monkeypatch,service,[certificate_pdf(pages)])
    c=service.connection('old-mail');authorize(service,c)
    before=v.all('snapshot');service.commit(service.preview(c['id'])['preview_id'])
    updated=service.connection(c['id'])
    assert updated['verified'] and updated['schedule']['mode']=='off' and len(v.all('snapshot'))==len(before)+1
    service.schedule(c['id'],Schedule.model_validate(updated['pending_schedule']),updated['revision'])
    service.scheduled_run(c['id'])
    assert v.get('connector_job',c['id'])['status']=='success' and len(v.all('snapshot'))==len(before)+1
    assert service.connection(c['id'])['schedule']['minutes']==60
    assert all(other['schedule']['mode']=='off' for other in v.all('connector_connection') if other['id']!=c['id'])
    assert set(v.get('account',account)['connector_identities'])=={'certificate'}


def test_latest_legacy_web_keeps_source_values_and_each_original_return_label_despite_cached_quotes(legacy):
    service,_,account,_,_=legacy;v=service.vault
    save_snapshot(v,snapshot(parse_page(page()),'旧理财通账户',account,at='2026-09-02T10:02:03+08:00'))
    v.put('market_data','cnfund:000002',{'price':'99999','currency':'CNY','as_of':'2026-09-03T00:00:00Z'})
    before=dashboard(v,'CNY');install(legacy);after=dashboard(v,'CNY')
    assert before['gross']==after['gross']=='1234.56' and before['reported_returns']==after['reported_returns']
    for field in ('id','value','quantity','cost','reported_returns'):
        assert {h['symbol']:h.get(field) for h in before['holdings']}=={h['symbol']:h.get(field) for h in after['holdings']}
    assert all(h['quantity'] is None for h in after['holdings'])
    assert all(h['cost'] is None for h in latest_snapshots(v)[0]['holdings'])


def test_excluded_legacy_holding_and_its_audit_settings_remain_excluded_after_migration(legacy):
    from backend.asset_visibility import VisibilityChange,change_visibility,inventory
    service,_,_,_,row=legacy;v=service.vault
    h=next(h for h in dashboard(v,'CNY')['holdings'] if h['id']==row)
    change_visibility(v,VisibilityChange(action='remove',holdings=[{'id':row,'snapshot_id':h['snapshot_id']}]))
    before=v.all('asset_exclusion');gross=dashboard(v,'CNY')['gross'];install(legacy)
    assert v.all('asset_exclusion')==before and dashboard(v,'CNY')['gross']==gross
    assert next(h for group in inventory(v) for h in group['holdings'] if h['id']==row)['removed']


@pytest.mark.parametrize('intervening',['unknown','changed_quantity','empty','clear_cost'])
def test_legacy_cost_bridge_never_skips_an_intervening_unusable_snapshot(legacy,intervening):
    service,_,account,_,row=legacy;v=service.vault
    if intervening=='unknown':
        save_snapshot(v,snapshot(parse_page(page()),'旧理财通账户',account,at='2026-09-02T10:02:03+08:00'))
    else:
        previous=next(s for s in v.all('snapshot') if s['method']=='certificate')
        middle=copy.deepcopy(previous);middle.update(id='synthetic-middle',as_of='2026-09-02T10:02:03+08:00')
        if intervening=='changed_quantity':middle['holdings'][0]['quantity']='3.00'
        elif intervening=='empty':middle['holdings']=[]
        else:v.put('override',row,{'snapshot_id':'synthetic-middle','cost':None})
        v.put('snapshot',middle['id'],middle)
    v.delete('meta','indexed')
    install(legacy)
    c=service.connection('old-file_pdf');authorize(service,c)
    newer=[p.replace('09月01日','09月03日') for p in certificate_pages()]
    service.commit(service.preview(c['id'],data=certificate_pdf(newer))['preview_id'])
    assert not any(c['holding_id']==row for c in carry_candidates(v,dashboard(v,'CNY')['holdings']))


def test_weak_web_cannot_supply_a_legacy_cost_bridge_or_restore_the_saved_plan(legacy,monkeypatch):
    from backend.adapters.package import read_json
    from backend.connector_v3 import browser as browser_driver
    service,_,account,_,row=legacy;v=service.vault;install(legacy)
    source=read_json((ROOT/'tests/web.json').read_bytes())
    observations={r['request']['spec']['view']:r['response']['data'] for r in source['transcript']
        if r['request']['capability']=='browser.read'}
    class Worker:
        def __init__(self,*args,**kwargs):pass
        def start(self):pass
        def close(self):pass
        def execute(self,command,**args):
            if command=='storage':return {'cookies':[],'origins':[]}
            op=args['operation']
            if op['capability']=='browser.navigate':return {'navigated':True}
            if op['capability']=='browser.wait':
                time.sleep(op['spec'].get('settle_ms',0)/1000+.005)
                return {'page':'account','ready':True,'document':'d'*32}
            return copy.deepcopy(observations[op['spec']['view']])
    monkeypatch.setattr(browser_driver,'BrowserWorker',Worker)
    c=next(c for c in service.connections() if c['method']=='web');authorize(service,c)
    p=service.preview(c['id']);assert p['identity_kind']=='weak' and not p['automatic_allowed']
    service.commit(p['preview_id']);state=dashboard(v,'CNY')
    assert len(state['holdings'])==2 and state['gross']=='1234.56'
    assert row in {h['id'] for h in state['holdings']} and carry_candidates(v,state['holdings'])==[]
    assert not v.get('account',account).get('connector_identities')
    c=service.connection(c['id'])
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.schedule(c['id'],Schedule.model_validate(c['pending_schedule']),c['revision'])
    assert service.connection(c['id'])['schedule']['mode']=='off'


def test_native_history_without_old_installed_archive_uses_the_same_explicit_migration(legacy):
    service,p,_,_,_=legacy;v=service.vault
    v.delete('adapter',IDENT)
    preview=install(legacy)
    assert preview['migration']['previous_version'] is None and len(v.all('connector_connection'))==4
    assert service.load(IDENT).digest==p.digest


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
@pytest.mark.parametrize('failure',['consent','busy','changed','write','checkpoint'])
def test_migration_failure_is_atomic_and_old_archive_remains_readable(legacy,monkeypatch,failure,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,p,_,registry,_=legacy;v=service.vault;preview=service.inspect(p.raw)
    if failure=='busy':service.legacy_busy=lambda _:True
    elif failure=='changed':v.put('secret','licaitong_web',{**v.get('secret','licaitong_web'),'identity_hash':'changed'})
    before={k:v.all(k) for k in KINDS};original=v.put
    if failure=='write':
        def fail(kind,key,value):
            if kind=='connector_blob':raise OSError('synthetic disk full')
            return original(kind,key,value)
        monkeypatch.setattr(v,'put',fail)
    elif failure=='checkpoint':monkeypatch.setattr(v,'migration_backup',lambda _:(_ for _ in ()).throw(OSError('checkpoint unavailable')))
    with pytest.raises((ConnectorError,OSError)):
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=failure!='consent')
    assert {k:v.all(k) for k in KINDS}==before and not v.all('connector_package') and not v.all('connector_connection')
    assert LegacyAdapterMetadata(v).export(IDENT)['digest']==v.get('adapter',IDENT)['active']
    assert preview['preview_id'] in service.previews


@pytest.mark.parametrize('invalid',['publisher','foreign_snapshot','foreign_connection','fingerprint','ambiguous_mail','web_account','mail_filter'])
def test_inconsistent_legacy_state_cannot_be_silently_rebound(legacy,invalid):
    service,p,account,_,_=legacy;v=service.vault
    if invalid=='publisher':
        a=v.get('adapter',IDENT);a['publisher']='0'*64;v.put('adapter',IDENT,a)
    elif invalid=='foreign_snapshot':
        s=v.all('snapshot')[0];s['account_id']='missing';v.put('snapshot',s['id'],s)
    elif invalid=='foreign_connection':
        c=v.get('adapter_connection','old-mail');c['account_id']='missing';v.put('adapter_connection',c['id'],c)
    elif invalid=='fingerprint':
        a=v.get('account',account);a['fingerprint']='0'*64;v.put('account',account,a)
    elif invalid=='ambiguous_mail':
        a=v.get('account',account);a['id']='ambiguous';v.put('account',a['id'],a)
    elif invalid=='web_account':
        s=v.get('secret','licaitong_web');s['account_id']='missing';v.put('secret','licaitong_web',s)
    else:
        c=v.get('adapter_connection','old-mail');c['sender']='not a mailbox';v.put('adapter_connection',c['id'],c)
    before={k:v.all(k) for k in KINDS}
    with pytest.raises(ConnectorError,match='MIGRATION'):service.inspect(p.raw)
    assert {k:v.all(k) for k in KINDS}==before and not list(v.directory.glob('before-schema-connector3-*'))


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
def test_checkpoint_reopens_original_and_portable_backup_keeps_ids_constraints_without_authority(legacy,tmp_path,monkeypatch,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,_,account,_,_=legacy;v=service.vault;before={k:v.all(k) for k in KINDS};install(legacy)
    checkpoint,=v.directory.glob('before-schema-connector3-*.sqlite3')
    assert b'SYNTHETIC-OLD-COOKIE' not in checkpoint.read_bytes()
    location=tmp_path/'checkpoint';location.mkdir();shutil.copyfile(checkpoint,location/'portfolio.sqlite3')
    restored=Vault(location,test_key=b'L'*32)
    try:
        assert {k:restored.all(k) for k in KINDS}==before and not restored.all('connector_package')
        assert LegacyAdapterMetadata(restored).export(IDENT) and restored.get('secret','licaitong_web')
    finally:restored.db.close()
    portable=Vault(tmp_path/'portable',test_key=b'P'*32)
    try:
        restore_backup(portable,export_backup(v,'synthetic-backup-password'),'synthetic-backup-password')
        assert not portable.all('secret') and not portable.all('connector_blob')
        assert portable.get('account',account)==v.get('account',account)
        assert portable.all('snapshot')==v.all('snapshot')
        assert {h['id'] for h in dashboard(portable,'CNY')['holdings']}=={h['id'] for h in dashboard(v,'CNY')['holdings']}
        assert not portable.all('connector_package')[0]['installed']
        assert all(c['grant'] is None and not c['verified'] and c['schedule']['mode']=='off' for c in portable.all('connector_connection'))
    finally:portable.db.close()
