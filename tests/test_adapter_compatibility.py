"""Retired-reader compatibility remains historical, not current execution proof."""
import pytest

from backend.adapters.compatibility import software_compatibility
from tests.test_adapter_native_gates import local, install
from tests.fixtures.legacy_archives import LEGACY_PACKAGES


@pytest.fixture(autouse=True)
def historical_catalog(monkeypatch):
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', LEGACY_PACKAGES)
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED', LEGACY_PACKAGES)


def test_compatibility_available_before_install_after_install_and_after_uninstall(local):
    vault, engine, client = local
    registry = engine.adapters.registry
    ident = 'org.folio.usmart'
    bundled = next(p for p in client.get('/api/adapters').json()['bundled'] if p['id'] == ident)
    assert client.post('/api/adapters/official/' + ident, json={}).status_code == 410
    expected = bundled['software_compatibility']
    assert expected['historical'] and bundled['execution_retired']
    assert expected['verified_versions'][0]['version'] == 'V4.6.12'
    assert '现金' in expected['verified_versions'][0]['scope']
    assert '未复测' in expected['verified_versions'][1]['verification']
    assert 'software_compatibility' not in bundled['manifest']
    install(engine, ident)
    record = vault.get('adapter', ident)
    assert 'software_compatibility' not in record  # Historical metadata is displayed separately.
    assert client.get('/api/adapters').json()['installed'][0]['software_compatibility'] == expected
    registry.change(ident, 'uninstall', record['revision'])
    assert client.get('/api/adapters').json()['retained'][0]['software_compatibility'] == expected


def test_catalog_does_not_trust_stored_official_badge_for_host_compatibility(local):
    vault, engine, client = local
    registry = engine.adapters.registry
    install(engine, 'org.folio.usmart')
    record = vault.get('adapter', 'org.folio.usmart')
    record.update(publisher='untrusted', official=True)
    vault.put('adapter', record['id'], record)
    assert client.get('/api/adapters').json()['installed'][0]['software_compatibility'] is None
    assert software_compatibility('org.folio.usmart', trusted_official=False) is None
    assert software_compatibility('dev.example.usmart', trusted_official=True) is None


def test_unrecorded_browser_version_is_not_presented_as_verified(local):
    _, _, client = local
    catalog = client.get('/api/adapters').json()['bundled']
    browser = next(p for p in catalog if p['id'] == 'org.folio.licaitong')['software_compatibility']
    assert browser['software'] == 'Microsoft Edge' and browser['verified_versions'] == []
    assert '未记录' in browser['version_note']
    assert next(p for p in catalog if p['id'] == 'org.folio.binance')['software_compatibility'] is None
