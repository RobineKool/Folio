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


def cleanup_scope(vault, ident, records,*,validate_retained=False):
    from .adapters.archive_registry import LEGACY_ALIASES as OFFICIAL
    from .connection_removal import BINANCE_SOURCES
    from .mail_documents import CONNECTION_FIELDS
    if ident in PLATFORMS:
        raise HTTPException(400, '请选择平台适配包；手动录入和场外现金请在对应账户中管理。')
    connector = vault.get('connector_package',ident)
    native = None if connector else next((key for key, value in OFFICIAL.items() if value == ident), None)
    platform_id = native or ident
    adapter = vault.get('adapter', ident) or connector
    platform = vault.get('platform', platform_id)
    all_accounts = {a['id']: a for a in vault.all('account')}
    owned_accounts = [a for a in all_accounts.values() if a['platform_id'] == platform_id]
    accounts = {a['id'] for a in owned_accounts}
    all_connections=vault.all('adapter_connection')+vault.all('connector_connection')
    connections = [c for c in all_connections if c['adapter_id'] == ident]
    jobs = {c['id'] for c in connections}
    sources = {platform_id, 'custom.' + ident}
    native_jobs = {'binance': list(BINANCE_SOURCES), 'usmart': ['usmart_mail', 'usmart_desktop', 'usmart_desktop_cash'],
                   'licaitong': ['licaitong_mail', 'licaitong_web']}.get(native, [])
    sources.update(native_jobs)
    selected = [s for s in records if s.get('account_id') in accounts or s.get('platform_id') == platform_id
                or s['source'] in sources or (s.get('adapter') or {}).get('id') == ident
                or s.get('connection_id') in jobs]
    if not native and not adapter and not platform and not selected and not connections:
        raise HTTPException(404, '此平台的本地数据已不存在，请刷新后重试。')
    if any(s.get('account_id') in all_accounts and all_accounts[s['account_id']]['platform_id'] != platform_id for s in selected):
        raise HTTPException(409, '平台记录与其他平台的账户冲突，请先核对导入来源。')
    jobs.update(connection_owner(s) for s in selected if connection_owner(s))
    jobs.update(r['connection_id'] for r in vault.all('import_run')
                if (r.get('adapter') or {}).get('id') == ident and r.get('connection_id'))
    reserved = {*BINANCE_SOURCES, 'binance', 'usmart_mail', 'usmart_desktop', 'usmart_desktop_cash', 'licaitong_mail', 'licaitong_web'}
    if jobs.intersection(reserved - set(native_jobs) - ({'binance'} if native == 'binance' else set())):
        raise HTTPException(409, '平台记录与内置连接冲突，请先核对导入来源。')
    if any(c['id'] in jobs and c['adapter_id'] != ident for c in all_connections):
        raise HTTPException(409, '平台记录与其他平台的连接冲突，请先核对导入来源。')
    adapter_jobs = jobs - reserved
    jobs.update(native_jobs)
    credentials = {'adapter:' + key: vault.get('secret', 'adapter:' + key) for key in sorted(adapter_jobs)}
    credentials.update({'connector:'+key:vault.get('secret','connector:'+key) for key in sorted(adapter_jobs)})
    credentials.update({'connector-browser:'+key:vault.get('secret','connector-browser:'+key) for key in sorted(adapter_jobs)})
    native_secrets = {'binance': ['binance'], 'usmart': ['usmart_desktop', 'usmart_desktop_cash'], 'licaitong': ['licaitong_web']}.get(native, [])
    credentials.update({key: vault.get('secret', key) for key in native_secrets})
    mail_field = {'usmart': 'pdf_password', 'licaitong': 'licaitong_pdf_password'}.get(native)
    if mail_field:
        credentials['mail:' + mail_field] = vault.get('secret', 'mail', {}).get(mail_field)
    configs = {key: vault.get('config', key) for key in native_jobs}
    if native == 'usmart' and configs.get('usmart_mail'):
        configs['usmart_mail'] = {key: value for key, value in configs['usmart_mail'].items() if key not in CONNECTION_FIELDS}
    accounts.update(s['account_id'] for s in selected if s.get('account_id'))
    owned_rows = {holding_id(s, h) for s in selected for h in s['holdings']}
    selected_ids = {s['id'] for s in selected}
    scopes = {current_key(s) for s in selected}
    for account in owned_accounts:
        scopes.update(current_key({'account_id': account['id'], 'partition_id': part}) for part in account['partitions'])
    metadata = {}
    for kind in ('quote_approval', 'adapter_document', 'import_run', 'import_gap', 'override_history',
                 'pnl_override_history', 'event', 'override', 'pnl_override', 'asset_exclusion', 'cost_statement',
                 'connector_baseline','connector_baseline_history','connector_cost_basis','connector_cost_basis_history',
                 'connector_cost_report','connector_cost_report_history'):
        metadata[kind] = {key: row for key, row in rows(vault, kind).items() if
            row.get('account_id') in accounts or row.get('adapter_id') == ident
            or (row.get('adapter') or {}).get('id') == ident or row.get('holding') in owned_rows
            or row.get('source') in sources or row.get('connection_id') in jobs
            or row.get('snapshot_id') in selected_ids
            or (kind in ('override', 'pnl_override') and key in owned_rows)
            or (kind == 'asset_exclusion' and key in scopes)}
    if native == 'binance':
        for kind in ('baseline', 'cost_binance_basis', 'cost_basis_history', 'cost_report', 'cost_report_history'):
            metadata[kind] = rows(vault, kind)
    retained_conflict=False
    if connector and platform:
        from .connector_v3.history import retained_records
        try:retained=retained_records(vault,platform)
        except (ValueError,TypeError,KeyError):
            if validate_retained:raise HTTPException(409,'迁移留存记录已改变，请先核对历史数据归属。') from None
            retained={};retained_conflict=True
        for kind,entries in retained.items():metadata.setdefault(kind,{}).update(entries)
    job_states = {key: vault.get('job', key) for key in native_jobs}
    job_states.update({key:vault.get('connector_job',key) for key in adapter_jobs if vault.get('connector_connection',key)})
    state = {'adapter': adapter, 'platform': platform, 'accounts': owned_accounts, 'connections': connections,
             'credentials': credentials, 'configs': configs, 'metadata': metadata, 'jobs': job_states}
    native_connections = sum(bool(configs.get(key) or job_states.get(key) or credentials.get(key)) for key in native_jobs)
    if native == 'binance':
        native_connections = int(bool(native_connections or credentials.get('binance')))
    status = {'accounts': len(owned_accounts), 'connections': len(connections) + native_connections,
              'credentials': sum(bool(value) for value in credentials.values()), 'imports': len(selected),
              'holdings': sum(len(s['holdings']) for s in selected),
              'history': sum(len(value) for value in metadata.values())+len((platform or {}).get('connector_migration_task_history',[]))}
    status['has_data'] = any(status.values())
    if retained_conflict:status.update(has_data=True,migration_history_review_required=True)
    name = (platform or {}).get('name') or (adapter or {}).get('manifest', {}).get('name') or PLATFORMS.get(native, ident)
    return {'key': ident, 'name': name, 'selected': selected, 'jobs': sorted(jobs), 'adapter_jobs': adapter_jobs,
            'native': native, 'native_jobs': native_jobs, 'native_secrets': native_secrets, 'mail_field': mail_field,
            'account_ids': accounts, 'adapter_cleanup': ident, 'owned_accounts': owned_accounts,
            'metadata': metadata, 'local_data': status,
            'notes': ['清除本平台所有本地账户、连接、专用凭证、自动计划，以及文件导入和同步生成的历次持仓。',
                      '适配包及其启用状态保留，可重新配置账户。其他平台、共用邮箱登录、公开接口策略和撤销安全记录保留。',
                      '不会删除你另存的备份或原始文件，也不会在服务商网站撤销 API Key。'],
            'connected': bool(status['connections']), 'adapter_connection': None,
            'credential_revision': hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()}


def delete_adapter_connections(vault, scope, removed):
    from .connection_removal import delete_connection
    from .mail_documents import CONNECTION_FIELDS
    for key in scope['adapter_jobs']:
        connector=vault.get('connector_connection',key)
        delete_connection(vault, {'key': key, 'secret_key': ('connector:' if connector else 'adapter:') + key, 'jobs': [key],
                                  'adapter_connection': connector or vault.get('adapter_connection', key)}, removed)
    for key in scope['native_secrets']:
        vault.delete('secret', key)
    if scope['mail_field']:
        mail = vault.get('secret', 'mail', {})
        if scope['mail_field'] in mail:
            mail.pop(scope['mail_field'])
            vault.put('secret', 'mail', mail)
    for key in scope['native_jobs']:
        config = vault.get('config', key, {})
        shared = {field: config[field] for field in CONNECTION_FIELDS if field in config} if key == 'usmart_mail' else {}
        if shared:
            vault.put('config', key, shared)
        else:
            vault.delete('config', key)
        vault.delete('job', key)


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
        if not any(s.get('account_id') == key for s in remaining) and not any(c['account_id'] == key for c in vault.all('adapter_connection')+vault.all('connector_connection')):
            vault.delete('account', key)
    platform=vault.get('platform',scope['key'])
    if platform and ('connector_migration_retained_records' in platform or 'connector_migration_task_history' in platform):
        platform.pop('connector_migration_retained_records',None)
        platform.pop('connector_migration_task_history',None)
        vault.put('platform',scope['key'],platform)
    vault.delete('meta','connector-migration:'+scope['key'])
    # Package blobs, publisher continuity, version history, platform identity and
    # enablement are installation state, not user data. Keep them for reuse.
