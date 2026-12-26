from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.backup import export_backup, preview_backup, restore_backup
from backend.connector_v3.evidence import verify
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault
from tests.test_connector_v3_representations import receipt, related, snapshots

URL = '/api/realized-pnl'
TODAY = date.today().isoformat()
PASSWORD = 'synthetic-backup'


@pytest.fixture
def ledger(tmp_path):
    vault = Vault(tmp_path, test_key=b'r' * 32)
    with closing(vault.db), TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        yield vault, client


def snapshot(vault, day, quantity, account='A', category='stock', currency='USD'):
    holdings = [] if quantity is None else [Holding(symbol='DEMO', name='示例', category=category,
                                                    currency=currency, quantity=quantity, value='810')]
    save_snapshot(vault, Snapshot(source='manual', account=account, as_of=f'2025-04-{day:02d}T00:00:00Z',
                                  holdings=holdings))


def stock(vault, account='A'):
    return next(h for h in dashboard(vault)['holdings'] if h['account'] == account)


def manual(**fields):
    return dict({'id': uuid4().hex, 'day': TODAY, 'currency': 'USD', 'name': '示例', 'amount': '-12.50'}, **fields)


def target(h):
    return dict(holding_id=h['id'], snapshot_id=h['snapshot_id'])


def cost_change(vault, client, before='100', after='60', cost='1000', mode='total'):
    snapshot(vault, 1, before)
    h = stock(vault)
    path = '/api/holdings/' + h['id'] + '/cost'
    client.post(path, json=dict(snapshot_id=h['snapshot_id'], cost=cost, cost_mode=mode)).raise_for_status()
    snapshot(vault, 2, after)
    h = stock(vault)
    body = dict(snapshot_id=h['snapshot_id'], previous_cost_at=h['pnl_manual']['at'], cost='600',
                realized=dict(id=uuid4().hex, price='12.5', fee='1.50', day=TODAY, confirmed=True))
    return path, body


def pending_receipt(vault, client):
    """Only the synthetic wallet is present, without the matching underlying position."""
    manifest, value, _ = related()
    _, wallet = snapshots(manifest, verify(manifest, value))
    save_snapshot(vault, wallet)
    h = receipt(vault)
    path = '/api/holdings/' + h['id'] + '/cost'
    client.post(path, json={'snapshot_id': h['snapshot_id'], 'cost': '20'}).raise_for_status()
    wallet.as_of += timedelta(days=1)
    wallet.holdings[0].quantity = Decimal('1')
    save_snapshot(vault, wallet)
    h = receipt(vault)
    assert h['is_receipt'] and not h['excluded'] and not h['receipt_match']
    assert h['pnl_needs_review'] and h['pnl_manual']['quantity'] == '2' and h['quantity'] == '1'
    return h


@pytest.mark.parametrize('category', ['stock', 'crypto'])
def test_receipt_ticker_is_a_regular_investment(ledger, category):
    vault, client = ledger

    def position(day, quantity):
        asset = Holding(symbol='RECEIPT', name='普通标的', category=category, currency='USD',
                        quantity=quantity, value=15 * quantity, risk='high')
        save_snapshot(vault, Snapshot(source='manual', account='A', as_of=f'2025-04-0{day}T00:00:00Z',
                                      holdings=[asset]))
        return stock(vault)

    h = position(1, 2)
    path = '/api/holdings/' + h['id'] + '/cost'
    client.post(path, json={'snapshot_id': h['snapshot_id'], 'cost': '20'}).raise_for_status()
    h = position(2, 1)
    sale = dict(id=uuid4().hex, price='15', fee='0', day=TODAY, confirmed=True)
    result = client.post(path, json=dict(snapshot_id=h['snapshot_id'], previous_cost_at=h['pnl_manual']['at'],
                                         cost='10', realized=sale))
    assert result.status_code == 200, result.text
    assert h['is_receipt'] is False and h['risk'] == 'high'
    assert Decimal(result.json()['entry']['amount']) == 5
    assert Decimal(stock(vault)['cost']) == 10


def test_pending_receipt_cannot_generate_sale_but_can_be_recorded_manually(ledger):
    vault, client = ledger
    h = pending_receipt(vault, client)
    path = '/api/holdings/' + h['id'] + '/cost'
    cost = dict(snapshot_id=h['snapshot_id'], previous_cost_at=h['pnl_manual']['at'], cost='10')
    sale = dict(id=uuid4().hex, price='15', fee='0', day=TODAY, confirmed=True, allow_duplicate=True)
    result = client.post(path, json={**cost, 'realized': sale})
    assert result.status_code == 400 and '凭证' in result.json()['detail']
    assert not client.get(URL).json() and receipt(vault) == h
    entry = client.post(URL, json=manual(target=target(h), amount='5')).json()['entry']
    assert entry['sale'] is None and entry['location']['holding_id'] == h['id']
    assert receipt(vault)['pnl_needs_review']
    client.post(path, json=cost).raise_for_status()
    assert client.get(URL).json() == [entry] and not receipt(vault)['pnl_needs_review']


def test_standalone_edit_void_and_backup(ledger, tmp_path):
    vault, client = ledger
    event = manual()
    first = client.post(URL, json=event).json()['entry']
    assert client.post(URL, json=event).status_code == 409
    assert client.post(URL, json=manual()).json() == {'duplicate': True}
    assert client.post(URL, json=manual(allow_duplicate=True)).json()['entry']
    assert client.post(URL, json=manual(currency='CNY')).json()['entry']
    assert len(client.get(URL).json()) == 3
    url = URL + '/' + first['id']
    edit = {**event, 'amount': '0', 'version': first['version']}
    del edit['id']
    updated = client.post(url, json=edit).json()['entry']
    assert client.post(url, json=edit).status_code == 409
    assert updated['amount'] == '0' and updated['edited']
    assert not vault.all('snapshot') and not vault.all('observation')
    older = export_backup(vault, PASSWORD)
    assert client.post(url + '/void', json={'version': first['version']}).status_code == 409
    client.post(url + '/void', json={'version': updated['version']}).raise_for_status()
    new = export_backup(vault, PASSWORD)
    other = Vault(tmp_path / 'other', test_key=b's' * 32)
    with closing(other.db):
        assert preview_backup(other, new, PASSWORD)['kinds']['realized_pnl']['add'] == 3
        restore_backup(other, new, PASSWORD)
        restore_backup(other, older, PASSWORD)
        assert other.get('realized_pnl', first['id'])['voided']
    assert len(client.get(URL).json()) == 2


def test_link_is_snapshot_specific_and_keeps_history(ledger):
    vault, client = ledger
    snapshot(vault, 1, '5')
    snapshot(vault, 1, '2', 'B')
    snapshot(vault, 1, '2', 'C', 'cash')
    a, b = stock(vault), stock(vault, 'B')
    baseline = dashboard(vault)
    for h in (a, b):
        row = client.post(URL, json=manual(target=target(h), name='fake')).json()['entry']
        assert row['location']['account_id'] == h['account_id'] and row['name'] == '示例'
    for key in ('net', 'pnl', 'holdings', 'reported_returns'):
        assert dashboard(vault)[key] == baseline[key]
    for ref in (target(stock(vault, 'C')), dict(holding_id=a['id'], snapshot_id=b['snapshot_id'])):
        assert client.post(URL, json=manual(target=ref)).status_code >= 400
    snapshot(vault, 2, None)
    assert client.post(URL, json=manual(target=target(a))).status_code == 409
    assert len(client.get(URL).json()) == 2


def test_small_amount_preserves_plain_decimal(ledger):
    _, client = ledger
    amount = '0.' + '0' * 114 + '1'
    assert client.post(URL, json=manual(amount=amount)).json()['entry']['amount'] == amount
    assert client.get(URL).json()[0]['amount'] == amount


@pytest.mark.parametrize('mode,cost', [('unit', '10'), ('total', '1000')])
def test_reduction_preserves_cost_and_uses_net(ledger, mode, cost):
    vault, client = ledger
    path, body = cost_change(vault, client, cost=cost, mode=mode)
    assert client.post(path, json={**body, 'cost': '500'}).status_code == 409
    assert not client.get(URL).json()
    assert stock(vault)['pnl_needs_review']
    entry = client.post(path, json=body).json()['entry']
    assert Decimal(entry['amount']) == Decimal('98.50')
    assert entry['sale']['quantity'] == '40'
    assert Decimal(stock(vault)['cost']) == 600 and Decimal(stock(vault)['unrealized']) == 210
    assert client.post(path, json=body).status_code == 409
    assert len(client.get(URL).json()) == 1
    client.post(URL + '/' + entry['id'] + '/void', json={'version': entry['version']}).raise_for_status()
    assert not client.get(URL).json() and Decimal(stock(vault)['cost']) == 600


def test_reduction_can_warn_without_consuming_review_and_rolls_back(ledger, monkeypatch):
    vault, client = ledger
    path, body = cost_change(vault, client)
    client.post(URL, json=manual(amount='98.5')).raise_for_status()
    assert client.post(path, json=body).json() == {'duplicate': True}
    assert stock(vault)['pnl_needs_review']
    body['realized']['allow_duplicate'] = True
    original = vault.put

    def fail(kind, key, value):
        if kind == 'pnl_override':
            raise RuntimeError('rollback')
        original(kind, key, value)

    with monkeypatch.context() as patch:
        patch.setattr(vault, 'put', fail)
        with pytest.raises(RuntimeError, match='rollback'):
            client.post(path, json=body)
    assert stock(vault)['pnl_needs_review'] and len(client.get(URL).json()) == 1
    client.post(path, json=body).raise_for_status()
    assert len(client.get(URL).json()) == 2


def test_recurring_basis_and_no_implicit_sale(ledger):
    vault, client = ledger
    path, body = cost_change(vault, client, '3', '2', '1')
    body['cost'] = '0.' + '6' * 34 + '7'
    body['realized'].update(price='0', fee='0')
    assert not client.get(URL).json()
    assert client.post(path, json={**body, 'previous_cost_at': None}).status_code == 409
    entry = client.post(path, json=body).json()['entry']
    assert Decimal(entry['amount']) == Decimal('-0.' + '3' * 35)


def test_reject_invalid_inputs_and_unconfirmed_sells(ledger):
    vault, client = ledger
    for patch in [dict(name=' '), dict(amount='NaN'), dict(amount=''), dict(day='2023-02-29'),
                  dict(day=(date.today() + timedelta(days=1)).isoformat()), dict(currency='???'),
                  dict(location={}), dict(sale={})]:
        assert client.post(URL, json=manual(**patch)).status_code == 422
    path, body = cost_change(vault, client)
    for patch in [dict(confirmed=False), dict(price='-1'), dict(fee='-0.001'), dict(fee=None)]:
        assert client.post(path, json={**body, 'realized': {**body['realized'], **patch}}).status_code >= 400
    assert not client.get(URL).json() and stock(vault)['pnl_needs_review']
    del body['realized']
    client.post(path, json=body).raise_for_status()
    assert not client.get(URL).json()
