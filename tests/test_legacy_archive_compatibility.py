"""Normal 0.4 archive/history continuity on a simulated 0.5 host.

Only existing signed archives and isolated synthetic vaults are used. No parser,
source, real credentials or release signing key is executed or accessed.
"""
from copy import deepcopy
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from backend.adapters.history import archive
from backend.adapters.package import AdapterError, digest, inspect_package
from backend.adapters.registry import Registry
from backend.app import create_app
from backend.backup import export_backup, restore_backup
from backend.models import Holding, Snapshot
from backend.portfolio import save_snapshot
from backend.vault import Vault
from tests.test_adapter_native_gates import install
from tests.fixtures.legacy_archives import LEGACY_PACKAGES,legacy_package


@pytest.fixture(params=['usmart', 'licaitong', 'binance'])
def retained(request, tmp_path, monkeypatch):
    platform = request.param
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', LEGACY_PACKAGES)
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED', LEGACY_PACKAGES)
    ident = 'org.folio.' + platform
    vault = Vault(tmp_path / 'original', test_key=b'H' * 32)
    record = install(SimpleNamespace(vault=vault), ident)
    raw = legacy_package(ident)
    result = save_snapshot(vault, Snapshot(source=platform, account='Synthetic legacy history',
        as_of='2026-10-01T00:00:00Z', holdings=[Holding(symbol='SYNTH', name='Synthetic',
            currency='USD', quantity=2, value=20, cost=15)]))
    vault.put('baseline', platform, vault.get('snapshot', result['id']))
    vault.put('config', platform + '_mail', {'expected_account': 'Synthetic legacy history',
        'schedule': {'mode': 'interval', 'minutes': 60}})
    vault.put('secret', platform, {'api_key': 'synthetic-only', 'api_secret': 'synthetic-only'})

    def old_install(*args):
        pytest.fail('The current host must not bootstrap an old executable package')

    monkeypatch.setattr(Registry, 'bootstrap_official', old_install)
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.5.0')
    yield vault, ident, record, raw
    vault.db.close()


def enter(client):
    client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']


def financial_records(vault):
    return {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'baseline', 'account')}


def test_historical_archive_is_readable_without_extending_runtime_support(retained):
    _, _, record, raw = retained
    value = archive(raw)
    assert set(value) == {'raw', 'manifest', 'digest', 'publisher'}
    assert value['raw'] == raw and value['digest'] == digest(raw) == record['active']
    assert value['manifest'] == record['manifest']
    assert tuple(map(int, value['manifest']['max_app'].split('.'))) < (0, 5, 0)
    with pytest.raises(AdapterError):
        inspect_package(raw)


def test_catalog_and_export_preserve_old_bytes_while_execution_stays_retired(retained):
    vault, ident, record, raw = retained
    before = financial_records(vault)
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        enter(client)
        response = client.get('/api/adapters')
        assert response.status_code == 200, response.text
        catalog = response.json()
        item = next(item for item in catalog['installed'] if item['id'] == ident)
        assert item['execution_retired'] and not item['missing']
        assert item['manifest'] == record['manifest']
        assert next(item for item in catalog['bundled'] if item['id'] == ident)['execution_retired']
        exported = client.get('/api/adapters/' + ident + '/export')
        assert exported.status_code == 200 and exported.content == raw
        assert digest(exported.content) == record['active']
        assert client.post('/api/adapters/official/' + ident, json={}).status_code == 410
        assert client.post('/api/adapters/' + ident + '/action',
            json={'action': 'enable', 'revision': record['revision']}).status_code == 410
        assert client.get('/api/dashboard').json()['net'] == '20'
        assert financial_records(vault) == before


def test_portable_backup_restores_legacy_finances_and_metadata_without_authority(retained, tmp_path):
    original, ident, record, _ = retained
    before = financial_records(original)
    data = export_backup(original, 'synthetic-backup-password')
    target = Vault(tmp_path / 'restored', test_key=b'J' * 32)
    try:
        result = restore_backup(target, data, 'synthetic-backup-password')
        assert result['restored'] > 0 and financial_records(target) == before
        restored = target.get('adapter', ident)
        assert restored['manifest'] == record['manifest']
        assert restored['active'] == record['active'] and restored['versions'] == record['versions']
        assert not restored['enabled'] and restored['permissions'] is None
        assert restored['revision'] != record['revision']
        assert target.all('secret') == [] and target.all('adapter_blob') == []
        assert target.get('config', ident.removeprefix('org.folio.') + '_mail')['schedule']['mode'] == 'off'
        with TestClient(create_app(target, run_scheduler=False)) as client:
            enter(client)
            assert client.get('/api/dashboard').json()['net'] == '20'
            catalog = client.get('/api/adapters').json()
            item = next(item for item in catalog['installed'] if item['id'] == ident)
            assert item['execution_retired'] and item['missing'] and not item['enabled']
            assert not target.all('connector_package') and not target.all('connector_connection')
            assert financial_records(target) == before
        assert restore_backup(target, data, 'synthetic-backup-password')['restored'] == 0
        assert financial_records(original) == before
    finally:
        target.db.close()


@pytest.mark.parametrize('host_version', ['0.4.0', '0.5.0'])
@pytest.mark.parametrize('bundled_files', [True, False])
def test_opening_native_history_never_bootstraps_or_requires_a_package(retained, monkeypatch, host_version, bundled_files, tmp_path):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', host_version)
    if not bundled_files:
        monkeypatch.setattr('backend.adapters.registry.BUNDLED', tmp_path / 'no-package-files')
    vault, ident, record, _ = retained
    vault.delete('adapter', ident)
    vault.delete('adapter_blob', record['active'])
    before = financial_records(vault)
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        enter(client)
        assert client.get('/api/dashboard').json()['net'] == '20'
        assert vault.get('meta', 'adapter_schema') == 1
        assert not vault.all('adapter') and not vault.all('connector_package')
        assert not vault.all('connector_connection')
        assert [job['id'] for job in client.app.state.engine.list()] == ['fx']
        assert financial_records(vault) == before


@pytest.mark.parametrize('action', ['disable', 'uninstall'])
def test_retained_metadata_lifecycle_keeps_history_on_05(retained, action):
    vault, ident, record, _ = retained
    before = financial_records(vault)
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        enter(client)
        response = client.post('/api/adapters/' + ident + '/action',
            json={'action': action, 'revision': record['revision']})
        assert response.status_code == 200, response.text
        assert not vault.get('adapter', ident)['enabled']
        assert bool(vault.get('adapter_blob', record['active'])) == (action == 'disable')
        assert client.get('/api/dashboard').json()['net'] == '20'
        assert financial_records(vault) == before
