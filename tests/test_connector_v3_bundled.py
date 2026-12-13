"""Normal bundled discovery/install using synthetic signing keys and vaults."""
import base64
from copy import deepcopy
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
import pytest

from backend.adapters.package import build_package, canonical, digest, read_json, read_signed_archive
from backend.adapters.registry import Registry
from backend.adapters.history import archive as historical_archive
from backend.app import create_app
from backend.connector_v3.tooling import load_files
from backend.models import Holding, Snapshot
from backend.portfolio import save_snapshot
from backend.vault import Vault
from tests.fixtures.legacy_archives import legacy_package


IDENT = 'org.folio.usmart'
SOURCE = Path(__file__).parents[1] / 'backend/connector_v3/packages/usmart'


@pytest.fixture
def bundled(tmp_path, monkeypatch):
    folder = tmp_path / 'bundled'
    folder.mkdir()
    key = Ed25519PrivateKey.generate()
    publisher = digest(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
    (folder / 'trust.json').write_bytes(canonical({'publisher': publisher}))
    files = load_files(SOURCE)
    raw = build_package(files, key)
    (folder / (IDENT + '.folio-adapter')).write_bytes(raw)
    # Keep a second, old-format bundled source as an ordinary historical fixture.
    old_files = read_signed_archive(legacy_package('org.folio.licaitong'))['files']
    (folder / 'org.folio.licaitong.folio-adapter').write_bytes(build_package(old_files, key))
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', folder)
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED', folder)
    vault = Vault(tmp_path / 'data', test_key=b'B' * 32)
    yield vault, folder, files, key, raw
    vault.db.close()


def client_for(vault):
    client = TestClient(create_app(vault, run_scheduler=False))
    return client


def enter(client):
    client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']


def install(client):
    preview = client.post('/api/adapters/official/' + IDENT, json={})
    assert preview.status_code == 200, preview.text
    value = preview.json()
    assert value['protocol_version'] == 3 and not value['migration']
    result = client.post('/api/adapters/install', json={'preview_id': value['preview_id'],
        'digest': value['digest'], 'permissions': value['permission_hash']})
    assert result.status_code == 200, result.text
    return value


def test_mixed_bundled_catalog_and_explicit_current_install(bundled):
    vault, folder, _, _, raw = bundled
    before = {p.name: digest(p.read_bytes()) for p in folder.iterdir()}
    with client_for(vault) as client:
        enter(client)
        catalog = client.get('/api/adapters').json()
        current = next(item for item in catalog['bundled'] if item['id'] == IDENT)
        old = next(item for item in catalog['bundled'] if item['id'] != IDENT)
        assert current['manifest']['protocol_version'] == 3 and not current.get('execution_retired')
        assert old['execution_retired']
        assert not catalog['installed'] and not vault.all('connector_package')
        value = install(client)
        installed = client.get('/api/adapters').json()['installed'][0]
        assert installed['id'] == IDENT and installed['update_channel'] == 'bundled'
        assert not installed.get('execution_retired')
        assert base64.b64decode(vault.get('connector_blob', value['digest'])['data']) == raw
        assert not vault.all('connector_connection') and not vault.all('secret')
        assert not vault.all('snapshot') and not vault.all('current')
    assert {p.name: digest(p.read_bytes()) for p in folder.iterdir()} == before


def test_bundled_update_checks_are_local_and_require_a_new_install_preview(bundled):
    vault, folder, files, key, _ = bundled
    with client_for(vault) as client:
        enter(client)
        old = install(client)
        initial = client.post('/api/adapters/' + IDENT + '/updates', json={})
        assert initial.status_code == 200 and not initial.json()['releases']
        updated = deepcopy(files)
        manifest = read_json(updated['manifest.json'])
        major, minor, patch = map(int, manifest['version'].split('.'))
        manifest['version'] = f'{major}.{minor}.{patch + 1}'
        updated['manifest.json'] = canonical(manifest)
        (folder / (IDENT + '.folio-adapter')).write_bytes(build_package(updated, key))
        result = client.post('/api/adapters/' + IDENT + '/updates', json={})
        assert result.status_code == 200, result.text
        release, = result.json()['releases']
        assert release['source'] == 'bundled' and release['version'] == manifest['version']
        assert vault.get('connector_package', IDENT)['active'] == old['digest']
        preview = client.post('/api/adapters/official/' + IDENT, json={})
        assert preview.status_code == 200, preview.text
        value = preview.json()
        assert value['digest'] == release['digest']
        assert vault.get('connector_package', IDENT)['active'] == old['digest']
        result = client.post('/api/adapters/install', json={'preview_id': value['preview_id'],
            'digest': value['digest'], 'permissions': value['permission_hash']})
        assert result.status_code == 200, result.text
        assert vault.get('connector_package', IDENT)['manifest']['version'] == manifest['version']
        assert not vault.all('snapshot') and not vault.all('secret')


def test_opening_native_history_with_current_bundle_does_not_install_or_migrate(bundled, monkeypatch):
    vault, _, _, _, _ = bundled
    save_snapshot(vault, Snapshot(source='usmart', account='Synthetic legacy history',
        as_of='2026-01-01T00:00:00Z', holdings=[Holding(symbol='SYNTH', name='Synthetic',
            currency='USD', quantity=2, value=20, cost=15)]))
    vault.put('config', 'usmart_mail', {'expected_account': 'Synthetic legacy history',
        'schedule': {'mode': 'interval', 'minutes': 60}})
    vault.put('secret', 'mail', {'auth_code': 'synthetic-auth', 'pdf_password': 'synthetic-document'})
    before = {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'current', 'account', 'config', 'secret')}

    def old_install(*args):
        pytest.fail('Startup must not install an old package in place of the current bundle')

    monkeypatch.setattr(Registry, 'bootstrap_official', old_install)
    with client_for(vault) as client:
        enter(client)
        assert client.get('/api/dashboard').status_code == 200
        assert not vault.all('adapter') and not vault.all('connector_package')
        assert not vault.all('connector_connection')
        assert all(vault.all(kind) == value for kind, value in before.items())


def test_legacy_installed_card_can_review_a_current_bundle_without_enabling_old_execution(bundled):
    vault, folder, _, key, _ = bundled
    old_files = read_signed_archive(legacy_package(IDENT))['files']
    old_raw = build_package(old_files, key)
    package = historical_archive(old_raw)
    vault.put('meta', 'identity_schema', 2)
    vault.put('meta', 'adapter_schema', 1)
    vault.put('adapter', IDENT, {'id': IDENT, 'manifest': package['manifest'], 'publisher': package['publisher'],
        'active': package['digest'], 'enabled': True, 'revision': 'synthetic-old',
        'versions': [{'digest': package['digest'], 'version': package['manifest']['version']}]})
    vault.put('adapter_blob', package['digest'], {'data': base64.b64encode(old_raw).decode()})
    with client_for(vault) as client:
        enter(client)
        item = client.get('/api/adapters').json()['installed'][0]
        assert item['execution_retired'] and item['bundled_upgrade']
        result = client.post('/api/adapters/' + IDENT + '/updates', json={})
        assert result.status_code == 200 and result.json()['releases'][0]['source'] == 'bundled'
        preview = client.post('/api/adapters/official/' + IDENT, json={})
        assert preview.status_code == 200, preview.text
        assert preview.json()['migration'] and preview.json()['protocol_version'] == 3
        assert not vault.all('connector_package')
        assert vault.get('adapter', IDENT)['active'] == package['digest']
