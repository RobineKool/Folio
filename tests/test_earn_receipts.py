"""LD receipts must never duplicate their confirmed flexible Earn position."""
import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.connectors import Binance, SyncError
from backend.legacy_portfolio import BINANCE_EARN_RECEIPTS
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault
from tests.fixtures.legacy_archives import historical_parser_package


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'r' * 32)


def pair(vault, *, asset='BTC', spot_changes=None, earn_changes=None, priced=False):
    at = datetime.now(timezone.utc) - timedelta(minutes=2)
    spot = dict(source='binance_spot', account='Test account', as_of=at, method='api',
                summary={'connection_ref': 'same-connection'},
                holdings=[Holding(symbol='LD' + asset, name='Receipt', currency='USD',
                                  quantity='2', value='999' if priced else None, cost='1' if priced else None)])
    earn = dict(source='binance_earn', account='Test account', as_of=at, method='api',
                summary={'connection_ref': 'same-connection', 'flexible_amounts': {asset: '2.125'}},
                holdings=[Holding(symbol=asset, name=asset, currency='USD', category='crypto',
                                  quantity='2.5', value='250', cost='200')])
    spot.update(spot_changes or {})
    earn.update(earn_changes or {})
    save_snapshot(vault, Snapshot(**spot))
    save_snapshot(vault, Snapshot(**earn))
    return spot, earn


def receipt(state):
    return next(h for h in state['holdings'] if h['symbol'].startswith('LD'))


@pytest.mark.parametrize('asset', BINANCE_EARN_RECEIPTS.values())
def test_matched_receipts_keep_raw_units_and_are_excluded_from_all_totals(vault, asset):
    pair(vault, asset=asset, priced=True)
    original = vault.all('snapshot')
    state = dashboard(vault)
    row = receipt(state)
    assert row['excluded'] and row['hidden_by_default']
    assert row['exclusion_reason'] == 'earn_receipt'
    assert row['quantity'] == '2'
    assert row['receipt_match']['flexible_quantity'] == '2.125'
    assert row['receipt_match']['total_quantity'] == '2.5'
    assert all(row[k] is None for k in ('base_value', 'base_cost', 'unrealized', 'unrealized_percent', 'weight'))
    assert Decimal(state['net']) == 250
    assert Decimal(state['pnl']['unrealized']) == 50
    assert Decimal(state['pnl']['coverage']) == 100
    assert state['missing_valuations'] == 0
    assert state['valuation']['excluded_count'] == 1
    assert vault.all('snapshot') == original


@pytest.mark.parametrize('spot_changes,earn_changes', [
    ({'account': 'Other account'}, {}),
    ({'summary': {'connection_ref': 'other-key'}}, {}),
    ({'summary': {}}, {}),
    ({'summary': {'connection_ref': []}}, {}),
    ({'source': 'binance_funding'}, {}),
    ({'method': 'manual'}, {}),
    ({}, {'method': 'manual'}),
    ({}, {'as_of': datetime.now(timezone.utc) - timedelta(days=2)}),
    ({}, {'summary': {}}),
    ({}, {'summary': {'connection_ref': []}}),
    ({}, {'summary': {'connection_ref': 'same-connection', 'flexible_amounts': {}}}),
    ({}, {'summary': {'connection_ref': 'same-connection', 'flexible_amounts': None}}),
    ({}, {'summary': {'connection_ref': 'same-connection', 'flexible_amounts': {'BTC': '0'}}}),
    ({}, {'summary': {'connection_ref': 'same-connection', 'flexible_amounts': {'BTC': 'NaN'}}}),
    ({}, {'summary': {'connection_ref': 'same-connection', 'flexible_amounts': {'BTC': 'invalid'}}}),
    ({}, {'summary': {'connection_ref': 'same-connection', 'flexible_amounts': {'BTC': '3'}}}),
    ({}, {'holdings': []}),
])
def test_unconfirmed_records_stay_visible_and_pending(vault, spot_changes, earn_changes):
    pair(vault, spot_changes=spot_changes, earn_changes=earn_changes)
    state = dashboard(vault)
    row = receipt(state)
    assert not row['excluded'] and not row['hidden_by_default']
    assert row['receipt_match'] is None
    assert state['missing_valuations'] == 1


def test_ld_prefix_alone_is_not_enough(vault):
    pair(vault, asset='UNVERIFIED')
    assert not receipt(dashboard(vault))['hidden_by_default']


def test_missing_underlying_price_is_counted_once(vault):
    pair(vault, earn_changes={'holdings': [Holding(symbol='BTC', name='BTC', currency='USD', quantity='2.5')]})
    state = dashboard(vault)
    assert receipt(state)['excluded']
    assert state['missing_valuations'] == 1
    assert Decimal(state['net']) == 0


def test_latest_empty_earn_snapshot_restores_receipt_for_reconciliation(vault):
    _, earn = pair(vault)
    assert receipt(dashboard(vault))['hidden_by_default']
    earn.update(as_of=datetime.now(timezone.utc), holdings=[],
                summary={'connection_ref': 'same-connection', 'flexible_amounts': {}})
    save_snapshot(vault, Snapshot(**earn))
    state = dashboard(vault)
    assert not receipt(state)['hidden_by_default']
    assert state['missing_valuations'] == 1
    assert len(vault.all('snapshot')) == 3


def test_matched_receipt_is_readonly_even_from_old_editor(vault):
    pair(vault)
    row = receipt(dashboard(vault))
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        token = client.get('/api/bootstrap').json()['token']
        response = client.post('/api/holdings/' + row['id'], headers={'X-Folio-Token': token},
                               json={'snapshot_id': row['snapshot_id'], 'category': 'other', 'risk': 'unclassified', 'cost': '100'})
    assert response.status_code == 409
    assert vault.all('override') == []


def test_connector_preserves_flexible_partition_and_connection_identity(monkeypatch):
    package = historical_parser_package('org.folio.binance')
    client = Binance.__new__(Binance)
    client.key = 'synthetic-api-key'
    monkeypatch.setattr(client, 'check_permissions', lambda: None)
    monkeypatch.setattr(client, 'prices', lambda: ({'BTCUSDT': Decimal('100')}, Decimal('1')))
    monkeypatch.setattr(client, 'pages', lambda path: [
        {'asset': 'BTC', 'totalAmount': '2'}, {'asset': 'BTC', 'totalAmount': '0.125'}
    ] if '/flexible/' in path else [{'asset': 'BTC', 'amount': '0.375'}])
    snap = client.crypto('binance_earn', package)
    assert snap.holdings[0].quantity == Decimal('2.500')
    assert snap.summary['flexible_amounts'] == {'BTC': '2.125'}
    assert snap.summary['connection_ref'] == hashlib.sha256(client.key.encode()).hexdigest()
    assert client.key not in snap.model_dump_json()
    monkeypatch.setattr(client, 'request', lambda path: {'balances': [{'asset': 'LDBTC', 'free': '2', 'locked': '0'}]})
    assert client.crypto('binance_spot', package).summary['connection_ref'] == snap.summary['connection_ref']

    def incomplete(path):
        if '/locked/' in path:
            raise SyncError('Synthetic failed partition')
        return [{'asset': 'BTC', 'totalAmount': '2.125'}]

    monkeypatch.setattr(client, 'pages', incomplete)
    with pytest.raises(SyncError):
        client.crypto('binance_earn', package)
