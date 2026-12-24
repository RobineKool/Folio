import asyncio
from fastapi import APIRouter, File, UploadFile
from fastapi.responses import Response
from pydantic import Field
from .package import AdapterError, MAX_PACKAGE, digest
from .schema import Strict
from ..network import api_settings
from .network import fetch
from ..uploads import MemoryUploadRoute


class InstallBody(Strict):
    preview_id: str
    digest: str
    permissions: str
    renew_trust: bool = False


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
    vault = engine.vault
    router = APIRouter(route_class=MemoryUploadRoute)

    @router.get('/api/adapters')
    def catalog():
        return engine.connectors.catalog()

    def inspect_data(data):
        return engine.connectors.inspect(data)

    @router.post('/api/adapters/inspect')
    async def inspect(file: UploadFile = File(...)):
        return await asyncio.to_thread(inspect_data, await file.read(MAX_PACKAGE + 1))

    @router.post('/api/adapters/inspect-url')
    async def inspect_url(body: InspectURL):
        def work():
            data = fetch(body.url, network=api_settings(vault))
            if body.expected_digest and digest(data) != body.expected_digest:
                raise AdapterError('下载内容与更新索引摘要不一致。')
            return inspect_data(data)
        return await asyncio.to_thread(work)

    @router.post('/api/adapters/official/{ident}')
    async def official(ident: str):
        from ..connector_v3.bundled import for_install
        def work():
            item = for_install(ident)
            if not item:
                raise AdapterError('未知官方包。')
            return inspect_data(item[0].raw)
        return await asyncio.to_thread(work)

    @router.post('/api/adapters/install')
    def install(body: InstallBody):
        with engine.lock:
            return engine.connectors.install(body.preview_id,body.digest,body.permissions,body.renew_trust)

    @router.post('/api/adapters/{ident}/action')
    def action(ident: str, body: ActionBody):
        with engine.lock:
            return engine.connectors.action(ident,body.action,body.revision,body.digest)
    @router.post('/api/adapters/{ident}/updates')
    def updates(ident: str):
        from ..connector_v3 import bundled
        return bundled.updates(engine.connectors,ident)

    @router.get('/api/adapters/{ident}/export')
    def export(ident: str):
        package=engine.connectors.load(ident,inactive=True)
        return Response(package.raw,media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="{ident}.folio-adapter"'})
    @router.get('/api/platforms')
    def platforms():
        return {'platforms': vault.all('platform'), 'accounts': vault.all('account')}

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
        from ..connector_v3.partitions import display_labels, account_partition_names, account_scope_status
        from ..connector_v3.state import blob_ids, safe_manifest
        snapshots = latest_snapshots(vault)
        history = vault.all('snapshot')
        current_connections = vault.all('connector_connection')
        connections = current_connections
        packages={p['id']:p for p in vault.all('connector_package') if isinstance(p, dict) and isinstance(p.get('id'), str)}
        blobs = blob_ids(vault)
        platforms={p['id']:p['name'] for p in vault.all('platform')}
        def latest(values):
            return max((v for v in values if v), key=lambda v: datetime.fromisoformat(v).timestamp(), default=None)
        result = []
        for account in vault.all('account'):
            def belongs(s):
                return account_scope(s)==account['id']
            package = packages.get(account['platform_id'])
            manifest = safe_manifest(package)
            owned = [s for s in snapshots if belongs(s)]
            imported = [s for s in history if belongs(s)]
            ids = {c['id'] for c in connections if c['account_id'] == account['id']}
            ids.update(s.get('connection_id') for s in owned if s.get('connection_id'))
            successes = [vault.get('connector_job',key,{}).get('last_success') for key in ids]
            result.append({**account, 'has_imports': bool(imported),
                'platform_name':platforms.get(account['platform_id'],account['platform_id']),
                'scope_status': account_scope_status(package, account['id'], current_connections, vault=vault, blobs=blobs),
                'partition_names':account_partition_names(manifest),
                'partition_labels':display_labels(manifest,account['id'],account['partitions'],
                    [c for c in current_connections if c.get('adapter_id')==account['platform_id']]),
                'last_synced_at': latest(successes), 'last_import_at': latest(s.get('fetched_at') for s in imported)})
        return result

    @router.post('/api/accounts')
    def create_account(body: AccountBody):
        return engine.connectors.create_account(body.platform_id,body.name)

    @router.post('/api/accounts/{key}/name')
    def rename(key: str, body: RenameBody):
        with vault.transaction():
            account = vault.get('account', key)
            if not account or not body.name.strip():
                raise AdapterError('账户不存在或名称无效。')
            account['name'] = body.name.strip()
            vault.put('account', key, account)
        return {'ok': True}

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

    @router.get('/api/import-runs')
    def runs():
        return sorted(vault.all('import_run', limit=100), key=lambda r: r['at'], reverse=True)

    return router
