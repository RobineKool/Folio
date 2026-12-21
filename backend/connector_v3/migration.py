"""Versioned, host-owned conversion of historical data to protocol 3.

Profiles can only stage a review. Apply runs inside the installation transaction
after a backup and a fresh comparison of the source revision.
"""
import secrets

from ..adapters.package import canonical, digest
from .errors import ConnectorError


def check_identity(account,namespace,value):
    """Only digest recipes persisted by the host migration can constrain a bind."""
    for rule in account.get('connector_identity_constraints',{}).get(namespace,[]):
        actual=(digest(canonical([*rule['canonical_prefix'],value])) if 'canonical_prefix' in rule
            else digest((rule['prefix']+value).encode())[:rule['length']])
        if not secrets.compare_digest(actual,rule['expected']):raise ConnectorError('IDENTITY')


def _profile(vault, ident):
    from .migration_profiles import PROFILES
    old = vault.get('adapter', ident)
    version = old['manifest'].get('protocol_version', 1) if old else 0
    profile = PROFILES.get((ident, version))
    if old and not profile:
        raise ConnectorError('MIGRATION')
    return profile, version


def prepare(vault, package, *, choices=None):
    manifest, _ = package.contents()
    if vault.get('connector_package', manifest.id):
        return None
    profile, version = _profile(vault, manifest.id)
    if choices and not (profile and profile.review):
        raise ConnectorError('INPUT')
    if not profile:
        return None
    plan = profile.reader.prepare(vault, package, **({'choices':choices} if profile.review else {}))
    if plan:
        # Extra capabilities may be advertised but never inherited.
        for task in plan['drafts']:
            method = manifest.methods.get(task['method'])
            if (not method or not task['scopes'] or not set(task['scopes']) <= set(method.scopes)
                    or not set(task['scopes']) <= profile.scopes or task.get('grant')):
                raise ConnectorError('MIGRATION')
        plan['profile'] = (manifest.id, version, profile.revision)
    return plan


def apply(vault, package, plan, checkpoint):
    manifest, _ = package.contents()
    profile, version = _profile(vault, manifest.id)
    if not profile or plan.get('profile') != (manifest.id, version, profile.revision):
        raise ConnectorError('CONFLICT')
    profile.reader.apply(vault, package, plan, checkpoint)
    key = 'connector-migration:' + manifest.id
    record = vault.get('meta', key)
    if record:
        vault.put('meta', key, {**record, 'source_protocol':version,
                                'mapping_version':profile.revision, 'target_protocol':3})
