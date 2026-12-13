"""Public market enrichment and account quotes remain separate; no live I/O."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from backend.identities import stable
from backend.market import MarketEngine, MarketSettings, Providers, quote, refresh_instrument
from backend.market_approvals import ApprovalBody, approve, pending
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault


@pytest.fixture
def local(tmp_path):
    vault = Vault(tmp_path, test_key=b'P' * 32)
    vault.put('secret', 'binance', {'api_key': 'synthetic-legacy-key', 'api_secret': 'synthetic-legacy-secret'})
    yield vault
    vault.db.close()


def recent():
    return datetime.now(timezone.utc) - timedelta(minutes=1)


def test_public_stock_provider_does_not_read_legacy_or_connection_credentials(local, monkeypatch):
    calls = []
    before = local.all('secret')
    original = local.get

    def get(kind, *args):
        if kind == 'secret':
            pytest.fail('Public market enrichment must not read account credentials')
        return original(kind, *args)

    monkeypatch.setattr(local, 'get', get)
    payload = {'chart': {'result': [{'meta': {'symbol': 'MSFT', 'currency': 'USD',
        'regularMarketPrice': '101.25', 'regularMarketTime': recent().timestamp(), 'exchangeTimezoneName': 'UTC'},
        'timestamp': [], 'indicators': {'quote': [{'close': []}]}}]}}

    def response(request):
        calls.append(request)
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(response))
    provider = Providers(local, MarketSettings(), client)
    try:
        result = provider.equity('MSFT')
        assert result['price'] == '101.25' and result['source'].startswith('Yahoo Finance')
        request, = calls
        assert request.url.host == 'query1.finance.yahoo.com'
        assert request.url.path == '/v8/finance/chart/MSFT'
        assert not request.headers.get('X-MBX-APIKEY') and not request.headers.get('Authorization')
        assert set(request.url.params) == {'range', 'interval', 'events'}
        assert local.all('secret') == before and not local.all('snapshot')
    finally:
        provider.close()


def test_disabled_public_stock_provider_keeps_last_quote_without_using_old_key(local):
    previous = quote('99', 'USD', recent().isoformat(), 'Synthetic previous source', 'quote')
    local.put('market_data', 'us:MSFT', {'quote': previous})
    calls = []

    def response(request):
        calls.append(request)
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(response))
    provider = Providers(local, MarketSettings(allow_yahoo=False), client)
    try:
        assert refresh_instrument(local, provider, {'id': 'us:MSFT', 'market': 'us_stock', 'symbol': 'MSFT'}) is False
        record = local.get('market_data', 'us:MSFT')
        assert record['quote'] == previous and record['error']
        assert calls == []
    finally:
        provider.close()


def test_current_source_prices_stay_until_public_quote_approval_without_changing_positions(local, monkeypatch):
    saved = save_snapshot(local, Snapshot(source='custom.dev.example.positions', platform_id='dev.example.positions',
        account='Synthetic source', as_of=recent().isoformat(), adapter={'protocol': 3}, method='connector',
        holdings=[Holding(symbol='MSFT', name='Synthetic', market='us_stock', category='stock', currency='USD',
            quantity='2', price='100', value='200', cost='150', quote_approved=False)]))
    history = local.all('snapshot')
    calls = []

    class PublicProviders:
        def __init__(self, vault, settings):
            self.settings = settings

        def fx_history(self):
            return {}

        def equity(self, symbol):
            calls.append(symbol)
            return quote('125', 'USD', recent().isoformat(), 'Synthetic public quote', 'quote')

        def yahoo(self, symbol):
            return {'closed_history': [], 'history_basis': 'Synthetic history'}

        def close(self):
            pass

    monkeypatch.setattr('backend.market.Providers', PublicProviders)
    engine = MarketEngine(local)
    engine.run()
    assert calls == [] and dashboard(local)['gross'] == '200'
    assert not local.all('market_data')
    snapshot = local.get('snapshot', saved['id'])
    local.put('quote_approval', stable('quote', snapshot['account_id'], 'us_stock', 'MSFT'),
        {'account_id': snapshot['account_id'], 'market': 'us_stock', 'symbol': 'MSFT'})
    engine.run()
    row, = dashboard(local)['holdings']
    assert calls == ['MSFT'] and Decimal(row['value']) == 250
    assert row['quantity'] == '2' and Decimal(row['cost']) == 150
    assert Decimal(row['original_value']) == 200
    assert local.all('snapshot') == history
    assert local.get('market_data', 'us:MSFT')['quote']['source'] == 'Synthetic public quote'


@pytest.mark.parametrize('legacy', [False, True], ids=['connector', 'legacy'])
def test_source_values_support_offline_risk_and_opt_in_history_without_reimport(local, monkeypatch, legacy):
    funds = [
        Holding(symbol=symbol, name='Synthetic fund', market='cn_fund', category=category,
                currency='CNY', quantity=None, value='120', quote_approved=False)
        for symbol, category in [('011319', 'other'), ('990001', 'other'), ('990002', 'money_fund')]
    ]
    equity = Holding(symbol='SYNTH', name='Synthetic share', market='us_stock', category='stock',
                     currency='USD', quantity='2', value='80', cost='70', quote_approved=False)
    for platform, positions, kind, partition, method in (
            ('licaitong', funds, 'value', 'web_holdings', 'web'),
            ('usmart', [equity], 'quantity_value', 'desktop_us_equities', 'desktop')):
        source = platform if legacy else 'custom.org.folio.' + platform
        snap = Snapshot(source=source, account='Synthetic account', as_of=recent(), holdings=positions,
                        partition_id=partition, connection_id='usmart_desktop' if method == 'desktop' else 'licaitong_web',
                        method=method if legacy else 'connector', adapter=None if legacy else {'protocol': 3},
                        summary={} if legacy else {'kind': kind, 'valuation': 'source', 'provider': 'Synthetic'})
        save_snapshot(local, snap)
    snapshots = local.all('snapshot')
    rows = {h['symbol']: h for h in dashboard(local)['holdings']}
    assert {symbol: h['risk'] for symbol, h in rows.items()} == {
        '011319': 'medium', '990001': 'unclassified', '990002': 'low', 'SYNTH': 'medium'}
    assert rows['SYNTH']['risk_provisional'] and rows['SYNTH']['volatility'] is None
    assert rows['011319']['quantity'] is None and rows['011319']['market'] == 'none'
    assert rows['990001']['category'] == 'other'
    local.put('override', rows['SYNTH']['id'], {'risk_mode': 'manual', 'risk': 'unclassified'})

    history = [{'date': (recent().date() - timedelta(days=i)).isoformat(), 'value': str(100 + 5 * (i % 2))}
               for i in range(70)]
    calls = []

    class Public:
        def __init__(self, vault, settings):
            self.settings = settings
        def fx_history(self):
            return {}
        def equity(self, symbol):
            calls.append(symbol)
            return quote('900', 'USD', recent().isoformat(), 'Synthetic', 'quote')
        def yahoo(self, symbol):
            return {'closed_history': history, 'history_basis': 'Synthetic closes'}
        def fund(self, symbol):
            calls.append(symbol)
            return {'quote': quote('900', 'CNY', recent().isoformat(), 'Synthetic', 'nav'),
                    'history': history, 'history_basis': 'Synthetic NAV'}
        def close(self):
            pass

    monkeypatch.setattr('backend.market.Providers', Public)
    engine = MarketEngine(local)
    engine.run()
    assert not calls and not local.all('market_data')
    review = pending(local)
    by_symbol = {v['symbol']: v['id'] for v in review['items']}
    assert set(by_symbol) == {'011319', '990001', 'SYNTH'}
    approve(local, ApprovalBody(revision=review['revision'], selected=[by_symbol['011319'], by_symbol['SYNTH']]))
    engine.run()
    assert sorted(calls) == ['011319', 'SYNTH']
    assert [v['symbol'] for v in pending(local)['items']] == ['990001']
    rows = {h['symbol']: h for h in dashboard(local)['holdings']}
    assert rows['011319']['risk'] == 'high' and not rows['011319']['risk_provisional'] and rows['011319']['volatility']['observations'] == 69
    assert rows['011319']['value'] == '120' and rows['011319']['quantity'] is None
    assert rows['SYNTH']['risk'] == 'unclassified' and rows['SYNTH']['risk_reason'] == '手动分类'
    assert rows['SYNTH']['value'] == '80' and rows['SYNTH']['cost'] == '70'
    assert rows['990001']['risk'] == 'unclassified' and not local.get('market_data', 'cnfund:990001')
    local.put('override', rows['SYNTH']['id'], {'risk_mode': 'auto', 'risk': 'unclassified'})
    assert next(h for h in dashboard(local)['holdings'] if h['symbol'] == 'SYNTH')['risk'] == 'high'
    assert local.all('snapshot') == snapshots
