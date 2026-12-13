"""Current protocol cleanup plus retained native history, with synthetic data only."""
from pathlib import Path
import threading

import pytest
from backend.connector_v3.service import ConnectionBody
from backend.models import Snapshot, Holding
from backend.portfolio import save_snapshot, holding_id
from backend.identities import current_key
from tests.test_import_management import setup, preview, remove
from tests.fixtures.legacy_archives import legacy_package, retain_legacy_archive

IDENT = 'org.folio.bybit.accounts'


@pytest.fixture
def platform(setup):
    vault, engine, client = setup
    data = (Path(__file__).parents[1] / 'packaging/optional/bybit-accounts-2.0.4.folio-adapter').read_bytes()
    service = engine.connectors
    value = service.inspect(data)
    service.install(value['preview_id'], value['digest'], value['permission_hash'])
    account = service.create_account(IDENT, '合成 Bybit 账户')['id']
    connection = service.configure(ConnectionBody(adapter_id=IDENT, account_id=account, method='api', scopes=['fund'],
        accepted_digest=value['digest'], accepted_permissions=value['permission_hash']))['id']
    service.credentials(connection, {'api': {'api_key': 'SYNTHETIC-LOCAL-ONLY', 'api_secret': 'SYNTHETIC-SECRET'}})
    return vault, engine, client, account, connection, data


def add_snapshot(vault, account, connection=None, partition='fund', day='01'):
    return save_snapshot(vault, Snapshot(source='custom.' + IDENT, platform_id=IDENT, account_id=account,
        account=account, partition_id=partition, connection_id=connection, method='connector' if connection else 'manual',
        as_of='2026-01-' + day + 'T00:00:00Z', holdings=[Holding(symbol='SYNTH', name='合成资产', currency='USD', quantity='2', value='10')]))['id']


def test_uninstall_leaves_installed_catalog_but_preserves_history_and_can_reinstall(platform):
    vault, engine, client, account, connection, data = platform
    ident = add_snapshot(vault, account, connection)
    old = vault.get('connector_package', IDENT)
    engine.connectors.action(IDENT, 'uninstall', old['revision'])
    catalog = client.get('/api/adapters').json()
    assert catalog['installed'] == []
    assert [p['id'] for p in catalog['retained']] == [IDENT]
    assert catalog['retained'][0]['local_data']['has_data']
    assert vault.get('snapshot', ident) and vault.get('account', account)
    assert vault.get('secret', 'connector:' + connection) is None
    value = engine.connectors.inspect(data)
    assert value['previous_version'] == '2.0.4'
    engine.connectors.install(value['preview_id'], value['digest'], value['permission_hash'])
    catalog = client.get('/api/adapters').json()
    assert len(catalog['installed']) == 1 and catalog['retained'] == []


def test_cleanup_covers_all_accounts_scopes_files_and_credentials_and_preserves_other_platform(platform):
    vault, engine, client, account, connection, _ = platform
    first = add_snapshot(vault, account, connection)
    add_snapshot(vault, account, connection, partition='unified', day='02')
    add_snapshot(vault, account, partition='fund', day='03')
    empty = engine.connectors.create_account(IDENT, '空合成账户')['id']
    other = save_snapshot(vault, Snapshot(source='manual', account='Bybit 同名但不同平台', as_of='2026-01-01T00:00:00Z',
        holdings=[Holding(symbol='SYNTH', name='同名资产', quantity='3', value='30', currency='USD')]))['id']
    original = vault.get('snapshot', first)
    row = holding_id(original, original['holdings'][0])
    for kind in ('override', 'pnl_override'):
        vault.put(kind, row, {'synthetic': True})
    vault.put('pnl_override_history', 'synthetic-history', {'holding': row})
    vault.put('override_history', 'synthetic-cost-history', {'holding': row, 'previous': {'cost': '123'}})
    vault.put('event', 'synthetic-event', {'source': 'custom.' + IDENT})
    vault.put('asset_exclusion', current_key(original), {'all': True})
    vault.put('quote_approval', 'synthetic-approval', {'account_id': account})
    vault.put('adapter_document', 'synthetic-doc', {'id': 'synthetic-doc', 'snapshot_id': first})
    vault.put('import_run', 'synthetic-run', {'connection_id': connection, 'adapter': {'id': IDENT}})
    vault.put('import_gap', 'synthetic-gap', {'connection_id': connection})
    shared = {'auth_code': 'SYNTHETIC-SHARED-MAIL'}
    vault.put('secret', 'mail', shared)
    policies = vault.all('api_policy')
    before = vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    plan = preview(client, adapter_id=IDENT)
    assert plan['count'] == 3 and plan['account_count'] == 2 and plan['connection_count'] == 1
    assert 'SYNTHETIC-SECRET' not in str(plan) and 'SYNTHETIC-LOCAL-ONLY' not in str(plan)
    assert vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall() == before
    remove(client, adapter_id=IDENT)
    assert [s['id'] for s in vault.all('snapshot')] == [other]
    for key in (account, empty):
        assert vault.get('account', key) is None
    for kind in ('connector_connection', 'connector_job', 'adapter_connection', 'adapter_job',
                 'adapter_document', 'import_run', 'import_gap', 'quote_approval', 'asset_exclusion',
                 'override', 'pnl_override', 'pnl_override_history', 'override_history', 'event'):
        assert not vault.all(kind), kind
    assert vault.get('secret', 'mail') == shared
    assert vault.get('secret', 'connector:' + connection) is None
    assert vault.all('api_policy') == policies
    assert vault.get('platform', IDENT)
    installed = client.get('/api/adapters').json()['installed']
    assert len(installed) == 1 and installed[0]['enabled']
    assert not installed[0]['local_data']['has_data']
    assert vault.all('connector_blob') and vault.get('connector_package', IDENT)['installed']
    assert client.get('/api/adapters').json()['retained'] == []


@pytest.mark.parametrize('change', ['credentials', 'new_account', 'uninstall'])
def test_cleanup_rejects_stale_confirmation_without_echoing_secrets(platform, change):
    vault, engine, client, account, connection, _ = platform
    plan = preview(client, adapter_id=IDENT)
    if change == 'credentials':
        engine.connectors.credentials(connection, {'api': {'api_key': 'SYNTHETIC-CHANGED-KEY', 'api_secret': 'SYNTHETIC-SECRET'}})
    elif change == 'new_account':
        engine.connectors.create_account(IDENT, '新合成账户')
    else:
        engine.connectors.action(IDENT, 'uninstall', vault.get('connector_package', IDENT)['revision'])
    response = client.post('/api/imports/remove', json={'adapter_id': IDENT, 'revision': plan['revision']})
    assert response.status_code == 409 and vault.get('connector_package', IDENT)
    assert 'SYNTHETIC' not in response.text


@pytest.mark.parametrize('state', ['connector', 'market'])
def test_cleanup_waits_for_inflight_work(platform, state):
    vault, engine, client, _, connection, _ = platform
    plan = preview(client, adapter_id=IDENT)
    if state == 'connector':
        engine.connectors.active[connection] = {'adapter_id': IDENT, 'cancel': threading.Event()}
    else:
        engine.market.running = True
    try:
        assert client.post('/api/imports/remove', json={'adapter_id': IDENT, 'revision': plan['revision']}).status_code == 409
        assert vault.get('secret', 'connector:' + connection)
    finally:
        engine.connectors.active.clear()
        engine.market.running = False


def test_cleanup_failure_rolls_back_the_entire_platform(platform, monkeypatch):
    vault, _, client, account, connection, _ = platform
    add_snapshot(vault, account, connection)
    plan = preview(client, adapter_id=IDENT)
    before = vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    def fail(*args):
        raise RuntimeError('synthetic cleanup failure')
    monkeypatch.setattr('backend.import_management.record_observation', fail)
    with pytest.raises(RuntimeError):
        client.post('/api/imports/remove', json={'adapter_id': IDENT, 'revision': plan['revision']})
    assert vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall() == before


def test_pending_manual_preview_cannot_recreate_a_cleared_account(platform):
    vault, _, client, account, _, _ = platform
    response = client.post('/api/import/manual', json={'account_id': account, 'partition_id': 'fund', 'source': 'manual',
        'account': account, 'as_of': '2026-01-01T00:00:00Z',
        'holdings': [{'symbol': 'SYNTH', 'name': '合成资产', 'currency': 'USD', 'quantity': '1', 'price': '2'}]})
    assert response.status_code == 200
    token = response.json()['preview_id']
    remove(client, adapter_id=IDENT)
    assert client.post('/api/import/commit/' + token, json={}).status_code == 409
    assert not vault.all('snapshot') and vault.get('account', account) is None


def test_platform_cleanup_rejects_builtin_targets_and_mixed_requests(setup):
    _, _, client = setup
    for ident in ('manual', 'cash', 'binance', 'usmart', 'licaitong'):
        assert client.post('/api/imports/removal-preview', json={'adapter_id': ident}).status_code == 400
    assert client.post('/api/imports/removal-preview', json={'adapter_id': IDENT, 'connection_id': 'extra'}).status_code == 422
    assert client.post('/api/imports/removal-preview', json={'adapter_id': 'dev.nonexistent'}).status_code == 404


def test_cleanup_rejects_conflicting_connection_ownership(platform):
    vault, _, client, account, connection, _ = platform
    add_snapshot(vault, account, connection)
    foreign = vault.get('connector_connection', connection)
    foreign['adapter_id'] = 'dev.example.other'
    vault.put('connector_connection', connection, foreign)
    before = vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    response = client.post('/api/imports/removal-preview', json={'adapter_id': IDENT})
    assert response.status_code == 409
    assert vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall() == before


@pytest.mark.parametrize('enabled', [True, False])
def test_cleanup_preserves_installed_bytes_and_enablement_and_allows_new_accounts(platform, enabled):
    vault, engine, client, _, _, _ = platform
    service = engine.connectors
    if not enabled:
        service.action(IDENT, 'disable', vault.get('connector_package', IDENT)['revision'])
    before = vault.get('connector_package', IDENT)
    blobs = vault.all('connector_blob')
    remove(client, adapter_id=IDENT)
    assert vault.get('connector_package', IDENT) == before
    assert vault.all('connector_blob') == blobs
    assert client.get('/api/adapters').json()['installed'][0]['local_data'] == {
        'has_data': False, 'accounts': 0, 'connections': 0, 'credentials': 0, 'imports': 0, 'holdings': 0, 'history': 0}
    if enabled:
        created = service.create_account(IDENT, '重新配置的合成账户')
        assert vault.get('account', created['id'])['platform_id'] == IDENT


def test_fresh_bundled_packages_have_no_local_data_and_no_secret_values(setup):
    _, _, client = setup
    catalog = client.get('/api/adapters').json()
    assert len(catalog['bundled']) == 3
    assert all(not row['local_data']['has_data'] for row in catalog['bundled'])


@pytest.mark.parametrize('platform_id', ['binance', 'usmart', 'licaitong'])
def test_native_platform_cleanup_keeps_package_other_platform_and_shared_mail(setup, platform_id):
    vault, engine, client = setup
    ident = 'org.folio.' + platform_id
    retain_legacy_archive(vault, legacy_package(ident))
    installed = vault.get('adapter', ident)
    account = 'synthetic-native-' + platform_id
    vault.put('account', account, {'id': account, 'platform_id': platform_id, 'name': '合成平台账户',
        'partitions': ['holdings'], 'created_at': '2026-01-01T00:00:00Z'})
    source = 'binance_spot' if platform_id == 'binance' else platform_id
    save_snapshot(vault, Snapshot(source=source, platform_id=platform_id, account_id=account, account=account,
        method='manual', as_of='2026-01-01T00:00:00Z', holdings=[Holding(symbol='SYNTH', name='合成资产', currency='USD', quantity='1', value='3')]))
    foreign = save_snapshot(vault, Snapshot(source='manual', account='其他平台', as_of='2026-01-01T00:00:00Z',
        holdings=[Holding(symbol='OTHER', name='其他合成资产', currency='USD', quantity='2', value='6')]))
    secret_key = {'binance': 'binance', 'usmart': 'usmart_desktop', 'licaitong': 'licaitong_web'}[platform_id]
    native_job = 'binance_spot' if platform_id == 'binance' else secret_key
    vault.put('secret', secret_key, {'account_id': account, 'synthetic_credential': 'DO-NOT-EXPOSE'})
    vault.put('config', native_job, {'schedule': {'mode': 'interval', 'minutes': 30}})
    vault.put('job', native_job, {'status': 'ok'})
    shared = {'username': 'synthetic@example.invalid', 'host': 'mail.example.invalid', 'mail_provider': 'imap'}
    vault.put('config', 'usmart_mail', {**shared, 'sender': 'usmart@example.invalid', 'expected_account': 'SYNTHETIC'})
    vault.put('secret', 'mail', {'auth_code': 'SHARED', 'pdf_password': 'USMART', 'licaitong_pdf_password': 'LCT'})
    if platform_id == 'binance':
        vault.put('baseline', 'stocks', {'account': 'synthetic'})
        vault.put('cost_report', 'binance', {'synthetic': True})
    plan = preview(client, adapter_id=ident)
    assert plan['local_data']['has_data'] and plan['local_data']['credentials'] > 0
    assert 'DO-NOT-EXPOSE' not in str(plan) and 'SHARED' not in str(client.get('/api/adapters').json())
    remove(client, adapter_id=ident)
    assert vault.get('adapter', ident) == installed
    assert vault.get('platform', platform_id)
    assert vault.get('secret', secret_key) is None and vault.get('job', native_job) is None
    assert [s['id'] for s in vault.all('snapshot')] == [foreign['id']]
    assert vault.get('secret', 'mail')['auth_code'] == 'SHARED'
    if platform_id == 'usmart':
        assert vault.get('config', 'usmart_mail') == shared
        assert vault.get('secret', 'mail').get('pdf_password') is None
        assert vault.get('secret', 'mail')['licaitong_pdf_password'] == 'LCT'
    if platform_id == 'licaitong':
        assert vault.get('secret', 'mail').get('licaitong_pdf_password') is None
        assert vault.get('secret', 'mail')['pdf_password'] == 'USMART'
    assert not next(p for p in client.get('/api/adapters').json()['installed'] if p['id'] == ident)['local_data']['has_data']


def test_changed_related_history_invalidates_confirmation(platform):
    vault, _, client, account, _, _ = platform
    plan = preview(client, adapter_id=IDENT)
    vault.put('quote_approval', 'late-approval', {'account_id': account})
    assert client.post('/api/imports/remove', json={'adapter_id': IDENT, 'revision': plan['revision']}).status_code == 409
    assert vault.get('account', account)
