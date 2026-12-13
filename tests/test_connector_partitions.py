"""A physical partition is a complete head, not a holding-identity alias."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from backend.adapters.package import canonical,build_package,read_json
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.partitions import display_labels,validate,validate_plan
from backend.connector_v3.service import ConnectionBody
from backend.models import Schedule
from backend.portfolio import latest_snapshots
from tests.test_connector_v3_binance import installed,api,fast_wasm
from tests.pooled_cost_fixture import api as pooled_api
from tests.test_connector_v3_binance_activities import setup as install_pooled


@pytest.fixture
def project(installed,monkeypatch):
    service,key,files=installed;raw=read_json(files['manifest.json']);raw['id']='dev.independent.partitions'
    files={**files,'manifest.json':canonical(raw)}
    monkeypatch.setattr('backend.connector_v3.package.official_key',lambda:'0'*64)
    monkeypatch.setattr('backend.adapters.registry.official_key',lambda:'0'*64)
    monkeypatch.setattr('backend.adapters.archive_registry.official_key',lambda:'0'*64)
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account(raw['id'],'Synthetic independent source')['id']
    assert not service.catalog()['installed'][0]['official']
    return service,account,p


def configure(project,scopes,*,mapping=None,method='api',account=None,key=None):
    service,original,p=project
    return service.configure(ConnectionBody(adapter_id=p['manifest']['id'],account_id=account or original,method=method,scopes=scopes,
        partition_map=mapping,accepted_digest=p['digest'],accepted_permissions=p['permission_hash'],
        expected_revision=service.connection(key)['revision'] if key else None),key)['id']


def credentials(service,key):
    service.credentials(key,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})


def stored(v):return v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()


@pytest.mark.parametrize('left,right',[('spot','earn'),('funding','stocks')])
def test_different_coverage_cannot_share_a_physical_head_even_with_a_shared_holding_identity(project,left,right):
    service,_,_=project;connection=configure(project,[left]);before=stored(service.vault)
    physical=service.connection(connection)['partition_map'][left]
    with pytest.raises(ConnectorError,match='PARTITION'):configure(project,[right],mapping={right:physical})
    assert stored(service.vault)==before


def test_actual_wasm_api_and_cost_methods_can_share_equal_coverage_without_losing_other_wallets(installed,pooled_api):
    service,_,_,cost,_=install_pooled(installed,pooled_api)
    c=service.connection(cost);record=service.vault.get('connector_package',c['adapter_id'])
    spot=service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=c['account_id'],method='api',scopes=['spot'],
        accepted_digest=record['active'],accepted_permissions=record['permissions']))['id']
    credentials(service,spot)
    service.commit(service.preview(spot)['preview_id']);old=deepcopy(service.vault.all('snapshot'))
    service.commit(service.preview(cost)['preview_id'])
    assert {s['summary']['connector_scope'] for s in latest_snapshots(service.vault)}=={'spot','funding','earn'}
    assert len(service.vault.all('snapshot'))==4
    assert all(service.vault.get('snapshot',s['id'])==s for s in old)


@pytest.mark.parametrize('empty',[False,True])
def test_disconnected_history_and_complete_empty_heads_still_reserve_their_coverage(project,api,empty):
    service,_,_=project;fund=configure(project,['funding']);credentials(service,fund)
    if empty:api[0]['funding']=[]
    service.commit(service.preview(fund)['preview_id'])
    physical=service.connection(fund)['partition_map']['funding']
    service.disconnect(fund,service.connection(fund)['revision'])
    before=stored(service.vault)
    with pytest.raises(ConnectorError,match='PARTITION'):configure(project,['stocks'],mapping={'stocks':physical})
    assert stored(service.vault)==before and not service.connections()
    assert configure(project,['stocks'])


def test_reconfiguring_the_same_scopes_cannot_move_them_over_another_connection(project):
    service,_,_=project;configure(project,['spot']);earn=configure(project,['earn']);before=stored(service.vault)
    with pytest.raises(ConnectorError,match='PARTITION'):configure(project,['earn'],mapping={'earn':'spot'},key=earn)
    assert stored(service.vault)==before


def test_preexisting_bad_mapping_is_rejected_before_source_access_and_cannot_be_scheduled(project,api):
    service,_,_=project;configure(project,['spot']);earn=configure(project,['earn']);credentials(service,earn)
    c=service.connection(earn);c['partition_map']={'earn':'spot'};c['verified']=True;c['identity_kind']='stable'
    service.vault.put('connector_connection',earn,c);before=stored(service.vault);calls=list(api[1])
    with pytest.raises(ConnectorError,match='PARTITION'):service.preview(earn)
    with pytest.raises(ConnectorError,match='PARTITION'):service.schedule(earn,Schedule(mode='interval',minutes=30),c['revision'])
    assert stored(service.vault)==before and api[1]==calls and not service.active
    # Turning a bad old plan off must remain possible.
    service.schedule(earn,Schedule(),c['revision'])


def test_commit_rechecks_another_connections_physical_mapping_without_consuming_its_preview(project,api):
    service,_,_=project;spot=configure(project,['spot']);credentials(service,spot)
    preview=service.preview(spot);earn=configure(project,['earn'])
    c=service.connection(earn);c['partition_map']={'earn':'spot'};service.vault.put('connector_connection',earn,c)
    before=stored(service.vault)
    with pytest.raises(ConnectorError,match='PARTITION'):service.commit(preview['preview_id'])
    assert stored(service.vault)==before and preview['preview_id'] in service.previews


def test_equal_partition_names_in_different_accounts_do_not_conflict(project):
    service,_,p=project;configure(project,['spot'])
    other=service.create_account(p['manifest']['id'],'Different local account')['id']
    assert configure(project,['earn'],mapping={'earn':'spot'},account=other)


def manifest():
    return SimpleNamespace(scopes={
        'broad':SimpleNamespace(covers=['cash','shares']),
        'narrow':SimpleNamespace(covers=['shares']),
        'alias':SimpleNamespace(covers=['shares','cash'])})


def connection(scope,ident='new',partition='shared'):
    return dict(id=ident,account_id='account',adapter_id='dev.synthetic',scopes=[scope],partition_map={scope:partition})


def test_unconfigured_storage_targets_use_signed_labels_without_changing_partition_identity():
    declaration={'scopes':{'wallet':{'label':'来源钱包','storage_partition':'physical_wallet'},
        'shares':{'label':'证券','storage_partition':'physical_shares'}}}
    partitions=['wallet','physical_wallet','physical_shares','custom_history','holdings']
    before=deepcopy((declaration,partitions))
    assert display_labels(declaration,'account',partitions,[])=={
        'wallet':'来源钱包','physical_wallet':'来源钱包','physical_shares':'证券',
        'custom_history':'custom_history','holdings':'完整持仓'}
    assert (declaration,partitions)==before


def test_actual_account_mapping_takes_precedence_over_storage_default_and_other_accounts():
    declaration={'scopes':{'wallet':{'label':'来源钱包','storage_partition':'shared'},
        'shares':{'label':'已保留证券'},'other':{'label':'其他账户范围'}}}
    mapped=connection('shares')
    foreign={**connection('other','foreign'),'account_id':'another-account'}
    records=[foreign,mapped]
    before=deepcopy(records)
    assert display_labels(declaration,'account',['shared'],records)=={'shared':'已保留证券'}
    assert display_labels(declaration,'unconfigured',['shared'],records)=={'shared':'来源钱包'}
    assert records==before


def head(ident,units,*,at='2026-10-01T00:00:00Z',**changes):
    return dict(id=ident,account_id='account',platform_id='dev.synthetic',partition_id='shared',as_of=at,fetched_at=at,
        summary={'coverage_units':{u:{'holdings':[],'liabilities':[]} for u in units}},**changes)


def test_scope_aliases_with_the_exact_same_coverage_can_share_a_head():
    validate(manifest(),connection('broad'),[connection('alias','other')],[head('empty',['cash','shares'])])


def test_partial_coverage_cannot_replace_a_broader_retained_head_without_an_active_connection():
    with pytest.raises(ConnectorError,match='PARTITION'):validate(manifest(),connection('narrow'),[],[head('old',['cash','shares'])])


def test_old_noncurrent_heads_and_other_platforms_do_not_create_false_conflicts():
    snapshots=[head('old',['cash','shares']),head('current',['shares'],at='2026-10-02T00:00:00Z'),
        {**head('foreign',['cash','shares']),'platform_id':'different','account_id':'different-account'}]
    validate(manifest(),connection('narrow'),[],snapshots)


@pytest.mark.parametrize('proof',[{'connector_scope':'narrow'}, {'acquisition':{'scope':'narrow','complete':True}}])
def test_uncovered_scopes_use_original_host_scope_metadata(proof):
    m=SimpleNamespace(scopes={'narrow':SimpleNamespace(covers=[])})
    s=head('old',[]);s['summary']=proof;s['adapter']={'protocol':2 if 'acquisition' in proof else 3}
    validate(m,connection('narrow'),[],[s])


def test_unidentified_legacy_history_cannot_prove_equal_coverage():
    s=head('old',[]);s['summary']={}
    with pytest.raises(ConnectorError,match='PARTITION'):validate(manifest(),connection('narrow'),[],[s])


def test_incompatible_migration_drafts_are_rejected_before_installation():
    plan={'drafts':[connection('broad'),connection('narrow','other')],'snapshots':[],'state':{}}
    with pytest.raises(ConnectorError,match='MIGRATION'):validate_plan(manifest(),plan)
