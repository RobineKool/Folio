"""Normal bundled discovery/install using synthetic signing keys and vaults."""
import base64
from copy import deepcopy
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
import pytest

from backend.adapters.package import build_package, canonical, digest, read_json, read_signed_archive
from backend.app import create_app
from backend.connector_v3.tooling import load_files
from backend.connector_v3.package import permission_digest
from backend.connector_v3.schema import WireManifest
from backend.models import Holding, Snapshot
from backend.portfolio import save_snapshot
from backend.vault import Vault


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
    (folder / 'unlisted.folio-adapter').write_bytes(b'invalid file outside catalog')
    publication = tmp_path / 'connector-release.json'
    def publish(data):
        manifest = WireManifest.model_validate(read_json(read_signed_archive(data)['files']['manifest.json']))
        publication.write_bytes(canonical({'format_version':1, 'status':'release', 'packages':[{
            'id':IDENT, 'channel':'bundled','publisher':publisher, 'version':manifest.version,'sha256':digest(data),
            'permission_hash':permission_digest(manifest),
            'path':'backend/adapters/bundled/'+IDENT+'.folio-adapter'}]}))
    publish(raw)
    monkeypatch.setattr('backend.connector_v3.bundled.RELEASE_FILE',publication)
    monkeypatch.setattr('backend.adapters.trust.BUNDLED', folder)
    vault = Vault(tmp_path / 'data', test_key=b'B' * 32)
    vault.publish = publish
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
    assert value['protocol_version'] == 3 and 'migration' not in value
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
        assert current['manifest']['protocol_version'] == 3 and not current.get('execution_retired')
        assert len(catalog['bundled'])==1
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
        release=build_package(updated,key)
        (folder / (IDENT + '.folio-adapter')).write_bytes(release)
        vault.publish(release)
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
