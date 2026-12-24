"""Offline discovery of current protocol packages shipped with the host."""
from pathlib import Path
import re

from ..adapters.package import read_json
from ..adapters.schema import APP_VERSION, version
from .errors import ConnectorError
from .package import inspect_package


RELEASE_FILE = Path(__file__).resolve().parents[2] / 'packaging' / 'connector-release.json'


def _entry(row):
    ident = row['id']
    if not re.fullmatch(r'org\.folio\.[a-z0-9][a-z0-9_.-]*', ident):
        raise ValueError('Invalid release ID')
    if row['channel'] == 'bundled':
        valid = row['path'] == f'backend/adapters/bundled/{ident}.folio-adapter'
    elif row['channel'] == 'optional':
        valid = re.fullmatch(r'packaging/optional/[a-zA-Z0-9_.-]+-' + re.escape(row['version']) + r'\.folio-adapter', row['path'])
    else:
        valid = False
    if not valid:
        raise ValueError('Connector release channel or path differs')
    return ident


def release_entries(record, *, strict=True, issues=None):
    """Strict for packaging. At runtime quarantine every occurrence of an ambiguous ID."""
    from collections import Counter
    if (not isinstance(record, dict) or record.get('format_version') != 1
            or record.get('status') != 'release' or not isinstance(record.get('packages'), list)):
        raise ValueError('Unsupported connector release record')
    entries = {}
    rows = record['packages']
    counts = Counter(r['id'] for r in rows if isinstance(r,dict) and isinstance(r.get('id'),str))
    for i, row in enumerate(rows, 1):
        try:
            ident = _entry(row)
            if counts[ident] != 1:
                raise ValueError('Duplicate release ID')
            if strict:
                for field in ('sha256','permission_hash','publisher'):
                    if not re.fullmatch('[a-f0-9]{64}', row[field]):
                        raise ValueError('Invalid release digest')
                version(row['version'])
            entries[ident] = row
        except (KeyError, TypeError, ValueError):
            if strict:
                raise ValueError('Invalid or duplicate release entry') from None
            if issues is not None:
                issues.append(f'发布清单第 {i} 项无效或重复，已隔离。')
    return entries


def _bundled(issues=None):
    try:
        if not RELEASE_FILE.is_file():
            return {}
        entries = release_entries(read_json(RELEASE_FILE.read_bytes()), strict=False, issues=issues)
        return {k:r for k,r in entries.items() if r['channel'] == 'bundled'}
    except (ValueError, OSError, RecursionError):
        if issues is not None:
            issues.append('随附目录无法读取，请检查安装文件。已安装的平台仍可单独核验。')
        return {}


def catalog_ids():
    return set(_bundled())


def _read_release(ident, row):
    from ..adapters.trust import BUNDLED, official_key
    from .package import permission_digest
    path = BUNDLED / (ident + '.folio-adapter')
    if path.is_symlink() or not path.is_file():
        raise ConnectorError('PACKAGE')
    package = inspect_package(path.read_bytes(), host_version=APP_VERSION)
    manifest, _ = package.contents()
    if (manifest.id != ident or package.publisher != official_key() or package.digest != row.get('sha256')
            or manifest.version != row.get('version') or package.publisher != row.get('publisher')
            or permission_digest(manifest) != row.get('permission_hash')):
        raise ConnectorError('PACKAGE')
    return package, manifest


def for_install(ident):
    row = _bundled().get(ident)
    return _read_release(ident, row) if row else None


def packages(issues=None):
    result = {}
    for ident, row in sorted(_bundled(issues).items()):
        try:
            result[ident] = _read_release(ident, row)
        except (ConnectorError, OSError, ValueError):
            if issues is not None:
                issues.append(f'{ident} 随附文件缺失或核验未通过，已隔离。')
    return result


def catalog(service, releases, counts):
    return [{'id': ident, 'manifest': service._ui_manifest(manifest), 'official': True,
        'publisher': package.publisher, 'digest': package.digest, 'update_channel': 'bundled',
        'access': service._permissions(manifest),
        'local_data': counts[ident]} for ident, (package, manifest) in releases.items()]


def updates(service, ident):
    release = for_install(ident)
    if not release:
        return {'releases': [], 'message': '请通过导入适配包检查已下载的新版本。'}
    package, manifest = release
    record = service.vault.get('connector_package', ident)
    if not isinstance(record, dict):
        raise ConnectorError('NOT_FOUND')
    raw_versions = record.get('versions') if isinstance(record.get('versions'), list) else []
    if any(isinstance(item, dict) and item.get('version') == manifest.version and item.get('digest') != package.digest for item in raw_versions):
        raise ConnectorError('PACKAGE')
    current_manifest = record.get('manifest') if isinstance(record.get('manifest'), dict) else {}
    current_version = current_manifest.get('version') if isinstance(current_manifest.get('version'), str) else None
    try:
        newer = True if not current_version else version(manifest.version) > version(current_version)
    except ValueError:
        newer = True
    return {'channel': 'bundled', 'releases': [{'id': ident, 'version': manifest.version,
        'digest': package.digest, 'source': 'bundled'}] if newer else [],
        'message': '发现应用随附的新版，检查并确认后安装。' if newer else '当前应用随附的此包没有更高版本。此检查只读取本机随附文件。'}
