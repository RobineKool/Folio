"""Immutable legacy desktop identifiers and financial history composition."""
from datetime import datetime

from .instruments import identify
from .row_kinds import is_adjustment

SOURCE = 'usmart_desktop'
CASH_SOURCE = 'usmart_desktop_cash'
SOURCES = (SOURCE, CASH_SOURCE)
# Keep old combined snapshots immutable: they may still supply cash after a
# newer stock-only read. New tasks have independent current-index partitions.
LEGACY_PARTITION = 'desktop_us_stocks'
PARTITION = 'desktop_us_equities'
CASH_PARTITION = 'desktop_usd_cash'
CASH_COVERAGE = 'us_stocks_usd_cash'


def is_desktop(snap):
    return (snap.get('source') == 'usmart' and snap.get('method') == 'desktop'
            and ((snap.get('connection_id') == SOURCE and snap.get('partition_id') in (PARTITION, LEGACY_PARTITION))
                 or (snap.get('connection_id') == CASH_SOURCE and snap.get('partition_id') == CASH_PARTITION)))


def compose_snapshots(snapshots):
    """Choose stock and USD-cash winners independently, including legacy coverage."""
    baseline = {s.get('account_id'): s for s in snapshots
                if s.get('source') == 'usmart' and s.get('partition_id', 'holdings') == 'holdings'}
    winners = {}
    def timestamp(s):
        return datetime.fromisoformat(s['as_of']), datetime.fromisoformat(s.get('fetched_at', s['as_of']))
    for snap in snapshots:
        if not is_desktop(snap):
            continue
        account = snap['account_id']
        base = baseline.get(account)
        if base and datetime.fromisoformat(snap['as_of']) <= datetime.fromisoformat(base['as_of']):
            continue  # A newer complete statement supersedes both scopes.
        coverage = snap.get('summary', {}).get('coverage', 'us_stocks')
        scopes = ('stocks', 'cash') if coverage == CASH_COVERAGE else ('cash',) if coverage == 'usd_cash' else ('stocks',)
        for scope in scopes:
            key = (account, scope)
            if key not in winners or timestamp(snap) > timestamp(winners[key]):
                winners[key] = snap
    result = []
    for s in snapshots:
        account = s.get('account_id')
        stock, cash = winners.get((account, 'stocks')), winners.get((account, 'cash'))
        def cash_holding(h):
            return h['category'] == 'cash' and h['currency'] == 'USD'
        if is_desktop(s):
            kept = [h for h in s['holdings'] if (cash is s if cash_holding(h) else stock is s)]
            if kept:
                result.append({**s, 'holdings': kept})
        elif (stock or cash) and s is baseline.get(account):
            kept = [h for h in s['holdings'] if not (stock and identify('usmart', h)['market'] == 'us_stock')
                    and not (stock and is_adjustment(s, h))
                    and not (cash and cash_holding(h))]
            if kept or s.get('liabilities'):
                result.append({**s, 'holdings': kept, 'warnings': [*s.get('warnings', []),
                    '已覆盖的美股及现金由较新桌面快照提供；本记录仅保留其他资产及负债，日期仍为结单日期。']})
        else:
            result.append(s)
    return result
