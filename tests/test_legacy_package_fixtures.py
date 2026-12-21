"""Original public archive provenance/signatures; no parser or source execution."""
import hashlib
import json
from pathlib import Path

import pytest

from backend.adapters.package import read_signed_archive
from backend.connector_v3.package import inspect_package
from backend.connector_v3.errors import ConnectorError


ROOT = Path(__file__).parent / 'fixtures'
ARCHIVES = ROOT / 'legacy_packages'
FILES = ['org.folio.usmart.folio-adapter', 'org.folio.licaitong.folio-adapter',
    'org.folio.binance.folio-adapter', 'trust.json', 'policies/binance.json']


@pytest.mark.parametrize('name', FILES)
def test_original_public_archive_bytes_match_the_frozen_index(name):
    index = json.loads((ARCHIVES / 'SHA256SUMS.json').read_text(encoding='utf-8'))
    assert index['format_version'] == 1 and set(index['files']) == set(FILES)
    data = (ARCHIVES / name).read_bytes()
    value = index['files'][name]
    assert len(data) == value['bytes'] and hashlib.sha256(data).hexdigest() == value['sha256']
    assert value['original_path'] == 'backend/adapters/bundled/' + name


@pytest.mark.parametrize('ident', ['org.folio.usmart', 'org.folio.licaitong', 'org.folio.binance'])
def test_original_archive_signature_and_digest_match_the_financial_baseline(ident):
    baseline = json.loads((ROOT / 'connector_baseline.json').read_text(encoding='utf-8'))
    original = next(item for item in baseline['packages'] if item['id'] == ident)
    raw = (ARCHIVES / (ident + '.folio-adapter')).read_bytes()
    package = read_signed_archive(raw)
    package['manifest'] = json.loads(package['files']['manifest.json'])
    with pytest.raises(ConnectorError):
        inspect_package(raw)
    trust = json.loads((ARCHIVES / 'trust.json').read_text(encoding='utf-8'))
    assert package['digest'] == original['sha256'] and package['publisher'] == trust['publisher']
    assert package['manifest']['id'] == ident and package['manifest']['version'] == original['version']
    assert package['manifest'].get('protocol_version', 1) in (1, 2)
