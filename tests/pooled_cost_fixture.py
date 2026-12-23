"""Exercise the generic activity protocol with a test-only, independently named package."""
from pathlib import Path

import pytest

from backend.adapters.package import canonical, read_signed_archive, read_json
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_binance import mock_exchange

ARCHIVE = Path(__file__).parent / 'fixtures/connector_packages/binance-2.3.0.folio-adapter'
IDENT = 'dev.example.historical_costs'


def package_files(ident=IDENT):
    files = read_signed_archive(ARCHIVE.read_bytes())['files']
    manifest = read_json(files['manifest.json'])
    # Keep the test Wasm's pooled activity workflow, with a fresh current-protocol
    # declaration. Never edit the archive or allow its retired publisher in production.
    manifest.update(id=ident, name='合成成本来源')
    for method in manifest['methods'].values():
        proof = method['proof']
        for scope in proof['scopes'].values():
            for field in ('assets', 'unique', 'operation', 'catalog', 'quantity', 'symbol'):
                assert not scope.pop(field)
            scope['unknown_currency'] = 'USD'
        if 'activity' in proof:
            proof['activity']['settlement_market'] = 'crypto'
    return {**files, 'manifest.json': canonical(manifest)}


def manifest():
    return Manifest.model_validate(read_json(package_files()['manifest.json']))


@pytest.fixture
def api(monkeypatch):
    return mock_exchange(monkeypatch, manifest())
