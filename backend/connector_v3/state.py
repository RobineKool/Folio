"""Single host source of truth for connector package and connection runtime state.

Distinguishes installed, enabled, authorized, verified and executable (ready)
states consistently across catalog, connections, accounts, scheduler, cost review
and execution without decoding package archives or reading secrets for inactive
or retired packages.
"""
from dataclasses import dataclass
from types import SimpleNamespace

from ..adapters.package import AdapterError
from ..adapters.schema import APP_VERSION, version
from ..adapters.trust import check_publisher, is_retired
from .authorization import BROWSER_ACTIONS, DESKTOP_ACTIONS, method_operations, task_available
from .credentials import load as load_api_credentials, uses as api_credential_uses, validate_manifest as validate_credentials
from .errors import ConnectorError
from .evidence import validate_method_proofs
from .host import HostBroker
from .package import permission_digest
from .schema import WireManifest


HOST_CAPABILITIES = frozenset({'workflow.v1', *HostBroker.capabilities})


@dataclass(frozen=True)
class PackageState:
    record: dict | None
    manifest: WireManifest | None
    installed: bool
    enabled_setting: bool
    missing: bool
    retired: bool
    publisher_trusted: bool
    host_compatible: bool
    incompatible: bool
    enabled: bool
    executable: bool
    permission_hash: str | None
    reason: str | None

    def summary(self):
        return {
            'installed': self.installed,
            'enabled': self.enabled,
            'retired': self.retired,
            'incompatible': self.incompatible,
            'missing': self.missing,
            'executable': self.executable,
            'reason': self.reason,
        }


@dataclass(frozen=True)
class ConnectionState:
    package: PackageState
    task_removed: bool
    installed: bool
    enabled: bool
    grant_valid: bool
    authorized: bool
    ready: bool
    verified: bool
    executable: bool
    readiness_reason: str | None = None

    def summary(self):
        if not self.package.executable:
            reason = self.package.reason
        elif self.task_removed:
            reason = 'task_removed'
        elif not self.authorized:
            reason = 'unauthorized'
        elif not self.ready:
            reason = self.readiness_reason or 'not_ready'
        else:
            reason = None
        return {
            'installed': self.installed,
            'enabled': self.enabled,
            'authorized': self.authorized,
            'ready': self.ready,
            'verified': self.verified,
            'executable': self.executable,
            'retired': self.package.retired,
            'incompatible': self.package.incompatible,
            'missing': self.package.missing,
            'task_removed': self.task_removed,
            'reason': reason,
        }


def blob_ids(vault):
    """Read stored archive keys without decrypting or decoding archive payloads."""
    if vault is None:
        return None
    with vault.transaction():
        return {key for key, in vault.db.execute("SELECT id FROM records WHERE kind='connector_blob'")}


def _blob_present(vault, active_digest, blobs=None):
    if not active_digest or not isinstance(active_digest, str):
        return False
    if blobs is not None:
        return active_digest in blobs
    if vault is None:
        return True
    return vault.db.execute(
        "SELECT 1 FROM records WHERE kind='connector_blob' AND id=?",
        (active_digest,),
    ).fetchone() is not None


def _validated_manifest(record):
    try:
        if not isinstance(record.get('id'), str) or not record['id']:
            return None
        manifest = WireManifest.model_validate(record['manifest'])
        if manifest.id != record['id']:
            return None
        validate_method_proofs(manifest)
        validate_credentials(manifest)
        return manifest
    except (KeyError, TypeError, ValueError, ConnectorError):
        return None


def _valid_versions(record, manifest):
    if manifest is None:
        return False
    versions = record.get('versions')
    active = record.get('active')
    publisher = record.get('publisher')
    if (not isinstance(versions, list) or not versions or len(versions) > 200
            or not isinstance(active, str) or not active
            or not isinstance(publisher, str) or not publisher):
        return False
    matched = False
    for entry in versions:
        if (not isinstance(entry, dict)
                or not isinstance(entry.get('version'), str) or not entry['version']
                or not isinstance(entry.get('digest'), str) or not entry['digest']
                or not isinstance(entry.get('publisher'), str) or not entry['publisher']):
            return False
        if entry['digest'] == active and entry['publisher'] == publisher and entry['version'] == manifest.version:
            matched = True
    return matched


def safe_manifest(record):
    """Return validated display metadata for a package record, or {} if damaged."""
    if not isinstance(record, dict):
        return {}
    if any(k in record for k in ('installed', 'active', 'publisher', 'versions')):
        manifest = _validated_manifest(record)
        return manifest.model_dump(mode='json') if manifest is not None else {}
    raw = record.get('manifest')
    if not isinstance(raw, dict):
        return {}
    clean = {}
    if isinstance(raw.get('name'), str):
        clean['name'] = raw['name']
    for section in ('scopes', 'methods'):
        table = raw.get(section)
        if isinstance(table, dict):
            clean[section] = {
                k: v for k, v in table.items()
                if isinstance(k, str) and isinstance(v, dict)
            }
    return clean


def package_state(vault, record, *, blobs=None) -> PackageState:
    if not record or not isinstance(record, dict) or not isinstance(record.get('id'), str) or not record['id']:
        return PackageState(
            record=None, manifest=None, installed=False, enabled_setting=False,
            missing=False, retired=False, publisher_trusted=False, host_compatible=False,
            incompatible=True, enabled=False, executable=False, permission_hash=None,
            reason='uninstalled',
        )
    installed = bool(record.get('installed'))
    enabled_setting = bool(installed and record.get('enabled'))
    missing = bool(installed and not _blob_present(vault, record.get('active'), blobs=blobs))
    manifest = _validated_manifest(record)
    publisher = record.get('publisher')
    publisher_trusted = False
    retired = False
    host_compatible = False
    perm_hash = None
    if manifest is not None and isinstance(publisher, str):
        try:
            check_publisher(manifest.id, publisher)
            publisher_trusted = True
        except (AdapterError, ValueError):
            publisher_trusted = False
        try:
            retired = is_retired(manifest.id, manifest.version, publisher)
        except ValueError:
            retired = True
        try:
            host_compatible = (
                version(APP_VERSION) >= version(manifest.min_app)
                and not (set(manifest.required_host_capabilities) - HOST_CAPABILITIES)
            )
        except ValueError:
            host_compatible = False
        perm_hash = permission_digest(manifest)
    versions_valid = _valid_versions(record, manifest)
    incompatible = manifest is None or not versions_valid or not publisher_trusted or retired or not host_compatible
    enabled = bool(installed and enabled_setting and not incompatible)
    executable = bool(enabled and not missing)
    if not installed:
        reason = 'uninstalled'
    elif retired:
        reason = 'retired'
    elif incompatible:
        reason = 'incompatible'
    elif missing:
        reason = 'missing'
    elif not enabled_setting:
        reason = 'disabled'
    else:
        reason = None
    return PackageState(
        record=record,
        manifest=manifest,
        installed=installed,
        enabled_setting=enabled_setting,
        missing=missing,
        retired=retired,
        publisher_trusted=publisher_trusted,
        host_compatible=host_compatible,
        incompatible=incompatible,
        enabled=enabled,
        executable=executable,
        permission_hash=perm_hash,
        reason=reason,
    )


def _grant_matches(pkg: PackageState, connection: dict) -> bool:
    manifest = pkg.manifest
    record = pkg.record
    if manifest is None or record is None:
        return False
    grant = connection.get('grant')
    if not isinstance(grant, dict):
        return False
    scopes = connection.get('scopes') or []
    grant_scopes = grant.get('scopes')
    if not isinstance(grant_scopes, list) or len(grant_scopes) != len(scopes) or set(grant_scopes) != set(scopes):
        return False
    if (grant.get('package_digest') != record.get('active')
            or grant.get('publisher') != record.get('publisher')
            or grant.get('permissions') != pkg.permission_hash
            or (record.get('permissions') is not None and grant.get('permissions') != record.get('permissions'))
            or grant.get('connection_id') != connection.get('id')
            or grant.get('account_id') != connection.get('account_id')
            or grant.get('method') != connection.get('method')):
        return False
    try:
        expected_ops = tuple(method_operations(manifest, connection['method'], scopes))
    except ConnectorError:
        return False
    if 'operations' in grant and tuple(grant.get('operations') or ()) != expected_ops:
        return False
    ops = tuple(grant.get('operations') or expected_ops)
    if any(manifest.operations[o].capability in DESKTOP_ACTIONS for o in ops) and not grant.get('desktop_navigation'):
        return False
    browser_actions = grant.get('browser_actions', False)
    if type(browser_actions) is not bool:
        return False
    if any(manifest.operations[o].capability in BROWSER_ACTIONS for o in ops) and not browser_actions:
        return False
    return True


def _runtime_ready(vault, pkg: PackageState, connection: dict) -> tuple[bool, str | None]:
    """Check runtime prerequisites (keys, baselines, mailbox) only for executable packages."""
    if vault is None or pkg.manifest is None or pkg.record is None:
        return True, None
    kind = connection.get('kind')
    manifest = pkg.manifest
    if kind == 'api':
        pkg_ref = SimpleNamespace(digest=pkg.record.get('active'), publisher=pkg.record.get('publisher'))
        try:
            needed = api_credential_uses(manifest, connection['method'], connection['scopes'])
        except ConnectorError:
            return False, 'missing_credentials'
        if needed:
            try:
                load_api_credentials(vault, pkg_ref, manifest, connection)
            except ConnectorError:
                return False, 'missing_credentials'
        method = manifest.methods.get(connection['method'])
        if method and method.baseline and method.baseline.scope in connection['scopes']:
            account = vault.get('account', connection.get('account_id'))
            if not account:
                return False, 'missing_baseline'
            from .baselines import current as current_baseline, session as baseline_session
            try:
                ctx = baseline_session(vault, pkg_ref, manifest, connection, account)
                current_baseline(vault, ctx)
            except ConnectorError:
                return False, 'missing_baseline'
        return True, None
    if kind == 'mail':
        from ..mail_connection import read as shared_profile
        from .mailbox import mailbox_binding
        profile = shared_profile(vault)
        if profile.get('mail_provider') == 'microsoft':
            ms = vault.get('secret', 'microsoft', {})
            if ms.get('needs_auth') or not (ms.get('refresh_token') or ms.get('access_token')):
                return False, 'missing_mail_credentials'
        else:
            if not (profile.get('username') and vault.get('secret', 'mail', {}).get('auth_code')):
                return False, 'missing_mail_credentials'
        if connection.get('mail_profile') != mailbox_binding(vault):
            return False, 'mail_profile_changed'
        return True, None
    return True, None


def connection_state(pkg: PackageState, connection: dict, *, vault=None) -> ConnectionState:
    obsolete = pkg.manifest is None or not task_available(pkg.manifest, connection)
    grant_valid = bool(
        pkg.installed and not pkg.incompatible and not pkg.missing and not obsolete
        and _grant_matches(pkg, connection)
    )
    authorized = bool(pkg.executable and grant_valid)
    if authorized:
        prereqs_ok, readiness_reason = _runtime_ready(vault, pkg, connection)
    else:
        prereqs_ok, readiness_reason = False, None
    ready = bool(authorized and prereqs_ok)
    verified = bool(authorized and connection.get('verified'))
    executable = ready
    return ConnectionState(
        package=pkg,
        task_removed=obsolete,
        installed=pkg.installed,
        enabled=pkg.enabled,
        grant_valid=grant_valid,
        authorized=authorized,
        ready=ready,
        verified=verified,
        executable=executable,
        readiness_reason=readiness_reason,
    )
