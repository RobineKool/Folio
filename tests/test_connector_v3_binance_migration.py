"""Migration exercises encrypted synthetic vaults, not the user's databases."""
import copy
import base64
import hashlib
import json
import shutil
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from backend.adapters.package import build_package,read_signed_archive,canonical
from backend.adapters.registry import Registry
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.adapters import registry as legacy_registry
from backend.backup import export_backup,restore_backup
from tests.fixtures.legacy_binance_costs import store_basis
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectionBody
from backend.connector_v3.migration_binance import TASKS
from backend.models import Snapshot,Schedule
from backend.portfolio import save_snapshot,latest_snapshots,dashboard,holding_id
from backend.profit import save_manual_profit
from backend.vault import Vault
from tests.test_connector_v3_binance import installed,api,fast_wasm
from tests.fixtures.legacy_archives import retain_legacy_archive,legacy_package,frozen_file


def old_package(service,key):
    vault=service.vault
    old_files=read_signed_archive(legacy_package('org.folio.binance'))['files']
    registry=Registry(vault)
    policy=json.loads(frozen_file('policies/binance.json'))['policy']
    registry.policies.save(canonical({'policy':policy,'public_key':base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode(),
        'signature':base64.b64encode(key.sign(canonical(policy))).decode()}))
    retain_legacy_archive(vault,build_package(old_files,key))
    return registry


@pytest.fixture
def legacy(installed):
    service,key,files=installed;vault=service.vault
    registry=old_package(service,key)
    refs=[];connection=hashlib.sha256(b'SYNTHETIC-KEY').hexdigest()
    for source,quantity in [('binance_spot','1'),('binance_earn','2'),('binance_funding','1')]:
        holdings=[dict(symbol='BTC',name='Synthetic',category='crypto',currency='USD',quantity=quantity,price='30')]
        if source=='binance_spot':holdings.append(dict(symbol='LDBTC',name='Receipt',currency='USD',quantity='99'))
        if source=='binance_funding':holdings.append(dict(symbol='EQ_AAPL',name='Equity',currency='USD',quantity='8'))
        refs.append(save_snapshot(vault,Snapshot(source=source,account='Synthetic same native owner',as_of='2026-09-08T00:00:00Z',
            method='api',holdings=holdings,summary={'connection_ref':connection,'usdt_usd':'0.9','flexible_amounts':{'BTC':'1.5'}}))['id'])
    report=dict(id='legacy-report',connection=connection,start=0,through=100,at='2026-09-08T00:00:00Z',snapshot_ids=refs,
        pairs=['BTCUSDT'],flows=[],rows=[dict(asset='BTC',quantity='4',reconstructed_quantity='4',candidate_cost='80',
            continued=False,currency='USDT',trades=1,rewards='0',fees={},reason='Synthetic')])
    vault.put('cost_report','binance',report);store_basis(vault,report,'BTC','80','manual_pool')
    stocks=Snapshot(source='binance_stocks',account='Synthetic stocks',as_of='2026-09-07T00:00:00Z',method='reconstructed',
        holdings=[dict(symbol='AAPL',name='Synthetic equity',category='stock',currency='USD',quantity='3',price='100',cost='30')])
    save_snapshot(vault,stocks);vault.put('baseline','stocks',stocks.model_dump(mode='json'))
    for index,source in enumerate(TASKS):
        vault.put('config',source,{'schedule':Schedule(mode='interval',minutes=30+index*5).model_dump()})
        vault.put('job',source,{'status':'success','last_success':'2026-09-08T00:00:00Z'})
    vault.put('secret','binance',{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'})
    yield service,key,files,registry


def inspect(legacy):
    service,key,files,_=legacy
    return service.inspect(build_package(files,key))


def install(legacy):
    service,_,_,_=legacy;p=inspect(legacy)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    return p


def authorize(service,connection):
    package=service.vault.get('connector_package','org.folio.binance')
    result=service.configure(ConnectionBody(adapter_id=connection['adapter_id'],account_id=connection['account_id'],
        method=connection['method'],scopes=connection['scopes'],config={},accepted_digest=package['active'],
        accepted_permissions=package['permissions'],expected_revision=connection['revision']),connection['id'])
    service.credentials(result['id'],{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    return result['id']


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
def test_preview_is_readonly_and_install_keeps_history_ids_money_and_paused_plans(legacy,monkeypatch,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,_,_,_=legacy;v=service.vault
    before=copy.deepcopy(v.all('snapshot'));accounts=copy.deepcopy(v.all('account'));financials={kind:copy.deepcopy(v.all(kind))
        for kind in ('cost_binance_basis','cost_basis_history','cost_report','cost_report_history','baseline')}
    displayed=dashboard(v)
    preview=inspect(legacy)
    assert preview['migration']['associated_accounts']==3
    assert preview['migration']['connections']==4 and preview['migration']['scheduled']==5
    assert v.all('snapshot')==before and v.all('account')==accounts
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=True)
    assert {s['id'] for s in v.all('snapshot')}=={s['id'] for s in before}
    for old in before:
        current=v.get('snapshot',old['id'])
        assert all(current[field]==old[field] for field in ('holdings','account_id','partition_id','as_of','source','method'))
        assert [holding_id(current,h) for h in current['holdings']]==[holding_id(old,h) for h in old['holdings']]
    assert {kind:v.all(kind) for kind in financials}==financials
    assert {a['id']:a['name'] for a in accounts}=={a['id']:a['name'] for a in v.all('account')}
    links=service.connections()
    assert len({c['account_id'] for c in links})==1
    assert len(links)==4 and all(c['schedule']['mode']=='off' and not c['verified'] and not c['authorized'] and not c['credentials']['api'] for c in links)
    assert sorted(c['pending_schedule']['minutes'] for c in links)==[30,35,40,45]
    assert all(v.get('config',source)['schedule']['mode']=='off' for source in TASKS)
    assert not v.get('secret','binance') and v.get('secret','connector-migration:org.folio.binance')['native']['api_key']=='SYNTHETIC-KEY'
    after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after.get(field)==displayed.get(field)
    assert not v.all('connector_cost_basis') and not v.all('connector_cost_report')


def test_first_new_read_uses_canonical_account_and_preserves_partition_specific_manual_ids(legacy,api):
    service,_,_,_=legacy;v=service.vault
    old=dashboard(v)
    spot=next(h for h in old['holdings'] if h['source']=='binance_spot' and h['symbol']=='BTC')
    earn=next(h for h in old['holdings'] if h['source']=='binance_earn' and h['symbol']=='BTC')
    assert spot['id']!=earn['id']
    save_manual_profit(v,spot,'unit_cost','5')
    install(legacy)
    before={s['id'] for s in v.all('snapshot')}
    wallets=[c for c in service.connections() if c['method']=='api']
    assert {tuple(c['scopes']) for c in wallets}=={('spot',),('funding',),('earn',)}
    for connection in wallets:
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):
            service.schedule(connection['id'],Schedule.model_validate(connection['pending_schedule']),connection['revision'])
        authorize(service,connection)
        preview=service.preview(connection['id'])
        assert not before.intersection(s.get('id') for s in preview['snapshots'])
        service.commit(preview['preview_id'])
    rows=[h for h in dashboard(v)['holdings'] if h['symbol']=='BTC']
    assert len(rows)==2 and {h['id'] for h in rows}=={spot['id'],earn['id']}
    assert next(h for h in rows if h['id']==spot['id'])['unit_cost']=='5'
    assert all(s['id'] in before or s['account_id']==connection['account_id'] for s in v.all('snapshot'))
    assert len([s for s in latest_snapshots(v) if s['source'].startswith('custom.')])==3
    assert service.connection(connection['id'])['schedule']['mode']=='off'
    pending=service.connection(connection['id'])
    service.schedule(connection['id'],Schedule.model_validate(pending['pending_schedule']),pending['revision'])
    assert service.connection(connection['id'])['schedule']==pending['pending_schedule']


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
@pytest.mark.parametrize('kind',['snapshot','account','connector_connection','secret','connector_package'])
def test_interrupted_mapping_rolls_back_all_records_and_keeps_old_archive_readable(legacy,monkeypatch,kind,host_version):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    service,_,_,registry=legacy;v=service.vault;preview=inspect(legacy)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    original=v.put
    def put(record_kind,ident,value):
        if record_kind==kind:raise RuntimeError('Synthetic interrupted migration')
        return original(record_kind,ident,value)
    monkeypatch.setattr(v,'put',put)
    with pytest.raises(RuntimeError):service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before
    assert LegacyAdapterMetadata(v).export('org.folio.binance')['digest']==v.get('adapter','org.folio.binance')['active']
    assert preview['preview_id'] in service.previews


def test_encrypted_checkpoint_reopens_the_complete_old_state(legacy,tmp_path):
    service,_,_,_=legacy;v=service.vault
    before=copy.deepcopy({kind:v.all(kind) for kind in ('account','snapshot','secret','config','cost_binance_basis','baseline')})
    install(legacy)
    checkpoint=list(v.directory.glob('before-schema-connector3-*.sqlite3'))
    assert len(checkpoint)==1 and b'SYNTHETIC-SECRET' not in checkpoint[0].read_bytes()
    target=tmp_path/'old-restored';target.mkdir();shutil.copyfile(checkpoint[0],target/'portfolio.sqlite3')
    restored=Vault(target,test_key=b'B'*32)
    try:
        assert {kind:restored.all(kind) for kind in before}==before
        assert not restored.all('connector_package')
    finally:restored.db.close()


@pytest.mark.parametrize('change',['snapshot','secret','plan','financial'])
def test_migration_preview_conflicts_if_its_sources_change_before_install(legacy,change):
    service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    if change=='snapshot':
        row=v.all('snapshot')[0];row['warnings'].append('Changed after preview');v.put('snapshot',row['id'],row)
    elif change=='secret':v.put('secret','binance',{'api_key':'CHANGED','api_secret':'CHANGED'})
    elif change=='plan':v.put('config','binance_costs',{'schedule':Schedule(mode='daily',times=['08:00']).model_dump()})
    else:
        row=v.all('cost_binance_basis')[0];row['cost']='81';v.put('cost_binance_basis',row['connection']+':BTC',row)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    with pytest.raises(ConnectorError,match='CONFLICT'):service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before


@pytest.mark.parametrize('change',['publisher','orphan','ambiguous-owner','duplicate-native-task'])
def test_unproven_or_ambiguous_migration_never_changes_existing_records(legacy,change):
    service,_,_,_=legacy;v=service.vault
    if change=='publisher':
        row=v.get('adapter','org.folio.binance');row['publisher']='0'*64;v.put('adapter',row['id'],row)
    elif change=='orphan':
        row=v.all('snapshot')[0];row['account_id']='not-existing';v.put('snapshot',row['id'],row)
    elif change=='ambiguous-owner':
        row=next(s for s in v.all('snapshot') if s['source']=='binance_spot');row['summary']['connection_ref']='b'*64;v.put('snapshot',row['id'],row)
    else:
        account=next(a for a in v.all('account') if a.get('legacy_source')=='binance_spot')
        account={**account,'id':'another-old-native-account'};v.put('account',account['id'],account)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    if change in ('ambiguous-owner','duplicate-native-task'):
        preview=inspect(legacy)
        assert not preview['migration']['ready'] and preview['migration']['pending_mappings']
        with pytest.raises(ConnectorError,match='MIGRATION'):
            service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=True)
    else:
        with pytest.raises(ConnectorError,match='MIGRATION'):inspect(legacy)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before


def test_busy_old_task_and_checkpoint_failure_both_precede_any_record_change(legacy,monkeypatch):
    service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    service.legacy_busy=lambda _:True
    with pytest.raises(ConnectorError,match='BUSY'):service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    service.legacy_busy=lambda _:False
    monkeypatch.setattr(v,'migration_backup',lambda _:(_ for _ in ()).throw(OSError('Synthetic checkpoint failure')))
    with pytest.raises(OSError):service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before


def test_old_accounts_remain_readable_but_only_the_configuration_account_accepts_new_connections(legacy):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    alias=next(a for a in v.all('account') if a.get('connector_account_alias'))
    p=v.get('connector_package','org.folio.binance')
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.configure(ConnectionBody(adapter_id=p['id'],account_id=alias['id'],
        method='api',scopes=['spot'],accepted_digest=p['active'],accepted_permissions=p['permissions']))
    assert any(snapshot['account_id']==alias['id'] for snapshot in v.all('snapshot'))


@pytest.mark.parametrize('mode',['replace','disconnect','uninstall'])
def test_legacy_credential_archive_is_released_without_becoming_live_authority(legacy,mode):
    service,_,_,_=legacy;v=service.vault;install(legacy);links=service.connections();archive='connector-migration:org.folio.binance'
    assert all(not c['credentials']['api'] for c in links)
    if mode=='uninstall':
        p=v.get('connector_package','org.folio.binance');service.action(p['id'],'uninstall',p['revision'])
    else:
        for c in links[:-1]:
            if mode=='replace':authorize(service,c)
            else:service.disconnect(c['id'],c['revision'])
        assert v.get('secret',archive)
        if mode=='replace':authorize(service,links[-1])
        else:service.disconnect(links[-1]['id'],links[-1]['revision'])
    assert v.get('secret',archive) is None
    assert v.all('cost_binance_basis') and v.all('snapshot')


@pytest.mark.parametrize('scope',['none','credentials','baseline'])
def test_old_package_without_history_supports_an_empty_upgrade_or_a_fresh_pending_account(installed,scope):
    service,key,files=installed;v=service.vault
    # Native-only installations are also migratable; no old parser is invoked.
    if scope=='credentials':v.put('secret','binance',{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'})
    elif scope=='baseline':v.put('baseline','stocks',Snapshot(source='binance_stocks',account='Stocks',as_of='2026-09-08T00:00:00Z',
        holdings=[]).model_dump(mode='json'))
    else:
        v.put('adapter','org.folio.binance',{'id':'org.folio.binance','publisher':legacy_registry.official_key(),
            'manifest':{'protocol_version':1,'version':'1.0.0'}})
    p=service.inspect(build_package(files,key))
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert not v.all('snapshot')
    assert len(v.all('account'))==(0 if scope=='none' else 1)
    assert all(not c['verified'] and not c['authorized'] and c['schedule']['mode']=='off' for c in service.connections())


def test_complete_empty_legacy_wallet_keeps_confirmed_cost_and_all_inventory_references(legacy):
    service,_,_,_=legacy;v=service.vault
    empty=save_snapshot(v,Snapshot(source='binance_funding',account='Synthetic same native owner',as_of='2026-09-09T00:00:00Z',
        method='api',holdings=[],summary={'connection_ref':hashlib.sha256(b'SYNTHETIC-KEY').hexdigest(),'usdt_usd':'0.9'}))['id']
    report=v.get('cost_report','binance');report['id']='empty-wallet-report'
    report['snapshot_ids']=[s['id'] for s in latest_snapshots(v) if s['source'] in ('binance_spot','binance_earn','binance_funding')]
    report['rows'][0].update(quantity='3',reconstructed_quantity='3')
    v.put('cost_report','binance',report);store_basis(v,report,'BTC','80','manual_pool')
    assert sum(Decimal(h['cost']) for h in dashboard(v)['holdings'] if h['cost_source']=='binance_ledger')==80
    before=dashboard(v)
    install(legacy)
    assert any(s['id']==empty for s in latest_snapshots(v,include_empty=True))
    assert sum(Decimal(h['cost']) for h in dashboard(v)['holdings'] if h['cost_source']=='binance_ledger')==80
    after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after.get(field)==before.get(field)
    assert any(h['symbol']=='AAPL' and not h['excluded'] for h in after['holdings'])


def test_partial_legacy_funding_equity_does_not_clear_another_stock_from_the_other_old_source(legacy):
    service,_,_,_=legacy;v=service.vault
    save_snapshot(v,Snapshot(source='binance_stocks',account='Synthetic stocks',as_of='2026-09-10T00:00:00Z',method='reconstructed',
        holdings=[dict(symbol=symbol,name=symbol,category='stock',currency='USD',quantity='1',price=price,cost='20')
            for symbol,price in [('AAPL','100'),('GOOG','200')]]))
    save_snapshot(v,Snapshot(source='binance_funding',account='Synthetic same native owner',as_of='2026-09-11T00:00:00Z',method='api',
        holdings=[dict(symbol='BTC',name='Synthetic',category='crypto',currency='USD',quantity='1',price='30'),
            dict(symbol='EQ_AAPL',name='Synthetic equity',currency='USD',quantity='8',price='50')],
        summary={'connection_ref':hashlib.sha256(b'SYNTHETIC-KEY').hexdigest(),'usdt_usd':'0.9'}))
    before=dashboard(v);install(legacy);after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after.get(field)==before.get(field)
    assert {h['instrument_id'] for h in after['holdings'] if not h['excluded'] and h['category']=='stock'}=={'us:AAPL','us:GOOG'}


def test_empty_wallet_after_migration_preserves_legacy_report_and_retires_cost_plan(legacy,api):
    service,_,_,_=legacy;v=service.vault;old_report=v.get('cost_report','binance')
    install(legacy);api[0]['funding']=[]
    connection=next(c for c in service.connections() if c['scopes']==['funding'])
    authorize(service,connection)
    service.commit(service.preview(connection['id'])['preview_id'])
    assert v.get('cost_report','binance')==old_report
    assert not service.cost_reports() and not v.all('connector_cost_basis')
    assert all(c['method']!='costs' for c in v.all('connector_connection'))
    assert v.get('config','binance_costs')['schedule']['mode']=='off'


def test_protocol_one_wallet_connections_keep_their_ids_and_switch_from_old_partitions_without_duplicating_holdings(installed,api):
    service,key,files=installed;v=service.vault;old_package(service,key)
    ref=hashlib.sha256(b'SYNTHETIC-KEY').hexdigest()
    v.put('account','explicit-old',{'id':'explicit-old','platform_id':'binance','name':'Original API account',
        'partitions':['old_spot','old_earn','old_funding'],'fingerprint':hashlib.sha256(('binance:'+ref).encode()).hexdigest()})
    for index,scope in enumerate(('spot','earn','funding')):
        ident='old-'+scope
        save_snapshot(v,Snapshot(source='binance_'+scope,platform_id='binance',account_id='explicit-old',account='explicit-old',
            connection_id=ident,partition_id='old_'+scope,as_of='2026-09-08T00:00:00Z',method='api',
            holdings=[dict(symbol='BTC',name='Synthetic',category='crypto',currency='USD',quantity='1')],summary={'connection_ref':ref}))
        v.put('adapter_connection',ident,{'id':ident,'adapter_id':'org.folio.binance','account_id':'explicit-old',
            'partition_id':'old_'+scope,'kind':'api','parameters':{'wallet':scope},'schedule':Schedule(mode='interval',minutes=30+index*5).model_dump()})
        v.put('secret','adapter:'+ident,{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'})
    original=copy.deepcopy(v.all('snapshot'));install((service,key,files,None))
    links=service.connections()
    assert {c['id'] for c in links}=={'old-spot','old-earn','old-funding'}
    assert all(c['partition_map']=={c['scopes'][0]:'funding_balance' if c['scopes'][0]=='funding' else c['scopes'][0]} and not c['credentials']['api'] for c in links)
    assert {s['account_id'] for s in v.all('snapshot')}=={'explicit-old'}
    assert {s['partition_id'] for s in v.all('snapshot')}=={'old_spot','old_earn','old_funding'}
    authorize(service,next(c for c in links if c['id']=='old-spot'))
    service.commit(service.preview('old-spot')['preview_id'])
    assert len([h for s in latest_snapshots(v) for h in s['holdings'] if h['symbol']=='BTC'])==3
    assert all(v.get('snapshot',s['id'])['holdings']==s['holdings'] for s in original)


def test_migrated_history_and_account_links_survive_portable_backup_without_credential_archives(legacy,tmp_path):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    original=dashboard(v)
    restored=Vault(tmp_path/'portable',test_key=b'R'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-migration-password'),'synthetic-migration-password')
        assert not restored.all('secret')
        assert {a['id']:a.get('connector_account_alias') for a in restored.all('account')}=={
            a['id']:a.get('connector_account_alias') for a in v.all('account')}
        after=dashboard(restored)
        for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after.get(field)==original.get(field)
        assert all(not c.get('grant') and not c.get('verified') and c['schedule']['mode']=='off' and not c.get('migration_credential_ref')
            for c in restored.all('connector_connection'))
    finally:restored.db.close()


def test_another_key_cannot_take_over_the_first_uid_binding_or_manual_history(legacy):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    connection=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    package=v.get('connector_package','org.folio.binance')
    configured=service.configure(ConnectionBody(adapter_id=connection['adapter_id'],account_id=connection['account_id'],
        method=connection['method'],scopes=connection['scopes'],config={},accepted_digest=package['active'],
        accepted_permissions=package['permissions'],expected_revision=connection['revision']),connection['id'])
    before=copy.deepcopy(v.all('snapshot'))
    with pytest.raises(ConnectorError,match='IDENTITY'):
        service.credentials(configured['id'],{'api':{'api_key':'ANOTHER-ACCOUNTS-KEY','api_secret':'ANOTHER-SECRET'}})
    assert v.get('secret','connector:'+connection['id']) is None
    assert service.connection(connection['id'])['revision']==configured['revision']
    assert v.all('snapshot')==before and v.get('secret','connector-migration:org.folio.binance')


def test_after_first_verified_uid_a_key_rotation_is_allowed_and_another_uid_is_still_rejected(legacy,api):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    connection=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    authorize(service,connection);service.commit(service.preview(connection['id'])['preview_id'])
    before=copy.deepcopy(v.all('snapshot'))
    api[0]['spot']['uid']=654321
    with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(connection['id'])
    assert v.all('snapshot')==before
    service.credentials(connection['id'],{'api':{'api_key':'ROTATED-SAME-OWNER-KEY','api_secret':'ROTATED-SECRET'}})
    assert next(c for c in service.connections() if c['id']==connection['id'])['credentials']['api']


def test_competing_historical_stock_row_ids_with_manual_settings_require_explicit_resolution(legacy):
    service,_,_,_=legacy;v=service.vault
    stock=next(snapshot for snapshot in v.all('snapshot') if snapshot['source']=='binance_stocks')
    ident=holding_id(stock,stock['holdings'][0])
    v.put('pnl_override',ident,{'mode':'unit_cost','amount':'5','currency':'USD','quantity':'3',
        'snapshot_id':stock['id'],'at':'2026-09-08T00:00:00Z'})
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    preview=inspect(legacy)
    assert preview['migration']['ready'] is False and preview['migration']['issues']
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before
