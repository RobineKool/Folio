import json
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.vault import Vault
from backend.models import Holding, Snapshot
from backend.portfolio import save_snapshot, dashboard
from backend.instruments import identify, default_risk
from backend.market import (MarketError, MarketSettings, Providers, MarketEngine,
                            quote, parse_fund, parse_yahoo, proxy_quote, refresh_instrument)
from backend.risk import measure_risk
from backend.cash import CashBody, CashConflict, save_cash
from backend.backup import export_backup, restore_backup
from backend.app import create_app
from backend.connectors import Binance

UTC = timezone.utc


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'v' * 32)


def instant(days=0):
    return (datetime.now(UTC) - timedelta(days=days, minutes=1)).isoformat()


def position(vault, source='usmart', symbol='MSFT', currency='USD', category='stock', value=None, cost='80', at=None):
    snap = Snapshot(source=source, account='Synthetic', as_of=at or instant(4),
                    holdings=[Holding(symbol=symbol, name='Synthetic', currency=currency,
                                      category=category, quantity=2, value=value, cost=cost)])
    save_snapshot(vault, snap)
    return snap


def store_quote(vault, key='us:MSFT', price='60', currency='USD', kind='quote', **extras):
    record = {'quote': quote(price, currency, instant(), 'test-source', kind, **extras)}
    vault.put('market_data', key, record)
    return record


def test_live_quote_does_not_mutate_snapshot_or_lose_manual_cost(vault):
    position(vault, value='100')
    original = vault.all('snapshot')
    row = dashboard(vault)['holdings'][0]
    vault.put('override', row['id'], {'snapshot_id': row['snapshot_id'], 'cost': '90', 'risk': 'low'})
    store_quote(vault)
    view = dashboard(vault)
    assert Decimal(view['net']) == 120
    assert Decimal(view['pnl']['unrealized']) == 30
    assert view['holdings'][0]['risk'] == 'low'
    assert view['holdings'][0]['original_value'] == '100'
    assert vault.all('snapshot') == original


def test_missing_cost_stays_missing_and_fallback_keeps_original_value(vault):
    position(vault, value='100', cost=None)
    assert dashboard(vault)['holdings'][0]['valuation_kind'] == 'statement'
    store_quote(vault)
    view = dashboard(vault)
    assert view['pnl']['unrealized'] is None
    assert view['holdings'][0]['cost'] is None


def test_zero_market_value_with_known_cost_still_reports_loss(vault):
    position(vault, value='0', cost='80')
    assert Decimal(dashboard(vault)['pnl']['unrealized']) == -80


def test_cross_currency_quote_preserves_original_cost_currency(vault):
    position(vault, source='licaitong', symbol='018064', currency='CNY', category='equity_fund', value='100', cost='80')
    vault.put('settings', 'fx', {'rates': {'USD': '1', 'CNY': '7'}, 'as_of': '2026-01-01'})
    store_quote(vault, 'cnfund:018064', '10', currency='USD')
    view = dashboard(vault, 'CNY')
    row = view['holdings'][0]
    assert row['currency'] == 'CNY' and row['exposure'] == 'USD'
    assert Decimal(row['value']) == 140
    assert Decimal(row['unrealized']) == 60
    assert Decimal(row['threshold_values']['USD']) == 20


def test_estimate_toggle_and_anchor_mismatch(vault):
    position(vault, source='licaitong', symbol='018064', currency='CNY', category='equity_fund', value='2', cost=None)
    anchor = (datetime.now(UTC) - timedelta(days=2)).date().isoformat()
    record = {'quote': quote('1', 'CNY', instant(2), 'official', 'nav', nav_date=anchor),
              'estimate': quote('1.2', 'CNY', instant(), 'proxy', 'estimate', anchor_date=anchor)}
    vault.put('market_data', 'cnfund:018064', record)
    assert Decimal(dashboard(vault, 'CNY', True)['net']) == Decimal('2.4')
    assert dashboard(vault, 'CNY', True)['valuation']['estimated_count'] == 1
    assert Decimal(dashboard(vault, 'CNY', False)['net']) == 2
    record['estimate']['anchor_date'] = '2000-01-01'
    vault.put('market_data', 'cnfund:018064', record)
    assert Decimal(dashboard(vault, 'CNY', True)['net']) == 2


def test_cash_independent_accounts_zero_balance_and_conflict(vault):
    a = CashBody(name='Cash A', currency='CNY', balance='200', as_of=instant())
    b = CashBody(name='Cash B', currency='CNY', balance='300', as_of=instant())
    save_cash(vault, a)
    save_cash(vault, b)
    assert Decimal(dashboard(vault, 'CNY')['gross']) == 500
    account = next(a for a in vault.all('cash_account') if a['name'] == 'Cash A')
    save_cash(vault, CashBody(**{**account, 'balance': '0', 'as_of': instant()}), account['id'])
    assert Decimal(dashboard(vault, 'CNY')['gross']) == 300
    assert len(vault.all('snapshot')) == 3
    with pytest.raises(CashConflict):
        save_cash(vault, CashBody(**account), account['id'])


def test_cash_rejects_invalid_and_backdated_update(vault):
    for field in ({'balance': '-1'}, {'balance': 'NaN'}, {'as_of': '2026-01-01T00:00:00'}, {'name': '  '}):
        with pytest.raises(ValueError):
            CashBody(**{'name': 'Cash', 'balance': '1', 'currency': 'USD', 'as_of': instant(), **field})
    save_cash(vault, CashBody(name='Cash', currency='USD', balance='10', as_of=instant()))
    account = vault.all('cash_account')[0]
    for fields in ({'as_of': instant(5)}, {'currency': 'CNY'}):
        with pytest.raises(CashConflict):
            save_cash(vault, CashBody(**{**account, **fields}), account['id'])


def test_cash_backup_and_market_schedule_restore(vault, tmp_path):
    save_cash(vault, CashBody(name='Cash', currency='USD', balance='10', as_of=instant()))
    vault.put('settings', 'market', MarketSettings().model_dump(mode='json'))
    vault.put('price_history', 'secret-history-test', {'anything': 1})
    target = Vault(tmp_path / 'restored', test_key=b'z' * 32)
    restore_backup(target, export_backup(vault, 'password-long-enough'), 'password-long-enough')
    assert Decimal(dashboard(target)['gross']) == 10
    assert len(target.all('cash_account')) == 1
    assert target.get('settings', 'market')['schedule']['mode'] == 'off'
    assert not target.all('price_history')


def test_restoring_newer_cash_history_reconciles_editable_balance(vault, tmp_path):
    save_cash(vault, CashBody(name='Cash', currency='USD', balance='10', as_of=instant(2)))
    old = export_backup(vault, 'password-long-enough')
    account = vault.all('cash_account')[0]
    save_cash(vault, CashBody(**{**account, 'balance': '20', 'as_of': instant(1)}), account['id'])
    newer = export_backup(vault, 'password-long-enough')
    target = Vault(tmp_path / 'cash-restored', test_key=b'z' * 32)
    restore_backup(target, old, 'password-long-enough')
    restore_backup(target, newer, 'password-long-enough')
    restored = target.all('cash_account')[0]
    assert Decimal(dashboard(target)['gross']) == 20
    assert Decimal(restored['balance']) == 20
    assert restored['version'] == vault.all('cash_account')[0]['version']
    restore_backup(target, old, 'password-long-enough')
    assert Decimal(target.all('cash_account')[0]['balance']) == 20


def test_equity_wallet_and_baseline_do_not_double_count(vault):
    position(vault, source='binance_stocks', value='100', at=instant(5))
    position(vault, source='binance_funding', symbol='EQ_MSFT', category='crypto', value=None, at=instant(1))
    store_quote(vault)
    view = dashboard(vault)
    assert Decimal(view['gross']) == 120
    assert view['valuation']['excluded_count'] == 1
    assert view['missing_valuations'] == 0
    row = [h for h in view['holdings'] if not h['excluded']][0]
    assert row['category'] == 'stock' and row['instrument_id'] == 'us:MSFT'


def test_unresolved_receipts_not_stripped_or_assumed_zero(vault):
    position(vault, source='binance_spot', symbol='LDBTC', category='crypto', value=None)
    store_quote(vault, 'crypto:BTC', '60000')
    view = dashboard(vault)
    assert view['holdings'][0]['value'] is None
    assert view['missing_valuations'] == 1
    assert view['holdings'][0]['risk'] == 'unclassified'


def test_gold_fund_registry_and_manual_category_override(vault):
    position(vault, source='licaitong', symbol='000216', currency='CNY', category='equity_fund', value='100')
    row = dashboard(vault, 'CNY')['holdings'][0]
    assert row['category'] == 'commodity_fund'
    assert row['exposure'] == 'gold'
    vault.put('override', row['id'], {'category': 'other'})
    assert dashboard(vault, 'CNY')['holdings'][0]['category'] == 'other'


def test_product_risk_prevents_stablecoin_low_risk():
    h = Holding(symbol='USDT', name='Tether', currency='USD', quantity=1, category='stablecoin').model_dump(mode='json')
    meta = identify('binance_earn', h)
    assert default_risk(meta, {'level': 'low'})[0] == 'high'
    assert meta['liquidity'] == 'investment'


def test_volatility_short_history_split_adjustment_and_hysteresis():
    def history(n, amplitude):
        return [{'date': (datetime.now(UTC).date() - timedelta(days=n-i)).isoformat(),
                 'value': 100 * math.exp((amplitude if i % 2 else -amplitude))} for i in range(n)]
    assert measure_risk(history(40, .01))['level'] == 'unclassified'
    low = measure_risk(history(252, .002))
    high = measure_risk(history(252, .03))
    assert low['level'] == 'low' and high['level'] == 'high'
    assert measure_risk(history(252, .002), previous={'level': 'high'})['level'] == 'low'
    assert measure_risk([{'date': '2024-01-01', 'value': 100}, {'date': '2025-01-01', 'value': 100}])['observations'] == 0


def test_fund_parser_uses_unit_nav_and_daily_growth_not_cumulative_nav():
    t = datetime.fromisoformat(instant(2)).timestamp() * 1000
    text = 'var fS_code="018064"; var fS_name="Synthetic"; var Data_netWorthTrend=' + json.dumps([
        {'x': t - 86400000, 'y': 2, 'equityReturn': 0, 'unitMoney': ''},
        {'x': t, 'y': 1, 'equityReturn': 0, 'unitMoney': '拆分'}]) + ';var Data_ACWorthTrend=[[1,99]];'
    parsed = parse_fund(text, '018064')
    assert Decimal(parsed['quote']['price']) == 1
    assert parsed['quote']['date_only'] is True
    assert parsed['quote']['as_of'].endswith('T00:00:00+08:00')
    assert parsed['history'][0]['value'] == parsed['history'][1]['value']
    with pytest.raises(MarketError):
        parse_fund(text, '018065')
    with pytest.raises(MarketError):
        parse_fund(text.replace('var Data_netWorthTrend=', 'var Data_netWorthTrend=evil();'), '018064')


def test_proxy_return_and_fx_applied_once_and_anchor_required():
    anchor = (datetime.now(UTC) - timedelta(days=3)).date().isoformat()
    end = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    fund = {'quote': quote(1, 'CNY', instant(3), 'official', 'nav', nav_date=anchor)}
    benchmark = {'quote': quote(110, 'USD', instant(1), 'Yahoo', 'quote'),
                 'history': [{'date': anchor, 'value': '100'}, {'date': end, 'value': '110'}],
                 'prices': [{'date': anchor, 'value': '100'}, {'date': end, 'value': '110'}]}
    result = proxy_quote(fund, benchmark, {anchor: '7', end: '7.7'}, 'SPY')
    assert Decimal(result['price']) == Decimal('1.21')
    with pytest.raises(MarketError):
        proxy_quote(fund, benchmark, {end: '7.7'}, 'SPY')


def test_provider_failure_retains_official_quote_but_drops_estimate(vault):
    record = store_quote(vault)
    record['estimate'] = {'invalid': True}
    vault.put('market_data', 'us:MSFT', record)
    class Fails:
        settings = MarketSettings()
        def equity(self, _): raise RuntimeError('PRIVATE_ERROR_DO_NOT_ECHO')
    h = Holding(symbol='MSFT', name='', category='stock', currency='USD', quantity=1).model_dump(mode='json')
    assert refresh_instrument(vault, Fails(), identify('usmart', h)) is False
    result = vault.get('market_data', 'us:MSFT')
    assert result['quote'] == record['quote']
    assert 'estimate' not in result
    assert 'PRIVATE_ERROR' not in json.dumps(result)


def test_binance_equity_key_without_signature_and_no_leak_to_public(vault):
    seen = []
    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={'bidPrice': '99', 'askPrice': '101'})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = Binance('secret-key', 'secret-value', client)
    connector.request('/sapi/v1/equity/market/quote', {'symbol': 'MSFT'}, signed=False)
    connector.request('/api/v3/ticker/price', signed=False)
    assert seen[0].headers['X-MBX-APIKEY'] == 'secret-key'
    assert 'signature' not in seen[0].url.params
    assert 'X-MBX-APIKEY' not in seen[1].headers


def test_market_api_validation_cash_and_auth(vault):
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        assert client.post('/api/cash', json={}).status_code == 401
        headers = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        config = MarketSettings().model_dump(mode='json')
        config['schedule'].update(mode='daily', times=['09:00', '22:30'])
        assert client.post('/api/market/settings', json=config, headers=headers).status_code == 200
        assert client.get('/api/market').json()['next_run'] is not None
        config['low_volatility'] = 30
        assert client.post('/api/market/settings', json=config, headers=headers).status_code == 422
        payload = {'name': 'Synthetic cash', 'currency': 'CNY', 'balance': '100', 'as_of': instant()}
        assert client.post('/api/cash', json=payload, headers=headers).status_code == 200
        assert len(client.get('/api/cash').json()['accounts']) == 1
        assert Decimal(client.get('/api/dashboard?base=CNY').json()['gross']) == 100


def test_market_restart_catches_up_once(vault, monkeypatch):
    engine = MarketEngine(vault)
    vault.put('job', 'market', {'next_run': instant(1)})
    calls = []
    def trigger():
        calls.append(True)
        engine.running = True
    monkeypatch.setattr(engine, 'trigger', trigger)
    engine.tick()
    engine.tick()
    assert calls == [True]


def test_future_fx_does_not_replace_valid_rates(vault):
    valid = {'rates': {'USD': '1', 'CNY': '7'}, 'as_of': '2026-01-01'}
    vault.put('settings', 'fx', valid)
    future = (datetime.now(UTC).date() + timedelta(days=5)).isoformat()
    xml = f'<root><Cube time="{future}"><Cube currency="USD" rate="1"/><Cube currency="CNY" rate="7"/></Cube></root>'
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=xml)))
    provider = Providers(vault, MarketSettings(), client)
    try:
        with pytest.raises(MarketError):
            provider.fx_history()
        assert vault.get('settings', 'fx') == valid
    finally:
        provider.close()
