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


def consecutive(previous, current):
    day = previous + timedelta(days=1)
    while day < current:
        if day.weekday() < 5:
            return False
        day += timedelta(days=1)
    return previous < current


def statement_costs(vault):
    from .portfolio import holding_id
    from .connector_v3.cost_carry import same_identity
    result, accounts = {}, defaultdict(list)
    snapshots = vault.all('snapshot')
    superseded = {s.get('supersedes') for s in snapshots if s.get('supersedes')}
    for snap in snapshots:
        normalized=(snap.get('adapter') or {}).get('protocol')==3 and snap.get('summary',{}).get('statement_activity') is not None
        if normalized and snap['id'] not in superseded:
            accounts[(snap.get('platform_id'), snap.get('account_id'), snap.get('partition_id', 'holdings'))].append(snap)
    overrides = {}
    for entry in sorted(vault.all('override_history'), key=lambda e: e.get('at', '')):
        for change in (entry.get('previous'), entry.get('next')):
            if change and change.get('snapshot_id') and entry.get('holding'):
                overrides[entry['holding'], change['snapshot_id']] = change
    for snap_list in accounts.values():
        previous_day, previous, prior_snapshot = None, {}, None
        # One authoritative statement per day; revisions do not count as another trade day.
        by_day = {}
        for snap in sorted(snap_list, key=lambda s: s['fetched_at']):
            by_day[datetime.fromisoformat(snap['as_of']).date()] = snap
        for day, snap in sorted(by_day.items()):
            if prior_snapshot is None or not same_identity(snap, prior_snapshot):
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
                if h['category'] != 'stock':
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
                        elif prior and previous_day and consecutive(previous_day, day) and prior[0] == opening and prior[1] is not None:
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
