"""Portable password-encrypted backups. API/mail credentials are intentionally excluded."""
import json
import os
from datetime import datetime, timezone
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from .models import Snapshot, Schedule
from .network import BinanceNetwork
from .market import MarketSettings
from .cash import CashBody

KINDS = ('snapshot', 'override', 'override_history', 'observation', 'baseline', 'config', 'settings', 'cash_account', 'cost_statement', 'cost_binance_basis', 'cost_basis_history', 'cost_report', 'cost_report_history')
KINDS += ('tag_catalog',)
KINDS += ('platform', 'account', 'adapter', 'adapter_connection', 'adapter_document',
          'adapter_event', 'mail_state', 'graph_mail_state', 'import_gap', 'import_run', 'quote_approval')
KINDS += ('api_policy','policy_revoked')
KINDS += ('asset_exclusion',)
KINDS += ('pnl_override', 'pnl_override_history')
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
                    value=portable_record(kind,ident,value)
                records.append({'kind': kind, 'id': ident, 'value': value})
    salt, nonce = os.urandom(16), os.urandom(12)
    data = json.dumps({'version': 2, 'records': records}, ensure_ascii=False).encode()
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
    records = _read_archive(data, password)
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
        if archive['version'] not in (1, 2) or len(archive['records']) > 100000:
            raise ValueError()
        for record in archive['records']:
            if record['kind'] not in KINDS or not isinstance(record['id'], str) or len(record['id']) > 200:
                raise ValueError()
            if record['kind'].startswith('connector_'):
                from .connector_v3.backup import portable_record
                record['value']=portable_record(record['kind'],record['id'],record['value'])
            if record['kind'] == 'snapshot':
                Snapshot.model_validate(record['value'])
                activity = record['value'].get('summary', {}).get('cost_activity')
                if activity is not None:
                    from .statement_costs import StatementActivity
                    StatementActivity.model_validate(activity)
                normalized = record['value'].get('summary', {}).get('statement_activity')
                if normalized is not None:
                    from .connector_v3.schema import CostActivity
                    CostActivity.model_validate(normalized)
            if record['kind'] == 'pnl_override':
                from .profit import ProfitOverride
                ProfitOverride.model_validate(record['value'])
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
                from .statement_costs import StatementActivity
                from .connector_v3.schema import CostActivity
                validator=CostActivity if record['value'].get('protocol')==3 else StatementActivity
                validator.model_validate(record['value']['activity'])
                if record['value']['snapshot_id'] != record['id']:
                    raise ValueError()
            if record['kind'] in ('cost_binance_basis', 'cost_basis_history'):
                from .connector_v3.migration_binance_costs import Basis, basis_key
                if record['kind'] == 'cost_binance_basis':
                    basis = Basis.model_validate(record['value'])
                    if basis_key(basis.connection, basis.asset) != record['id']:
                        raise ValueError()
                else:
                    Basis.model_validate(record['value']['next'])
                    if record['value']['previous'] is not None:
                        Basis.model_validate(record['value']['previous'])
            if record['kind'] in ('cost_report', 'cost_report_history'):
                from .connector_v3.migration_binance_costs import CostReport
                CostReport.model_validate(record['value'])
            if record['kind'] == 'baseline':
                Snapshot.model_validate(record['value'])
            if record['kind'] == 'config':
                if record['id'] == 'mail_connection':
                    from .mail_connection import MailConnectionBody
                    record['value'] = MailConnectionBody.model_validate(record['value']).model_dump()
                else:
                    Schedule.model_validate(record['value']['schedule'])
                    record['value']['schedule']['mode'] = 'off'
            if record['kind'] == 'settings' and record['id'] == 'binance_network':
                record['value'] = BinanceNetwork.model_validate(record['value']).model_dump()
            if record['kind'] == 'settings' and record['id'] == 'market':
                record['value'] = MarketSettings.model_validate(record['value']).model_dump(mode='json')
                record['value']['schedule']['mode'] = 'off'
            if record['kind'] == 'cash_account':
                CashBody.model_validate(record['value'])
                if record['value'].get('id') != record['id'] or not record['value'].get('version'):
                    raise ValueError()
            if record['kind'] == 'adapter':
                from .adapters.history import manifest as historical_manifest
                import re, secrets
                value = record['value']
                value['manifest'] = historical_manifest(value['manifest'])
                if value['id'] != record['id'] or value['manifest']['id'] != record['id'] or not re.fullmatch('[a-f0-9]{64}', value['publisher']):
                    raise ValueError()
                if not any(v['digest'] == value['active'] for v in value['versions']) or len(value['versions']) > 200:
                    raise ValueError()
                value.update(enabled=False, permissions=None, revision=secrets.token_hex(16))
            if record['kind'] in ('api_policy','policy_revoked'):
                from .adapters.policy_archive import verify
                from .adapters.archive_registry import official_key
                from .adapters.package import canonical
                checked=verify(canonical(record['value']['document']),official_key())
                if record['kind']=='api_policy' and (checked['kind']!='policy' or checked['digest']!=record['id']):
                    raise ValueError()
                if record['kind']=='policy_revoked' and (checked['kind']!='revocation' or record['id'] not in checked['document']['revocation']['digests']):
                    raise ValueError()
            if record['kind'] == 'adapter_connection':
                from .adapters.schema import ConnectionBody
                import secrets
                value = record['value']
                ConnectionBody.model_validate({k: v for k, v in value.items() if k in ConnectionBody.model_fields})
                if value['id'] != record['id']:
                    raise ValueError()
                value.update(verified=False, permissions=None, revision=secrets.token_hex(16))
                value['schedule']['mode'] = 'off'
            if record['kind'] in ('platform', 'account'):
                value = record['value']
                if value['id'] != record['id'] or not isinstance(value['name'], str) or not 1 <= len(value['name']) <= 120:
                    raise ValueError()
                if record['kind'] == 'account' and (not isinstance(value['partitions'], list) or not value['partitions'] or len(value['partitions']) > 20):
                    raise ValueError()
    except Exception:
        raise ValueError('备份密码不正确、文件损坏或格式不受支持。') from None
    return archive['records']


def _restore_records(vault, records):
    # Merge only absent IDs, preserving current settings and all existing records.
    restored, skipped = 0, 0
    for record in records:
        if vault.get(record['kind'], record['id']) is None:
            vault.put(record['kind'], record['id'], record['value'])
            restored += 1
        else:
            skipped += 1
    vault.delete('meta', 'indexed')  # Rebuild the encrypted current-position index after merging.
    from .identities import bind_snapshot
    for snap in vault.all('snapshot'):
        bind_snapshot(vault, snap)
        vault.put('snapshot', snap['id'], snap)
    for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():
        vault.delete('current', row[0])
    # A restored newer cash snapshot must not leave its editable account form
    # pointing at an older balance/version. Reconcile from the selected snapshot.
    from .portfolio import latest_snapshots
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
