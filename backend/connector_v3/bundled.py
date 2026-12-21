"""Offline discovery of current protocol packages shipped with the host."""
from pathlib import Path
import re

from ..adapters.package import read_json, read_signed_archive
from ..adapters.schema import APP_VERSION, version
from .errors import ConnectorError
from .package import inspect_package


def retired_method(adapter_id, method):
    """An old signed archive can still be installed or restored from backup."""
    from ..legacy_connectors import RETIRED_METHODS
    return (adapter_id, method) in RETIRED_METHODS


def retired_operations(manifest):
    retired=set()
    active=set()
    for key,method in manifest.methods.items():
        operations=retired if retired_method(manifest.id,key) else active
        operations.update(method.operations)
    return retired-active


RELEASE_FILE = Path(__file__).resolve().parents[2] / 'packaging' / 'connector-release.json'


def release_entries(record):
    """Distribution selects membership only. It cannot grant signing authority."""
    if record.get('format_version') != 1 or record.get('status') != 'release':
        raise ValueError('Unsupported connector release record')
    entries = {}
    for row in record['packages']:
        ident = row['id']
        if ident in entries or not re.fullmatch(r'org\.folio\.[a-z0-9][a-z0-9_.-]*', ident):
            raise ValueError('Invalid or duplicate release ID')
        if row['channel'] == 'bundled':
            valid = row['path'] == f'backend/adapters/bundled/{ident}.folio-adapter'
        elif row['channel'] == 'optional':
            valid = re.fullmatch(r'packaging/optional/[a-zA-Z0-9_.-]+-' + re.escape(row['version']) + r'\.folio-adapter', row['path'])
        else:
            valid = False
        if not valid:
            raise ValueError('Connector release channel or path differs')
        entries[ident] = row
    return entries


def catalog_ids():
    if not RELEASE_FILE.is_file():
        return set()
    entries = release_entries(read_json(RELEASE_FILE.read_bytes()))
    return {ident for ident, row in entries.items() if row['channel'] == 'bundled'}


def _read_release(ident):
    from ..adapters.archive_registry import BUNDLED, official_key
    from ..legacy_connectors import LegacyConnectorRetired

    path = BUNDLED / (ident + '.folio-adapter')
    if not path.is_file():
        return None
    raw = path.read_bytes()
    archive = read_signed_archive(raw)
    document = read_json(archive['files']['manifest.json'])
    if document.get('id') != ident:
        raise ConnectorError('PACKAGE')
    if document.get('protocol_version') != 3:
        raise LegacyConnectorRetired()
    package = inspect_package(raw, host_version=APP_VERSION)
    manifest, _ = package.contents()
    if package.publisher != official_key():
        raise ConnectorError('PACKAGE')
    return package, manifest


def for_install(ident):
    return _read_release(ident) if ident in catalog_ids() else None


def packages():
    from ..legacy_connectors import LegacyConnectorRetired

    result = {}
    for ident in sorted(catalog_ids()):
        try:
            item = _read_release(ident)
        except LegacyConnectorRetired:
            continue  # Displayed by the read-only archive catalog.
        if item:
            result[ident] = item
    return result


def catalog(service, releases):
    return [{'id': ident, 'manifest': service._ui_manifest(manifest), 'official': True,
        'publisher': package.publisher, 'digest': package.digest, 'update_channel': 'bundled',
        'local_data': service.local_data(ident)} for ident, (package, manifest) in releases.items()]


def updates(service, ident):
    release = packages().get(ident)
    if not release:
        return {'releases': [], 'message': '请通过导入适配包检查已下载的新版本。'}
    package, manifest = release
    record = service.vault.get('connector_package', ident) or service.vault.get('adapter', ident)
    if not record:
        raise ConnectorError('NOT_FOUND')
    if any(item['version'] == manifest.version and item['digest'] != package.digest for item in record['versions']):
        raise ConnectorError('PACKAGE')
    newer = version(manifest.version) > version(record['manifest']['version'])
    return {'channel': 'bundled', 'releases': [{'id': ident, 'version': manifest.version,
        'digest': package.digest, 'source': 'bundled'}] if newer else [],
        'message': '发现应用随附的新版，检查并确认后安装。' if newer else '当前应用随附的此包没有更高版本。此检查只读取本机随附文件。'}
