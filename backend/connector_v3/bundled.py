"""Offline discovery of current protocol packages shipped with the host."""
from ..adapters.package import read_json, read_signed_archive
from ..adapters.schema import APP_VERSION, version
from .errors import ConnectorError
from .package import inspect_package


def retired_method(adapter_id, method):
    """An old signed archive can still be installed or restored from backup."""
    from .migration import RETIRED_METHODS
    return (adapter_id, method) in RETIRED_METHODS


def retired_operations(manifest):
    retired=set()
    active=set()
    for key,method in manifest.methods.items():
        operations=retired if retired_method(manifest.id,key) else active
        operations.update(method.operations)
    return retired-active


def packages():
    from ..adapters.archive_registry import BUNDLED, OFFICIAL, official_key
    result = {}
    for path in sorted(BUNDLED.glob('*.folio-adapter')):
        raw = path.read_bytes()
        archive = read_signed_archive(raw)
        document = read_json(archive['files']['manifest.json'])
        if document.get('protocol_version') != 3:
            continue
        package = inspect_package(raw, host_version=APP_VERSION)
        manifest, _ = package.contents()
        if (manifest.id not in OFFICIAL.values() or path.stem != manifest.id
                or package.publisher != official_key()):
            raise ConnectorError('PACKAGE')
        result[manifest.id] = (package, manifest)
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
