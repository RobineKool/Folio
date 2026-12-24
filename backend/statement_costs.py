"""Cash-cost evidence from daily statements; never infer cost from market value."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

D = Decimal


def save_evidence(vault, snap, key):
    normalized = snap.summary.get('statement_activity')
    if normalized is not None and (snap.adapter or {}).get('protocol') == 3:
        from .connector_v3.schema import CostActivity
        activity = CostActivity.model_validate(normalized).model_dump(mode='json')
        vault.put('cost_statement', key, {'snapshot_id': key, 'protocol': 3, 'activity': activity})


def consecutive(previous, current, calendar):
    # Absence of calendar evidence never authorizes a skipped date.
    if not 0 < (current - previous).days <= 31:
        return False
    trading = set(calendar.get('weekdays', range(7)))
    closures = set(calendar.get('closures', []))
    day = previous + timedelta(days=1)
    while day < current:
        if day.weekday() in trading and day.isoformat() not in closures:
            return False
        day += timedelta(days=1)
    return True


def affected_units(snap):
    return set(snap.get('summary', {}).get('coverage_units', {}))


def overlaps(left, right):
    a, b = affected_units(left), affected_units(right)
    return bool(a & b) if a and b else left.get('partition_id') == right.get('partition_id')



def _earlier_statement_revision(other, ref, at, ref_at):
    return (
        at == ref_at
        and other.get('partition_id', 'holdings') == ref.get('partition_id', 'holdings')
        and (other.get('adapter') or {}).get('protocol') == 3
        and other.get('summary', {}).get('statement_activity') is not None
        and datetime.fromisoformat(other['fetched_at']) < datetime.fromisoformat(ref['fetched_at'])
    )


def statement_costs(vault):
    from .portfolio import holding_id
    from .connector_v3.cost_carry import same_identity
    result, accounts = {}, defaultdict(list)
    snapshots = vault.all('snapshot')
    superseded = {s.get('supersedes') for s in snapshots if s.get('supersedes')}
    timelines = defaultdict(list)
    for snap in snapshots:
        if snap['id'] in superseded:
            continue
        timelines[snap.get('platform_id'), snap.get('account_id')].append(
            (datetime.fromisoformat(snap['as_of']), snap))
        normalized=(snap.get('adapter') or {}).get('protocol')==3 and snap.get('summary',{}).get('statement_activity') is not None
        if normalized and snap['id'] not in superseded:
            accounts[(snap.get('platform_id'), snap.get('account_id'), snap.get('partition_id', 'holdings'))].append(snap)
    overrides = {}
    for entry in sorted(vault.all('override_history'), key=lambda e: e.get('at', '')):
        for change in (entry.get('previous'), entry.get('next')):
            if change and change.get('snapshot_id') and entry.get('holding'):
                overrides[entry['holding'], change['snapshot_id']] = change
    for (platform, account, _), snap_list in accounts.items():
        previous_day, previous, prior_snapshot = None, {}, None
        # One authoritative statement per day; revisions do not count as another trade day.
        by_day = {}
        for snap in sorted(snap_list, key=lambda s: datetime.fromisoformat(s['fetched_at'])):
            by_day[datetime.fromisoformat(snap['as_of']).date()] = snap
        for day, snap in sorted(by_day.items()):
            calendar = snap['summary'].get('statement_calendar', {})
            if (prior_snapshot is None or not same_identity(snap, prior_snapshot)
                    or affected_units(snap) != affected_units(prior_snapshot)
                    or calendar != prior_snapshot['summary'].get('statement_calendar', {})):
                previous = {}
            if previous:
                start = datetime.fromisoformat(prior_snapshot['as_of'])
                stop = datetime.fromisoformat(snap['as_of'])
                # A manual correction, empty or value-only observation counts
                # even when it has no activity proof or uses another method.
                if any(start <= at <= stop and other['id'] not in (prior_snapshot['id'], snap['id'])
                       and not _earlier_statement_revision(other, prior_snapshot, at, start)
                       and not _earlier_statement_revision(other, snap, at, stop)
                       and overlaps(other, snap) for at, other in timelines[platform, account]):
                    previous = {}
            prior_snapshot = snap
            evidence = vault.get('cost_statement', snap['id'], {}).get('activity') or snap.get('summary', {}).get('statement_activity')
            from .connector_v3.schema import CostActivity
            activity = CostActivity.model_validate(evidence) if evidence else None
            ledger = defaultdict(list)
            if activity and activity.complete:
                for trade in activity.trades:
                    key=(trade.market,trade.symbol,trade.currency)
                    ledger[key].append(trade)
            current = {}
            for h in snap['holdings']:
                if h['category'] not in ('stock','etf'):
                    continue
                ident = holding_id(snap, h)
                override = vault.get('override', ident, {})
                if override.get('snapshot_id') != snap['id']:
                    override = overrides.get((ident, snap['id']), {})
                cost = h.get('cost')
                source, note = 'imported', '导入的剩余持仓成本。'
                if 'cost' in override:
                    cost, source, note = override['cost'], override.get('cost_source', 'manual'), '人工确认的剩余成本基线。'
                elif cost is None:
                    source = 'statement_trades'
                    note = activity.reason if activity and not activity.complete else '缺少期初成本或连续结单，需补录一次剩余成本。'
                    if activity and activity.complete:
                        instrument=(h.get('market',''),h['symbol'],h['currency'])
                        trades = ledger[instrument]
                        buy = next((t for t in trades if t.side == 'buy'), None)
                        sell = next((t for t in trades if t.side == 'sell'), None)
                        q = D(h['quantity'])
                        opening = q - (D(buy.quantity) if buy else 0) + (D(sell.quantity) if sell else 0)
                        prior = previous.get((h.get('market',''),h['symbol'],h['currency']))
                        if buy and sell:
                            note = '同日既买又卖但结单无成交时分，无法确定移动平均顺序。'
                        elif opening < 0:
                            note = '成交数量与期末持仓无法对平。'
                        elif opening == 0 and buy:
                            cost = str(D(buy.amount) + D(buy.fee))
                            note = f"结单买入 {buy.amount} + 费用 {buy.fee} {h['currency']}；当日期初持仓为零。"
                        elif prior and previous_day and consecutive(previous_day, day, calendar) and prior[0] == opening and prior[1] is not None:
                            cost = D(prior[1])
                            if buy:
                                cost += D(buy.amount) + D(buy.fee)
                            if sell:
                                cost *= q / opening
                            cost = str(cost)
                            note = '连续结单按移动平均法维护；买入费用计入成本，卖出按比例结转剩余成本。'
                current[h.get('market',''),h['symbol'],h['currency']] = D(h['quantity']), cost
                result[snap['id'], h.get('market',''),h['symbol'],h['currency']] = {'cost': cost, 'cost_source': source if cost is not None else 'unknown', 'cost_note': note}
            previous, previous_day = current, day
    return result
