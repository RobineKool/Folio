"""Pooled cost confirmations use real Binance Wasm with synthetic sources."""
import copy
from decimal import Decimal,localcontext

import pytest

from backend.connector_v3 import cost_pools
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.cost_pools import Confirm,CURRENT,REPORT,REPORT_HISTORY,HISTORY
from backend.portfolio import dashboard,latest_snapshots,holding_id
from tests.test_connector_v3_binance import installed,fast_wasm
from tests.pooled_cost_fixture import api,IDENT,manifest as cost_manifest
from tests.test_connector_v3_binance_activities import setup


def first(installed,api,*,confirm=False):
    service,values,calls,connection,at=setup(installed,api)
    preview=service.preview(connection)
    assert 'cost_report' in preview
    assert service.vault.all(REPORT)==[] and service.vault.all(CURRENT)==[]
    service.commit(preview['preview_id'])
    report=service.cost_reports()[0]
    if confirm:service.confirm_cost(connection,body(service,connection,report))
    return service,values,calls,connection,report


def body(service,connection,report,**updates):
    row=next(row for row in report['rows'] if row['computation']['asset']=='BTC')
    return Confirm(report_id=report['id'],connection_revision=service.connection(connection)['revision'],
        expected_basis_revision=row['basis_revision'],asset='BTC',mode='history',confirmed=True,**updates)


def grow(values):
    values['flexible']['rows'][0].update(totalAmount='2.01',cumulativeTotalRewards='0.11')


def test_first_candidate_requires_confirmation_then_exact_pool_cost_reaches_generic_dashboard(installed,api):
    service,values,calls,connection,report=first(installed,api)
    row=next(row for row in report['rows'] if row['computation']['asset']=='BTC')
    assert row['computation']['candidate_cost']=='33800' and row['computation']['continued'] is False
    assert row['used_counter'] and not row['blockers'] and report['stale'] is False
    assert service.vault.all(CURRENT)==[]
    assert all(h['cost'] is None for h in dashboard(service.vault)['holdings'] if h['symbol']=='BTC')
    service.confirm_cost(connection,body(service,connection,report))
    basis=service.vault.all(CURRENT)[0]
    assert basis['data']['cost']=='33800' and basis['data']['quantity']=='3.5' and basis['origin']=='history'
    assert basis['data']['counters']=={'flexible:BTC001':'0.1','flexible:BTC002':'0.02'}
    holdings=[h for h in dashboard(service.vault)['holdings'] if h['symbol']=='BTC']
    assert len(holdings)==2 and {h['cost_currency'] for h in holdings}=={'USDT'}
    with localcontext() as exact:
        exact.prec=160
        assert sum(Decimal(h['cost']) for h in holdings)==Decimal('33800')
    assert all(h['cost_source']=='connector_pool' for h in holdings)
    assert len(service.vault.all(HISTORY))==1 and len(service.vault.all(REPORT_HISTORY))==1


def test_confirmed_counter_delta_continues_only_after_preview_commit_and_replays_without_growth(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True)
    before=copy.deepcopy(service.vault.all(CURRENT));grow(values)
    preview=service.preview(connection);assert service.vault.all(CURRENT)==before
    row=next(row for row in preview['cost_report']['rows'] if row['computation']['asset']=='BTC')
    assert row['used_counter'] and row['computation']['continued'] and row['computation']['candidate_cost']=='33800'
    service.commit(preview['preview_id']);basis=service.vault.all(CURRENT)[0]
    assert basis['origin']=='continued' and basis['data']['quantity']=='3.51' and basis['data']['cost']=='33800'
    assert basis['data']['counters']['flexible:BTC001']=='0.11'
    service.commit(service.preview(connection)['preview_id'])
    replay=service.vault.all(CURRENT)[0]['data']
    assert replay['cost']=='33800' and replay['quantity']=='3.51' and replay['counters']==basis['data']['counters']


@pytest.mark.parametrize('kind',[CURRENT,HISTORY,REPORT,REPORT_HISTORY,'snapshot'])
def test_failure_at_any_cost_or_snapshot_write_rolls_back_all_wallets_and_financial_records(installed,api,monkeypatch,kind):
    service,values,calls,connection,report=first(installed,api,confirm=True);grow(values)
    preview=service.preview(connection);vault=service.vault
    before=vault.db.execute("SELECT kind,id,payload FROM records WHERE kind NOT IN ('connector_job') ORDER BY kind,id").fetchall()
    original=vault.put
    def put(record_kind,ident,value):
        if record_kind==kind:raise RuntimeError('Synthetic interrupted pooled cost commit')
        return original(record_kind,ident,value)
    monkeypatch.setattr(vault,'put',put)
    with pytest.raises(RuntimeError):service.commit(preview['preview_id'])
    assert vault.db.execute("SELECT kind,id,payload FROM records WHERE kind NOT IN ('connector_job') ORDER BY kind,id").fetchall()==before


def test_manual_basis_change_invalidates_waiting_preview_and_old_confirmation_revision(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True)
    old=body(service,connection,report);grow(values);preview=service.preview(connection)
    service.confirm_cost(connection,Confirm(**{**old.model_dump(),'expected_basis_revision':service.vault.all(CURRENT)[0]['revision'],
        'mode':'manual','cost':'40000'}))
    with pytest.raises(ConnectorError):service.commit(preview['preview_id'])
    with pytest.raises(ConnectorError):service.confirm_cost(connection,old)
    assert service.vault.all(CURRENT)[0]['data']['cost']=='40000'


def test_missing_fee_or_unavailable_pair_preserves_known_baseline_and_requires_new_manual_review(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True);before=copy.deepcopy(service.vault.all(CURRENT))
    original=values['trades']
    def trades(query):
        rows=original(query)
        for row in rows:row.pop('commission')
        return rows
    values['trades']=trades;grow(values)
    # Historical missing-fee rows before an explicit baseline do not invalidate
    # that already confirmed opening; a new unavailable source is a current gap.
    values['trade_catalog']['symbols']=[{'symbol':'USDCUSDT'}]
    service.commit(service.preview(connection)['preview_id'])
    assert service.vault.all(CURRENT)==before
    report=service.cost_reports()[0];row=next(row for row in report['rows'] if row['computation']['asset']=='BTC')
    assert row['blockers']==['source_gap'] and row['computation']['candidate_cost'] is None


def test_changed_credential_generation_cannot_continue_a_basis_from_the_old_authority(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True);before=copy.deepcopy(service.vault.all(CURRENT))
    secret=service.vault.get('secret','connector:'+connection);secret['api']['generation']='e'*64
    service.vault.put('secret','connector:'+connection,secret);grow(values)
    service.commit(service.preview(connection)['preview_id'])
    row=next(row for row in service.cost_reports()[0]['rows'] if row['computation']['asset']=='BTC')
    assert row['blockers']==['authority_changed'] and row['computation']['candidate_cost'] is None
    assert service.vault.all(CURRENT)==before


def test_locked_manual_wallet_cost_wins_and_is_never_silently_overwritten(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True)
    snapshot=next(s for s in latest_snapshots(service.vault) if s['summary']['connector_scope']=='spot')
    holding=next(h for h in snapshot['holdings'] if h['symbol']=='BTC');ident=holding_id(snapshot,holding)
    service.vault.put('pnl_override',ident,{'holding_id':ident,'mode':'total_cost','amount':'50000','currency':'USD','at':'2026-01-01T00:00:00Z'})
    grow(values);before=copy.deepcopy(service.vault.all(CURRENT))
    service.commit(service.preview(connection)['preview_id']);report=service.cost_reports()[0]
    row=next(row for row in report['rows'] if row['computation']['asset']=='BTC')
    assert row['blockers']==['manual_cost'] and service.vault.all(CURRENT)==before
    with pytest.raises(ConnectorError):service.confirm_cost(connection,body(service,connection,report))


def test_restore_keeps_financial_cost_history_but_drops_automatic_authority(installed,api,tmp_path):
    from backend.backup import export_backup,restore_backup
    from backend.vault import Vault
    service,values,calls,connection,report=first(installed,api,confirm=True)
    blob=export_backup(service.vault,'Synthetic backup password 123')
    vault=Vault(tmp_path/'restored',test_key=b'R'*32)
    try:
        restore_backup(vault,blob,'Synthetic backup password 123')
        assert vault.all(CURRENT)[0]['data']['cost']=='33800' and vault.all(CURRENT)[0]['binding'] is None
        assert vault.all(REPORT)[0]['binding'] is None and len(vault.all(HISTORY))==1
        assert all(h['cost'] is not None for h in dashboard(vault)['holdings'] if h['symbol']=='BTC')
        assert not vault.all('secret')
    finally:vault.db.close()


def test_expired_basis_is_not_silently_reset_to_a_new_zero_opening(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True)
    basis=service.vault.all(CURRENT)[0];basis['data']['through']-=90*86400000
    service.vault.put(CURRENT,cost_pools.key(connection,'BTC'),basis);grow(values)
    service.commit(service.preview(connection)['preview_id'])
    report=service.cost_reports()[0];row=next(row for row in report['rows'] if row['computation']['asset']=='BTC')
    assert row['computation']['candidate_cost'] is None and row['computation']['issues']==[{'code':'expired_basis','event':None}]
    assert service.vault.all(CURRENT)[0]==basis


def test_explicit_manual_zero_cost_is_known_and_a_second_manual_confirmation_has_a_history_link(installed,api):
    service,values,calls,connection,report=first(installed,api)
    manual=Confirm(**{**body(service,connection,report).model_dump(),'mode':'manual','cost':'0'})
    service.confirm_cost(connection,manual);first_basis=service.vault.all(CURRENT)[0]
    assert first_basis['data']['cost']=='0'
    report=service.cost_reports()[0]
    assert next(row for row in report['rows'] if row['computation']['asset']=='BTC')['applied_cost']=='0'
    service.confirm_cost(connection,Confirm(**{**manual.model_dump(),'expected_basis_revision':first_basis['revision'],'cost':'40000'}))
    assert service.vault.all(CURRENT)[0]['previous_revision']==first_basis['revision']
    assert len(service.vault.all(HISTORY))==2


def test_new_manual_override_between_read_and_commit_prevents_automatic_cost_writes(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True);grow(values)
    preview=service.preview(connection);before=copy.deepcopy(service.vault.all(CURRENT))
    snapshot=next(s for s in latest_snapshots(service.vault) if s['summary']['connector_scope']=='spot')
    holding=next(h for h in snapshot['holdings'] if h['symbol']=='BTC');ident=holding_id(snapshot,holding)
    service.vault.put('pnl_override',ident,{'mode':'total_cost','amount':'50000','currency':'USD',
        'snapshot_id':snapshot['id'],'quantity':'1','at':'2026-01-01T00:00:00Z'})
    with pytest.raises(ConnectorError,match='CONFLICT'):service.commit(preview['preview_id'])
    assert service.vault.all(CURRENT)==before


@pytest.mark.parametrize('change',['decrease','product_set','sell','new_unknown_fee'])
def test_counter_or_activity_gaps_prevent_continuation_without_erasing_the_old_basis(installed,api,change):
    service,values,calls,connection,report=first(installed,api,confirm=True);before=copy.deepcopy(service.vault.all(CURRENT));grow(values)
    if change=='decrease':values['flexible']['rows'][0]['cumulativeTotalRewards']='0.01'
    elif change=='product_set':values['flexible']['rows'][0]['productId']='BTC_NEW'
    else:
        original=values['trades']
        def trades(query):
            rows=original(query)
            if query['symbol']==['BTCUSDT']:
                row={'symbol':'BTCUSDT','id':9,'qty':'0.01','quoteQty':'100','isBuyer':change!='sell',
                    'commissionAsset':'BTC','time':int(__import__('time').time()*1000)}
                if change=='sell':row['commission']='0'
                rows.append(row)
            return rows
        # Freeze source time before the next acquisition begins, so this is
        # new activity after the basis but not a moving two-read fixture.
        stamp=int(__import__('time').time()*1000)
        def fixed(query):
            rows=trades(query)
            for row in rows:
                if row['id']==9:row['time']=stamp
            return rows
        values['trades']=fixed
    service.commit(service.preview(connection)['preview_id'])
    assert service.vault.all(CURRENT)==before
    row=next(row for row in service.cost_reports()[0]['rows'] if row['computation']['asset']=='BTC')
    assert row['computation']['candidate_cost'] is None


def test_disconnect_retains_cost_history_while_explicit_connection_data_clear_removes_only_its_pool(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True);revision=service.connection(connection)['revision']
    before=copy.deepcopy(service.vault.all(CURRENT));service.disconnect(connection,revision)
    assert service.vault.all(CURRENT)==before and service.cost_reports()[0]['stale']
    assert all(h['cost'] is not None for h in dashboard(service.vault)['holdings'] if h['symbol']=='BTC')
    cost_pools.clear(service.vault,connection)
    assert all(not service.vault.all(kind) for kind in cost_pools.KINDS)


@pytest.mark.parametrize('change',[{'confirmed':False},{'confirmed':1},{'mode':'manual','cost':None},
    {'cost':'1'},{'mode':'manual','cost':'-1'},{'mode':'manual','cost':1.0},{'mode':'manual','cost':'1e2'},
    {'mode':'manual','cost':'9'*36}])
def test_cost_confirmation_rejects_implicit_consent_and_non_decimal_or_overlong_amounts(change):
    from pydantic import ValidationError
    value={'report_id':'a'*32,'connection_revision':'r','asset':'TEST','mode':'history','confirmed':True,**change}
    with pytest.raises(ValidationError):Confirm.model_validate(value)


def test_manual_basis_confirmed_by_another_writer_during_acquisition_survives_the_failed_run(installed,api):
    service,values,calls,connection,report=first(installed,api,confirm=True);grow(values)
    original=values['trades'];changed=[];snapshot_ids={s['id'] for s in service.vault.all('snapshot')}
    stored=cost_pools.Report.model_validate(service.vault.get(REPORT,connection))
    row=next(row for row in stored.rows if row.computation.asset=='BTC')
    def trades(query):
        if not changed:
            cost_pools.store_basis(service.vault,stored,row,'40000','manual');changed.append(True)
        return original(query)
    values['trades']=trades
    with pytest.raises(ConnectorError,match='CONFLICT'):service.preview(connection)
    assert service.vault.all(CURRENT)[0]['data']['cost']=='40000'
    assert {s['id'] for s in service.vault.all('snapshot')}==snapshot_ids
    assert service.vault.get(REPORT,connection)['id']==report['id']


@pytest.mark.parametrize('kind',[HISTORY,REPORT_HISTORY])
def test_full_audit_history_stops_the_commit_without_partial_wallet_updates(installed,api,kind):
    service,values,calls,connection,report=first(installed,api,confirm=True);grow(values)
    value=service.vault.all(kind)[0]
    with service.vault.transaction():
        for index in range(999):
            ident=f'{index:032x}';record={**value,'revision':ident} if kind==HISTORY else {**value,'id':ident}
            service.vault.put(kind,cost_pools.prefix(connection)+ident,record)
    preview=service.preview(connection);before=copy.deepcopy(service.vault.all('snapshot'));basis=copy.deepcopy(service.vault.all(CURRENT))
    with pytest.raises(ConnectorError,match='LIMIT'):service.commit(preview['preview_id'])
    assert service.vault.all('snapshot')==before and service.vault.all(CURRENT)==basis


def test_uniform_http_endpoints_confirm_decimal_cost_and_reject_stale_or_unconfirmed_input(installed,api):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    service,values,calls,connection,report=first(installed,api)
    with TestClient(create_app(service.vault,run_scheduler=False,connectors_v3=True)) as client:
        token=client.get('/api/bootstrap').json()['token']
        client.headers.update({'X-Folio-Token':token})
        result=client.get('/api/connectors/costs');assert result.status_code==200
        wire=result.json()[0];assert 'binding' not in wire and wire['id']==report['id']
        payload=body(service,connection,wire).model_dump(mode='json')
        bad=client.post('/api/connectors/connections/'+connection+'/costs/confirm',json={**payload,'confirmed':False})
        assert bad.status_code==422 and not service.vault.all(CURRENT)
        good=client.post('/api/connectors/connections/'+connection+'/costs/confirm',json=payload)
        assert good.status_code==200 and service.vault.all(CURRENT)[0]['data']['cost']=='33800'
        stale=client.post('/api/connectors/connections/'+connection+'/costs/confirm',json=payload)
        assert stale.status_code==400 and 'CONFLICT' in stale.json()['detail']


@pytest.mark.parametrize('bad',['capability','quote','duplicate_counter','not_inventory','optional','alias','not_accrual','wrong_id','missing_dependency'])
def test_pool_counter_contract_cannot_reinterpret_unverified_or_aliased_fields(bad):
    from backend.connector_v3.evidence import validate_method_proofs
    manifest=cost_manifest();proof=manifest.methods['costs'].proof;counter=proof['activity']['costs']['counters'][0]
    fields=manifest.operations['flexible'].spec['rows']['items']['fields']
    if bad=='capability':manifest.required_host_capabilities.remove('portfolio.pooled_costs.v1')
    elif bad=='quote':proof['activity']['quote_asset']='not-a-currency'
    elif bad=='duplicate_counter':proof['activity']['costs']['counters'].append(copy.deepcopy(counter))
    elif bad=='not_inventory':counter['operation']='trades'
    elif bad=='optional':fields['cumulative_total_rewards']['optional']=True
    elif bad=='alias':fields['cumulative_total_rewards']['path']=fields['total_amount']['path']
    elif bad=='not_accrual':counter['quantity']='total_amount'
    elif bad=='wrong_id':counter['id']='asset'
    else:proof['scopes']['spot']['evidence'].remove('flexible')
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


def test_new_confirmation_invalidates_a_prior_delete_preview_and_clear_scope_names_cost_history(installed,api):
    from backend.import_management import removal_plan,RemovalTarget
    service,values,calls,connection,report=first(installed,api)
    before=removal_plan(service.vault,RemovalTarget(connection_id=connection))
    service.confirm_cost(connection,body(service,connection,report))
    after=removal_plan(service.vault,RemovalTarget(connection_id=connection))
    assert before[0]['revision']!=after[0]['revision']
    assert any('合并成本基线' in note for note in after[0]['connection_notes'])


def test_cancelling_during_host_cost_computation_never_publishes_or_commits_a_partial_review(installed,api,monkeypatch):
    import threading
    service,values,calls,connection,report=first(installed,api,confirm=True);grow(values)
    cancel=threading.Event();original=cost_pools.review
    before={kind:copy.deepcopy(service.vault.all(kind)) for kind in (*cost_pools.KINDS,'snapshot')}
    def review(*args,**kwargs):
        cancel.set()
        return original(*args,**kwargs)
    monkeypatch.setattr(cost_pools,'review',review)
    with pytest.raises(ConnectorError,match='CANCELLED'):service.preview(connection,cancel=cancel)
    assert {kind:service.vault.all(kind) for kind in before}==before


@pytest.mark.parametrize('confirmed',[False,True])
def test_missing_private_time_proof_blocks_both_first_candidate_and_existing_basis_continuation(installed,api,confirmed):
    from backend.models import Snapshot
    service,values,calls,connection,report=first(installed,api,confirm=confirmed)
    before=copy.deepcopy(service.vault.all(CURRENT));grow(values)
    preview=service.preview(connection)
    snapshots=[Snapshot.model_validate(value) for value in preview['snapshots']]
    for snapshot in snapshots:
        if snapshot.summary.get('pooled_activity'):
            snapshot.summary['pooled_activity']['costs'].pop('temporal_complete')
    package=service.load(IDENT);manifest,_=package.contents()
    context=cost_pools.session(service.vault,package,manifest,service.connection(connection))
    fingerprint=snapshots[0].summary['account_fingerprint']
    review=cost_pools.prepare(service.vault,context,fingerprint,snapshots,cost_pools.heads(service.vault,connection))
    row=next(row for row in review.rows if row.computation.asset=='BTC')
    assert row.blockers==['time_gap'] and row.computation.candidate_cost is None and not row.computation.continued
    assert service.vault.all(CURRENT)==before
