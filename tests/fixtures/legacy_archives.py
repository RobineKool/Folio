"""Prepare ordinary retained package records without installing/running them.

Inputs are existing signed historical bytes, or the same ordinary historical
contents signed by a synthetic test publisher for migration continuity.
"""
import base64
import hashlib
import json
from pathlib import Path

from backend.adapters.history import archive
from backend.adapters.registry import OFFICIAL, permission_hash
from backend.adapters import registry


LEGACY_PACKAGES = Path(__file__).with_name('legacy_packages')


def bybit_203_manifest():
    from backend.adapters.package import read_json, read_signed_archive
    path = Path(__file__).parents[2] / 'packaging/optional/bybit-accounts-2.0.3.folio-adapter'
    return read_json(read_signed_archive(path.read_bytes())['files']['manifest.json'])


def frozen_file(name):
    """Read a known original fixture, independently of current release bundles."""
    index = json.loads((LEGACY_PACKAGES / 'SHA256SUMS.json').read_text(encoding='utf-8'))
    expected = index['files'][name]
    data = (LEGACY_PACKAGES / name).read_bytes()
    assert len(data) == expected['bytes'] and hashlib.sha256(data).hexdigest() == expected['sha256']
    return data


def legacy_package(ident):
    return frozen_file(ident + '.folio-adapter')


def historical_parser_package(ident):
    """Inspect original normal samples under their declared historical host."""
    import pytest
    from backend.adapters.package import inspect_package
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')
        return inspect_package(legacy_package(ident))


def retain_legacy_archive(vault, raw):
    package = archive(raw)
    manifest, ident = package['manifest'], package['manifest']['id']
    record = {'id': ident, 'manifest': manifest, 'publisher': package['publisher'],
        'active': package['digest'], 'enabled': True, 'permissions': permission_hash(manifest),
        'revision': 'synthetic-retained-release', 'official': package['publisher'] == registry.official_key(),
        'versions': [{'version': manifest['version'], 'digest': package['digest'],
            'publisher': package['publisher']}]}
    vault.put('adapter', ident, record)
    vault.put('adapter_blob', package['digest'], {'data': base64.b64encode(raw).decode()})
    platform = next((key for key, value in OFFICIAL.items() if value == ident), ident)
    if not vault.get('platform', platform):
        vault.put('platform', platform, {'id': platform, 'name': manifest['name'], 'adapter_id': ident})
    return package
