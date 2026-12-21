"""Connection-bound cleanup; never infer ownership from a platform label alone."""
import hashlib
import json

from fastapi import HTTPException

from .identities import account_name
from .connector_v3.history import connection_owner


def connection_scope(vault, target, records):
    if target.snapshot_id:
        return None
    if target.adapter_id:
        from .adapter_cleanup import cleanup_scope
        return cleanup_scope(vault, target.adapter_id, records)
    key, secret_key = target.connection_id, 'connector:' + target.connection_id
    connection = vault.get('connector_connection',key)
    selected = [s for s in records if connection_owner(s) == key]
    if connection:
        from .connector_v3.coverage import account_scope
        if any(s.get('platform_id')!=connection['adapter_id'] or account_scope(s)!=connection['account_id'] for s in selected):
            raise HTTPException(409,'连接历史与其他平台或账户冲突，请先核对导入来源。')
    if not connection and not selected:
        raise HTTPException(404, '连接或其导入记录已不存在，请刷新后重试。')
    adapter_id = connection['adapter_id'] if connection else (selected[0].get('adapter') or {}).get('id', '')
    adapter_name = vault.get('connector_package',adapter_id,{}).get('manifest', {}).get('name', adapter_id or '适配包')
    account_id = connection['account_id'] if connection else selected[0].get('account_id')
    name = adapter_name + ' · ' + vault.get('account', account_id, {}).get('name', '账户连接')
    if connection:
        manifest=vault.get('connector_package',adapter_id,{}).get('manifest',{})
        method=manifest.get('methods',{}).get(connection['method'],{}).get('label',connection['method'])
        scopes='、'.join(manifest.get('scopes',{}).get(s,{}).get('label',s) for s in connection['scopes'])
        name+=' · '+method+' · '+scopes
    jobs = [key]
    notes = ['删除这个适配包连接、专用 API / PDF 凭证及自动同步计划，适配包本身仍保留。',
             '清理此连接历次导入的全部分区，包括本连接的文件导入记录。其他连接和共用邮箱凭证保留。',
             '同时删除本连接的合并成本基线、核对报告及其历史。']

    credential = vault.get('secret', secret_key, {})
    account_ids = {s.get('account_id') for s in selected}
    if connection:
        account_ids.add(connection['account_id'])
    account_ids.discard(None)
    from .connector_v3.cost_pools import heads,REPORT
    cost_revision=hashlib.sha256(json.dumps([heads(vault,key),vault.get(REPORT,key,{}).get('id')],sort_keys=True).encode()).hexdigest()
    return {'key': key, 'name': name, 'selected': selected, 'jobs': jobs, 'secret_key': secret_key,
            'account_ids': account_ids, 'notes': notes, 'adapter_connection': connection,
            'connected': bool(connection),
            'cost_revision':cost_revision,
            # A credential-only change must invalidate an earlier confirmation.
            'credential_revision': hashlib.sha256(json.dumps(credential, sort_keys=True).encode()).hexdigest()}


def connection_targets(vault, records):
    # Imported lazily to keep the request models in the router module.
    from .import_management import RemovalTarget
    adapter_ids = {c['id'] for c in vault.all('connector_connection')}
    adapter_ids.update(connection_owner(s) for s in records if connection_owner(s))
    targets = []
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
    vault.delete('secret','connector-browser:'+key)
    from .connector_v3.checkpoints import clear
    clear(vault,key)
    from .connector_v3.baselines import clear as clear_baselines
    clear_baselines(vault,key)
    from .connector_v3.cost_pools import clear as clear_costs
    clear_costs(vault,key)
    vault.delete('connector_connection',key)
    vault.delete('connector_job',key)
    for kind in ('import_run', 'event'):
        for ident, payload in vault.db.execute('SELECT id,payload FROM records WHERE kind=?', (kind,)).fetchall():
            row = vault._decode(kind, ident, payload)
            if row.get('connection_id', row.get('source')) in scope['jobs']:
                vault.delete(kind, ident)
