"""Original public archive provenance/signatures; no parser or source execution."""
import hashlib
import json
from pathlib import Path

import pytest

from backend.adapters.history import archive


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
    package = archive((ARCHIVES / (ident + '.folio-adapter')).read_bytes())
    trust = json.loads((ARCHIVES / 'trust.json').read_text(encoding='utf-8'))
    assert package['digest'] == original['sha256'] and package['publisher'] == trust['publisher']
    assert package['manifest']['id'] == ident and package['manifest']['version'] == original['version']
    assert package['manifest']['protocol_version'] in (1, 2)
    assert tuple(map(int, package['manifest']['max_app'].split('.'))) < (0, 5, 0)
