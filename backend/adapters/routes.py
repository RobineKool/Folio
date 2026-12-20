import asyncio
from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import Field
from .package import AdapterError, MAX_PACKAGE, digest, canonical, read_json, read_signed_archive
from .schema import Strict
from .network import fetch
from ..legacy_connectors import LegacyConnectorRetired
from ..uploads import MemoryUploadRoute
from ..connector_v3.migration_review import ResolveBody as MigrationResolveBody


class InstallBody(Strict):
    preview_id: str
    digest: str
    permissions: str
    renew_trust: bool = False
    migrate_legacy: bool = False


class InspectURL(Strict):
    url: str = Field(max_length=1000)
    expected_digest: str | None = None


class ActionBody(Strict):
    action: str
    revision: str
    digest: str | None = None


class DisconnectBody(Strict):
    revision: str = Field(min_length=1,max_length=100)


class AccountBody(Strict):
    platform_id: str
    name: str = Field(min_length=1, max_length=100)


class RenameBody(Strict):
    name: str = Field(min_length=1, max_length=100)


class PartitionBody(Strict):
    partition_id: str = Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')


def adapter_router(engine):
    service, vault = engine.adapters, engine.vault
    registry = service.registry
    router = APIRouter(route_class=MemoryUploadRoute)

    @router.get('/api/adapters')
    def catalog():
        legacy=registry.catalog();new=engine.connectors.catalog()
        current_bundled={item['id'] for item in new['bundled']}
        old={kind:[{**item,'execution_retired':True,'bundled_upgrade':item['id'] in current_bundled} for item in legacy.get(kind,[])]
            for kind in ('bundled','installed','retained')}
        return {'bundled':old['bundled']+new['bundled'],
            'installed':old['installed']+new['installed'],'retained':old['retained']+new['retained']}

    def inspect_data(data):
        manifest=read_json(read_signed_archive(data)['files']['manifest.json'])
        if manifest.get('protocol_version')!=3:
            raise LegacyConnectorRetired()
        return engine.connectors.inspect(data)

    @router.get('/api/adapters/policies')
    def policies():
        return registry.policies.catalog()

    @router.post('/api/adapters/policies/inspect')
    @router.post('/api/adapters/policies/inspect-url')
    @router.post('/api/adapters/policies/install')
    def retired_policy():
        raise LegacyConnectorRetired()

    @router.get('/api/adapters/policies/{hash}/export')
    def export_policy(hash: str):
        return Response(registry.policies.export(hash),media_type='application/json',
            headers={'Content-Disposition':'attachment; filename="service.folio-policy"'})

    @router.post('/api/adapters/inspect')
    async def inspect(file: UploadFile = File(...)):
        return await asyncio.to_thread(inspect_data, await file.read(MAX_PACKAGE + 1))

    @router.post('/api/adapters/inspect-url')
    async def inspect_url(body: InspectURL):
        def work():
            data = fetch(body.url, network=vault.get('settings', 'binance_network', {}))
            if body.expected_digest and digest(data) != body.expected_digest:
                raise AdapterError('下载内容与更新索引摘要不一致。')
            return inspect_data(data)
        return await asyncio.to_thread(work)

    @router.post('/api/adapters/official/{ident}')
    async def official(ident: str):
        from .archive_registry import BUNDLED, OFFICIAL
        if ident not in OFFICIAL.values():raise AdapterError('未知官方包。')
        def work():
            raw=(BUNDLED/(ident+'.folio-adapter')).read_bytes()
            manifest=read_json(read_signed_archive(raw)['files']['manifest.json'])
            if manifest.get('id')!=ident:raise AdapterError('随附包身份与文件名不匹配。')
            return inspect_data(raw)
        return await asyncio.to_thread(work)

    @router.post('/api/adapters/install')
    def install(body: InstallBody):
        with engine.lock:
            if not body.preview_id.startswith('c3_'):raise LegacyConnectorRetired()
            return engine.connectors.install(body.preview_id,body.digest,body.permissions,body.renew_trust,body.migrate_legacy)

    @router.post('/api/adapters/migration/resolve')
    def resolve_migration(body:MigrationResolveBody):
        with engine.lock:return engine.connectors.resolve_migration(body.preview_id,body.choices)

    @router.post('/api/adapters/{ident}/action')
    def action(ident: str, body: ActionBody):
        with engine.lock:
            if vault.get('connector_package',ident):
                return engine.connectors.action(ident,body.action,body.revision,body.digest)
            if body.action not in ('disable','uninstall'):raise LegacyConnectorRetired()
            return registry.change(ident, body.action, body.revision, body.digest)

    @router.post('/api/adapters/{ident}/updates')
    def updates(ident: str):
        from ..connector_v3 import bundled
        if vault.get('connector_package',ident) or ident in bundled.packages():
            return bundled.updates(engine.connectors,ident)
        raise LegacyConnectorRetired()

    @router.get('/api/adapters/{ident}/export')
    def export(ident: str):
        if vault.get('connector_package',ident):
            package=engine.connectors.load(ident,inactive=True)
            return Response(package.raw,media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="{ident}.folio-adapter"'})
        package = service.export(ident)
        return Response(package['raw'], media_type='application/octet-stream',
                        headers={'Content-Disposition': f'attachment; filename="{ident}-{package["manifest"]["version"]}.folio-adapter"'})

    @router.get('/api/platforms')
    def platforms():
        return {'platforms': vault.all('platform'), 'accounts': service.accounts()}

    @router.post('/api/platforms/{key}/name')
    def rename_platform(key: str, body: RenameBody):
        with vault.transaction():
            platform = vault.get('platform', key)
            if not platform or not body.name.strip():
                raise AdapterError('平台不存在或名称无效。')
            platform['name'] = body.name.strip()
            vault.put('platform', key, platform)
        return {'ok': True}

    @router.get('/api/accounts')
    def accounts():
        from datetime import datetime
        from ..portfolio import latest_snapshots
        from ..connector_v3.coverage import account_scope
        from ..connector_v3.partitions import display_labels, account_partition_names
        snapshots = latest_snapshots(vault)
        history = vault.all('snapshot')
        current_connections = vault.all('connector_connection')
        connections = vault.all('adapter_connection')+current_connections
        packages={p['id']:p['manifest'] for p in vault.all('connector_package')}
        platforms={p['id']:p['name'] for p in vault.all('platform')}
        def latest(values):
            return max((v for v in values if v), key=lambda v: datetime.fromisoformat(v).timestamp(), default=None)
        result = []
        for account in service.accounts():
            def belongs(s):
                return (s.get('account_id')==account['id'] or account_scope(s)==account['id'] or
                    s.get('summary',{}).get('migration_source_account_id')==account['id'] or
                    'migration_source_account_id' not in s.get('summary',{}) and account.get('connector_migration_parent')==s.get('account_id') and
                    s.get('partition_id','holdings') in account.get('connector_migration_partitions',[]))
            owned = [s for s in snapshots if belongs(s)]
            imported = [s for s in history if belongs(s)]
            ids = {c['id'] for c in connections if c['account_id'] == account['id']}
            ids.update(s.get('connection_id') for s in owned if s.get('connection_id'))
            successes = [vault.get('connector_job',key,{}).get('last_success') or vault.get('adapter_job', key, {}).get('last_success') or vault.get('job', key, {}).get('last_success') for key in ids]
            result.append({**account, 'has_imports': bool(imported),
                'platform_name':platforms.get(account['platform_id'],account['platform_id']),
                'partition_names':account_partition_names(packages.get(account['platform_id'],{})),
                'partition_labels':display_labels(packages.get(account['platform_id'],{}),account['id'],account['partitions'],
                    [c for c in current_connections if c.get('adapter_id')==account['platform_id']]),
                'last_synced_at': latest(successes), 'last_import_at': latest(s.get('fetched_at') for s in imported)})
        return result

    @router.post('/api/accounts')
    def create_account(body: AccountBody):
        if vault.get('connector_package',body.platform_id):return engine.connectors.create_account(body.platform_id,body.name)
        raise LegacyConnectorRetired()

    @router.post('/api/accounts/{key}/name')
    def rename(key: str, body: RenameBody):
        return service.rename_account(key, body.name)

    @router.get('/api/accounts/{key}/removal')
    def preview_empty_account_removal(key: str):
        from ..account_removal import preview
        return preview(engine.connectors, key)

    @router.post('/api/accounts/{key}/remove')
    def remove_empty_account(key: str, body: DisconnectBody):
        from ..account_removal import remove
        return remove(engine.connectors, key, body.revision)

    @router.post('/api/accounts/{key}/partitions')
    def partition(key: str, body: PartitionBody):
        with vault.transaction():
            account = vault.get('account', key)
            if not account or len(account['partitions']) >= 20:
                raise AdapterError('账户不存在或分区过多。')
            if body.partition_id not in account['partitions']:
                account['partitions'].append(body.partition_id)
                vault.put('account', key, account)
        return {'ok': True}

    @router.post('/api/imports/preview')
    @router.post('/api/imports/commit')
    def retired_import():
        raise LegacyConnectorRetired()

    @router.get('/api/connections/adapters')
    def connections():
        return [{**c, 'state': vault.get('adapter_job', c['id'], {}), 'running': c['id'] in service.active,
                 'credentials': {k: bool(v) for k, v in vault.get('secret', 'adapter:' + c['id'], {}).items()},
                 'execution_retired': True, 'blocked': digest(canonical(vault.get('adapter_blocked', c['id']))) if vault.get('adapter_blocked', c['id']) else None} for c in vault.all('adapter_connection')]+engine.connectors.connections()

    @router.post('/api/connections/adapters')
    def retired_connection():
        raise LegacyConnectorRetired()

    @router.post('/api/connections/adapters/{key}')
    @router.post('/api/connections/adapters/{key}/credentials')
    @router.post('/api/connections/adapters/{key}/sync')
    @router.post('/api/connections/adapters/{key}/preview')
    @router.post('/api/connections/adapters/{key}/skip')
    def retired_connection_action(key: str):
        raise LegacyConnectorRetired()

    @router.post('/api/connections/adapters/{key}/disconnect')
    def disconnect(key:str,body:DisconnectBody):
        with vault.transaction():
            connection=vault.get('adapter_connection',key)
            if not connection or connection['revision']!=body.revision or key in service.active:
                raise AdapterError('连接已变化或正在运行，请刷新后重试。')
            for kind in ('adapter_connection','adapter_job','adapter_blocked'):
                vault.delete(kind,key)
            vault.delete('secret','adapter:'+key)
        return {'ok':True}

    @router.get('/api/import-runs')
    def runs():
        return sorted(vault.all('import_run', limit=100), key=lambda r: r['at'], reverse=True)

    return router
