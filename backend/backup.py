"""Portable password-encrypted backups. API/mail credentials are intentionally excluded."""
import json
import os
from datetime import datetime, timezone
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from .models import Snapshot, Schedule
from .network import API_NETWORK_KEY, ApiNetwork
from .market import stored_settings
from .cash import CashBody

KINDS = ('snapshot', 'override', 'override_history', 'observation', 'config', 'settings', 'cash_account', 'cost_statement')
KINDS += ('tag_catalog',)
KINDS += ('platform', 'account', 'import_run', 'quote_approval')
KINDS += ('asset_exclusion',)
KINDS += ('pnl_override', 'pnl_override_history')
KINDS += ('realized_pnl',)
KINDS += ('connector_package', 'connector_connection')
KINDS += ('connector_baseline','connector_baseline_history')
KINDS += ('connector_cost_basis','connector_cost_basis_history','connector_cost_report','connector_cost_report_history')
MAGIC = b'FOLIOBACKUP1\0'


def derive(password, salt):
    if len(password) < 12:
        raise ValueError('备份密码至少 12 个字符。')
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode('utf-8'))


def export_backup(vault, password):
    records = []
    with vault.lock:
        for kind in KINDS:
            for ident, payload in vault.db.execute('SELECT id,payload FROM records WHERE kind=?', (kind,)).fetchall():
                value=vault._decode(kind, ident, payload)
                if kind.startswith('connector_'):
                    from .connector_v3.backup import portable_record
                    try:
                        value=portable_record(kind,ident,value)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        # A damaged or obsolete package metadata record must never
                        # block exporting the user's snapshots, accounts and history.
                        if kind == 'connector_package':
                            continue
                        raise
                records.append({'kind': kind, 'id': ident, 'value': value})
    salt, nonce = os.urandom(16), os.urandom(12)
    data = json.dumps({'version': 3, 'records': records}, ensure_ascii=False).encode()
    if len(data) > 10 * 1024 * 1024:
        raise ValueError('数据超过初版便携备份容量，请先关闭程序备份 data 文件夹。')
    encrypted = AESGCM(derive(password, salt)).encrypt(nonce, data, MAGIC)
    return MAGIC + salt + nonce + encrypted


def restore_backup(vault, data, password):
    records = _read_archive(data, password)
    with vault.transaction():
        return _restore_records(vault, records)


def preview_backup(vault, data, password):
    """Report what a merge restore would add, using the same checks, without writing anything."""
    from .portfolio import migrate_backup_records
    records, _, _ = migrate_backup_records(_read_archive(data, password))
    with vault.lock:
        existing = {kind: {row[0] for row in vault.db.execute('SELECT id FROM records WHERE kind=?', (kind,))}
                    for kind in {record['kind'] for record in records}}
    kinds, seen, latest = {}, set(), None
    for record in records:
        kind, ident = record['kind'], record['id']
        counts = kinds.setdefault(kind, {'add': 0, 'keep': 0})
        # Mirrors _restore_records: only IDs absent from this vault (and not repeated in the file) are added.
        counts['keep' if ident in existing[kind] or (kind, ident) in seen else 'add'] += 1
        seen.add((kind, ident))
        if kind == 'snapshot':
            moment = _instant(record['value'].get('as_of'))
            if moment and (latest is None or moment > latest[0]):
                latest = (moment, record['value']['as_of'])
    return {'add': sum(c['add'] for c in kinds.values()), 'keep': sum(c['keep'] for c in kinds.values()),
            'kinds': kinds, 'latest_as_of': latest[1] if latest else None}


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _read_archive(data, password):
    """Decrypt and validate a backup without touching any vault; returns the normalized records."""
    if len(data) > 12 * 1024 * 1024 or not data.startswith(MAGIC):
        raise ValueError('不是有效的持仓簿备份。')
    offset = len(MAGIC)
    try:
        salt, nonce = data[offset:offset + 16], data[offset + 16:offset + 28]
        content = AESGCM(derive(password, salt)).decrypt(nonce, data[offset + 28:], MAGIC)
        archive = json.loads(content)
        if archive['version'] != 3 or len(archive['records']) > 100000:
            raise ValueError()
        for record in archive['records']:
            if record['kind'] not in KINDS or not isinstance(record['id'], str) or len(record['id']) > 200:
                raise ValueError()
            if record['kind'].startswith('connector_'):
                from .connector_v3.backup import portable_record
                record['value']=portable_record(record['kind'],record['id'],record['value'])
            if record['kind'] == 'observation':
                from .ledger_format import check_observation
                check_observation(record['value'])
            if record['kind'] == 'snapshot':
                from .ledger_format import check_snapshot
                Snapshot.model_validate(record['value'])
                check_snapshot(record['value'])
                normalized = record['value'].get('summary', {}).get('statement_activity')
                if normalized is not None:
                    from .connector_v3.schema import CostActivity
                    CostActivity.model_validate(normalized)
            if record['kind'] == 'pnl_override':
                from .profit import ProfitOverride
                ProfitOverride.model_validate(record['value'])
            if record['kind'] == 'realized_pnl':
                from .realized_pnl import Entry
                entry = Entry.model_validate(record['value'])
                if entry.id != record['id']:
                    raise ValueError()
                record['value'] = entry.model_dump(mode='json')
            if record['kind'] == 'pnl_override_history':
                from .profit import ProfitOverride
                for field in ('previous', 'next'):
                    if record['value'].get(field) is not None:
                        ProfitOverride.model_validate(record['value'][field])
            if record['kind'] == 'tag_catalog':
                from .tags import Catalog
                if record['id'] != 'main':
                    raise ValueError()
                record['value'] = Catalog.model_validate(record['value']).model_dump()
            if record['kind'] == 'cost_statement':
                from .connector_v3.schema import CostActivity
                if record['value'].get('protocol')!=3:raise ValueError()
                CostActivity.model_validate(record['value']['activity'])
                if record['value']['snapshot_id'] != record['id']:
                    raise ValueError()
            if record['kind'] == 'config':
                if record['id'] == 'mail_connection':
                    from .mail_connection import MailConnectionBody
                    record['value'] = MailConnectionBody.model_validate(record['value']).profile()
                elif record['id'] == 'fx':
                    Schedule.model_validate(record['value']['schedule'])
                    record['value']['schedule']['mode'] = 'off'
                else:raise ValueError()
            if record['kind'] == 'settings' and record['id'] == API_NETWORK_KEY:
                record['value'] = ApiNetwork.model_validate(record['value']).model_dump()
            if record['kind'] == 'settings' and record['id'] == 'market':
                record['value'] = stored_settings(record['value']).pinned()
                record['value']['schedule']['mode'] = 'off'
            if record['kind'] == 'cash_account':
                CashBody.model_validate(record['value'])
                if record['value'].get('id') != record['id'] or not record['value'].get('version'):
                    raise ValueError()
            if record['kind'] in ('platform', 'account'):
                value = record['value']
                if record['kind'] == 'account':
                    from .ledger_format import check_account
                    check_account(value)
                if value['id'] != record['id'] or not isinstance(value['name'], str) or not 1 <= len(value['name']) <= 120:
                    raise ValueError()
                if record['kind'] == 'account' and (not isinstance(value['partitions'], list) or not value['partitions'] or len(value['partitions']) > 20):
                    raise ValueError()
    except Exception:
        raise ValueError('备份密码不正确、文件损坏或格式不受支持。') from None
    return archive['records']


def _restore_records(vault, records):
    from .portfolio import (
        latest_snapshots,
        merge_migration_summary,
        migrate_backup_records,
        migrate_manual_holding_ids,
        record_migration_merge_conflict,
    )
    # 1. Migrate the target vault's own legacy records against its own snapshots first.
    migrate_manual_holding_ids(vault)
    # 2. Resolve legacy holding IDs inside the backup strictly against the backup's own
    #    snapshots BEFORE merging so legacy exclusions/overrides never bind to unrelated
    #    newer holdings already present in the target vault.
    normalized, backup_conflicts, backup_migrated = migrate_backup_records(records)
    # Merge only absent IDs, preserving current settings and all existing records.
    restored, skipped = 0, 0
    merge_conflicts = list(backup_conflicts)
    for record in normalized:
        kind, ident, value = record['kind'], record['id'], record['value']
        legacy_id = record.get('_legacy_id')
        existing = vault.get(kind, ident)
        if existing is None:
            vault.put(kind, ident, value)
            restored += 1
        else:
            skipped += 1
            if legacy_id and kind in ('override', 'pnl_override') and existing != value:
                merge_conflicts.append(record_migration_merge_conflict(vault, kind, legacy_id, ident, value))
    if merge_conflicts or any(backup_migrated.values()):
        merge_migration_summary(vault, backup_migrated, merge_conflicts)
    vault.delete('meta', 'indexed')  # Rebuild the encrypted current-position index after merging.
    from .identities import bind_snapshot
    for snap in vault.all('snapshot'):
        bind_snapshot(vault, snap)
        vault.put('snapshot', snap['id'], snap)
    for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():
        vault.delete('current', row[0])
    # A restored newer cash snapshot must not leave its editable account form
    # pointing at an older balance/version. Reconcile from the selected snapshot.
    for snap in latest_snapshots(vault):
        key = snap.get('summary', {}).get('cash_account_id')
        if snap['source'] != 'cash' or not key or len(snap['holdings']) != 1:
            continue
        h = snap['holdings'][0]
        if h['category'] != 'cash' or not snap.get('source_hash'):
            continue
        record = {'id': key, 'version': snap['source_hash'],
                  'name': snap.get('summary', {}).get('cash_name') or h['name'],
                  'currency': h['currency'], 'balance': h['quantity'],
                  'as_of': snap['as_of'], 'note': h.get('note', '')}
        vault.put('cash_account', key, record)
    return {'restored': restored, 'skipped': skipped}
