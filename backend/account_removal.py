"""Remove an unused local account after an exact, current inventory review."""
from .adapters.package import AdapterError, canonical, digest
from .connector_v3.errors import ConnectorError
from .connector_v3.coverage import account_scope
from .connector_v3.baselines import CURRENT, HISTORY


def _references(value, key):
    if isinstance(value, dict):
        return any(_references(v, key) for v in value.values())
    if isinstance(value, list):
        return any(_references(v, key) for v in value)
    return value == key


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
    migrated = (any(name.startswith('connector_migration') or name == 'connector_account_alias' for name in account)
        or any(c.get('migration_source') or c.get('migration_credential_ref') for c in connections))
    related = any(_references(value, key) for row in vault.all('account') + vault.all('platform')
        if row.get('id') != key for name, value in row.items() if name.startswith('connector_'))
    imported = any(s.get('account_id') == key or account_scope(s) == key or
        s.get('summary', {}).get('migration_source_account_id') == key for s in vault.all('snapshot'))
    baseline = any(row.get('account_id') == key or row.get('connection_id') in ids
        for kind in (CURRENT, HISTORY) for row in vault.all(kind))
    legacy = any(c.get('account_id') == key for c in vault.all('adapter_connection'))
    if (migrated or related or imported or baseline or legacy or any(c.get('verified') for c in connections)
            or any(j.get('last_success') for j in jobs.values()) or any(row.get('status') == 'success' for row in runs)):
        raise AdapterError('此入口仅删除尚未导入的空账户。账户已有持仓、历史、基线或迁移引用时，请保留并通过对应数据管理入口处理。')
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
            service.disconnect(connection['id'], connection['revision'], prune_migration=False)
        for row in state['runs']:
            service.vault.delete('import_run', row['id'])
        service.vault.delete('account', key)
        return {'ok': True}
