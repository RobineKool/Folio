"""Connection-bound cleanup; never infer ownership from a platform label alone."""
import hashlib
import json

from fastapi import HTTPException

from .identities import account_name
from .usmart_desktop_data import SOURCE, CASH_SOURCE, is_desktop
from .connector_v3.history import connection_owner


BINANCE_SOURCES = ('binance_spot', 'binance_earn', 'binance_funding', 'binance_stocks', 'binance_costs')


def builtin_binance(snap):
    return (snap['source'] in BINANCE_SOURCES and not snap.get('connection_id')
            and not snap.get('summary',{}).get('migrated_coverage') and snap.get('method') in ('api', 'reconstructed'))


def connection_scope(vault, target, records):
    if target.snapshot_id:
        return None
    if target.adapter_id:
        from .adapter_cleanup import cleanup_scope
        return cleanup_scope(vault, target.adapter_id, records,validate_retained=True)
    if target.desktop or target.builtin == CASH_SOURCE:
        key = CASH_SOURCE if target.builtin == CASH_SOURCE else SOURCE
        name = '盈立 SG · 现金账户同步' if key == CASH_SOURCE else '盈立 SG · 美股账户同步'
        secret_key = key
        selected = [s for s in records if is_desktop(s) and s.get('connection_id') == key]
        jobs = [key]
        notes = ['删除本任务的账户关联、自动计划和历次导入；另一项桌面任务及完整结单保留。']
        if any(s.get('summary', {}).get('coverage') == 'us_stocks_usd_cash' for s in selected):
            notes.append('此连接含旧版美股与现金合并记录，删除这些旧记录也会移除其现金；独立现金任务的记录保留。')
    elif target.builtin == 'binance':
        key, name, secret_key = 'binance', '币安 · 内置 API 连接', 'binance'
        selected = [s for s in records if builtin_binance(s)]
        jobs = list(BINANCE_SOURCES)
        notes = ['删除本机保存的币安 API Key、API Secret 和全部内置币安同步计划。',
                 '清理此内置连接历次导入的现货、Simple Earn、资金钱包及美股推算记录，以及相关成本核对数据。',
                 '手工持仓基线、文件导入及其他适配包连接的记录保留；不在币安网站撤销 API Key。']
    elif target.builtin == 'licaitong_web':
        key, name, secret_key = 'licaitong_web', '理财通 · 网页登录', 'licaitong_web'
        selected = [s for s in records if s.get('connection_id') == key and s['source'] == 'licaitong' and s['method'] == 'web']
        jobs = [key]
        notes = ['删除本机保存的理财通网页登录会话和网页自动同步计划。',
                 '清理历次网页登录导入的持仓；资产证明、文件与邮箱导入、其他连接及共用邮箱凭证继续保留。']
    else:
        key, secret_key = target.connection_id, 'adapter:' + target.connection_id
        connection = vault.get('adapter_connection', key) or vault.get('connector_connection',key)
        if vault.get('connector_connection',key):secret_key='connector:'+key
        selected = [s for s in records if connection_owner(s) == key]
        if not connection and any((s.get('adapter') or {}).get('protocol')==3 or
                s.get('summary',{}).get('migration_connection_id')==key for s in selected):secret_key='connector:'+key
        if secret_key.startswith('connector:') and connection:
            from .connector_v3.coverage import account_scope
            if any(s.get('platform_id')!=connection['adapter_id'] or account_scope(s)!=connection['account_id'] for s in selected):
                raise HTTPException(409,'连接历史与其他平台或账户冲突，请先核对导入来源。')
        if not connection and not selected:
            raise HTTPException(404, '连接或其导入记录已不存在，请刷新后重试。')
        adapter_id = connection['adapter_id'] if connection else (selected[0].get('adapter') or {}).get('id', '')
        adapter_name = (vault.get('adapter', adapter_id) or vault.get('connector_package',adapter_id,{})).get('manifest', {}).get('name', adapter_id or '适配包')
        account_id = connection['account_id'] if connection else selected[0].get('account_id')
        name = adapter_name + ' · ' + vault.get('account', account_id, {}).get('name', '账户连接')
        if secret_key.startswith('connector:') and connection:
            manifest=vault.get('connector_package',adapter_id,{}).get('manifest',{})
            method=manifest.get('methods',{}).get(connection['method'],{}).get('label',connection['method'])
            scopes='、'.join(manifest.get('scopes',{}).get(s,{}).get('label',s) for s in connection['scopes'])
            name+=' · '+method+' · '+scopes
        jobs = [key]
        notes = ['删除这个适配包连接、专用 API / PDF 凭证及自动同步计划，适配包本身仍保留。',
                 '清理此连接历次导入的全部分区，包括后来取消勾选的范围；文件导入、其他连接和共用邮箱凭证保留。']
        if secret_key.startswith('connector:'):
            notes[1]='清理此连接历次导入的全部分区，包括本连接的文件导入记录；其他连接和共用邮箱凭证保留。'
            notes.append('同时删除本连接的合并成本基线、核对报告及其历史。')
            if any(s.get('summary',{}).get('migration_connection_id')==key for s in selected):
                notes.append('包括迁移时明确关联到此连接的旧导入历史；未采用旧任务的历史及其他连接的记录保留。')
            retained=vault.get('platform',adapter_id,{}).get('connector_migration_retained_records',[])
            if isinstance(retained,list) and any(ref.get('kind') in ('baseline','cost_binance_basis','cost_basis_history','cost_report','cost_report_history')
                    for ref in retained if isinstance(ref,dict)):
                notes.append('平台共用的旧成本记录和股票基线保留；如需一并清理，请使用“清除本平台本地数据”。')
    connection = (vault.get('adapter_connection', key) or vault.get('connector_connection',key)) if target.connection_id else None
    credential = vault.get('secret', secret_key, {})
    account_ids = {s.get('account_id') for s in selected}
    if connection:
        account_ids.add(connection['account_id'])
    elif key in (SOURCE, CASH_SOURCE, 'licaitong_web') and credential.get('account_id'):
        account_ids.add(credential['account_id'])
    account_ids.discard(None)
    cost_revision=None
    if secret_key.startswith('connector:'):
        from .connector_v3.cost_pools import heads,REPORT
        cost_revision=hashlib.sha256(json.dumps([heads(vault,key),vault.get(REPORT,key,{}).get('id')],sort_keys=True).encode()).hexdigest()
    return {'key': key, 'name': name, 'selected': selected, 'jobs': jobs, 'secret_key': secret_key,
            'account_ids': account_ids, 'notes': notes, 'adapter_connection': connection,
            'connected': bool(connection) if target.connection_id else bool(credential),
            'cost_revision':cost_revision,
            # A credential-only change must invalidate an earlier confirmation.
            'credential_revision': hashlib.sha256(json.dumps(credential, sort_keys=True).encode()).hexdigest()}


def connection_targets(vault, records):
    # Imported lazily to keep the request models in the router module.
    from .import_management import RemovalTarget
    adapter_ids = {c['id'] for c in vault.all('adapter_connection')}
    adapter_ids.update(c['id'] for c in vault.all('connector_connection'))
    adapter_ids.update(connection_owner(s) for s in records if connection_owner(s) not in (None, SOURCE, CASH_SOURCE, 'licaitong_web', 'binance'))
    targets = [{'desktop': True}, {'builtin': CASH_SOURCE}, {'builtin': 'binance'}, {'builtin': 'licaitong_web'}]
    targets.extend({'connection_id': key} for key in sorted(adapter_ids))
    result = []
    for target in targets:
        scope = connection_scope(vault, RemovalTarget(**target), records)
        if scope['selected'] or scope['connected']:
            result.append({'target': target, 'name': scope['name'], 'count': len(scope['selected']),
                'accounts': sorted({account_name(vault, s) for s in scope['selected']}), 'connected': scope['connected']})
    return result


def delete_connection(vault, scope, removed):
    if scope.get('adapter_cleanup'):
        from .adapter_cleanup import delete_adapter_connections
        return delete_adapter_connections(vault, scope, removed)
    vault.delete('secret', scope['secret_key'])
    key = scope['key']
    if scope['secret_key'].startswith('connector:'):
        vault.delete('secret','connector-browser:'+key)
        from .connector_v3.checkpoints import clear
        clear(vault,key)
        from .connector_v3.baselines import clear as clear_baselines
        clear_baselines(vault,key)
        from .connector_v3.cost_pools import clear as clear_costs
        clear_costs(vault,key)
        vault.delete('connector_connection',key)
        vault.delete('connector_job',key)
    elif scope['adapter_connection'] or scope['secret_key'].startswith('adapter:'):
        vault.delete('adapter_connection', key)
        vault.delete('adapter_job', key)
        blocked = vault.get('adapter_blocked', key)
        if blocked and blocked.get('kind') in ('mail_state', 'graph_mail_state'):
            vault.delete(blocked['kind'], blocked['fingerprint'])
        vault.delete('adapter_blocked', key)
    else:
        for source in scope['jobs']:
            vault.delete('config', source)
            vault.delete('job', source)
    for kind in ('import_run', 'import_gap', 'event'):
        for ident, payload in vault.db.execute('SELECT id,payload FROM records WHERE kind=?', (kind,)).fetchall():
            row = vault._decode(kind, ident, payload)
            if row.get('connection_id', row.get('source')) in scope['jobs']:
                vault.delete(kind, ident)
    if key == 'binance':
        # These records can contain several snapshot IDs. Delete only evidence
        # derived from the removed imports, never costs for a surviving account.
        surviving = {s['id'] for s in vault.all('snapshot')} - removed
        for kind in ('cost_binance_basis', 'cost_basis_history', 'cost_report', 'cost_report_history'):
            for ident, payload in vault.db.execute('SELECT id,payload FROM records WHERE kind=?', (kind,)).fetchall():
                row = vault._decode(kind, ident, payload)
                versions = (row.get('previous') or {}, row.get('next') or {}) if kind == 'cost_basis_history' else (row,)
                ids = {ident for value in versions for ident in value.get('snapshot_ids', [])}
                if ids and (removed.intersection(ids) or not surviving.intersection(ids)):
                    vault.delete(kind, ident)
