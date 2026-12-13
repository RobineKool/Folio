"""Ordinary upgrade requests against isolated synthetic data; no source reads."""
from copy import deepcopy
import base64

from fastapi.testclient import TestClient
import pytest

from backend.app import create_app
from backend.legacy_connectors import LegacyConnectorRetired
from backend.models import Holding, Snapshot
from backend.portfolio import save_snapshot
from backend.vault import Vault
from tests.fixtures.legacy_archives import LEGACY_PACKAGES,legacy_package


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', LEGACY_PACKAGES)
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED', LEGACY_PACKAGES)
    vault = Vault(tmp_path, test_key=b'L' * 32)
    vault.put('meta', 'identity_schema', 2)
    vault.put('meta', 'adapter_schema', 1)
    save_snapshot(vault, Snapshot(source='usmart', account='Synthetic', as_of='2026-10-01T00:00:00Z',
        holdings=[Holding(symbol='SYNTH', name='Synthetic', currency='USD', quantity=2, value=20, cost=15)]))
    vault.put('config', 'usmart_mail', {'expected_account': 'Synthetic', 'schedule': {'mode': 'interval', 'minutes': 60}})
    vault.put('job', 'usmart_mail', {'status': 'success', 'last_success': '2026-10-01T00:00:00Z'})
    vault.put('adapter_connection', 'old', {'id': 'old', 'adapter_id': 'dev.example.old', 'account_id': 'synthetic',
        'kind': 'api', 'revision': 'old-revision', 'verified': True, 'schedule': {'mode': 'interval', 'minutes': 60}})
    vault.put('secret', 'adapter:old', {'api_key': 'synthetic-key'})
    app = create_app(vault, run_scheduler=False)
    with TestClient(app) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        yield vault, app.state.engine, client
    vault.db.close()


def retained(vault):
    return {kind: deepcopy(vault.all(kind)) for kind in
        ('snapshot', 'current', 'override', 'config', 'job', 'adapter_connection', 'secret', 'event',
         'adapter', 'api_policy', 'policy_revoked')}


NATIVE = ['/api/' + name for name in ('usmart-desktop', 'usmart-desktop-cash', 'licaitong-web')]
RETIRED = [('GET', p) for p in NATIVE] + [
    ('POST', p + '/' + action) for p in NATIVE for action in ('start', 'confirm', 'cancel')
] + [('POST', p) for p in (
    '/api/import/usmart', '/api/import/licaitong', '/api/costs/binance/confirm',
    '/api/imports/preview', '/api/imports/commit', '/api/connections/adapters',
    '/api/connections/adapters/old', '/api/connections/adapters/old/credentials',
    '/api/connections/adapters/old/sync', '/api/connections/adapters/old/preview',
    '/api/connections/adapters/old/skip', '/api/adapters/policies/inspect',
    '/api/adapters/policies/inspect-url', '/api/adapters/policies/install')]


@pytest.mark.parametrize('method,path', RETIRED)
def test_old_urls_explain_upgrade_and_preserve_records(local, method, path):
    vault, _, client = local
    before = retained(vault)
    response = client.request(method, path)
    assert response.status_code == 410, response.text
    assert '旧版连接入口已停用' in response.json()['detail']
    assert retained(vault) == before


@pytest.mark.parametrize('path', NATIVE)
def test_old_disconnect_clears_only_binding_and_preserves_history(local, path):
    vault, _, client = local
    source = path.removeprefix('/api/').replace('-', '_')
    vault.put('secret', source, {'session': 'synthetic-session'})
    vault.put('config', source, {'schedule': {'mode': 'interval', 'minutes': 60}})
    vault.put('job', source, {'last_success': '2026-10-01T00:00:00Z', 'next_run': '2026-10-02T00:00:00Z'})
    history = {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'current', 'override', 'account')}
    for _ in range(2):
        response = client.delete(path)
        assert response.status_code == 200 and response.json()['history_retained']
        assert not vault.get('secret', source)
        assert vault.get('config', source)['schedule'] == {'mode': 'off', 'minutes': 60}
        assert vault.get('job', source) == {'last_success': '2026-10-01T00:00:00Z', 'next_run': None}
        assert all(vault.all(kind) == values for kind, values in history.items())
        assert vault.get('secret', 'adapter:old')


@pytest.mark.parametrize('source', ['binance_spot', 'usmart_mail', 'licaitong_web', 'usmart_desktop_cash'])
def test_core_runner_and_plan_cannot_execute_old_sources(local, source):
    vault, engine, client = local
    before = retained(vault)
    for action in (engine.trigger, engine.run):
        with pytest.raises(LegacyConnectorRetired):
            action(source, manual=True)
    assert client.post('/api/sync/' + source, json={}).status_code == 410
    assert client.post('/api/connections/' + source, json={}).status_code == 410
    assert retained(vault) == before
    assert [job['id'] for job in client.get('/api/connections').json()['jobs']] == ['fx']
    assert client.get('/api/connections/adapters').json()[0]['execution_retired']


def test_bundled_old_package_is_readable_but_cannot_be_installed(local):
    vault, _, client = local
    before = retained(vault)
    raw = legacy_package('org.folio.usmart')
    result = client.post('/api/adapters/inspect', files={'file': ('old.folio-adapter', raw)})
    assert result.status_code == 410, result.text
    assert client.post('/api/adapters/official/org.folio.usmart', json={}).status_code == 410
    assert client.post('/api/adapters/install', json={'preview_id': 'old-preview', 'digest': 'old', 'permissions': 'old'}).status_code == 410
    assert retained(vault) == before


def test_legacy_catalog_and_policy_exports_remain_readonly(local):
    from backend.adapters.policies import verify
    from backend.adapters.registry import official_key
    vault, _, client = local
    before = retained(vault)
    catalog = client.get('/api/adapters').json()
    assert catalog['bundled']
    assert all(item['execution_retired'] for item in catalog['bundled'])
    policies = client.get('/api/adapters/policies').json()
    assert policies
    for policy in policies:
        exported = client.get('/api/adapters/policies/' + policy['digest'] + '/export')
        assert exported.status_code == 200, exported.text
        assert verify(exported.content, official_key())['digest'] == policy['digest']
    assert retained(vault) == before


def test_old_package_can_be_disabled_exported_or_uninstalled_while_history_stays(local):
    from backend.adapters.history import archive
    vault, _, client = local
    # Prepare an existing, signed legacy record; do not run its parser or source.
    raw = legacy_package('org.folio.usmart')
    package = archive(raw)
    ident, version = package['manifest']['id'], package['manifest']['version']
    vault.put('adapter', ident, {'id': ident, 'manifest': package['manifest'], 'enabled': True,
        'active': package['digest'], 'publisher': package['publisher'], 'revision': 'historical-record',
        'versions': [{'version': version, 'digest': package['digest'], 'publisher': package['publisher']}]})
    vault.put('adapter_blob', package['digest'], {'data': base64.b64encode(raw).decode()})
    old = vault.get('adapter_connection', 'old')
    vault.put('adapter_connection', 'old', {**old, 'adapter_id': ident})
    vault.put('secret', 'mail', {'auth_code': 'shared-synthetic-auth', 'pdf_password': 'old-document'})
    history = {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'current', 'override', 'account')}
    item = client.get('/api/adapters').json()['installed'][0]
    assert item['execution_retired']
    before = retained(vault)
    for action in ('enable', 'rollback'):
        response = client.post('/api/adapters/' + ident + '/action', json={
            'action': action, 'revision': item['revision'], 'digest': package['digest']})
        assert response.status_code == 410, response.text
        assert retained(vault) == before
    assert client.get('/api/adapters/' + ident + '/export').content == raw
    response = client.post('/api/adapters/' + ident + '/action', json={'action': 'disable', 'revision': item['revision']})
    assert response.status_code == 200, response.text
    assert vault.get('adapter_connection', 'old')['schedule']['mode'] == 'off'
    assert vault.get('secret', 'adapter:old')
    current = vault.get('adapter', ident)
    response = client.post('/api/adapters/' + ident + '/action', json={'action': 'uninstall', 'revision': current['revision']})
    assert response.status_code == 200, response.text
    assert not vault.get('adapter_blob', package['digest']) and not vault.get('secret', 'adapter:old')
    assert vault.get('secret', 'mail') == {'auth_code': 'shared-synthetic-auth'}
    assert all(vault.all(kind) == values for kind, values in history.items())
    retained_item = client.get('/api/adapters').json()['retained'][0]
    assert retained_item['execution_retired'] and retained_item['missing']


def test_current_reads_guard_shared_mail_and_network_settings(local):
    vault, engine, client = local
    vault.put('connector_connection', 'mail-read', {'kind': 'mail'})
    engine.connectors.active['mail-read'] = {}
    before = retained(vault)
    try:
        assert client.post('/api/mail/connection', json={'username': 'synthetic@example.test', 'host': 'imap.qq.com'}).status_code == 409
        assert client.post('/api/credentials/mail', json={'auth_code': 'synthetic-auth'}).status_code == 409
        assert client.delete('/api/credentials/mail').status_code == 409
        assert client.post('/api/settings/binance-network', json={'mode': 'direct'}).status_code == 409
        assert retained(vault) == before
    finally:
        engine.connectors.active.clear()
    assert client.post('/api/mail/connection', json={'username': 'synthetic@example.test', 'host': 'imap.qq.com'}).status_code == 200
    assert client.post('/api/credentials/mail', json={'auth_code': 'synthetic-auth'}).status_code == 200
    assert client.post('/api/settings/binance-network', json={'mode': 'direct'}).status_code == 200


@pytest.mark.parametrize('source', ['licaitong', 'binance_stocks'])
@pytest.mark.parametrize('kind', ['manual', 'csv'])
def test_unbound_old_manual_sources_require_the_current_account_flow(local, source, kind):
    vault, _, client = local
    before = retained(vault)
    if kind == 'manual':
        response = client.post('/api/import/manual', json={
            'source': source, 'account': 'Synthetic old client', 'as_of': '2026-10-01T00:00:00Z',
            'holdings': [{'symbol': 'SYNTH', 'name': 'Synthetic', 'category': 'stock',
                          'currency': 'USD', 'quantity': '1', 'price': '10'}]})
    else:
        response = client.post('/api/import/csv', data={
            'source': source, 'account': 'Synthetic old client', 'as_of': '2026-10-01T00:00:00Z'},
            files={'file': ('synthetic.csv', b'symbol,name,category,currency,quantity,price\nSYNTH,Synthetic,stock,USD,1,10\n', 'text/csv')})
    assert response.status_code == 410, response.text
    assert '协议 3' in response.json()['detail']
    assert retained(vault) == before


def test_manual_update_of_retained_stock_history_does_not_rewrite_the_retired_baseline(local):
    vault, _, client = local
    saved = save_snapshot(vault, Snapshot(source='binance_stocks', account='Synthetic retained account',
        method='manual', as_of='2026-09-01T00:00:00Z',
        holdings=[Holding(symbol='SYNTH', name='Synthetic', category='stock', currency='USD', quantity='1', price='10')]))
    original = vault.get('snapshot', saved['id'])
    vault.put('baseline', 'stocks', original)
    response = client.post('/api/import/manual', json={
        'source': 'manual', 'account': 'ignored display name', 'account_id': original['account_id'],
        'partition_id': original.get('partition_id', 'holdings'), 'as_of': '2026-10-01T00:00:00Z',
        'holdings': [{'symbol': 'SYNTH', 'name': 'Synthetic', 'category': 'stock',
                      'currency': 'USD', 'quantity': '2', 'price': '10'}]})
    assert response.status_code == 200, response.text
    preview = response.json()
    assert vault.get('baseline', 'stocks') == original
    result = client.post('/api/import/commit/' + preview['preview_id'])
    assert result.status_code == 200, result.text
    assert vault.get('baseline', 'stocks') == original
    updated = vault.get('snapshot', result.json()['id'])
    assert updated['account_id'] == original['account_id']
    assert updated['account'] == original['account']
    assert updated['holdings'][0]['quantity'] == '2'


@pytest.mark.parametrize('currency,category', [('CNY', 'stock'), ('USD', 'cash')])
def test_retained_stock_account_keeps_its_original_inventory_domain(local, currency, category):
    vault, _, client = local
    saved = save_snapshot(vault, Snapshot(source='binance_stocks', account='Synthetic retained account',
        method='manual', as_of='2026-09-01T00:00:00Z',
        holdings=[Holding(symbol='SYNTH', name='Synthetic', category='stock', currency='USD', quantity='1', price='10')]))
    original = vault.get('snapshot', saved['id'])
    vault.put('baseline', 'stocks', original)
    before = retained(vault)
    response = client.post('/api/import/manual', json={
        'source': 'manual', 'account': 'ignored', 'account_id': original['account_id'],
        'partition_id': original.get('partition_id', 'holdings'), 'as_of': '2026-10-01T00:00:00Z',
        'holdings': [{'symbol': 'SYNTH', 'name': 'Synthetic', 'category': category,
                      'currency': currency, 'quantity': '2', 'price': '10'}]})
    assert response.status_code == 400, response.text
    assert retained(vault) == before
    assert vault.get('baseline', 'stocks') == original


def test_mail_authorization_clear_keeps_retained_document_passwords(local):
    vault, _, client = local
    vault.put('secret', 'mail', {'auth_code': 'synthetic-auth', 'pdf_password': 'synthetic-document'})
    assert client.delete('/api/credentials/mail').status_code == 200
    assert vault.get('secret', 'mail') == {'pdf_password': 'synthetic-document'}
    before = retained(vault)
    assert client.post('/api/credentials/binance', json={'api_key': 'synthetic-key'}).status_code == 410
    assert client.post('/api/credentials/mail', json={'pdf_password': 'new-document'}).status_code == 410
    assert retained(vault) == before


def test_reference_fx_schedule_still_saves_without_modifying_old_plans(local):
    vault, _, client = local
    old = vault.get('config', 'usmart_mail')
    response = client.post('/api/connections/fx', json={'schedule': {'mode': 'interval', 'minutes': 60}})
    assert response.status_code == 200, response.text
    assert vault.get('job', 'fx')['next_run']
    assert vault.get('config', 'usmart_mail') == old
    config = client.get('/api/connections').json()['jobs'][0]['config']
    assert set(config) == {'schedule'} and config['schedule']['minutes'] == 60


def test_retired_crypto_default_does_not_read_a_source_or_current_bundle(monkeypatch):
    from backend.connectors import Binance
    from backend.adapters.official import crypto_snapshot
    client = Binance.__new__(Binance)
    def no_source(*args, **kwargs):
        pytest.fail('An unpinned historical helper must stop before any source read')
    monkeypatch.setattr(client, 'check_permissions', no_source)
    with pytest.raises(LegacyConnectorRetired):client.crypto('binance_funding')
    with pytest.raises(LegacyConnectorRetired):crypto_snapshot(None, {}, ({}, None), 'synthetic')
