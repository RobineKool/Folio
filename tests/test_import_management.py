"""Removal uses only synthetic portfolios; never connects to a broker or market."""
import copy
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.legacy_connectors import LegacyConnectorRetired
from backend.backup import export_backup, restore_backup
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, latest_snapshots, save_snapshot, record_observation
from backend.usmart_desktop_data import SOURCE, PARTITION
from backend.vault import Vault
from tests.test_usmart_desktop import baseline, capture, ready


@pytest.fixture
def setup(tmp_path):
    vault = Vault(tmp_path, test_key=b'R' * 32)
    app = create_app(vault, run_scheduler=False)
    engine = app.state.engine
    with TestClient(app) as client:
        token = client.get('/api/bootstrap').json()['token']
        client.headers['X-Folio-Token'] = token
        yield vault, engine, client
    vault.db.close()


@pytest.fixture
def history(setup):
    # Only historical fixtures use these retired library classes. The current
    # application has no native reader objects or executable legacy routes.
    from backend.usmart_desktop import UsmartDesktop
    from backend.licaitong_web import LicaitongWeb
    vault, _, _ = setup
    def no_live_source(**_):
        raise AssertionError('History fixtures must not read a live source')
    readers = SimpleNamespace(desktop=UsmartDesktop(vault, reader=lambda **_: capture()),
        web=LicaitongWeb(vault, reader=no_live_source))
    yield readers
    readers.desktop.close()
    readers.web.close()


def connect(history, existing=False):
    service = history.desktop
    account_id = service.accounts()[0]['id'] if existing else None
    return service.confirm(ready(service, account_id))['id']


def preview(client, **target):
    response = client.post('/api/imports/removal-preview', json=target)
    assert response.status_code == 200, response.text
    return response.json()


def remove(client, **target):
    plan = preview(client, **target)
    response = client.post('/api/imports/remove', json={**target, 'revision': plan['revision']})
    assert response.status_code == 200, response.text
    return response.json()


def test_remove_first_legacy_desktop_import_restores_empty_and_can_reimport_fixture(setup, history):
    vault, engine, client = setup
    connect(history)
    assert vault.all('observation')
    vault.put('config', SOURCE, {'schedule': {'mode': 'interval', 'minutes': 30}})
    plan = preview(client, desktop=True)
    assert plan['count'] == 1 and not plan['remaining'] and plan['observation_count'] == 1
    assert remove(client, desktop=True) == {'removed': 1, 'disconnected': True}
    for kind in ('snapshot', 'current', 'account', 'observation'):
        assert not vault.all(kind), kind
    for kind in ('secret', 'config', 'job'):
        assert vault.get(kind, SOURCE) is None
    assert dashboard(vault)['holdings'] == []
    assert not history.desktop.status()['has_imports']
    connect(history)
    assert len(dashboard(vault)['holdings']) == 1


def test_bulk_removal_keeps_statements_cash_debt_other_accounts_and_manual_profit(setup, history):
    from backend.profit import save_manual_profit
    vault, engine, client = setup
    baseline(vault)
    stock = next(h for h in dashboard(vault)['holdings'] if h['symbol'] == 'SYNTH')
    save_manual_profit(vault, stock, 'amount', '7')
    other = save_snapshot(vault, Snapshot(source='manual', account='另一账户', as_of='2026-01-01T00:00:00Z',
        holdings=[Holding(symbol='OTHER', name='另一资产', quantity='2', price='3', currency='USD')]))
    expected = dashboard(vault)
    connect(history, existing=True)
    history.desktop.sync()
    assert preview(client, desktop=True)['count'] == 2
    remove(client, desktop=True)
    state = dashboard(vault)
    assert (state['gross'], state['net'], state['liabilities']) == (expected['gross'], expected['net'], expected['liabilities'])
    assert state['holdings'] == expected['holdings']
    assert vault.get('snapshot', other['id'])
    account = history.desktop.accounts()[0]
    assert PARTITION not in vault.get('account', account['id'])['partitions']
    assert history.desktop.status()['connected'] is False


def test_single_removal_restores_previous_desktop_and_pauses_schedule(setup, history):
    vault, engine, client = setup
    first = connect(history)
    history.desktop.sync()
    second = latest_snapshots(vault)[0]['id']
    assert second != first
    vault.put('config', SOURCE, {'schedule': {'mode': 'interval', 'minutes': 30}})
    plan = preview(client, snapshot_id=second)
    assert [s['id'] for s in plan['remaining']] == [first]
    remove(client, snapshot_id=second)
    assert latest_snapshots(vault)[0]['id'] == first
    assert vault.get('secret', SOURCE)
    assert vault.get('config', SOURCE)['schedule']['mode'] == 'off'
    # An already disconnected source still exposes all its imports for deletion.
    history.desktop.disconnect()
    assert history.desktop.status()['has_imports']
    remove(client, desktop=True)
    assert not dashboard(vault)['holdings']


def test_historical_removal_does_not_replace_newer_holdings(setup, history):
    vault, engine, client = setup
    first = connect(history)
    history.desktop.sync()
    second = latest_snapshots(vault)[0]['id']
    remove(client, snapshot_id=first)
    assert latest_snapshots(vault)[0]['id'] == second


def test_delete_connection_after_its_last_import_was_removed_cleans_empty_account(setup, history):
    vault, engine, client = setup
    ident = connect(history)
    remove(client, snapshot_id=ident)
    assert vault.all('account') and vault.get('secret', SOURCE)
    assert preview(client, desktop=True)['count'] == 0
    remove(client, desktop=True)
    assert not history.desktop.accounts() and not vault.get('secret', SOURCE)


def test_retired_queued_jobs_cannot_restart_after_removal(setup, history):
    vault, engine, client = setup
    ident = connect(history)
    remove(client, snapshot_id=ident)
    with pytest.raises(LegacyConnectorRetired):engine.trigger(SOURCE, scheduled=True)
    vault.put('adapter_connection', 'queued', {'id': 'queued', 'verified': True, 'schedule': {'mode': 'off'}})
    result=client.post('/api/connections/adapters/queued/sync',json={})
    assert result.status_code==410
    assert not vault.all('snapshot')


def test_removal_of_newest_statement_rebuilds_index_and_allows_reimport(setup):
    vault, _, client = setup
    first = baseline(vault)
    second = baseline(vault, at='2026-02-01T00:00:00Z', value='70')
    vault.put('cost_statement', second['id'], {'snapshot_id': second['id'], 'activity': {}})
    vault.put('adapter_document', 'synthetic-document', {'id': 'synthetic-document', 'snapshot_id': second['id']})
    remove(client, snapshot_id=second['id'])
    assert latest_snapshots(vault)[0]['id'] == first['id']
    assert not vault.get('cost_statement', second['id'])
    assert not vault.get('adapter_document', 'synthetic-document')
    again = baseline(vault, at='2026-02-01T00:00:00Z', value='70')
    assert again['id'] == second['id'] and not again['duplicate']


def test_correction_chain_survives_middle_revision_removal(setup):
    vault, _, client = setup
    a = baseline(vault)
    original = vault.get('snapshot', a['id'])
    b = save_snapshot(vault, Snapshot.model_validate({**original, 'source_hash': 'correction-b', 'supersedes': a['id']}))
    c = save_snapshot(vault, Snapshot.model_validate({**original, 'source_hash': 'correction-c', 'supersedes': b['id']}))
    remove(client, snapshot_id=b['id'])
    assert vault.get('snapshot', c['id'])['supersedes'] == a['id']
    assert [s['id'] for s in latest_snapshots(vault)] == [c['id']]
    remove(client, snapshot_id=c['id'])
    assert [s['id'] for s in latest_snapshots(vault)] == [a['id']]


@pytest.mark.parametrize('change', ['new_snapshot', 'schedule', 'reconnect'])
def test_stale_preview_cannot_delete_new_data_or_connection(setup, change, history):
    vault, engine, client = setup
    connect(history)
    plan = preview(client, desktop=True)
    if change == 'new_snapshot':
        history.desktop.sync()
    elif change == 'schedule':
        vault.put('config', SOURCE, {'schedule': {'mode': 'interval', 'minutes': 60}})
    else:
        secret = vault.get('secret', SOURCE)
        vault.put('secret', SOURCE, {**secret, 'revision': 'replacement-connection'})
    before = vault.all('snapshot')
    result = client.post('/api/imports/remove', json={'desktop': True, 'revision': plan['revision']})
    assert result.status_code == 409
    assert vault.all('snapshot') == before


def test_preview_revision_is_bound_to_the_selected_import(setup, history):
    vault, engine, client = setup
    first = connect(history)
    history.desktop.sync()
    second = latest_snapshots(vault)[0]['id']
    # Make observation coverage identical so only the selected target differs.
    for ident, in vault.db.execute("SELECT id FROM records WHERE kind='observation'").fetchall():
        vault.delete('observation', ident)
    plan = preview(client, snapshot_id=first)
    result = client.post('/api/imports/remove', json={'snapshot_id': second, 'revision': plan['revision']})
    assert result.status_code == 409 and len(vault.all('snapshot')) == 2


def test_web_import_rollback_preserves_session_and_pauses_only_its_plan(setup, history):
    from tests.test_licaitong_web import page, ready as web_ready
    from backend.licaitong_web import parse_page
    vault, engine, client = setup
    initial = save_snapshot(vault, Snapshot(source='licaitong', account='微信理财通', method='certificate',
        as_of='2026-01-01T00:00:00Z', holdings=[Holding(symbol='SYNTH', name='合成基金', quantity='2', price='5', currency='CNY')]))
    data = page()
    history.web.reader = lambda **_: (data, {'cookies': [], 'origins': []}, parse_page(data))
    service = history.web
    service.confirm(web_ready(service, service.accounts()[0]['id']))
    web = next(s for s in vault.all('snapshot') if s['method'] == 'web')
    remove(client, snapshot_id=web['id'])
    assert latest_snapshots(vault)[0]['id'] == initial['id']
    assert vault.get('secret', 'licaitong_web')
    assert vault.get('config', 'licaitong_web')['schedule']['mode'] == 'off'


def test_adapter_removal_pauses_connection_and_preserves_other_partition(setup):
    vault, _, client = setup
    vault.put('account', 'synthetic-account', {'id': 'synthetic-account', 'name': '合成账户', 'platform_id': 'synthetic', 'partitions': ['fund', 'earn']})
    def add(partition, at, quantity):
        return save_snapshot(vault, Snapshot(source='custom.synthetic', platform_id='synthetic', account_id='synthetic-account',
            account='synthetic-account', partition_id=partition, connection_id='synthetic-connection', method='adapter', as_of=at,
            holdings=[Holding(symbol='BTC', name='合成资产', quantity=quantity, price='1', currency='USD')]))['id']
    first = add('fund', '2026-01-01T00:00:00Z', '1')
    second = add('fund', '2026-02-01T00:00:00Z', '2')
    earn = add('earn', '2026-02-01T00:00:00Z', '3')
    vault.put('adapter_connection', 'synthetic-connection', {'id': 'synthetic-connection', 'account_id': 'synthetic-account',
        'revision': 'before', 'schedule': {'mode': 'interval', 'minutes': 30}})
    remove(client, snapshot_id=second)
    assert {s['id'] for s in latest_snapshots(vault)} == {first, earn}
    saved = vault.get('adapter_connection', 'synthetic-connection')
    assert saved['revision'] != 'before' and saved['schedule']['mode'] == 'off'


def test_removing_stock_baseline_rolls_back_reconstruction_input(setup):
    vault, _, client = setup
    def add(at, quantity):
        snap = Snapshot(source='binance_stocks', account='合成账户', method='manual', as_of=at,
            holdings=[Holding(symbol='SYNTH', name='合成股票', quantity=quantity, price='1', currency='USD')])
        saved = save_snapshot(vault, snap)
        vault.put('baseline', 'stocks', snap.model_dump(mode='json'))
        return saved['id']
    first = add('2026-01-01T00:00:00Z', '1')
    second = add('2026-02-01T00:00:00Z', '2')
    remove(client, snapshot_id=second)
    assert vault.get('baseline', 'stocks')['as_of'] == vault.get('snapshot', first)['as_of']
    remove(client, snapshot_id=first)
    assert vault.get('baseline', 'stocks') is None


@pytest.mark.parametrize('busy', ['fx', 'legacy_coordination', 'api', 'mail', 'desktop', 'browser'])
def test_in_flight_current_readers_block_historical_removal(setup, history, busy):
    vault, engine, client = setup
    connect(history)
    plan = preview(client, desktop=True)
    if busy == 'fx':engine.active.add('fx')
    elif busy == 'legacy_coordination':engine.adapters.active.add('synthetic')
    else:
        vault.put('connector_connection','synthetic-read',{'kind':busy})
        engine.connectors.active['synthetic-read']={'cancel':threading.Event()}
    try:
        result = client.post('/api/imports/remove', json={'desktop': True, 'revision': plan['revision']})
        assert result.status_code == 409
        assert vault.get('secret', SOURCE) and vault.all('snapshot')
    finally:
        engine.active.clear()
        engine.adapters.active.clear()
        engine.connectors.active.clear()


def test_removal_rolls_back_every_write_if_cleanup_fails(setup, monkeypatch, history):
    vault, engine, client = setup
    connect(history)
    plan = preview(client, desktop=True)
    before = vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    def fail(*args): raise RuntimeError('synthetic cleanup failure')
    monkeypatch.setattr('backend.import_management.record_observation', fail)
    with pytest.raises(RuntimeError, match='synthetic cleanup failure'):
        client.post('/api/imports/remove', json={'desktop': True, 'revision': plan['revision']})
    assert vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall() == before


def test_legacy_history_cleanup_keeps_unaffected_points(setup, history):
    vault, engine, client = setup
    connect(history)
    snap = latest_snapshots(vault)[0]
    vault.put('observation', 'legacy-affected', {'date': '2026-01-01', 'base': 'USD', 'accounts': [[snap['source'], snap['account']]], 'at': '2099-01-01T00:00:00+00:00'})
    vault.put('observation', 'unrelated', {'date': '2025-01-01', 'base': 'USD', 'accounts': [['manual', 'other']], 'at': '2025-01-01T00:00:00+00:00'})
    remove(client, desktop=True)
    assert not vault.get('observation', 'legacy-affected')
    assert vault.get('observation', 'unrelated')


def test_backup_after_removal_cannot_resurrect_deleted_snapshots(setup, tmp_path, history):
    vault, engine, client = setup
    baseline(vault)
    expected = dashboard(vault)['net']
    connect(history, existing=True)
    remove(client, desktop=True)
    other = Vault(tmp_path / 'restore', test_key=b'S' * 32)
    try:
        restore_backup(other, export_backup(vault, 'synthetic-password'), 'synthetic-password')
        assert dashboard(other)['net'] == expected
        assert not any(s['method'] == 'desktop' for s in other.all('snapshot'))
    finally:
        other.db.close()


def test_management_auth_validation_and_preview_are_non_destructive(setup, history):
    vault, engine, client = setup
    ident = connect(history)
    response = client.get('/api/imports')
    assert response.status_code == 200
    assert response.json()['items'][0]['current']
    assert capture()['identity'] not in response.text
    before = copy.deepcopy(vault.all('snapshot'))
    preview(client, snapshot_id=ident)
    assert vault.all('snapshot') == before
    assert client.post('/api/imports/removal-preview', json={}).status_code == 422
    assert client.post('/api/imports/removal-preview', json={'desktop': True, 'snapshot_id': ident}).status_code == 422
    assert client.post('/api/imports/removal-preview', json={'snapshot_id': 'missing'}).status_code == 404
    client.headers.pop('X-Folio-Token')
    assert client.post('/api/imports/remove', json={}).status_code == 403
    client.cookies.clear()
    assert client.get('/api/imports').status_code == 401
