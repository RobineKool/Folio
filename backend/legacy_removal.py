"""Deletion plans for historical native records, isolated from current connectors."""
from datetime import datetime
from .legacy_accounts import JOBS, SHARED_API
from .usmart_desktop_data import SOURCE, CASH_SOURCE, PARTITION, CASH_PARTITION, LEGACY_PARTITION, is_desktop

BINANCE_SOURCES = JOBS[SHARED_API]
TARGETS = ({'desktop': True}, {'builtin': CASH_SOURCE}, {'builtin': SHARED_API}, {'builtin': 'licaitong_web'})


def builtin_binance(snap):
    return (snap['source'] in BINANCE_SOURCES and not snap.get('connection_id')
            and not snap.get('summary',{}).get('migrated_coverage') and snap.get('method') in ('api', 'reconstructed'))


def removal_scope(target, records):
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
        raise ValueError('Unknown historical connection')
    return key, name, secret_key, selected, jobs, notes


def prune_costs(vault, key, removed):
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


def related_jobs(vault, snap, partition):
    jobs = set()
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
    return jobs


def restore_baseline(vault, selected, remaining):
    # Imported stock baselines also drive subsequent API reconstruction.
    baseline = vault.get('baseline', 'stocks')
    if baseline and any(s['source'] == 'binance_stocks' and s['method'] not in ('api', 'reconstructed') and s['account'] == baseline['account']
            and s['as_of'] == baseline['as_of'] and s.get('source_hash') == baseline.get('source_hash') for s in selected):
        prior = [s for s in remaining if s['source'] == 'binance_stocks' and s['method'] not in ('api', 'reconstructed')]
        if prior:
            vault.put('baseline', 'stocks', max(prior, key=lambda s: (datetime.fromisoformat(s['as_of']), datetime.fromisoformat(s['fetched_at']))))
        else:
            vault.delete('baseline', 'stocks')


def release_desktop_partitions(account, snapshots):
    if account.get('platform_id') != 'usmart':
        return
    for partition in (PARTITION, CASH_PARTITION, LEGACY_PARTITION):
        if partition in account['partitions'] and not any(s.get('partition_id') == partition for s in snapshots):
            account['partitions'].remove(partition)
