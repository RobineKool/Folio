"""Actual candidate resources, without overriding the production bundle path."""
import runpy
import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.adapters.history import archive
from backend.adapters.package import digest, read_signed_archive
from backend.adapters.schema import APP_VERSION
from backend.app import create_app
from backend.vault import Vault
from backend.connector_v3.package import inspect_package
from tests.fixtures.legacy_archives import legacy_package, retain_legacy_archive


ROOT = Path(__file__).parents[1]


def release_record():
    return runpy.run_path(str(ROOT / 'packaging/connector_release.py'))['verify'](ROOT)


@pytest.mark.parametrize('ident',['org.folio.usmart','org.folio.licaitong','org.folio.binance','org.folio.bybit.accounts'])
def test_tracked_source_blobs_reproduce_existing_signed_payloads(ident):
    """A correct working copy alone cannot prove a fresh Git checkout works."""
    record=json.loads((ROOT/'packaging/connector-release.json').read_text(encoding='utf-8'))
    item=next(row for row in record['packages'] if row['id']==ident)
    package=inspect_package((ROOT/item['path']).read_bytes())
    _,files=package.contents()
    for name,expected in files.items():
        relative=(Path(item['source'])/name).as_posix()
        result=subprocess.run(['git','show',':'+relative],cwd=ROOT,capture_output=True,check=True,timeout=10)
        assert digest(result.stdout)==digest(expected),relative


def test_candidate_versions_signed_bytes_sources_and_distribution_channels_agree():
    record = release_record()
    assert record['host_version'] == APP_VERSION == '0.6.0'
    assert sum(item['samples'] for item in record['packages']) == 35
    assert {item['id'] for item in record['packages'] if item['channel'] == 'bundled'} == {
        'org.folio.usmart', 'org.folio.licaitong', 'org.folio.binance'}
    assert [item['id'] for item in record['packages'] if item['channel'] == 'optional'] == ['org.folio.bybit.accounts']


def test_installer_notices_are_the_exact_signed_bundled_license_bytes():
    notices = runpy.run_path(str(ROOT / 'packaging/connector_release.py'))['license_files'](ROOT)
    assert len(notices) == 6
    for ident in ('org.folio.usmart', 'org.folio.licaitong', 'org.folio.binance'):
        files = read_signed_archive((ROOT / 'backend/adapters/bundled' / (ident + '.folio-adapter')).read_bytes())['files']
        for name in ('LICENSE', 'THIRD_PARTY_LICENSES.txt'):
            assert notices['licenses/connectors/' + ident + '/' + name] == files[name]
    assert not any('bybit' in name for name in notices)


def test_actual_bundled_packages_install_only_after_review_and_remain_empty(tmp_path):
    vault = Vault(tmp_path, test_key=b'R' * 32)
    expected = {item['id']: item for item in release_record()['packages'] if item['channel'] == 'bundled'}
    try:
        with TestClient(create_app(vault, run_scheduler=False)) as client:
            client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
            catalog = client.get('/api/adapters').json()
            assert {item['id'] for item in catalog['bundled']} == set(expected)
            assert all(item['manifest']['protocol_version'] == 3 and not item.get('execution_retired') for item in catalog['bundled'])
            assert catalog['installed'] == [] and vault.all('connector_package') == []
            for ident, item in expected.items():
                response = client.post('/api/adapters/official/' + ident, json={})
                assert response.status_code == 200, response.text
                preview = response.json()
                assert preview['protocol_version'] == 3 and not preview['migration']
                assert preview['digest'] == item['sha256'] and preview['manifest']['version'] == item['version']
                assert not vault.get('connector_package', ident)
                response = client.post('/api/adapters/install', json={'preview_id': preview['preview_id'],
                    'digest': preview['digest'], 'permissions': preview['permission_hash']})
                assert response.status_code == 200, response.text
                exported = client.get('/api/adapters/' + ident + '/export')
                assert exported.status_code == 200 and digest(exported.content) == item['sha256']
            assert {item['id'] for item in client.get('/api/adapters').json()['installed']} == set(expected)
            assert set(client.get('/api/dashboard').json()['installed_adapters']) == set(expected)
            assert not vault.all('snapshot') and not vault.all('current') and not vault.all('secret')
            assert not vault.all('account') and not vault.all('connector_connection')
    finally:
        vault.db.close()


@pytest.mark.parametrize('ident', ['org.folio.usmart', 'org.folio.licaitong', 'org.folio.binance'])
def test_actual_new_bundle_does_not_silently_migrate_a_retained_old_record(tmp_path, ident):
    vault = Vault(tmp_path, test_key=b'H' * 32)
    original = legacy_package(ident)
    retain_legacy_archive(vault, original)
    before = vault.get('adapter', ident)
    try:
        with TestClient(create_app(vault, run_scheduler=False)) as client:
            client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
            catalog = client.get('/api/adapters').json()
            old = next(item for item in catalog['installed'] if item['id'] == ident)
            assert old['execution_retired'] and old['bundled_upgrade']
            current = next(item for item in catalog['bundled'] if item['id'] == ident)
            assert current['manifest']['protocol_version'] == 3 and not current.get('execution_retired')
            assert client.get('/api/adapters/' + ident + '/export').content == original
            assert archive(original)['digest'] == before['active']
            assert vault.get('adapter', ident) == before and not vault.all('connector_package')
            assert not vault.all('connector_connection') and not vault.all('secret')
    finally:
        vault.db.close()
