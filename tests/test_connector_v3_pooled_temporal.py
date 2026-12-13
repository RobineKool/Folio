"""Wallet cutoffs cover net-zero conversions during acquisition, not just quantity."""
from datetime import datetime,timezone,timedelta
from decimal import Decimal,localcontext
import copy

import pytest

from backend.connector_v3 import runtime,cost_pools
from backend.connector_v3.errors import ConnectorError
from tests.test_connector_v3_binance import installed,fast_wasm
from tests.pooled_cost_fixture import api,manifest as cost_manifest
from tests.test_connector_v3_binance_activities import setup


def clock(monkeypatch):
    start=datetime.now(timezone.utc)-timedelta(seconds=120);calls=[]
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):
            value=start+timedelta(seconds=len(calls));calls.append(value);return value
    monkeypatch.setattr(runtime,'datetime',Clock)
    return int(start.timestamp()*1000),calls


def conversions(values,rows):
    def source(query):
        start=int(query['startTime'][0]);end=int(query['endTime'][0]);selected=[row for row in rows if start<=row['createTime']<=end]
        return {'list':selected,'startTime':start,'endTime':end,'limit':1000,'moreData':False}
    values['conversions']=source


def paired(stamp):return [
    {'orderId':8,'orderStatus':'SUCCESS','fromAsset':'USDT','fromAmount':'10','toAsset':'BTC','toAmount':'0.01','createTime':stamp},
    {'orderId':9,'orderStatus':'SUCCESS','fromAsset':'BTC','fromAmount':'0.01','toAsset':'USDT','toAmount':'10','createTime':stamp+100}]


def test_net_zero_conversion_after_run_start_but_before_wallet_cutoff_changes_cash_cost(installed,api,monkeypatch):
    service,values,calls,connection,at=setup(installed,api);start,ticks=clock(monkeypatch)
    conversions(values,paired(start+1500))
    preview=service.preview(connection);report=preview['cost_report'];row=next(row for row in report['rows'] if row['computation']['asset']=='BTC')
    with localcontext() as cash:
        cash.prec=28;expected=Decimal('33810')*(Decimal('3.5')/Decimal('3.51'))
    assert Decimal(row['computation']['candidate_cost'])==expected and row['computation']['candidate_cost']!='33800'
    assert row['computation']['quantity']=='3.5' and len(report['events'])==4
    audit=next(snapshot['summary']['pooled_activity'] for snapshot in preview['snapshots'] if snapshot['summary'].get('pooled_activity'))
    proof=audit['costs']['temporal_proof'];assert audit['costs']['temporal_complete'] is True
    assert start<proof['first_wallet_cutoff']<proof['closing_wallet_cutoff']==report['window']['end']
    assert not service.vault.all('snapshot') and not service.vault.all(cost_pools.CURRENT)


def test_net_zero_conversion_between_wallet_cutoffs_is_rejected_without_erasing_prior_holdings(installed,api,monkeypatch):
    service,values,calls,connection,at=setup(installed,api);service.commit(service.preview(connection)['preview_id'])
    before=copy.deepcopy(service.vault.all('snapshot'));report=service.vault.get(cost_pools.REPORT,connection)
    start,ticks=clock(monkeypatch);conversions(values,paired(start+10000))
    with pytest.raises(ConnectorError,match='INCOMPLETE'):service.preview(connection)
    assert service.vault.all('snapshot')==before and service.vault.get(cost_pools.REPORT,connection)==report


def test_late_zero_cash_reward_is_allowed_only_with_independently_reconciled_balance_counter_growth(installed,api,monkeypatch):
    service,values,calls,connection,at=setup(installed,api);start,ticks=clock(monkeypatch)
    original=copy.deepcopy(values['flexible']);reads=[]
    def flexible(query):
        value=copy.deepcopy(original);reads.append(True)
        if len(reads)==2:value['rows'][0].update(totalAmount='2.01',cumulativeTotalRewards='0.11')
        return value
    values['flexible']=flexible
    def rewards(query):
        rows=[{'asset':'BTC','rewards':'0.12','projectId':'BTC001','type':'REALTIME','time':at},
            {'asset':'BTC','rewards':'0.01','projectId':'BTC001','type':'REALTIME','time':start+10000}]
        selected=[row for row in rows if int(query['startTime'][0])<=row['time']<=int(query['endTime'][0])]
        return {'rows':selected,'total':len(selected)}
    values['rewards_flexible']=rewards
    preview=service.preview(connection);row=next(row for row in preview['cost_report']['rows'] if row['computation']['asset']=='BTC')
    assert row['computation']['quantity']=='3.51' and row['computation']['candidate_cost']=='33800' and row['used_counter']
    assert row['blockers']==[]


@pytest.mark.parametrize('change',['missing_counter','unknown_fees','other_group','buy','sell','deposit','withdraw','transfer'])
def test_late_records_without_zero_cash_and_counter_evidence_cannot_cross_the_wallet_cutoff(change):
    from backend.connector_v3.http_activity import HttpActivity
    from backend.connector_v3.http_evidence import HttpPortfolioProof
    from backend.connector_v3.pooled_temporal import compare
    manifest=cost_manifest();proof=HttpPortfolioProof.model_validate(manifest.methods['costs'].proof);activity=proof.activity
    source=activity.sources[1].model_copy(deep=True);activity.sources=[source]
    rule=proof.operations[source.operation];source.fees=[]
    if change=='unknown_fees':source.fees=None
    if change=='other_group':source.reward_group='other'
    if change in ('buy','sell','deposit','withdraw','transfer'):
        source.reward_group=None;source.kind=change
    runs=[]
    for index in range(2):
        rows=[] if index==0 else [{'asset':'BTC','time':150,'rewards':'0.01','project_id':'BTC001','type':'REALTIME'}]
        runs.append({'flexible':{'rows':[{'asset':'BTC','product_id':'BTC001','cumulative_total_rewards':'0.1'}]},
            source.operation:{'rows':rows,'metadata':[{'total':len(rows)}],'refs':[]}})
    if change=='missing_counter':runs[0]['flexible']['rows']=[]
    with pytest.raises(ConnectorError,match='INCOMPLETE'):compare(activity,proof,runs,[100,200],budget=lambda:None)


@pytest.mark.parametrize('change',['past_fee','past_status','past_time','missing_past','extra_past','metadata','queries','future','clock_reverse'])
def test_temporal_extension_cannot_hide_changes_to_common_history_or_protected_metadata(change):
    from backend.connector_v3.http_evidence import HttpPortfolioProof
    from backend.connector_v3.pooled_temporal import compare
    proof=HttpPortfolioProof.model_validate(cost_manifest().methods['costs'].proof);activity=proof.activity
    source=activity.sources[1];activity.sources=[source]
    row={'asset':'BTC','time':50,'rewards':'0.01','project_id':'BTC001','type':'REALTIME','fee':'0','status':'OK'}
    observed={'flexible':{'rows':[{'asset':'BTC','product_id':'BTC001','cumulative_total_rewards':'0.1'}]},
        source.operation:{'rows':[row],'metadata':[{'total':1,'subject':'same'}],'refs':[],'queries':{'checked':['BTCUSDT']}}}
    runs=[copy.deepcopy(observed),copy.deepcopy(observed)];closing=runs[1][source.operation];anchors=[100,200]
    if change=='past_fee':closing['rows'][0]['fee']='1'
    elif change=='past_status':closing['rows'][0]['status']='CHANGED'
    elif change=='past_time':closing['rows'][0]['time']=51
    elif change=='missing_past':closing['rows']=[]
    elif change=='extra_past':closing['rows'].append({**row,'time':75})
    elif change=='metadata':closing['metadata'][0]['subject']='different'
    elif change=='queries':closing['queries']['checked']=[]
    elif change=='future':closing['rows'].append({**row,'time':201})
    else:anchors.reverse()
    with pytest.raises(ConnectorError,match='EVIDENCE|INCOMPLETE'):compare(activity,proof,runs,anchors,budget=lambda:None)


@pytest.mark.parametrize('capability',['http.pooled_temporal.v1','workflow.observation_time.v1'])
def test_temporal_activity_requires_explicit_host_and_observation_capabilities(capability):
    from backend.connector_v3.evidence import validate_method_proofs
    manifest=cost_manifest();manifest.required_host_capabilities.remove(capability)
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


def test_cost_pool_cannot_treat_a_baseline_position_reconstruction_as_a_wallet_inventory():
    from backend.connector_v3.http_activity import validate
    from backend.connector_v3.http_evidence import HttpPortfolioProof,ApiScope
    manifest=cost_manifest();method=manifest.methods['costs'];proof=HttpPortfolioProof.model_validate(method.proof)
    # The ordinary API now supplies current funding-wallet quantities. This
    # contract concerns the separate baseline-and-trade reconstruction method.
    from backend.connector_v3.packages.binance.generate import build
    wallets=build()
    assert ApiScope.model_validate(wallets.methods['api'].proof['scopes']['stocks']).positions is None
    stock=ApiScope.model_validate(wallets.methods['stock_history'].proof['scopes']['stocks'])
    assert stock.positions is not None
    stock.evidence=proof.scopes['spot'].evidence;proof.scopes['spot']=stock
    with pytest.raises(ValueError,match='complete inventory'):validate(proof.activity,proof,manifest,method)
