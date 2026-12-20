"""Preview and atomically remove imported snapshots without hiding whole accounts."""
import hashlib
import json
import secrets
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .identities import account_name
from .models import Schedule, now
from .portfolio import latest_snapshots, select_latest_snapshots, record_observation, holding_id
from .usmart_desktop_data import SOURCE, CASH_SOURCE, PARTITION, CASH_PARTITION, LEGACY_PARTITION, is_desktop, compose_snapshots
from .connection_removal import BINANCE_SOURCES, connection_scope, connection_targets, delete_connection
from .connector_v3.history import connection_owner,overlapping_connections


class RemovalTarget(BaseModel):
    model_config = ConfigDict(extra='forbid')
    snapshot_id: str | None = Field(default=None, min_length=1, max_length=64)
    desktop: bool = False
    builtin: Literal['binance', 'licaitong_web', 'usmart_desktop_cash'] | None = None
    connection_id: str | None = Field(default=None, min_length=1, max_length=100)
    adapter_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode='after')
    def one_target(self):
        if sum((bool(self.snapshot_id), self.desktop, bool(self.builtin), bool(self.connection_id), bool(self.adapter_id))) != 1:
            raise ValueError('请选择一条导入记录、一个连接或一个平台。')
        if self.connection_id in (SOURCE, CASH_SOURCE, 'licaitong_web', 'binance'):
            raise ValueError('内置连接请使用对应的来源入口。')
        return self


class RemovalBody(RemovalTarget):
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')


def describe(vault, snap):
    return {**{k: snap.get(k) for k in ('id', 'source', 'method', 'as_of', 'fetched_at', 'account_id', 'partition_id')},
        'partition_label': snap.get('summary', {}).get('connector_scope_label'),
        'account': account_name(vault, snap), 'holding_count': len(snap['holdings']),
        'desktop': is_desktop(snap)}


def import_history(vault):
    with vault.transaction():
        heads = {s['id'] for s in latest_snapshots(vault)}
        records = sorted(vault.all('snapshot'), key=lambda s: datetime.fromisoformat(s['fetched_at']), reverse=True)
        return {'items': [{**describe(vault, s), 'current': s['id'] in heads}
                          for s in records if s['source'] != 'cash'], 'connections': connection_targets(vault, records)}


def remaining_snapshots(records, removed):
    # A surviving correction must continue to suppress its original document
    # when an intermediate revision is removed.
    by_id = {s['id']: s for s in records}
    result = []
    for snap in records:
        if snap['id'] in removed:
            continue
        parent, seen = snap.get('supersedes'), set()
        while parent in removed and parent not in seen:
            seen.add(parent)
            parent = by_id[parent].get('supersedes')
        result.append({**snap, 'supersedes': None if parent in seen else parent})
    return result


def affected_observations(vault, selected):
    ids = {s['id'] for s in selected}
    result = []
    for ident, payload in vault.db.execute("SELECT id,payload FROM records WHERE kind='observation'").fetchall():
        row = vault._decode('observation', ident, payload)
        if 'snapshot_ids' in row:
            affected = bool(ids.intersection(row['snapshot_ids']))
        else:
            # Older versions did not retain snapshot provenance. Only invalidate
            # records that could contain this import; never invent historical FX.
            affected = any(any([s['source'], name] in row.get('accounts', []) for name in (s['account'], account_name(vault, s)))
                and datetime.fromisoformat(row['at']) >= datetime.fromisoformat(s['fetched_at'])
                for s in selected) if row.get('at') else False
        if affected:
            result.append(ident)
    return result


def related_jobs(vault, selected, desktop=False):
    jobs = {SOURCE} if desktop else set()
    connections = vault.all('adapter_connection')+vault.all('connector_connection')
    for snap in selected:
        partition = snap.get('partition_id', 'holdings')
        for connection in connections:
            partitions = set(connection.get('partition_map', {}).values()) or set(connection.get('scopes',[])) or {connection.get('partition_id', 'holdings')}
            if connection.get('account_id') == snap.get('account_id') and partition in partitions:
                jobs.add(connection['id'])
        jobs.update(overlapping_connections(vault,snap))
        if connection_owner(snap):jobs.add(connection_owner(snap))
        if snap.get('summary',{}).get('migrated_coverage'):
            continue  # Migration provenance must not resurrect retired native jobs.
        account = vault.get('account', snap.get('account_id'), {})
        legacy_source = account.get('legacy_source', snap['source'])
        if partition == 'holdings' and legacy_source in BINANCE_SOURCES and (account.get('legacy_source') or not snap.get('connection_id')):
            jobs.add(legacy_source)
            if legacy_source in ('binance_spot', 'binance_earn', 'binance_funding'):
                jobs.add('binance_costs')
        elif partition == 'holdings' and legacy_source in ('usmart', 'licaitong'):
            source = legacy_source + '_mail'
            if vault.get('config', source, {}).get('expected_account') == account.get('legacy_account', snap['account']):
                jobs.add(source)
        for source, source_partition in ((SOURCE, PARTITION), (SOURCE, LEGACY_PARTITION), (CASH_SOURCE, CASH_PARTITION), ('licaitong_web', 'holdings')):
            if partition == source_partition and vault.get('secret', source, {}).get('account_id') == snap.get('account_id'):
                jobs.add(source)
    return sorted(jobs)


def removal_plan(vault, target):
    records = vault.all('snapshot')
    scope = connection_scope(vault, target, records)
    selected = scope['selected'] if scope else [s for s in records if s['id'] == target.snapshot_id]
    if not selected and not scope:
        raise HTTPException(404, '导入记录已不存在，请刷新后重试。')
    if any(s['source'] == 'cash' for s in selected):
        raise HTTPException(400, '场外现金请在现金账户中管理。')
    removed = {s['id'] for s in selected}
    remaining = remaining_snapshots(records, removed)
    accounts = {s.get('account_id') for s in selected}
    if scope:
        accounts.update(scope['account_ids'])
    from .identities import linked_account_ids
    from .connector_v3.coverage import managed,account_scope
    for snap in selected:
        if managed(snap):accounts.update(linked_account_ids(vault,account_scope(snap)))
    from .connector_v3.coverage import current_view
    after = current_view(select_latest_snapshots(remaining))
    jobs = related_jobs(vault, selected, target.desktop)
    if scope:
        jobs = sorted(set(jobs) | set(scope['jobs']))
    observations = affected_observations(vault, selected)
    revision_data = {'target': target.model_dump(include=set(RemovalTarget.model_fields)),
        'snapshots': sorted(records, key=lambda s: s['id']),
        'accounts': [vault.get('account', key) for key in sorted(accounts)],
        'credential_revision': scope['credential_revision'] if scope else None,
        'cost_revision':scope.get('cost_revision') if scope else None,
        'manual':[(ident,vault.get('override',ident),vault.get('pnl_override',ident))
            for ident in sorted({holding_id(s,h) for s in selected for h in s['holdings']})],
        'jobs': [(j, vault.get('config', j), vault.get('adapter_connection', j),vault.get('connector_connection',j)) for j in jobs],
        'observations': observations}
    revision = hashlib.sha256(json.dumps(revision_data, sort_keys=True).encode()).hexdigest()
    public = {'revision': revision, 'count': len(selected), 'holding_count': sum(len(s['holdings']) for s in selected),
        'accounts': sorted({vault.get('account', key, {}).get('name', key) for key in accounts}), 'desktop': target.desktop,
        'disconnect': bool(scope), 'connection_name': scope['name'] if scope else None,
        'connection_notes': scope['notes'] if scope else [],
        'account_ids': sorted(accounts),
        'selected': [describe(vault, s) for s in selected] if not scope else [],
        'remaining': [describe(vault, s) for s in after if s.get('account_id') in accounts],
        'observation_count': len(observations), 'paused_jobs': jobs}
    if target.adapter_id:
        public.update(adapter_cleanup=True, account_count=len(scope['owned_accounts']),
                      connection_count=scope['local_data']['connections'], local_data=scope['local_data'])
    return public, selected, remaining, observations


def remove_imports(vault, target):
    """Caller holds the engine and acquisition locks as well as the vault transaction."""
    plan, selected, remaining, observations = removal_plan(vault, target)
    if not secrets.compare_digest(plan['revision'], target.revision):
        raise HTTPException(409, '导入记录或同步设置已变化，请关闭确认框并重新预览。')
    removed = {s['id'] for s in selected}
    scope = connection_scope(vault, target, vault.all('snapshot'))
    for source in plan['paused_jobs']:
        if scope and source in scope['jobs']:
            continue  # These jobs are deleted with the connection below.
        connector = vault.get('connector_connection',source)
        connection = vault.get('adapter_connection', source) or connector
        if connection:
            connection['schedule']['mode'] = 'off'
            connection['revision'] = secrets.token_hex(16)
            if connector:connection['verified']=False
            vault.put('connector_connection' if connector else 'adapter_connection', source, connection)
        else:
            if source not in (*BINANCE_SOURCES, SOURCE, CASH_SOURCE, 'licaitong_web', 'usmart_mail', 'licaitong_mail'):
                continue  # Orphan adapter imports must not create native jobs.
            config = vault.get('config', source, {'schedule': Schedule().model_dump()})
            config['schedule']['mode'] = 'off'
            vault.put('config', source, config)
        kind = 'connector_job' if connector else 'adapter_job' if connection else 'job'
        state = vault.get(kind, source, {})
        state.update(status='cancelled', next_run=None, message='已撤销导入，自动同步已暂停。')
        vault.put(kind, source, state)
    if scope:
        delete_connection(vault, scope, removed)
    for snap in selected:
        vault.delete('snapshot', snap['id'])
        vault.delete('cost_statement', snap['id'])
    for snap in remaining:
        old = vault.get('snapshot', snap['id'])
        if old.get('supersedes') != snap.get('supersedes'):
            vault.put('snapshot', snap['id'], snap)
    for document in vault.all('adapter_document'):
        if document.get('snapshot_id') in removed:
            vault.delete('adapter_document', document['id'])
    # Imported stock baselines also drive subsequent API reconstruction.
    baseline = vault.get('baseline', 'stocks')
    if baseline and any(s['source'] == 'binance_stocks' and s['method'] not in ('api', 'reconstructed') and s['account'] == baseline['account']
            and s['as_of'] == baseline['as_of'] and s.get('source_hash') == baseline.get('source_hash') for s in selected):
        prior = [s for s in remaining if s['source'] == 'binance_stocks' and s['method'] not in ('api', 'reconstructed')]
        if prior:
            vault.put('baseline', 'stocks', max(prior, key=lambda s: (datetime.fromisoformat(s['as_of']), datetime.fromisoformat(s['fetched_at']))))
        else:
            vault.delete('baseline', 'stocks')
    surviving_rows = {holding_id(s, h) for s in remaining for h in s['holdings']}
    for snap in selected:
        for holding in snap['holdings']:
            ident = holding_id(snap, holding)
            if ident not in surviving_rows:
                for kind in ('override', 'pnl_override'):
                    vault.delete(kind, ident)
    for account_id in plan['account_ids']:
        account = vault.get('account', account_id)
        if not account:
            continue
        account_snaps = [s for s in remaining if s.get('account_id') == account_id]
        linked = any(c.get('account_id') == account_id for c in vault.all('adapter_connection')+vault.all('connector_connection')) or any(
            vault.get('secret', source, {}).get('account_id') == account_id for source in (SOURCE, CASH_SOURCE, 'licaitong_web'))
        associated=any(a.get('platform_id')==account.get('platform_id') and (a.get('connector_account_alias')==account_id
            or any(t['account_id']==account_id for t in a.get('connector_migration_targets',[]))) for a in vault.all('account'))
        retained=associated or account.get('connector_migration_task_history') or account.get('connector_migration_targets')
        if not account_snaps and not linked and account.get('legacy_source') and not retained:
            vault.delete('account', account_id)
        elif scope and not account_snaps and not linked and not retained:
            # Adapter accounts are created explicitly, before their first import.
            # Keep the empty account but release its imported identity binding.
            account.pop('fingerprint', None)
            account.pop('connector_identity',None)
            vault.put('account', account_id, account)
        else:
            for partition in (PARTITION, CASH_PARTITION, LEGACY_PARTITION):
                if partition in account['partitions'] and not any(s.get('partition_id') == partition for s in account_snaps):
                    account['partitions'].remove(partition)
            vault.put('account', account_id, account)
    if target.adapter_id:
        from .adapter_cleanup import finish_cleanup
        finish_cleanup(vault, scope, selected, remaining)
    vault.delete('meta', 'indexed')
    latest_snapshots(vault)
    for ident in observations:
        vault.delete('observation', ident)
    record_observation(vault, vault.get('settings', 'general', {'base': 'USD'})['base'])
    if not target.adapter_id:
        ident = secrets.token_hex(16)
        vault.put('event', ident, {'source': scope['key'] if scope else selected[0]['source'],
            'at': now(), 'status': 'cancelled', 'message': f'已撤销 {len(selected)} 条导入' + ('并删除连接及专用凭证。' if scope else '；相关自动同步已暂停。')})
    return {'removed': len(selected), 'disconnected': bool(scope)}


def import_router(engine):
    router = APIRouter(prefix='/api/imports')
    vault = engine.vault

    @router.get('')
    def history():
        return import_history(vault)

    @router.post('/removal-preview')
    def preview(body: RemovalTarget):
        with vault.transaction():
            return removal_plan(vault, body)[0]

    @router.post('/remove')
    def remove(body: RemovalBody):
        # Same acquisition -> vault lock order as the readers. Keep trigger and
        # preview confirmation from racing with removal, including adapter jobs.
        with engine.lock, engine.connectors.lock, engine.market.lock, vault.transaction():
            if engine.active or engine.adapters.active or engine.connectors.active:
                raise HTTPException(409, '请等待同步结束，并完成或取消持仓预览后再撤销导入。')
            if (body.builtin == 'binance' or body.adapter_id) and engine.market.running:
                raise HTTPException(409, '请等待行情更新结束后再清理本地数据。')
            result=remove_imports(vault, body)
            engine.connectors.prune_removed()
            return result

    return router
