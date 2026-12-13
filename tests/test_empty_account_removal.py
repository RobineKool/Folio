"""Normal local empty-account cleanup; no external reads or real credentials."""
import copy
import threading
import pytest
from tests.test_import_management import setup
from tests.test_adapter_cleanup import platform, add_snapshot, IDENT
from backend.connector_v3.service import ConnectionBody


def records(vault):
    return list(vault.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id'))


def test_preview_then_remove_unused_account_and_its_private_connection_only(platform):
    vault, engine, client, account, connection, _ = platform
    other = engine.connectors.create_account(IDENT, 'Keep this account')['id']
    package = copy.deepcopy(vault.get('connector_package', IDENT))
    other_connection = engine.connectors.configure(ConnectionBody(adapter_id=IDENT, account_id=other, method='api', scopes=['fund'],
        accepted_digest=package['active'], accepted_permissions=package['permissions']))['id']
    engine.connectors.credentials(other_connection, {'api': {'api_key': 'SYNTHETIC-OTHER', 'api_secret': 'SYNTHETIC-OTHER-SECRET'}})
    other_snapshot = add_snapshot(vault, other, other_connection)
    keep = {kind: copy.deepcopy(vault.get(kind, key)) for kind, key in
        [('snapshot', other_snapshot), ('connector_connection', other_connection), ('secret', 'connector:' + other_connection)]}
    before = records(vault)
    response = client.get('/api/accounts/' + account + '/removal')
    assert response.status_code == 200
    plan = response.json()
    assert plan['connections'] == 1 and plan['credentials'] == 1 and plan['diagnostic_records'] == 0
    assert records(vault) == before  # Reviewing/cancelling alone changes nothing.
    response = client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']})
    assert response.status_code == 200
    assert vault.get('account', account) is None and vault.get('account', other)
    assert vault.get('connector_connection', connection) is None
    assert vault.get('connector_job', connection) is None and vault.get('secret', 'connector:' + connection) is None
    assert vault.get('connector_package', IDENT) == package
    for kind, key in [('snapshot', other_snapshot), ('connector_connection', other_connection), ('secret', 'connector:' + other_connection)]:
        assert vault.get(kind, key) == keep[kind]


def test_failed_first_read_diagnostics_can_be_reviewed_and_removed(platform):
    vault, engine, client, account, connection, _ = platform
    vault.put('import_run', 'failed', {'id': 'failed', 'account_id': account, 'connection_id': connection, 'status': 'error', 'code': 'HTTP'})
    vault.put('connector_job', connection, {'status': 'error', 'code': 'HTTP'})
    plan = client.get('/api/accounts/' + account + '/removal').json()
    assert plan['diagnostic_records'] == 1
    assert client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']}).status_code == 200
    assert vault.all('import_run') == [] and vault.get('connector_job', connection) is None


@pytest.mark.parametrize('with_holdings', [False, True])
def test_any_confirmed_source_history_prevents_empty_account_deletion(platform, with_holdings):
    vault, _, client, account, connection, _ = platform
    snapshot = add_snapshot(vault, account, connection)
    if not with_holdings:
        row = vault.get('snapshot', snapshot);row['holdings'] = []
        vault.put('snapshot', snapshot, row)
    before = records(vault)
    response = client.get('/api/accounts/' + account + '/removal')
    assert response.status_code == 400 and '空账户' in response.text
    assert records(vault) == before


def test_account_edited_after_review_requires_a_new_review(platform):
    vault, _, client, account, _, _ = platform
    plan = client.get('/api/accounts/' + account + '/removal').json()
    row = vault.get('account', account);row['name'] = 'Renamed while reviewing';vault.put('account', account, row)
    before = records(vault)
    response = client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']})
    assert response.status_code == 400 and 'CONNECTOR_CONFLICT' in response.text
    assert records(vault) == before


def test_first_import_completed_after_review_cannot_be_deleted_as_empty(platform):
    vault, _, client, account, connection, _ = platform
    plan = client.get('/api/accounts/' + account + '/removal').json()
    add_snapshot(vault, account, connection)
    before = records(vault)
    assert client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']}).status_code == 400
    assert records(vault) == before


def test_normal_running_read_blocks_deletion_without_changes(platform):
    vault, engine, client, account, connection, _ = platform
    before = records(vault)
    engine.connectors.active[connection] = {'cancel': threading.Event()}
    try:
        response = client.get('/api/accounts/' + account + '/removal')
        assert response.status_code == 400 and 'CONNECTOR_BUSY' in response.text
        assert records(vault) == before
    finally:
        engine.connectors.active.pop(connection)


def test_migration_reference_keeps_an_otherwise_empty_account(platform):
    vault, engine, client, account, _, _ = platform
    other = engine.connectors.create_account(IDENT, 'Historical source')['id']
    row = vault.get('account', other);row['connector_account_alias'] = account;vault.put('account', other, row)
    before = records(vault)
    assert client.get('/api/accounts/' + account + '/removal').status_code == 400
    assert records(vault) == before


def test_unused_account_remains_removable_after_package_uninstall(platform):
    vault, engine, client, account, connection, _ = platform
    record = vault.get('connector_package', IDENT)
    engine.connectors.action(IDENT, 'uninstall', record['revision'])
    plan = client.get('/api/accounts/' + account + '/removal').json()
    assert client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']}).status_code == 200
    assert not vault.get('account', account) and not vault.get('connector_connection', connection)


def test_bare_account_without_a_saved_connection_can_be_removed(platform):
    vault, engine, client, _, _, _ = platform
    account = engine.connectors.create_account(IDENT, 'Cancelled before saving')['id']
    plan = client.get('/api/accounts/' + account + '/removal').json()
    assert plan['connections'] == 0
    assert client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']}).status_code == 200
    assert vault.get('account', account) is None


def test_empty_account_removal_does_not_sweep_unrelated_retained_migration_credentials(platform):
    vault, _, client, account, _, _ = platform
    vault.put('secret', 'connector-migration:retained-other', {'synthetic': 'retained for a different historical source'})
    before = vault.get('secret', 'connector-migration:retained-other')
    plan = client.get('/api/accounts/' + account + '/removal').json()
    assert client.post('/api/accounts/' + account + '/remove', json={'revision': plan['revision']}).status_code == 200
    assert vault.get('secret', 'connector-migration:retained-other') == before
