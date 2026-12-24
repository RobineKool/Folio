"""Stable account and physical partition identities."""
import uuid
from .models import now


PLATFORMS = {'manual': '其他平台', 'cash': '场外现金'}


def stable(*parts):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'folio:' + ':'.join(parts)).hex


def manual_account_id(source, label):
    # This namespace is part of the deterministic ID of a manual ledger entry.
    return stable('legacy-account', source, label)


def bind_snapshot(vault, record):
    source, label = record['source'], record['account']
    platform = record.get('platform_id') or source
    account = record.get('account_id') or manual_account_id(source, label)
    partition = record.get('partition_id') or 'holdings'
    existing = vault.get('account', account)
    if existing and existing['platform_id'] != platform:
        raise ValueError('账户与平台不一致。')
    if not vault.get('platform', platform):
        vault.put('platform', platform, {'id': platform, 'name': PLATFORMS.get(platform, platform)})
    if not existing:
        existing = {'id': account, 'platform_id': platform, 'name': record.get('summary', {}).get('cash_name', label),
                    'partitions': [partition], 'created_at': now()}
        vault.put('account', account, existing)
    if partition not in existing['partitions']:
        raise ValueError('账户分区不存在。')
    record.update(platform_id=platform, account_id=account, partition_id=partition)
    return record


def current_key(record):
    return stable('current', record['account_id'], record['partition_id'])


def account_name(vault, snap):
    if snap['source'] == 'cash':
        return snap.get('summary', {}).get('cash_name', snap['account'])
    record = vault.get('account', snap.get('account_id', ''), {})
    return record.get('name', snap.get('summary', {}).get('cash_name', snap['account']))


def partition_label(snap, manifest):
    """Display the source scope without using it as a holding or account ID."""
    summary = snap.get('summary', {})
    manual = summary.get('manual_coverage', {})
    scope = summary.get('connector_scope')
    partition = snap.get('partition_id', 'holdings')
    scopes = manifest.get('scopes', {}) if isinstance(manifest, dict) else {}
    spec = scopes.get(scope or partition) if isinstance(scopes, dict) else None
    manifest_label = spec.get('label') if isinstance(spec, dict) and isinstance(spec.get('label'), str) else None
    return (summary.get('connector_scope_label') or manifest_label
            or manual.get('label') or ('完整持仓' if partition == 'holdings' else partition))
