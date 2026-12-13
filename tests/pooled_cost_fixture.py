"""Exercise the generic activity protocol with a test-only, independently named package."""
from pathlib import Path

import pytest

from backend.adapters.package import canonical, read_signed_archive, read_json
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_binance import mock_exchange

ARCHIVE = Path(__file__).parent / 'fixtures/connector_packages/binance-2.3.0.folio-adapter'
IDENT = 'dev.example.historical_costs'


def package_files():
    files = read_signed_archive(ARCHIVE.read_bytes())['files']
    manifest = read_json(files['manifest.json'])
    manifest.update(id=IDENT, name='合成成本来源')
    return {**files, 'manifest.json': canonical(manifest)}


def manifest():
    return Manifest.model_validate(read_json(package_files()['manifest.json']))


@pytest.fixture
def api(monkeypatch):
    return mock_exchange(monkeypatch, manifest())
