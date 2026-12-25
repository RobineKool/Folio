"""Normal release assembly with a synthetic publisher, never the release key."""
import runpy
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PrivateFormat, PublicFormat, NoEncryption

from backend.adapters.package import build_package, canonical, digest, read_json
from backend.adapters.schema import APP_VERSION
from backend.connector_v3.package import inspect_package
from backend.connector_v3.tooling import load_files


ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize('state', ['next_version', 'identical_version', 'changed_without_version_increment', 'missing_capability'])
def test_optional_builder_preserves_identity_immutable_versions_and_exclusive_output(tmp_path, monkeypatch, state):
    root = tmp_path / 'source'
    files = load_files(ROOT / 'backend/connector_v3/packages/bybit')
    key = Ed25519PrivateKey.generate()
    publisher = digest(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
    raw = build_package(files, key)
    manifest = read_json(files['manifest.json'])
    source = root / 'backend/connector_v3/packages/bybit'
    for name, content in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    previous = manifest['version'] if state not in ('next_version', 'missing_capability') else '2.0.2'
    recorded = digest(raw)
    if state == 'changed_without_version_increment':
        changed = {**manifest, 'description': manifest['description'] + ' Updated release description.'}
        (source / 'manifest.json').write_bytes(canonical(changed))
    elif state == 'missing_capability':
        changed = {**manifest, 'required_host_capabilities': [c for c in manifest['required_host_capabilities'] if c != 'http.response_errors.v1']}
        (source / 'manifest.json').write_bytes(canonical(changed))
    (root / 'packaging').mkdir()
    (root / 'packaging/connector-release.json').write_bytes(canonical({'packages': [
        {'id': manifest['id'], 'version': previous, 'sha256': recorded}]}))
    key_path = tmp_path / 'synthetic-release-test.key'
    key_path.write_bytes(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    output = tmp_path / 'optional.folio-adapter'
    main = runpy.run_path(str(ROOT / 'packaging/build_bybit.py'))['main']
    monkeypatch.setitem(main.__globals__, 'ROOT', root)
    monkeypatch.setitem(main.__globals__, 'official_key', lambda: publisher)
    monkeypatch.setattr('backend.adapters.trust.policy', lambda: {'publisher':publisher})
    samples = []
    # Actual original sample replay was checked separately against the archived
    # release bytes. This test verifies assembly/immutability before that hook.
    monkeypatch.setitem(main.__globals__, 'test_package', lambda package: samples.append(package.digest))
    monkeypatch.setattr(sys, 'argv', ['build_bybit.py', '--key', str(key_path), '--output', str(output)])
    if state == 'changed_without_version_increment':
        with pytest.raises(ValueError, match='immutable'):
            main()
        assert not output.exists() and samples == []
        return
    if state == 'missing_capability':
        from backend.connector_v3.errors import ConnectorError
        with pytest.raises(ConnectorError, match='COMPATIBILITY'):
            main()
        assert not output.exists() and samples == []
        return
    main()
    assert output.read_bytes() == raw and samples == [recorded]
    package = inspect_package(output.read_bytes(), host_version=APP_VERSION)
    actual, contents = package.contents()
    assert actual.id == 'org.folio.bybit.accounts' and actual.protocol_version == 3
    assert package.publisher == publisher and contents == files
    with pytest.raises(FileExistsError):
        main()
    assert output.read_bytes() == raw
