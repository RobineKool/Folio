"""Read-only checks for the host's signed connector release resources."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def verify(root=ROOT):
    from backend.adapters.package import read_json
    from backend.adapters.schema import APP_VERSION
    from backend.connector_v3.host import HostBroker
    from backend.connector_v3.package import inspect_package, permission_digest
    from backend.connector_v3.tooling import load_files

    root = Path(root).resolve()
    record = read_json((root / 'packaging/connector-release.json').read_bytes())
    if record['format_version'] != 1 or record['status'] != 'release':
        raise ValueError('Unsupported connector release record')
    host_version = record['host_version']
    frontend = read_json((root / 'frontend/package.json').read_bytes())
    lock = read_json((root / 'frontend/package-lock.json').read_bytes())
    release_version = frontend['version']
    base, separator, candidate = release_version.partition('-rc.')
    if (base != APP_VERSION or base != host_version
            or (separator and (not candidate.isascii() or not candidate.isdecimal() or not 1 <= int(candidate) <= 65535))
            or lock['version'] != release_version or lock['packages']['']['version'] != release_version):
        raise ValueError('Host versions disagree')
    bundled = {'org.folio.usmart', 'org.folio.licaitong', 'org.folio.binance'}
    optional = {'org.folio.bybit.accounts'}
    rows = record['packages']
    if len(rows) != 4 or {item['id'] for item in rows} != bundled | optional:
        raise ValueError('Expected three bundled connectors and optional Bybit')
    trust = read_json((root / 'backend/adapters/bundled/trust.json').read_bytes())['publisher']
    actual_bundles = {path.stem for path in (root / 'backend/adapters/bundled').glob('*.folio-adapter')}
    if actual_bundles != bundled:
        raise ValueError('Bundled connector inventory differs')
    result = []
    for item in rows:
        expected_channel = 'bundled' if item['id'] in bundled else 'optional'
        expected_path = ('backend/adapters/bundled/' + item['id'] + '.folio-adapter' if expected_channel == 'bundled'
            else 'packaging/optional/bybit-accounts-' + item['version'] + '.folio-adapter')
        if item['channel'] != expected_channel or item['path'] != expected_path:
            raise ValueError('Connector release channel or path differs')
        path = (root / item['path']).resolve(strict=True)
        source = (root / item['source']).resolve(strict=True)
        if not path.is_relative_to(root) or not source.is_relative_to(root / 'backend/connector_v3/packages'):
            raise ValueError('Connector release path is outside the source tree')
        package = inspect_package(path.read_bytes(), host_version=host_version,
            host_capabilities={'workflow.v1', *HostBroker.capabilities})
        manifest, files = package.contents()
        if (manifest.id != item['id'] or manifest.version != item['version'] or package.digest != item['sha256']
                or package.publisher != item['publisher'] or package.publisher != trust
                or permission_digest(manifest) != item['permission_hash'] or manifest.min_app != item['min_app']
                or len(manifest.tests) != item['samples'] or files != load_files(source)):
            raise ValueError('Connector release bytes, declarations or sources disagree')
        result.append({'id': manifest.id, 'version': manifest.version, 'channel': item['channel'],
            'sha256': package.digest, 'samples': len(manifest.tests)})
    return {'host_version': host_version, 'status': record['status'], 'packages': result}


def license_files(root=ROOT):
    """Known notice names from verified bundled archives, never arbitrary paths."""
    from backend.adapters.package import read_signed_archive
    root = Path(root).resolve()
    record = verify(root)
    notices = {}
    for item in record['packages']:
        if item['channel'] != 'bundled':
            continue
        package = root / 'backend/adapters/bundled' / (item['id'] + '.folio-adapter')
        files = read_signed_archive(package.read_bytes())['files']
        for name in ('LICENSE', 'THIRD_PARTY_LICENSES.txt'):
            if name not in files:
                raise ValueError('Bundled connector is missing its license notices')
            notices['licenses/connectors/' + item['id'] + '/' + name] = files[name]
    return notices


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(verify(args.root), ensure_ascii=False))
