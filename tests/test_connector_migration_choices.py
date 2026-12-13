"""Review choices are bound to immutable package bytes and exact old state."""
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.migration_review import resolve
from backend.portfolio import holding_id,dashboard
from tests.test_connector_v3_binance_migration import legacy,inspect,authorize
from tests.test_connector_v3_binance import installed,api,fast_wasm


@pytest.fixture
def conflicting(legacy):
    service,_,_,_=legacy;vault=service.vault
    stock=next(snapshot for snapshot in vault.all('snapshot') if snapshot['source']=='binance_stocks')
    old_id=holding_id(stock,stock['holdings'][0])
    vault.put('pnl_override',old_id,{'mode':'unit_cost','amount':'5','currency':'USD','quantity':'3',
        'snapshot_id':stock['id'],'at':'2026-09-08T00:00:00Z'})
    return legacy,old_id


def stored(vault):return vault.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()


@pytest.mark.parametrize('selection',['fresh','old-stock','old-funding'])
def test_choice_is_readonly_until_explicit_install_and_only_changes_future_row_aliases(conflicting,selection):
    legacy,old_id=conflicting;service,_,_,_=legacy;v=service.vault
    current=dashboard(v);before=stored(v)
    preview=inspect(legacy);issue=preview['migration']['issues'][0]
    assert preview['migration']['ready'] is False
    assert {option['id'] for option in issue['options']} >= {'fresh',old_id}
    assert any('人工成本价 5 USD' in option['description'] for option in issue['options'])
    assert issue['selected'] is None
    selected=('fresh' if selection=='fresh' else old_id if selection=='old-stock' else
        next(option['id'] for option in issue['options'] if option['id'] not in ('fresh',old_id)))
    review=service.resolve_migration(preview['preview_id'],{issue['id']:selected})
    assert review['preview_id']!=preview['preview_id'] and review['digest']==preview['digest']
    assert review['permission_hash']==preview['permission_hash']
    assert review['migration']['ready'] and review['migration']['issues'][0]['selected']==selected
    assert stored(v)==before and not list(v.directory.glob('before-schema-connector3-*.sqlite3'))
    with pytest.raises(ConnectorError,match='EXPIRED'):
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=True)
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.install(review['preview_id'],review['digest'],review['permission_hash'])
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    account=next(account for account in v.all('account') if not account.get('connector_account_alias'))
    aliases=account['connector_holding_ids_by_partition']['funding']
    assert aliases.get('us_stock:AAPL')==(None if selected=='fresh' else selected)
    assert v.get('pnl_override',old_id)['amount']=='5'
    after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert current.get(field)==after.get(field)
    audit=v.get('meta','connector-migration:org.folio.binance')
    assert audit['issues'][0]['selected']==selected
    assert all(not connection.get('grant') and not connection['verified'] and connection['schedule']['mode']=='off'
        for connection in v.all('connector_connection'))


@pytest.mark.parametrize('choices',[{'unknown':'fresh'},None,{'actual':'foreign-row'},[],{'actual':True}])
def test_unoffered_or_malformed_choices_keep_the_existing_preview_and_all_records(conflicting,choices):
    legacy,_=conflicting;service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    actual=p['migration']['issues'][0]['id']
    if isinstance(choices,dict):choices={actual if key=='actual' else key:value for key,value in choices.items()}
    before=stored(v)
    if choices is None:
        review=service.resolve_migration(p['preview_id'],{})
        assert not review['migration']['ready']
    else:
        with pytest.raises(ConnectorError,match='INPUT'):service.resolve_migration(p['preview_id'],choices)
        assert p['preview_id'] in service.previews
    assert stored(v)==before


@pytest.mark.parametrize('change',['manual','snapshot','package-state'])
def test_review_and_install_reject_changes_since_the_approved_old_state(conflicting,change):
    legacy,old_id=conflicting;service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    issue=p['migration']['issues'][0]['id']
    approved=service.resolve_migration(p['preview_id'],{issue:'fresh'})
    if change=='manual':
        value=v.get('pnl_override',old_id);value['amount']='6';v.put('pnl_override',old_id,value)
    elif change=='snapshot':
        snapshot=v.all('snapshot')[0];snapshot['warnings'].append('Changed');v.put('snapshot',snapshot['id'],snapshot)
    else:
        v.put('connector_package','org.folio.binance',{'revision':'different'})
    before=stored(v)
    with pytest.raises(ConnectorError,match='CONFLICT'):service.resolve_migration(approved['preview_id'],{issue:'fresh'})
    with pytest.raises(ConnectorError,match='CONFLICT'):
        service.install(approved['preview_id'],approved['digest'],approved['permission_hash'],migrate_legacy=True)
    assert stored(v)==before


def test_http_preflight_resolution_requires_token_and_cannot_sneak_choices_into_install(conflicting):
    legacy,_=conflicting;service,_,_,_=legacy;v=service.vault
    with TestClient(create_app(v,run_scheduler=False,connectors_v3=True)) as client:
        local=client.app.state.engine.connectors;p=local.inspect(service._take(inspect(legacy)['preview_id'],'install')['package'].raw)
        issue=p['migration']['issues'][0]['id'];before=stored(v)
        body={'preview_id':p['preview_id'],'choices':{issue:'fresh'}}
        assert client.post('/api/adapters/migration/resolve',json=body).status_code==401
        client.headers.update({'X-Folio-Token':client.get('/api/bootstrap').json()['token']})
        response=client.post('/api/adapters/migration/resolve',json=body)
        assert response.status_code==200 and response.json()['migration']['ready']
        approved=response.json()
        bad=client.post('/api/adapters/install',json={'preview_id':approved['preview_id'],'digest':approved['digest'],
            'permissions':approved['permission_hash'],'migrate_legacy':True,'choices':{issue:'another'}})
        assert bad.status_code==422 and stored(v)==before


def test_choice_keys_and_values_are_limited_to_the_matching_issue():
    issues=[{'id':'one','options':[{'id':'a'}]},{'id':'two','options':[{'id':'b'}]}]
    with pytest.raises(ConnectorError):resolve(deepcopy(issues),{'one':'b'})
    selected,ready=resolve(deepcopy(issues),{'one':'a'})
    assert selected=={'one':'a'} and ready is False


@pytest.mark.parametrize('selection',['fresh','old-stock','old-funding'])
def test_first_actual_wasm_read_uses_selected_identity_and_preserves_all_other_manual_history(conflicting,api,selection):
    legacy,old_id=conflicting;service,_,_,_=legacy;v=service.vault
    stock=next(snapshot for snapshot in v.all('snapshot') if snapshot['source']=='binance_stocks')
    v.put('override',old_id,{'risk':'high','risk_mode':'manual','snapshot_id':stock['id'],'cost':'77'})
    original={kind:deepcopy(v.all(kind)) for kind in ('override','pnl_override','snapshot')}
    preview=inspect(legacy);issue=preview['migration']['issues'][0]
    selected=('fresh' if selection=='fresh' else old_id if selection=='old-stock' else
        next(option['id'] for option in issue['options'] if option['id'] not in ('fresh',old_id)))
    review=service.resolve_migration(preview['preview_id'],{issue['id']:selected})
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    connection=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['funding'])
    connection={**connection,'scopes':['funding','stocks']}
    authorize(service,connection)
    api[0]['stock_quote']={'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    future=service.preview(connection['id'])
    snap=next(s for s in future['snapshots'] if s['summary']['connector_scope']=='stocks')
    holding=next(h for h in snap['holdings'] if h['symbol']=='AAPL')
    new_id=holding_id(snap,holding)
    assert (new_id not in {option['id'] for option in issue['options']} if selected=='fresh' else new_id==selected)
    service.commit(future['preview_id'])
    row=next(h for h in dashboard(v)['holdings'] if h['source'].startswith('custom.') and h['symbol']=='AAPL')
    assert row['id']==new_id and row['quantity']=='0.3'
    if selection=='old-stock':
        assert row['unit_cost']=='5' and row['cost']=='1.5' and row['cost_source']=='manual'
        assert row['risk']=='high' and row['pnl_needs_review']
    else:
        assert row['cost'] is None and row['pnl_manual'] is None
    for kind in ('override','pnl_override'):assert v.all(kind)==original[kind]
    for old in original['snapshot']:
        assert v.get('snapshot',old['id'])['holdings']==old['holdings']


@pytest.mark.parametrize('kind',['snapshot','account','connector_connection','secret','connector_package'])
def test_resolved_choices_cannot_bypass_atomic_rollback(conflicting,monkeypatch,kind):
    legacy,_=conflicting;service,_,_,registry=legacy;v=service.vault;p=inspect(legacy)
    review=service.resolve_migration(p['preview_id'],{p['migration']['issues'][0]['id']:'fresh'})
    before=stored(v);put=v.put
    def interrupted(record_kind,ident,value):
        if record_kind==kind:raise RuntimeError('Synthetic interruption after choice')
        return put(record_kind,ident,value)
    monkeypatch.setattr(v,'put',interrupted)
    with pytest.raises(RuntimeError):
        service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    assert stored(v)==before and LegacyAdapterMetadata(v).export('org.folio.binance')
    assert review['preview_id'] in service.previews


def test_approved_choice_can_be_replaced_only_by_another_readonly_preflight(conflicting):
    legacy,old_id=conflicting;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);issue=p['migration']['issues'][0]['id']
    before=stored(v)
    first=service.resolve_migration(p['preview_id'],{issue:old_id})
    pending=service.resolve_migration(first['preview_id'],{})
    assert not pending['migration']['ready'] and pending['migration']['issues'][0]['selected'] is None
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(pending['preview_id'],pending['digest'],pending['permission_hash'],migrate_legacy=True)
    second=service.resolve_migration(pending['preview_id'],{issue:'fresh'})
    assert second['migration']['ready'] and second['migration']['issues'][0]['selected']=='fresh'
    assert stored(v)==before and first['preview_id'] not in service.previews


def test_multiple_conflicts_require_independent_complete_choices(conflicting):
    legacy,_=conflicting;service,_,_,_=legacy;v=service.vault
    for snapshot in v.all('snapshot'):
        if snapshot['source'] not in ('binance_stocks','binance_funding'):continue
        holding=deepcopy(next(h for h in snapshot['holdings'] if 'AAPL' in h['symbol']))
        holding['symbol']=holding['symbol'].replace('AAPL','MSFT');snapshot['holdings'].append(holding)
        v.put('snapshot',snapshot['id'],snapshot)
        if snapshot['source']=='binance_stocks':
            v.put('pnl_override',holding_id(snapshot,holding),dict(mode='amount',amount='9',currency='USD',quantity='3',
                snapshot_id=snapshot['id'],at='2026-09-08T00:00:00Z'))
    before=stored(v);p=inspect(legacy)
    one,two=p['migration']['issues'];assert len(p['migration']['issues'])==2
    partial=service.resolve_migration(p['preview_id'],{one['id']:'fresh'})
    assert not partial['migration']['ready']
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(partial['preview_id'],partial['digest'],partial['permission_hash'],migrate_legacy=True)
    foreign=next(option['id'] for option in one['options'] if option['id']!='fresh')
    with pytest.raises(ConnectorError,match='INPUT'):
        service.resolve_migration(partial['preview_id'],{one['id']:'fresh',two['id']:foreign})
    ready=service.resolve_migration(partial['preview_id'],{one['id']:'fresh',two['id']:'fresh'})
    assert ready['migration']['ready'] and stored(v)==before


def test_public_preview_mutation_does_not_change_the_bound_server_choice(conflicting):
    legacy,old_id=conflicting;service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    issue=p['migration']['issues'][0]['id'];review=service.resolve_migration(p['preview_id'],{issue:old_id})
    review['migration']['issues'][0]['selected']='fresh';review['migration']['ready']=False
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    account=next(a for a in v.all('account') if not a.get('connector_account_alias'))
    assert account['connector_holding_ids_by_partition']['funding']['us_stock:AAPL']==old_id


def test_expired_preview_never_reopens_by_submitting_choices(conflicting):
    legacy,_=conflicting;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);before=stored(v)
    service.previews[p['preview_id']]['expires']=0
    with pytest.raises(ConnectorError,match='EXPIRED'):
        service.resolve_migration(p['preview_id'],{p['migration']['issues'][0]['id']:'fresh'})
    assert stored(v)==before
