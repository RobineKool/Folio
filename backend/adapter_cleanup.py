"""Platform-owned data inventory and cleanup, independent of package installation."""
import hashlib
import json

from fastapi import HTTPException

from .identities import PLATFORMS, current_key
from .portfolio import holding_id
from .connector_v3.history import connection_owner


def rows(vault, kind):
    return {key: vault._decode(kind, key, payload) for key, payload in
            vault.db.execute('SELECT id,payload FROM records WHERE kind=?', (kind,)).fetchall()}


HISTORY_KINDS = ('quote_approval', 'import_run', 'override_history', 'realized_pnl',
                 'pnl_override_history', 'event', 'override', 'pnl_override', 'asset_exclusion', 'cost_statement',
                 'connector_baseline','connector_baseline_history','connector_cost_basis','connector_cost_basis_history',
                 'connector_cost_report','connector_cost_report_history')


def catalog_inventory(vault, ids):
    """One read-only pass. Never load secret values, package bytes or cleanup revisions."""
    counts = {i: dict(accounts=0, connections=0, credentials=0, imports=0, holdings=0, history=0) for i in ids}
    if not counts:
        return counts
    owners, jobs, snapshots, positions, partitions = {}, {}, {}, {}, {}
    with vault.transaction():
        for account in vault.all('account'):
            ident = account['platform_id']
            if ident not in counts:
                continue
            counts[ident]['accounts'] += 1
            owners[account['id']] = ident
            for part in account['partitions']:
                partitions[current_key(dict(account_id=account['id'], partition_id=part))] = ident
        for task in vault.all('connector_connection'):
            ident = task['adapter_id']
            if ident in counts:
                counts[ident]['connections'] += 1
                jobs[task['id']] = ident
        for snap in vault.all('snapshot'):
            ident = snap.get('platform_id')
            if ident not in counts:
                continue
            counts[ident]['imports'] += 1
            counts[ident]['holdings'] += len(snap['holdings'])
            snapshots[snap['id']] = ident
            partitions[current_key(snap)] = ident
            if connection_owner(snap):
                jobs[connection_owner(snap)] = ident
            for holding in snap['holdings']:
                positions[holding_id(snap, holding)] = ident
        for kind in HISTORY_KINDS:
            for key, row in rows(vault, kind).items():
                ident = (row.get('adapter_id') or (row.get('adapter') or {}).get('id')
                         or owners.get(row.get('account_id')) or snapshots.get(row.get('snapshot_id'))
                         or jobs.get(row.get('connection_id')) or positions.get(row.get('holding'))
                         or (row.get('source') or '').removeprefix('custom.'))
                if kind in ('override','pnl_override'):
                    ident = positions.get(key, ident)
                if kind == 'asset_exclusion':
                    ident = partitions.get(key, ident)
                if kind == 'realized_pnl':
                    ident = (row.get('location') or {}).get('source', '').removeprefix('custom.')
                if ident in counts:
                    counts[ident]['history'] += 1
                    if kind == 'import_run' and row.get('connection_id'):
                        jobs[row['connection_id']] = ident
        for key, in vault.db.execute("SELECT id FROM records WHERE kind='secret'"):
            prefix, _, job = key.partition(':')
            if prefix in ('connector','connector-browser') and job in jobs:
                counts[jobs[job]]['credentials'] += 1
    for status in counts.values():
        status['has_data'] = any(status.values())
    return counts


def cleanup_scope(vault, ident, records):
    if ident in PLATFORMS:
        raise HTTPException(400, '请选择平台适配包；手动录入和场外现金请在对应账户中管理。')
    connector = vault.get('connector_package',ident)
    platform_id = ident
    adapter = connector
    platform = vault.get('platform', platform_id)
    all_accounts = {a['id']: a for a in vault.all('account')}
    owned_accounts = [a for a in all_accounts.values() if a['platform_id'] == platform_id]
    accounts = {a['id'] for a in owned_accounts}
    all_connections=vault.all('connector_connection')
    connections = [c for c in all_connections if c['adapter_id'] == ident]
    jobs = {c['id'] for c in connections}
    sources = {platform_id, 'custom.' + ident}
    selected = [s for s in records if s.get('account_id') in accounts or s.get('platform_id') == platform_id
                or s['source'] in sources or (s.get('adapter') or {}).get('id') == ident
                or s.get('connection_id') in jobs]
    if not adapter and not platform and not selected and not connections:
        raise HTTPException(404, '此平台的本地数据已不存在，请刷新后重试。')
    if any(s.get('account_id') in all_accounts and all_accounts[s['account_id']]['platform_id'] != platform_id for s in selected):
        raise HTTPException(409, '平台记录与其他平台的账户冲突，请先核对导入来源。')
    jobs.update(connection_owner(s) for s in selected if connection_owner(s))
    jobs.update(r['connection_id'] for r in vault.all('import_run')
                if (r.get('adapter') or {}).get('id') == ident and r.get('connection_id'))
    if any(c['id'] in jobs and c['adapter_id'] != ident for c in all_connections):
        raise HTTPException(409, '平台记录与其他平台的连接冲突，请先核对导入来源。')
    adapter_jobs = jobs
    credentials = {}
    credentials.update({'connector:'+key:vault.get('secret','connector:'+key) for key in sorted(adapter_jobs)})
    credentials.update({'connector-browser:'+key:vault.get('secret','connector-browser:'+key) for key in sorted(adapter_jobs)})
    accounts.update(s['account_id'] for s in selected if s.get('account_id'))
    owned_rows = {holding_id(s, h) for s in selected for h in s['holdings']}
    selected_ids = {s['id'] for s in selected}
    scopes = {current_key(s) for s in selected}
    for account in owned_accounts:
        scopes.update(current_key({'account_id': account['id'], 'partition_id': part}) for part in account['partitions'])
    metadata = {}
    for kind in HISTORY_KINDS:
        metadata[kind] = {key: row for key, row in rows(vault, kind).items() if
            row.get('account_id') in accounts or row.get('adapter_id') == ident
            or (row.get('adapter') or {}).get('id') == ident or row.get('holding') in owned_rows
            or row.get('source') in sources or row.get('connection_id') in jobs
            or row.get('snapshot_id') in selected_ids
            or (kind == 'realized_pnl' and (row.get('location') or {}).get('source') == 'custom.' + ident)
            or (kind in ('override', 'pnl_override') and key in owned_rows)
            or (kind == 'asset_exclusion' and key in scopes)}
    job_states = {key:vault.get('connector_job',key) for key in adapter_jobs}
    state = {'adapter': adapter, 'platform': platform, 'accounts': owned_accounts, 'connections': connections,
             'credentials': credentials, 'metadata': metadata, 'jobs': job_states}
    status = {'accounts': len(owned_accounts), 'connections': len(connections),
              'credentials': sum(bool(value) for value in credentials.values()), 'imports': len(selected),
              'holdings': sum(len(s['holdings']) for s in selected),
              'history': sum(len(value) for value in metadata.values())}
    status['has_data'] = any(status.values())
    name = (platform or {}).get('name') or (adapter or {}).get('manifest', {}).get('name') or ident
    return {'key': ident, 'name': name, 'selected': selected, 'jobs': sorted(jobs), 'adapter_jobs': adapter_jobs,
            'account_ids': accounts, 'adapter_cleanup': ident, 'owned_accounts': owned_accounts,
            'metadata': metadata, 'local_data': status,
            'notes': ['清除本平台所有本地账户、连接、专用凭证、自动计划，以及文件导入和同步生成的历次持仓。',
                      f"同时清除关联本平台的已实现盈亏记录（含作废）共 {len(metadata['realized_pnl'])} 笔，未关联的手动记录保留。",
                      '适配包及其启用状态保留，可重新配置账户。其他平台、共用邮箱登录和发布者信任记录保留。',
                      '不会删除你另存的备份或原始文件，也不会在服务商网站撤销 API Key。'],
            'connected': bool(status['connections']), 'adapter_connection': None,
            'credential_revision': hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()}


def delete_adapter_connections(vault, scope, removed):
    from .connection_removal import delete_connection
    for key in scope['adapter_jobs']:
        delete_connection(vault, {'key': key, 'secret_key': 'connector:' + key, 'jobs': [key]}, removed)


def finish_cleanup(vault, scope, selected, remaining):
    surviving_rows = {holding_id(s, h) for s in remaining for h in s['holdings']}
    surviving_scopes = {current_key(s) for s in remaining}
    for kind, entries in scope['metadata'].items():
        for key, row in entries.items():
            if kind in ('override', 'pnl_override') and key in surviving_rows:
                continue
            if kind in ('override_history', 'pnl_override_history') and row.get('holding') in surviving_rows:
                continue
            if kind == 'asset_exclusion' and key in surviving_scopes:
                continue
            vault.delete(kind, key)
    for account in scope['owned_accounts']:
        key = account['id']
        if not any(s.get('account_id') == key for s in remaining) and not any(c['account_id'] == key for c in vault.all('connector_connection')):
            vault.delete('account', key)
