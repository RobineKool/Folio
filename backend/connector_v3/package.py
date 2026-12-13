"""Immutable signed connector archive, independent of the legacy install path."""
from dataclasses import dataclass

from ..adapters.package import canonical, digest, read_json, read_signed_archive
from ..adapters.archive_registry import official_key
from ..adapters.schema import version
from .errors import ConnectorError
from .schema import Manifest


@dataclass(frozen=True)
class Package:
    # Only immutable bytes are retained. Callers cannot mutate validated manifests.
    raw: bytes
    digest: str
    publisher: str

    def contents(self):
        archive = read_signed_archive(self.raw)
        if archive['digest'] != self.digest or archive['publisher'] != self.publisher:
            raise ConnectorError('PACKAGE')
        return Manifest.model_validate(read_json(archive['files']['manifest.json'])), archive['files']


def inspect_package(data, *, host_version=None, host_capabilities=None):
    """Offline inspection may omit host checks; an executor must check capabilities."""
    try:
        archive = read_signed_archive(data)
        manifest = Manifest.model_validate(read_json(archive['files']['manifest.json']))
        if manifest.id.startswith('org.folio.') and archive['publisher'] != official_key():
            raise ConnectorError('PACKAGE')
        if manifest.entry not in archive['files'] or any(p not in archive['files'] for p in manifest.tests):
            raise ConnectorError('PACKAGE')
        if not archive['files'][manifest.entry].startswith(b'\x00asm\x01\x00\x00\x00'):
            raise ConnectorError('PACKAGE')
        if host_version is not None and version(host_version) < version(manifest.min_app):
            raise ConnectorError('COMPATIBILITY')
        if host_capabilities is not None and set(manifest.required_host_capabilities) - set(host_capabilities):
            raise ConnectorError('COMPATIBILITY')
        return Package(bytes(data), archive['digest'], archive['publisher'])
    except ConnectorError:
        raise
    except Exception:
        raise ConnectorError('PACKAGE') from None


def permission_descriptor(manifest):
    # Every behavior-bearing declaration is bound, including selectors, domain,
    # parameter schemas, required software and scope meanings. Binary changes are
    # separately bound by package digest; no mutable global policy is selected.
    value=manifest.model_dump(mode='json', exclude={
        'version','changes','tests','entry','source_url','update_url'})
    # Adding optional guidance must not invalidate other installed connectors'
    # grants. A nonempty page requirement remains bound to the authorization.
    for method in value['methods'].values():
        if not method['start_page']:method.pop('start_page')
        if not method['default_scopes']:method.pop('default_scopes')
        if method['browser'] is None:method.pop('browser')
    if not value['credentials']:value.pop('credentials')
    return value


def permission_digest(manifest):
    return digest(canonical(permission_descriptor(manifest)))
