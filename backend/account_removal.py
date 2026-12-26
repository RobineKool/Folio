"""Remove an unused local account after an exact, current inventory review."""
from .adapters.package import AdapterError, canonical, digest
from .connector_v3.errors import ConnectorError
from .connector_v3.coverage import account_scope
from .connector_v3.baselines import CURRENT, HISTORY


def _inventory(service, key):
    vault = service.vault
    account = vault.get('account', key)
    if not account:
        raise ConnectorError('NOT_FOUND')
    connections = [c for c in vault.all('connector_connection') if c['account_id'] == key]
    ids = {c['id'] for c in connections}
    if ids & service.active.keys():
        raise ConnectorError('BUSY')
    runs = [row for row in vault.all('import_run') if row.get('account_id') == key or row.get('connection_id') in ids]
    jobs = {c['id']: vault.get('connector_job', c['id'], {}) for c in connections}
    imported = any(account_scope(s) == key for s in vault.all('snapshot'))
    baseline = any(row.get('account_id') == key or row.get('connection_id') in ids
        for kind in (CURRENT, HISTORY) for row in vault.all(kind))
    journal = any((row.get('location') or {}).get('account_id') == key for row in vault.all('realized_pnl'))
    if (imported or baseline or journal or any(c.get('verified') for c in connections)
            or any(j.get('last_success') for j in jobs.values()) or any(row.get('status') == 'success' for row in runs)):
        raise AdapterError('此入口仅删除尚未导入的空账户。账户已有持仓、历史、基线或其他引用时，请保留并通过对应数据管理入口处理。')
    state = {'account': account, 'connections': connections, 'jobs': jobs, 'runs': runs}
    return state, {'revision': digest(canonical(state)), 'account_id': key, 'account_name': account['name'],
        'connections': len(connections), 'credentials': sum(bool(vault.get('secret', 'connector:' + c['id'])) for c in connections),
        'diagnostic_records': len(runs)}


def preview(service, key):
    with service.lock, service.vault.transaction():
        return _inventory(service, key)[1]


def remove(service, key, revision):
    with service.lock, service.vault.transaction():
        state, plan = _inventory(service, key)
        if revision != plan['revision']:
            raise ConnectorError('CONFLICT')
        for connection in state['connections']:
            service.disconnect(connection['id'], connection['revision'])
        for row in state['runs']:
            service.vault.delete('import_run', row['id'])
        service.vault.delete('account', key)
        return {'ok': True}
