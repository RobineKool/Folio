"""Synthetic cross-partition legacy migration; no user data or real network."""
import hashlib
import hmac
from copy import deepcopy
from urllib.parse import parse_qs,urlsplit

import pytest

from backend.adapters.service import AdapterService
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.adapters.schema import ConnectionBody
from backend.connector_v3.errors import ConnectorError
from backend.models import Snapshot,Schedule
from backend.portfolio import select_latest_snapshots
from backend.portfolio import dashboard,holding_id
from backend.adapters.package import digest,canonical
from backend.connector_v3.service import ConnectionBody as NewConnectionBody
from backend.connector_v3.cost_pools import manual_state
from backend.import_management import RemovalTarget,RemovalBody,removal_plan,remove_imports
from backend.connector_v3.packages.binance import generate
from backend.backup import export_backup,restore_backup
from backend.vault import Vault
from tests.test_connector_v3_binance import installed,fast_wasm,api
from tests.test_connector_v3_binance_migration import legacy,inspect,authorize
from tests.test_connector_migration_choices import conflicting
from tests.test_connector_migration_families import families


@pytest.fixture
def mixed(legacy,monkeypatch):
    service,_,_,_=legacy;v=service.vault
    account=next(a for a in v.all('account') if a.get('legacy_source')=='binance_spot')
    assert not account.get('fingerprint')
    account['partitions'].append('additional_spot');v.put('account',account['id'],account)
    old=AdapterService(v)
    with monkeypatch.context() as historical:
        historical.setattr('backend.adapters.schema.APP_VERSION','0.4.0')
        connection=old.configure(ConnectionBody(adapter_id='org.folio.binance',account_id=account['id'],kind='api',
            partition_id='additional_spot',parameters={'wallet':'spot'}))['id']
    v.put('secret','adapter:'+connection,{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'})
    other_reference=hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest()
    class SyntheticSource:
        def __init__(self,key,secret,**kwargs):assert key=='OTHER-SYNTHETIC-KEY' and secret=='OTHER-SYNTHETIC-SECRET'
        def crypto(self,source,package):
            return Snapshot(source=source,account='Synthetic same native owner',method='api',as_of='2026-09-09T00:00:00Z',
                holdings=[dict(symbol='BTC',name='Synthetic',category='crypto',currency='USD',quantity='2',price='30')],
                summary={'connection_ref':other_reference},adapter={'id':package['manifest']['id'],
                    'version':package['manifest']['version'],'digest':package['digest']})
        def close(self):pass
    monkeypatch.setattr('backend.connectors.Binance',SyntheticSource)
    # Use the actual old configure/preview/commit path, not direct insertion of a
    # fabricated conflicting snapshot. The later protocol-1 commit is accepted.
    with monkeypatch.context() as historical:
        historical.setattr('backend.adapters.schema.APP_VERSION','0.4.0')
        old.commit(old.preview_api(connection)['preview_id'])
    current=[s for s in select_latest_snapshots(v.all('snapshot')) if s['account_id']==account['id']]
    assert len(current)==2 and len({s['summary']['connection_ref'] for s in current})==2
    return legacy,account['id'],connection


def ready(mixed,mode='split',spot='native'):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;p=inspect(legacy)
    native=next(e['target'] for e in p['migration']['partition_associations'] if e['id']==parent and e['partitions']==['holdings'])
    values={i['id']:(mode if i['id'].startswith('split_') else 'own' if i['id'].startswith('family_') else ('family_' if i['id'].startswith('account_') else 'account_')+
        digest(native.encode())[:32]) for i in p['migration']['issues']}
    p=service.resolve_migration(p['preview_id'],values)
    children={i['id']:'fresh' if i['id'].startswith('manual_') else next(o['id'] for o in i['options']
        if o['label'].startswith('原生任务' if spot=='native' else '旧适配包连接'))
        for i in p['migration']['issues'] if not i.get('reset_review')}
    if children:p=service.resolve_migration(p['preview_id'],{**values,**children})
    assert p['migration']['ready']
    return p,native


def install(mixed,mode='split',spot='native'):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;p,native=ready(mixed,mode,spot)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    return native


@pytest.fixture
def dual_api(api,monkeypatch):
    from backend.adapters import network
    original=network.fetch_response;values,calls=api;manifest=generate.build();identity={'different':False}
    def fetch(url,**kwargs):
        material=kwargs['refresh_request']() if kwargs.get('refresh_request') else {'url':url,'headers':kwargs['headers']}
        if material['headers'].get('X-MBX-APIKEY')!='OTHER-SYNTHETIC-KEY':return original(url,**kwargs)
        parsed=urlsplit(material['url']);query,_,signature=parsed.query.rpartition('&signature=')
        assert parsed.netloc=='api.binance.com' and signature==hmac.new(b'OTHER-SYNTHETIC-SECRET',query.encode(),hashlib.sha256).hexdigest()
        args=parse_qs(query);args.pop('timestamp')
        name='account' if parsed.path=='/api/v3/account' else next(n for n,o in manifest.operations.items()
            if o.capability=='http.request' and o.spec['path']==parsed.path)
        source=values.get('account',values['spot']) if name=='account' else values[name]
        response=deepcopy(source(args) if callable(source) else source)
        if name=='account' and identity['different']:response['uid']=999999
        calls.append(('second-'+name,args))
        return 200,canonical(response)
    monkeypatch.setattr(network,'fetch_response',fetch)
    monkeypatch.setattr(network,'fetch',lambda url,**kwargs:fetch(url,**kwargs)[1])
    return identity


def test_reachable_cross_partition_key_families_require_explicit_review_without_changing_the_old_database(mixed):
    legacy,parent,_=mixed;service,_,_,_=legacy;v=service.vault
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall();p=inspect(legacy)
    assert not p['migration']['ready'] and p['migration']['created_accounts']==2
    assert len([i for i in p['migration']['issues'] if i['id'].startswith('split_')])==1
    assert len([e for e in p['migration']['partition_associations'] if e['id']==parent])==2
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    ready(mixed)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before


def test_install_keeps_physical_history_and_financial_values_but_gives_each_key_family_a_separate_configuration(mixed):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault
    original=v.all('snapshot');before=dashboard(v);native=install(mixed)
    record=v.get('account',parent);assert len(record['connector_migration_targets'])==2
    links=service.connections();newer=next(c for c in links if c['id']==old_connection)
    assert newer['account_id']!=native and len(links)==5
    assert all(not c['authorized'] and not c['verified'] and c['schedule']['mode']=='off' for c in links)
    for old in original:
        current=v.get('snapshot',old['id'])
        for field in ('account_id','partition_id','holdings','as_of','connection_id'):assert current.get(field)==old.get(field)
        assert [holding_id(current,h) for h in current['holdings']]==[holding_id(old,h) for h in old['holdings']]
    after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after[field]==before[field]
    p=v.get('connector_package','org.folio.binance')
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.configure(NewConnectionBody(adapter_id=p['id'],account_id=parent,method='api',scopes=['spot'],
            accepted_digest=p['active'],accepted_permissions=p['permissions']))
    with pytest.raises(ConnectorError,match='IDENTITY'):authorize(service,newer)
    assert not v.get('secret','connector:'+newer['id'])


def test_manual_cost_binding_follows_logical_family_instead_of_all_partitions_of_the_old_account(mixed):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault;native=install(mixed)
    newer=service.connection(old_connection)['account_id']
    baseline=(manual_state(v,native),manual_state(v,newer))
    row=next(s for s in v.all('snapshot') if s.get('connection_id')==old_connection)
    ident=holding_id(row,row['holdings'][0]);v.put('pnl_override',ident,dict(mode='unit_cost',amount='7',currency='USD'))
    assert manual_state(v,native)==baseline[0] and manual_state(v,newer)!=baseline[1]


def test_removing_one_family_does_not_clear_the_other_partition_or_pause_its_task(mixed):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault;native=install(mixed)
    target=next(c for c in service.connections() if c['account_id']==native and c['scopes']==['spot'])
    remaining={s['id']:s for s in v.all('snapshot') if s.get('connection_id')==old_connection}
    c=service.connection(old_connection);c['schedule']=Schedule(mode='interval',minutes=45).model_dump();v.put('connector_connection',c['id'],c)
    plan=removal_plan(v,RemovalTarget(connection_id=target['id']))[0]
    with v.transaction():remove_imports(v,RemovalBody(connection_id=target['id'],revision=plan['revision']))
    assert all(v.get('snapshot',ident)==s for ident,s in remaining.items())
    assert service.connection(old_connection)['schedule']['minutes']==45
    assert v.get('account',parent)['connector_migration_targets']


def test_actual_wasm_first_read_uses_the_selected_family_and_keeps_the_other_old_partition(mixed,api):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault;native=install(mixed)
    other={s['id']:s for s in v.all('snapshot') if s.get('connection_id')==old_connection}
    c=next(c for c in service.connections() if c['account_id']==native and c['scopes']==['spot'])
    authorize(service,c);service.commit(service.preview(c['id'])['preview_id'])
    assert all(v.get('snapshot',ident)==s for ident,s in other.items())
    assert v.get('account',native)['connector_identities']['uid']
    assert not v.get('account',service.connection(old_connection)['account_id']).get('connector_identities')


@pytest.mark.parametrize('kind',['split-parent','snapshot','connector_connection','platform','secret','connector_package'])
def test_partition_split_and_original_parent_history_share_the_install_transaction(mixed,monkeypatch,kind):
    legacy,parent,_=mixed;service,_,_,registry=legacy;v=service.vault;p,_=ready(mixed)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall();put=v.put
    def interrupted(record_kind,ident,value):
        if record_kind==kind or kind=='split-parent' and record_kind=='account' and ident==parent:
            raise RuntimeError('Synthetic split interruption')
        return put(record_kind,ident,value)
    monkeypatch.setattr(v,'put',interrupted)
    with pytest.raises(RuntimeError):service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before
    assert p['preview_id'] in service.previews and LegacyAdapterMetadata(v).export('org.folio.binance')


@pytest.mark.parametrize('different_uid',[False,True])
def test_explicitly_shared_history_requires_each_old_key_and_the_same_live_uid_before_either_can_rotate(mixed,dual_api,different_uid):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault
    install(mixed,mode='merge',spot='old')
    spot=service.connection(old_connection)
    funding=next(c for c in service.connections() if c['scopes']==['funding'])
    assert spot['account_id']==funding['account_id']
    authorize(service,funding);service.commit(service.preview(funding['id'])['preview_id'])
    # Binding A's UID cannot waive B's outstanding historical-Key requirement.
    with pytest.raises(ConnectorError,match='IDENTITY'):authorize(service,spot)
    service.credentials(spot['id'],{'api':{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'}})
    before=deepcopy(v.all('snapshot'));dual_api['different']=different_uid
    if different_uid:
        with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(spot['id'])
        assert v.all('snapshot')==before and service.connection(spot['id'])['migration_credential_constraints']
    else:
        service.commit(service.preview(spot['id'])['preview_id'])
        assert not service.connection(spot['id']).get('migration_credential_constraints')
        # After this connection has independently passed the UID check, normal
        # same-UID credential rotation is available without the old Key.
        authorize(service,service.connection(spot['id']))
        service.commit(service.preview(spot['id'])['preview_id'])


@pytest.mark.parametrize('mode',['split','merge'])
def test_directory_counts_logically_linked_history_without_rewriting_the_old_physical_account(mixed,mode):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault;install(mixed,mode=mode)
    with TestClient(create_app(v,run_scheduler=False,connectors_v3=True)) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        accounts={a['id']:a for a in client.get('/api/accounts').json()}
        assert all(a['has_imports'] and a['last_import_at'] for a in accounts.values())


@pytest.mark.parametrize('mode',['split','merge'])
def test_split_or_shared_history_and_first_key_constraints_survive_portable_restore_and_whole_platform_cleanup(mixed,tmp_path,mode):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault;install(mixed,mode=mode,spot='old')
    restored=Vault(tmp_path/'portable-split',test_key=b'P'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-split-password'),'synthetic-split-password')
        assert restored.get('account',parent)['connector_migration_targets']==v.get('account',parent)['connector_migration_targets']
        assert not restored.all('secret') and not restored.all('connector_blob')
        assert all(not c['grant'] and c['schedule']['mode']=='off' for c in restored.all('connector_connection'))
        if mode=='merge':assert restored.get('connector_connection',old_connection)['migration_credential_constraints']
        plan=removal_plan(restored,RemovalTarget(adapter_id='org.folio.binance'))[0]
        with restored.transaction():remove_imports(restored,RemovalBody(adapter_id='org.folio.binance',revision=plan['revision']))
        assert not restored.all('account') and not restored.all('snapshot') and not restored.all('connector_connection')
    finally:restored.db.close()


@pytest.mark.parametrize('different_uid',[False,True])
def test_first_uid_may_be_bound_by_either_original_key_without_waiving_the_other_connection(mixed,dual_api,different_uid):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault;install(mixed,mode='merge',spot='old')
    spot=service.connection(old_connection);funding=next(c for c in service.connections() if c['scopes']==['funding'])
    service.configure(NewConnectionBody(adapter_id=spot['adapter_id'],account_id=spot['account_id'],method=spot['method'],scopes=spot['scopes'],
        accepted_digest=v.get('connector_package',spot['adapter_id'])['active'],accepted_permissions=v.get('connector_package',spot['adapter_id'])['permissions'],
        expected_revision=spot['revision']),spot['id'])
    service.credentials(spot['id'],{'api':{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'}})
    dual_api['different']=different_uid;service.commit(service.preview(spot['id'])['preview_id'])
    # Even though the shared account now has a UID, this older connection still
    # must use A's Key before it can prove that it belongs to the same account.
    service.configure(NewConnectionBody(adapter_id=funding['adapter_id'],account_id=funding['account_id'],method=funding['method'],scopes=funding['scopes'],
        accepted_digest=v.get('connector_package',funding['adapter_id'])['active'],accepted_permissions=v.get('connector_package',funding['adapter_id'])['permissions'],
        expected_revision=funding['revision']),funding['id'])
    with pytest.raises(ConnectorError,match='IDENTITY'):
        service.credentials(funding['id'],{'api':{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'}})
    authorize(service,service.connection(funding['id']));before=deepcopy(v.all('snapshot'))
    if different_uid:
        with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(funding['id'])
        assert v.all('snapshot')==before
    else:service.commit(service.preview(funding['id'])['preview_id'])


@pytest.mark.parametrize('join',[False,True])
def test_different_legacy_wallet_accounts_can_explicitly_remain_separate_or_share_configuration(families,dual_api,join):
    legacy,_=families;service,_,_,_=legacy;v=service.vault
    original=v.all('snapshot');spot=next(a['id'] for a in v.all('account') if a.get('legacy_source')=='binance_spot')
    p=inspect(legacy);values={}
    for issue in p['migration']['issues']:
        if issue['id'].startswith('family_'):values[issue['id']]=issue['options'][-1]['id'] if join else 'own'
        else:values[issue['id']]=('family_' if issue['id'].startswith('account_') else 'account_')+digest(spot.encode())[:32]
    review=service.resolve_migration(p['preview_id'],values)
    children={i['id']:'fresh' for i in review['migration']['issues'] if not i.get('reset_review')}
    if children:review=service.resolve_migration(review['preview_id'],{**values,**children})
    assert review['migration']['ready']
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    a=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    b=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['earn'])
    assert (a['account_id']==b['account_id']) is join
    assert all(v.get('snapshot',s['id'])['holdings']==s['holdings'] for s in original)
    if join:
        authorize(service,a);service.commit(service.preview(a['id'])['preview_id'])
        with pytest.raises(ConnectorError,match='IDENTITY'):authorize(service,b)
        service.credentials(b['id'],{'api':{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'}})
        service.commit(service.preview(b['id'])['preview_id'])


def test_transitive_historical_associations_keep_first_key_constraints_for_every_family():
    from backend.connector_v3.migration_binance_partitions import union_tokens
    a,b,c='a'*64,'b'*64,'c'*64
    result,merged=union_tokens({'first':a,'second':b,'third':c},[[b,c],[a,b]])
    assert set(result.values())=={a} and merged=={a,b,c}


def test_guest_cannot_replace_a_shared_accounts_required_first_uid_with_a_weak_label(mixed,api,monkeypatch):
    from dataclasses import replace
    from backend.connector_v3 import service as module
    legacy,_,_=mixed;service,_,_,_=legacy;v=service.vault;install(mixed,mode='merge')
    funding=next(c for c in service.connections() if c['scopes']==['funding']);authorize(service,funding)
    original=module.run
    def weak(*args,**kwargs):
        output=original(*args,**kwargs);result=deepcopy(output.result);result['identity']['kind']='weak'
        return replace(output,result=result)
    monkeypatch.setattr(module,'run',weak);before=deepcopy(v.all('snapshot'))
    with pytest.raises(ConnectorError,match='EVIDENCE|IDENTITY'):service.preview(funding['id'])
    assert v.all('snapshot')==before and service.connection(funding['id'])['migration_credential_constraints']
    assert not v.get('account',funding['account_id']).get('connector_identities')


@pytest.mark.parametrize('invalid',['digest','extra','empty','too_many'])
def test_portable_first_key_rules_are_bounded_typed_metadata_and_cannot_carry_secret_values(mixed,invalid):
    from backend.connector_v3.backup import portable_record
    legacy,_,old_connection=mixed;service,_,_,_=legacy;install(mixed,mode='merge',spot='old')
    c=service.connection(old_connection);rule=dict(field='api_key',prefix='binance:',expected='a'*64)
    if invalid=='digest':rule['expected']='invalid'
    elif invalid=='extra':rule['secret']='SYNTHETIC-SECRET'
    c['migration_credential_constraints']={'uid':[] if invalid=='empty' else [rule]*(11 if invalid=='too_many' else 1)}
    with pytest.raises(ValueError):portable_record('connector_connection',old_connection,c)


@pytest.mark.parametrize('carry',[False,True])
def test_shared_legacy_row_with_manual_settings_is_preserved_but_needs_explicit_carry_for_each_split_account(mixed,carry):
    legacy,parent,old_connection=mixed;service,_,_,_=legacy;v=service.vault
    native=next(s for s in v.all('snapshot') if s['account_id']==parent and s['partition_id']=='holdings')
    secondary=next(s for s in v.all('snapshot') if s['account_id']==parent and s['partition_id']=='additional_spot')
    ident=holding_id(native,native['holdings'][0])
    # Host history may explicitly preserve a shared legacy row across physical
    # partitions. The migration must not invent two new historical row IDs.
    key=secondary['holdings'][0].get('market','')+':'+secondary['holdings'][0]['symbol']
    secondary['summary']['holding_ids']={key:ident};v.put('snapshot',secondary['id'],secondary)
    v.put('pnl_override',ident,dict(mode='unit_cost',amount='7',currency='USD'))
    v.delete('meta','indexed');p=inspect(legacy)
    target=next(e['target'] for e in p['migration']['partition_associations'] if e['partitions']==['holdings'])
    choices={i['id']:'split' if i['id'].startswith('split_') else 'own' if i['id'].startswith('family_') else
        ('family_' if i['id'].startswith('account_') else 'account_')+digest(target.encode())[:32] for i in p['migration']['issues']}
    p=service.resolve_migration(p['preview_id'],choices)
    shared=[i for i in p['migration']['issues'] if '原来不同分区共用' in i['description']]
    assert len(shared)==2 and all('修改会影响' in i['description'] for i in shared)
    children={i['id']:('fresh' if i['id'].startswith('manual_') else i['options'][-1]['id']) for i in p['migration']['issues'] if not i.get('reset_review')}
    if carry:
        for i in shared:children[i['id']]=ident
    approved=service.resolve_migration(p['preview_id'],{**choices,**children})
    service.install(approved['preview_id'],approved['digest'],approved['permission_hash'],migrate_legacy=True)
    assert v.get('pnl_override',ident)['amount']=='7'
    assert holding_id(v.get('snapshot',native['id']),native['holdings'][0])==ident
    assert holding_id(v.get('snapshot',secondary['id']),secondary['holdings'][0])==ident
    for entry in v.get('account',parent)['connector_migration_targets']:
        aliases=v.get('account',entry['account_id'])['connector_holding_ids_by_partition'].get('spot',{})
        assert ('crypto:BTC' in aliases) is carry


def test_an_account_fingerprint_without_a_current_partition_still_creates_portable_configuration_metadata(tmp_path):
    from backend.connector_v3.migration_binance_partitions import segment
    from types import SimpleNamespace
    v=Vault(tmp_path/'source-empty-family',test_key=b'Q'*32)
    restored=Vault(tmp_path/'restored-empty-family',test_key=b'R'*32)
    try:
        account=dict(id='original',platform_id='binance',name='Synthetic empty family',partitions=['first','second'],fingerprint='c'*64)
        heads=[dict(account_id='original',partition_id=p,source='binance_spot',summary={'connection_ref':ref})
            for p,ref in [('first','a'*64),('second','b'*64)]]
        result=segment([account],heads,heads,SimpleNamespace(get=lambda *a:None),{})
        assert len(result['accounts'])==3 and len(result['parts'])==2
        empty=next(a for a in result['accounts'] if not a['connector_migration_partitions'])
        assert empty['partitions']  # A configuration-only family has no old history to move.
        for a in [*result['parents'],*result['accounts']]:v.put('account',a['id'],a)
        restore_backup(restored,export_backup(v,'synthetic-empty-family-password'),'synthetic-empty-family-password')
        assert restored.get('account',empty['id'])==empty
    finally:
        v.db.close();restored.db.close()
