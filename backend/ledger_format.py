"""Reject incompatible platform data before constructing execution services."""
from .adapters.trust import check_publisher


def check_account(row):
    # Unknown identity metadata must never be silently discarded on import.
    if any(name.startswith('connector_') and name != 'connector_identities' for name in row) or 'fingerprint' in row:
        raise ValueError('不支持的账户绑定。请保留原账本，使用独立数据目录启动。')
    identities = row.get('connector_identities', {})
    if not isinstance(identities, dict) or not all(isinstance(v, str) and v for v in identities.values()):
        raise ValueError('账户身份记录无效。')


def check_observation(row):
    ids = row.get('snapshot_ids')
    if not isinstance(ids, list) or not all(isinstance(key, str) and key for key in ids):
        raise ValueError('历史观察缺少快照依据。')


def check_snapshot(row):
    if not row.get('account_id') or not row.get('partition_id'):
        raise ValueError('不支持缺少账户或分区的持仓。')
    from .row_kinds import check_adjustments
    check_adjustments(row)
    source = row.get('source')
    if source in ('manual', 'cash') and not row.get('adapter'):
        return
    platform = row.get('platform_id')
    if platform and source == 'custom.' + platform and row.get('account_id'):
        adapter = row.get('adapter') or {}
        if row.get('method') == 'manual' and not adapter:
            return
        if row.get('method') == 'connector' and adapter.get('protocol') == 3 and adapter.get('id') == platform:
            return
    raise ValueError('账本含不支持的来源数据。请保留原账本，使用独立数据目录启动。')


def require_current(vault):
    from .portfolio import migrate_manual_holding_ids
    with vault.transaction():
        protocol = vault.get('meta', 'platform_protocol')
        if protocol == 3:
            migrate_manual_holding_ids(vault)
            return
        if protocol is not None:
            raise ValueError('账本协议不受支持。请保留原账本，使用独立数据目录启动。')
        if vault.db.execute("""SELECT 1 FROM records WHERE kind IN
            ('adapter','adapter_connection','api_policy','baseline','cost_report')
            OR (kind='config' AND id NOT IN ('mail_connection','fx'))
            OR (kind='meta' AND id LIKE 'connector-migration:%') LIMIT 1""").fetchone():
            raise ValueError('此账本包含旧版连接或迁移记录。请保留原账本，使用独立数据目录启动。')
        for item in vault.all('connector_package'):
            if not isinstance(item, dict) or not isinstance(item.get('manifest'), dict):
                raise ValueError('仅支持协议 3 适配包。')
            manifest = item['manifest']
            if manifest.get('format_version') != 2 or manifest.get('protocol_version') != 3:
                raise ValueError('仅支持协议 3 适配包。')
            check_publisher(item['id'], item['publisher'])
        from .connector_v3.backup import portable_record
        for item in vault.all('connector_connection'):
            portable_record('connector_connection', item['id'], item)
        for account in vault.all('account'):
            check_account(account)
        for row in vault.all('observation'):
            check_observation(row)
        for row in vault.all('snapshot'):
            check_snapshot(row)
        vault.put('meta', 'platform_protocol', 3)
        migrate_manual_holding_ids(vault)
