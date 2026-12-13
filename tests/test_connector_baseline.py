"""Frozen public/synthetic observations for the connector migration, never live data."""
import hashlib
import json
from pathlib import Path

import pytest

from backend.adapters.cli import load_files
from backend.adapters.package import inspect_package, read_json
from backend.adapters.runtime import parse_rules, parse_wasm
from backend.adapters.protocol import parse_result
from backend.adapters.legacy_desktop_data import parse_capture
from backend.licaitong_web import parse_page
from tests.fixtures.legacy_archives import LEGACY_PACKAGES

ROOT = Path(__file__).resolve().parents[1]
BASELINE = json.loads((Path(__file__).parent / 'fixtures/connector_baseline.json').read_text(encoding='utf-8'))


def normalized(value):
    return json.loads(json.dumps(value, default=lambda x: x.model_dump(mode='json') if hasattr(x, 'model_dump') else str(x)))


@pytest.mark.parametrize('sample', BASELINE['native'], ids=lambda x:x['name'])
def test_frozen_native_observation_preserves_unknowns_and_coverage(sample):
    if sample['name'] == 'licaitong_web':
        actual = parse_page(sample['input'])
        assert all(h.quantity is None and h.cost is None for h in actual['holdings'])
    else:
        actual = parse_capture(sample['input'], scope='cash' if sample['name']=='usmart_cash' else 'stocks')
    assert normalized(actual) == sample['expected']


@pytest.mark.parametrize('baseline', BASELINE['packages'], ids=lambda x:x['id'])
def test_frozen_release_samples_and_content(baseline,monkeypatch):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION','0.4.0')
    source = ROOT / baseline['source']
    if baseline['source'].startswith('backend/adapters/bundled/'):
        source=LEGACY_PACKAGES/source.name
    if source.is_file():
        package = inspect_package(source.read_bytes())
        assert package['digest'] == baseline['sha256']
        files, manifest = package['files'], package['manifest']
    else:
        files = load_files(source)
        assert {name:hashlib.sha256(data).hexdigest() for name,data in sorted(files.items())} == baseline['file_hashes']
        manifest = read_json(files['manifest.json'])
    assert manifest['version'] == baseline['version']
    for name, sample in baseline['samples'].items():
        assert read_json(files[name]) == sample
        def execute():
            content = files[manifest['parser']['entry']]
            payload = {**sample['input'], 'adapter_id': manifest['id']}
            raw = parse_wasm(content,payload) if manifest['parser']['kind']=='wasm' else parse_rules(read_json(content),payload)
            if isinstance(raw,dict) and 'error' in raw:
                raise ValueError('Rejected synthetic negative sample')
            return parse_result(raw,manifest.get('protocol_version',1))
        if sample.get('expect_error'):
            with pytest.raises((ValueError, KeyError)):
                execute()
        else:
            assert execute() == parse_result(sample['expected'],manifest.get('protocol_version',1))
