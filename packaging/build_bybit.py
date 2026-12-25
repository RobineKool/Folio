"""Build the optional protocol 3 Bybit package with the release identity."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from backend.adapters.package import build_package, canonical, digest, read_json
from backend.adapters.trust import official_key
from backend.adapters.schema import APP_VERSION, version
from backend.connector_v3.host import HostBroker
from backend.connector_v3.package import inspect_package, validate_declarations
from backend.connector_v3.tooling import load_files, test_package


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', required=True, help='Existing public-release private key, outside this repository')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    key_path = Path(args.key).resolve()
    if key_path.is_relative_to(ROOT):
        raise ValueError('Keep the release private key outside the repository.')
    key = Ed25519PrivateKey.from_private_bytes(key_path.read_bytes())
    publisher = digest(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))
    if publisher != official_key():
        raise ValueError('The key does not match the public-release trust identity.')
    files = load_files(ROOT / 'backend/connector_v3/packages/bybit')
    manifest = read_json(files['manifest.json'])
    if manifest['id'] != 'org.folio.bybit.accounts':
        raise ValueError('Unexpected optional package identity.')
    data = build_package(files, key)
    package = inspect_package(data, host_version=APP_VERSION)
    parsed_manifest, _ = package.contents()
    validate_declarations(parsed_manifest, host_capabilities={'workflow.v1', *HostBroker.capabilities})
    release = read_json((ROOT / 'packaging/connector-release.json').read_bytes())
    previous = next(item for item in release['packages'] if item['id'] == manifest['id'])
    if (version(manifest['version']) < version(previous['version']) or
            manifest['version'] == previous['version'] and digest(data) != previous['sha256']):
        raise ValueError('Released versions are immutable; increment the source version before changing bytes.')
    test_package(package)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream:
        stream.write(data)
    print(canonical({'id': manifest['id'], 'version': manifest['version'],
                     'publisher': publisher, 'sha256': digest(data),
                     'samples': len(manifest['tests'])}).decode())


if __name__ == '__main__':
    main()
