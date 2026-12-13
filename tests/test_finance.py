import hashlib
from datetime import datetime, timezone
from decimal import Decimal
import pytest
from backend.models import Holding, Snapshot, Schedule
from backend.portfolio import save_snapshot, dashboard, latest_snapshots, holding_id
from backend.vault import Vault
from backend.usmart import parse_text, StatementError
from backend.connectors import reconstruct_stocks, SyncError
from backend.scheduler import next_run


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'x' * 32)


def sample(**kwargs):
    values = dict(source='manual', account='test', as_of='2026-09-01T08:00:00+08:00', holdings=[Holding(symbol='TEST', name='Synthetic', category='stock', risk='high', currency='USD', quantity='2', price='50')])
    values.update(kwargs)
    return Snapshot(**values)


def statement_text():
    # Synthetic fixture: not the user's personal identity or statement contents.
    return '''市场/币种 美股/USD
账户号码 12345678 结单日期 2026-09-08
期末净资产 150.01 期末负债总额 0.00
期末股票市值 100.01 期末账户结余 50.00
期末待交收金额 -50.00
股票持仓明细
暂无数据
碎股持仓明细
AAA 测试甲 美国股票 USD 0.5000 0.5000 100.010 50.00 60.00% 30.00
2
BBB 测试乙 美国股票 USD 0.5000 0.0000 100.010 50.00 60.00% 30.00
期权做多持仓记录
暂无数据
期权做空持仓记录
暂无数据
沽空持仓明细
暂无数据
基金持仓明细
暂无数据
'''


def test_cross_page_statement_reconciliation():
    snap = parse_text(statement_text(), 'fixture')
    assert [h.symbol for h in snap.holdings] == ['AAA', 'BBB', 'ROUNDING.USD', 'CASH.USD']
    assert snap.holdings[1].settled == 0
    assert snap.holdings[1].quantity == Decimal('.5')
    assert sum(h.value for h in snap.holdings) == Decimal('150.01')
    assert all(h.cost is None for h in snap.holdings)
    assert snap.summary['pending'] == '-50.00'
    assert '12345678' not in snap.model_dump_json()


@pytest.mark.parametrize('old,new', [('100.01 期末账户','105.01 期末账户'), ('期末净资产 150.01','期末净资产 160.01'), ('基金持仓明细\n暂无数据','基金持仓明细\n某基金 USD 99.00'), ('市场/币种 美股/USD','市场/币种 港股/HKD')])
def test_statement_fails_closed(old, new):
    with pytest.raises(StatementError):
        parse_text(statement_text().replace(old, new), 'fixture')


def test_snapshot_dedup_and_old_does_not_replace(vault):
    current = sample(as_of='2026-09-09T00:00:00+00:00', source_hash='new')
    assert not save_snapshot(vault, current)['duplicate']
    assert save_snapshot(vault, current)['duplicate']
    save_snapshot(vault, sample(source_hash='old'))
    assert len(vault.all('snapshot')) == 2
    assert latest_snapshots(vault)[0]['source_hash'] == 'new'
    assert dashboard(vault)['gross'] == '100'


def test_datetime_order_is_absolute_not_lexical(vault):
    save_snapshot(vault, sample(as_of='2026-09-09T09:00:00+09:00', source_hash='older'))
    save_snapshot(vault, sample(as_of='2026-09-09T01:00:00+00:00', source_hash='newer'))
    assert latest_snapshots(vault)[0]['source_hash'] == 'newer'


def test_missing_cost_is_not_zero_and_unknown_risk_in_denominator(vault):
    snap = sample(holdings=[Holding(symbol='A', name='A', currency='USD', quantity=1, value=80, cost=60, category='stock', risk='high'), Holding(symbol='B', name='B', currency='USD', quantity=1, value=20)])
    save_snapshot(vault, snap)
    state = dashboard(vault)
    assert state['pnl']['unrealized'] == '20'
    assert state['pnl']['coverage'] == '80.0'
    assert state['holdings'][1]['unrealized'] is None
    assert state['holdings'][1]['weight'] == '20.0'


def test_debt_deducted_once_and_positive_gross_denominator(vault):
    save_snapshot(vault, sample(liabilities={'USD': '30'}))
    state = dashboard(vault)
    assert state['gross'] == '100'
    assert state['net'] == '70'
    assert state['holdings'][0]['weight'] == '100'


def test_fx_missing_is_not_zero_or_synthetic_peg(vault):
    save_snapshot(vault, sample())
    state = dashboard(vault, 'CNY')
    assert state['missing_valuations'] == 1
    assert state['holdings'][0]['base_value'] is None
    vault.put('settings', 'fx', {'rates': {'USD': '1.2', 'CNY': '8.4'}, 'as_of': '2026-09-01'})
    assert Decimal(dashboard(vault, 'CNY')['net']) == 700


def test_cost_override_expires_but_risk_persists(vault):
    save_snapshot(vault, sample())
    latest = latest_snapshots(vault)[0]
    ident = holding_id(latest, latest['holdings'][0])
    vault.put('override', ident, {'risk': 'medium', 'cost': '90', 'snapshot_id': latest['id']})
    assert dashboard(vault)['pnl']['unrealized'] == '10'
    save_snapshot(vault, sample(as_of='2026-09-02T08:00:00+08:00'))
    assert dashboard(vault)['holdings'][0]['risk'] == 'medium'
    assert dashboard(vault)['pnl']['unrealized'] is None


def test_sqlite_does_not_store_plaintext(vault):
    value = {'api_secret': 'do-not-store-this-plainly', 'balance': '90817263.18273645'}
    vault.put('secret', 'test', value)
    raw = vault.db.execute('SELECT payload FROM records').fetchone()[0]
    assert b'do-not-store-this-plainly' not in raw
    assert b'90817263' not in raw
    assert vault.get('secret', 'test') == value


def test_encryption_binds_record_identity(vault):
    vault.put('secret', 'one', {'value': 'secret'})
    raw = vault.db.execute('SELECT payload FROM records').fetchone()[0]
    with pytest.raises(Exception):
        vault._decode('secret', 'two', raw)


@pytest.mark.parametrize('field,value', [('quantity', '-1'), ('value', 'NaN'), ('cost', 'Infinity')])
def test_bad_money_rejected(field, value):
    args = {'symbol': 'A', 'name': 'A', 'currency': 'USD', 'quantity': 1, field: value}
    with pytest.raises(ValueError):
        Holding(**args)


def test_duplicate_symbols_rejected():
    h = Holding(symbol='A', name='A', currency='USD', quantity=1)
    with pytest.raises(ValueError):
        sample(holdings=[h, h])


def test_partial_fills_dedup_and_cost_unknown():
    base = [Holding(symbol='AAPL', name='Apple', category='stock', risk='high', currency='USD', quantity='1', cost='100').model_dump(mode='json')]
    fills = [dict(executionId='a', symbol='AAPL', side='BUY', qty='.2', executionAt=1001, updatedAt=1002), dict(executionId='b', symbol='AAPL', side='SELL', qty='.1', executionAt=1003, updatedAt=1004)]
    rows = reconstruct_stocks(base, fills + fills, 1000)
    assert rows[0].quantity == Decimal('1.1')
    assert rows[0].cost is None
    assert reconstruct_stocks(base, fills, 2000)[0].quantity == 1


def test_stock_negative_position_requires_reconciliation():
    with pytest.raises(SyncError):
        reconstruct_stocks([], [dict(executionId='a', symbol='A', side='SELL', qty='1', executionAt=2)], 1)


def test_schedule_daily_timezone_and_interval():
    after = datetime(2026, 9, 17, 0, 30, tzinfo=timezone.utc)
    assert next_run(Schedule(mode='daily', times=['09:00', '21:00']), after).hour == 1
    assert next_run(Schedule(mode='interval', minutes=15), after).minute == 45
    assert next_run(Schedule(mode='off'), after) is None
    after = datetime(2026, 9, 17, 13, 1, tzinfo=timezone.utc)
    assert next_run(Schedule(mode='daily', times=['09:00', '21:00']), after).day == 18
