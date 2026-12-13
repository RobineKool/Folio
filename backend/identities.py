"""Stable portfolio identities, with legacy row IDs retained for cost overrides."""
import hashlib
import uuid
from .models import now

PLATFORMS = {'binance': '币安', 'usmart': '盈立 SG', 'licaitong': '微信理财通',
             'manual': '其他平台', 'cash': '场外现金'}


def stable(*parts):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'folio:' + ':'.join(parts)).hex


def platform_for(source):
    return 'binance' if source.startswith('binance_') else source


def holding_aliases(record, account):
    """Host migration aliases are partition-specific; unrelated rows stay new."""
    partition=record.get('summary',{}).get('identity_partition',record.get('partition_id','holdings'))
    aliases=account.get('connector_holding_ids_by_partition',{}).get(partition,account.get('connector_holding_ids',{}))
    keys={h.get('market','')+':'+h['symbol'] for h in record['holdings']}
    return {key:aliases[key] for key in keys if key in aliases}


def linked_account_ids(vault, account_id):
    account=vault.get('account',account_id,{})
    return {account_id,*[a['id'] for a in vault.all('account')
        if a.get('connector_account_alias')==account_id and a.get('platform_id')==account.get('platform_id')]}


def bind_snapshot(vault, record):
    source, label = record['source'], record['account']
    platform = record.get('platform_id') or platform_for(source)
    account = record.get('account_id') or stable('legacy-account', source, label)
    partition = record.get('partition_id') or 'holdings'
    existing = vault.get('account', account)
    if existing and existing['platform_id'] != platform:
        raise ValueError('账户与平台不一致。')
    if not vault.get('platform', platform):
        vault.put('platform', platform, {'id': platform, 'name': PLATFORMS.get(platform, platform)})
    if not existing:
        existing = {'id': account, 'platform_id': platform, 'name': record.get('summary', {}).get('cash_name', label),
                    'partitions': [partition], 'created_at': now()}
        if not record.get('account_id'):
            existing['legacy_source'], existing['legacy_account'] = source, label
        if record.get('summary', {}).get('account_fingerprint'):
            existing['fingerprint'] = record['summary']['account_fingerprint']
        vault.put('account', account, existing)
    if partition not in existing['partitions']:
        raise ValueError('账户分区不存在。')
    record.update(platform_id=platform, account_id=account, partition_id=partition)
    from .connector_v3.coverage import managed
    current_coverage=managed(record)
    if record.get('method')=='connector' or current_coverage:
        aliases=holding_aliases(record,existing)
        if aliases:record.setdefault('summary',{})['holding_ids']=aliases
    if 'legacy_source' in existing and not ((record.get('method')=='connector' or current_coverage) and 'connector_holding_ids_by_partition' in existing):
        from .instruments import identify
        markets = existing.setdefault('legacy_markets', {})
        for holding in record['holdings']:
            markets.setdefault(holding['symbol'], holding.get('market') or identify(source, holding)['market'])
        vault.put('account', account, existing)
        record['legacy_identity'] = [existing['legacy_source'], existing['legacy_account']]
        record['legacy_markets'] = markets
    return record


def current_key(record):
    if record.get('account_id'):
        return stable('current', record['account_id'], record.get('partition_id', 'holdings'))
    return hashlib.sha256((record['source'] + ':' + record['account']).encode()).hexdigest()


def migrate(vault):
    if vault.get('meta', 'identity_schema') == 2:
        return
    vault.migration_backup(2)
    with vault.transaction():
        for record in vault.all('snapshot'):
            bind_snapshot(vault, record)
            vault.put('snapshot', record['id'], record)
        for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():
            vault.delete('current', row[0])
        vault.delete('meta', 'indexed')
        vault.put('meta', 'identity_schema', 2)


def account_name(vault, snap):
    if snap['source'] == 'cash':
        return snap.get('summary', {}).get('cash_name', snap['account'])
    record = vault.get('account', snap.get('account_id', ''), {})
    return record.get('name', snap.get('summary', {}).get('cash_name', snap['account']))


def partition_label(snap, manifest):
    """Display the source scope without using it as a holding or account ID."""
    summary = snap.get('summary', {})
    manual = summary.get('manual_coverage', {})
    scope = summary.get('connector_scope') or summary.get('acquisition', {}).get('scope')
    partition = snap.get('partition_id', 'holdings')
    return (summary.get('connector_scope_label') or manifest.get('scopes', {}).get(scope or partition, {}).get('label')
            or manual.get('label') or ('完整持仓' if partition == 'holdings' else partition))
