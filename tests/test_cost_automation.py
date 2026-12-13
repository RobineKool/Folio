"""Synthetic financial examples only; no account or source-document fixtures."""
from copy import deepcopy
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.backup import export_backup, restore_backup
from tests.fixtures.legacy_binance_costs import Flow, reconstruct, dedupe, paged, convert_rows, store_basis, with_reward_checkpoint, SOURCES
from backend.connectors import Binance, SyncError
from backend.cost_review import CarryBody, BinanceConfirm, carry_candidates, confirm_carry, confirm_binance, CostConflict
from backend.models import Snapshot
from backend.portfolio import save_snapshot, dashboard, latest_snapshots, holding_id
from backend.adapters.legacy_statement_costs import parse_activity
from backend.usmart import parse_text
from backend.vault import Vault
from test_finance import statement_text

D = Decimal


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'c' * 32)


def text_with_activity():
    return statement_text().replace('股票持仓明细', '''股票交易明细
证券/编号 账户类型 市场 买/卖 数量 币种 价格 金额 成交时间 交收日期
BBB 测试乙 美国股票 美股 买入 0.5000 USD 100.0000 50.00 2026-09-08 2026-09-09
期权交易明细
暂无数据
股票持仓明细''', 1) + '''资金出入
业务标志 币种 金额 时间 备注
买入股票 USD -50.00 2026-09-08 BBB 测试乙
买入股票费用 USD -0.80 2026-09-08 BBB 测试乙
证券提存
业务类型 账户类型 证券 数量 时间 备注
暂无数据
沽空融资利息
暂无数据
总买入金额 50.00
总卖出金额 0.00
变动金额总计 -50.80
'''


def test_parser_reconciles_fees_but_duplicate_does_not_silently_rewrite_evidence(vault):
    legacy = parse_text(statement_text(), 'same-file')
    legacy.summary.pop('cost_activity')
    original = save_snapshot(vault, legacy)
    updated = parse_text(text_with_activity(), 'same-file')
    assert updated.summary['cost_activity']['complete']
    assert save_snapshot(vault, updated)['duplicate']
    assert len(vault.all('snapshot')) == 1
    assert 'cost_activity' not in vault.get('snapshot', original['id'])['summary']
    rows = {h['symbol']: h for h in dashboard(vault)['holdings']}
    assert rows['AAA']['cost'] is None
    assert rows['BBB']['cost'] is None
    updated.source_hash = 'explicit-correction'
    updated.supersedes = original['id']
    save_snapshot(vault, updated)
    rows = {h['symbol']: h for h in dashboard(vault)['holdings']}
    assert rows['BBB']['cost'] == '50.80'
    assert rows['BBB']['cost_source'] == 'statement_trades'
    assert D(rows['BBB']['unrealized']) == D('-.80')


@pytest.mark.parametrize('old,new', [
    ('费用 USD -0.80', '费用 USD -0.90'),
    ('买入股票费用 USD -0.80 2026-09-08 BBB 测试乙', ''),
    ('资金出入', '未知段落'),
    ('美股 买入', '美股 卖空'),
    ('证券提存\n业务类型 账户类型 证券 数量 时间 备注\n暂无数据', '证券提存\nBBB 转入 0.5'),
    ('总买入金额 50.00', '总买入金额 60.00'),
    ('买入股票费用 USD -0.80', '资本返还 USD -0.80'),
])
def test_incomplete_cash_evidence_does_not_invent_cost_or_reject_holdings(old,new):
    snap = parse_text(text_with_activity().replace(old, new), 'test')
    assert snap.holdings
    assert not snap.summary['cost_activity']['complete']


def stock_snapshot(day, quantity, trades=(), complete=True, source='usmart', cost=None):
    return Snapshot(source=source, account='synthetic', as_of=f'2026-09-{day:02}T00:00:00+08:00', source_hash=f'day-{day}',
                    holdings=[dict(symbol='AAA', name='Synthetic', category='stock', currency='USD', quantity=quantity, value='100', cost=cost)],
                    summary={'cost_activity': {'version': 1, 'complete': complete, 'reason': 'Synthetic evidence', 'trades': list(trades)}})


def trade(side, quantity, amount, fee='1'):
    return dict(symbol='AAA', side=side, quantity=str(quantity), amount=str(amount), fee=fee)


def test_statement_average_cost_buy_sell_and_out_of_order_import(vault):
    # First day: 2 shares for 81; next buy 1 for 51; sell 1 leaves 88.
    save_snapshot(vault, stock_snapshot(10, 2, [trade('sell', 1, 70)]))
    save_snapshot(vault, stock_snapshot(8, 2, [trade('buy', 2, 80)]))
    assert dashboard(vault)['holdings'][0]['cost'] is None
    save_snapshot(vault, stock_snapshot(9, 3, [trade('buy', 1, 50)]))
    row = dashboard(vault)['holdings'][0]
    assert D(row['cost']) == 88
    assert D(row['unrealized']) == 12


@pytest.mark.parametrize('day,quantity,activity,complete', [
    (10, 2, [], True),  # missing business day
    (9, 3, [], True),   # unsupported share change
    (9, 2, [trade('buy', 1, 40), trade('sell', 1, 50)], True),
    (9, 2, [], False),
])
def test_statement_gaps_and_ambiguity_pause_cost(vault, day,quantity,activity,complete):
    save_snapshot(vault, stock_snapshot(8, 2, [trade('buy', 2, 80)]))
    save_snapshot(vault, stock_snapshot(day,quantity,activity,complete))
    assert dashboard(vault)['holdings'][0]['cost'] is None


def test_manual_usmart_baseline_and_weekend_continuation(vault):
    save_snapshot(vault, stock_snapshot(11, 2))  # Friday
    row = dashboard(vault)['holdings'][0]
    value = dict(snapshot_id=row['snapshot_id'], cost='70')
    vault.put('override', row['id'], value)
    save_snapshot(vault, stock_snapshot(14, 3, [trade('buy', 1, 29)]))
    assert D(dashboard(vault)['holdings'][0]['cost']) == 100


def test_historical_manual_baselines_follow_audit_time_not_uuid_order(vault):
    save_snapshot(vault,stock_snapshot(8,2))
    row=dashboard(vault)['holdings'][0]
    old={'snapshot_id':row['snapshot_id'],'cost':'60'}
    new={'snapshot_id':row['snapshot_id'],'cost':'90'}
    vault.put('override_history','z-old',{'holding':row['id'],'previous':None,'next':old,'at':'2026-09-08T01:00:00Z'})
    vault.put('override_history','a-new',{'holding':row['id'],'previous':old,'next':new,'at':'2026-09-08T02:00:00Z'})
    save_snapshot(vault,stock_snapshot(9,3,[trade('buy',1,29)]))
    assert D(dashboard(vault)['holdings'][0]['cost'])==120


def test_carry_requires_confirmation_equal_shares_and_current_version(vault):
    save_snapshot(vault, stock_snapshot(8, 2, source='licaitong', cost='70'))
    save_snapshot(vault, stock_snapshot(9, 2, source='licaitong'))
    rows = dashboard(vault)['holdings']
    c = carry_candidates(vault, rows)[0]
    assert rows[0]['cost'] is None
    body = CarryBody(**c, confirmed_no_activity=True)
    confirm_carry(vault, body)
    assert dashboard(vault)['holdings'][0]['cost_source'] == 'confirmed_carry'
    save_snapshot(vault, stock_snapshot(10, 3, source='licaitong'))
    assert not carry_candidates(vault, dashboard(vault)['holdings'])
    with pytest.raises(CostConflict):
        confirm_carry(vault, body)


def flow(kind, qty, amount='0', fee='0', fee_asset='', time=1, asset='AAA', ident=None):
    return Flow(id=ident or f'{time}:{asset}:{kind}', time=time, asset=asset, kind=kind, quantity=str(qty), amount=str(amount), fee=str(fee), fee_asset=fee_asset)


def test_binance_base_fee_quote_fee_partial_sale_rewards_and_dedupe():
    buy = flow('buy', 10, 100, 1, 'AAA')
    events = dedupe([buy,buy,flow('buy',1,20,1,'USDT',time=2),flow('sell',2,50,time=3),flow('reward',1,time=4)])
    r = reconstruct('AAA', D(9), events)
    assert r['candidate_cost'] == '96.8'  # (100+21) * 8/10, plus one free reward
    assert r['fees'] == {'AAA':'1','USDT':'1'}
    assert r['rewards'] == '1'


@pytest.mark.parametrize('events,closing', [
    ([flow('buy',1,100,1,'BNB')], 1),
    ([flow('sell',1,100)], 1),
    ([flow('deposit',1)], 1),
    ([flow('withdraw',1)], 1),
    ([flow('buy',1,100)], D('1.00000001')),
    ([flow('buy',2,100),flow('sell',1,60)], 1),
    ([flow('buy',1,100,1,'AAA',asset='BBB')], 1),
])
def test_binance_incomplete_or_ambiguous_history_cannot_apply(events,closing):
    assert reconstruct('AAA', D(closing), events)['candidate_cost'] is None


def test_binance_incremental_basis_and_third_asset_fee():
    events = [flow('buy',100,1000,time=1),flow('buy',1,29,1,'USDT',time=3)]
    r = reconstruct('AAA',D(3),events,dict(quantity='2',cost='70',through=2))
    assert r['candidate_cost']=='100' and r['continued']
    assert reconstruct('USDT',D(1),events)['candidate_cost'] is None


def test_earn_counter_supplies_unposted_rewards_without_double_counting():
    basis=dict(quantity='2',cost='80',through=2,flexible_rewards={'AAA001':'0.1'})
    events=[flow('reward','.01',time=3,ident='reward:flexible:old'),flow('reward','.02',time=4,ident='reward:locked:other'),flow('buy','1','39','1','USDT',time=5)]
    enriched,used=with_reward_checkpoint('AAA',events,basis,{'AAA001':'0.15'},6)
    assert used
    r=reconstruct('AAA',D('3.07'),enriched,basis)
    assert r['candidate_cost']=='120' and r['rewards']=='0.07'
    # Without counter evidence, the exact mismatch is retained instead of rounded away.
    assert reconstruct('AAA',D('3.07'),events,basis)['candidate_cost'] is None


def test_initial_earn_counter_is_only_a_zero_opening_candidate():
    events=[flow('buy','2','80'),flow('reward','.01',time=2,ident='reward:flexible:posted')]
    enriched,used=with_reward_checkpoint('AAA',events,None,{'AAA001':'.012'},3)
    assert used
    row=reconstruct('AAA',D('2.012'),enriched)
    assert row['candidate_cost']=='80' and not row['continued']
    # External principal and redemptions cannot be explained away by cumulative rewards.
    _,used=with_reward_checkpoint('AAA',events+[flow('deposit','1',time=2)],None,{'AAA001':'.012'},3)
    assert not used


@pytest.mark.parametrize('meters,extra',[({'AAA001':'0.01'},[]),({'AAA002':'0.2'},[]),({'AAA001':'0.2'},[flow('sell','1',time=4)])])
def test_reward_counter_resets_changed_products_and_sales_cannot_bypass_history(meters,extra):
    basis=dict(quantity='2',cost='80',through=2,flexible_rewards={'AAA001':'0.1'})
    _,used=with_reward_checkpoint('AAA',extra,basis,meters,6)
    assert not used


def test_conflicting_duplicate_flow_rejected():
    with pytest.raises(SyncError):
        dedupe([flow('buy',1,10),flow('buy',2,20)])


def test_pagination_fails_on_repeat_page_or_inconsistent_total():
    class Client:
        def request(self, path, params):
            return {'rows':[{'amount':'1'}]*100, 'total':300}
    with pytest.raises(SyncError):
        paged(Client(), '/test', {})


def test_convert_pagination_subdivides_without_overlapping_windows():
    queries=[]
    class Client:
        def request(self,path,p):
            queries.append((p['startTime'],p['endTime']))
            return {'list':[] if p['endTime']-p['startTime']>1 else [p['startTime']], 'moreData':p['endTime']-p['startTime']>1}
    assert convert_rows(Client(),0,3)==[0,2]
    assert queries==[(0,3),(0,1),(2,3)]


def pool(vault):
    ids=[]
    for source, qty in zip(SOURCES, ('1','2','1')):
        snap=Snapshot(source=source,account='Synthetic',as_of='2026-09-08T00:00:00Z',method='api',holdings=[dict(symbol='AAA',name='Synthetic',category='crypto',currency='USD',quantity=qty,price='30')],summary={'connection_ref':'a'*64,'usdt_usd':'0.9'})
        ids.append(save_snapshot(vault,snap)['id'])
    report=dict(id='report',connection='a'*64,through=100,start=0,at='2026-09-08T00:00:00Z',snapshot_ids=ids,pairs=['AAAUSDT'],flows=[],rows=[dict(asset='AAA',quantity='4',reconstructed_quantity='4',candidate_cost='80',continued=False,currency='USDT',trades=1,rewards='0',fees={},reason='Synthetic')])
    vault.put('cost_report','binance',report)
    return report


def test_retained_binance_basis_pool_allocation_fx_and_invalidation(vault):
    report=pool(vault)
    assert all(h['cost'] is None for h in dashboard(vault)['holdings'])
    # Seed a previously confirmed historical basis, rather than executing the
    # retired native confirmation path to manufacture today's history.
    store_basis(vault,report,'AAA','80','confirmed_history')
    state=dashboard(vault)
    assert sum(D(h['cost']) for h in state['holdings'])==80
    assert all(h['cost_currency']=='USDT' for h in state['holdings'])
    assert D(state['pnl']['unrealized'])==48  # 120 USD less 80 USDT * 0.9
    snap=latest_snapshots(vault)[0]
    snap['as_of']='2026-09-09T00:00:00Z'
    save_snapshot(vault,Snapshot.model_validate(snap))
    assert all(h['cost'] is None for h in dashboard(vault)['holdings'])
    with pytest.raises(CostConflict):
        confirm_binance(vault,BinanceConfirm(report_id=report['id'],asset='AAA',mode='manual',cost='20',confirmed=True))


def test_cost_evidence_and_basis_survive_encrypted_backup(vault,tmp_path):
    save_snapshot(vault,parse_text(text_with_activity(),'test'))
    report=pool(vault)
    store_basis(vault,report,'AAA','80','manual_pool')
    data=export_backup(vault,'synthetic-long-password')
    target=Vault(tmp_path/'restore',test_key=b'r'*32)
    restore_backup(target,data,'synthetic-long-password')
    rows=dashboard(target)['holdings']
    assert next(h for h in rows if h['symbol']=='BBB')['cost']=='50.80'
    assert sum(D(h['cost']) for h in rows if h['cost_source']=='binance_ledger')==80
    assert target.get('cost_report_history','report')['rows'][0]['candidate_cost']=='80'


@pytest.mark.parametrize('installed',[None,True,False])
def test_retired_cost_entry_stays_read_only_with_or_without_installed_package(vault,installed):
    from backend.cost_review import status
    report=pool(vault);store_basis(vault,report,'AAA','80','manual_pool')
    original={kind:deepcopy(vault.all(kind)) for kind in ('cost_report','cost_report_history','cost_binance_basis','cost_basis_history','snapshot')}
    if installed is not None:
        from backend.connector_v3.packages.binance import generate
        vault.put('connector_package','org.folio.binance',{'id':'org.folio.binance',
            'manifest':generate.build().model_dump(mode='json'),'installed':installed,'enabled':False})
    result=status(vault)
    assert result['binance_available'] is False and result['binance']['stale']
    assert result['binance']['rows'][0]['applied_cost']=='80'
    with TestClient(create_app(vault,run_scheduler=False)) as client:
        token=client.get('/api/bootstrap').json()['token']
        assert client.get('/api/costs').json()['binance_available'] is False
        response=client.post('/api/costs/binance/confirm',headers={'X-Folio-Token':token},
            json=dict(report_id=report['id'],asset='AAA',mode='manual',cost='90',confirmed=True))
        assert response.status_code==410
    with pytest.raises(CostConflict):confirm_binance(vault,BinanceConfirm(report_id=report['id'],asset='AAA',mode='manual',cost='90',confirmed=True))
    assert {kind:vault.all(kind) for kind in original}==original
    assert sum(D(h['cost']) for h in dashboard(vault)['holdings'])==80


def test_cost_api_csrf_confirmation_and_keep_automatic_basis(vault):
    save_snapshot(vault,parse_text(text_with_activity(),'test'))
    with TestClient(create_app(vault,run_scheduler=False)) as c:
        token=c.get('/api/bootstrap').json()['token'];headers={'X-Folio-Token':token}
        assert c.post('/api/costs/binance/confirm',json={}).status_code==403
        row=next(h for h in c.get('/api/dashboard').json()['holdings'] if h['symbol']=='BBB')
        body=dict(snapshot_id=row['snapshot_id'],category='stock',risk='medium',cost_action='keep')
        assert c.post('/api/holdings/'+row['id'],headers=headers,json=body).status_code==200
        new=next(h for h in c.get('/api/dashboard').json()['holdings'] if h['symbol']=='BBB')
        assert new['cost_source']=='statement_trades' and new['cost']=='50.80'
        assert c.get('/api/costs').json()['statement_known']==1
        before=deepcopy(vault.all('cost_binance_basis'))
        assert c.post('/api/costs/binance/confirm',headers=headers,json=dict(report_id='test',asset='AAA',mode='history',confirmed=False)).status_code==410
        assert vault.all('cost_binance_basis')==before


def test_new_api_allowlist_remains_read_only():
    client=Binance('synthetic','synthetic')
    try:
        for path in ['/api/v3/myTrades','/sapi/v1/capital/withdraw/history','/sapi/v1/convert/tradeFlow']:
            with pytest.raises(SyncError):client.request(path)
        for path in ['/api/v3/order','/sapi/v1/asset/transfer','/sapi/v1/capital/withdraw/apply']:
            with pytest.raises(SyncError):
                client.request(path,method='POST')
    finally:
        client.close()
