"""Cash-cost evidence from daily statements; never infer cost from market value."""
from .legacy_portfolio import historical_statement
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

D = Decimal


class StatementTrade(BaseModel):
    symbol: str = Field(pattern=r'^[A-Z][A-Z0-9.\-]{0,39}$')
    side: Literal['buy', 'sell']
    quantity: Decimal = Field(gt=0, allow_inf_nan=False)
    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    fee: Decimal = Field(ge=0, allow_inf_nan=False)


class StatementActivity(BaseModel):
    version: Literal[1] = 1
    complete: bool
    reason: str = Field(max_length=300)
    trades: list[StatementTrade] = Field(default_factory=list, max_length=5000)


def save_evidence(vault, snap, key):
    activity = snap.summary.get('cost_activity')
    normalized = snap.summary.get('statement_activity')
    if normalized is not None and (snap.adapter or {}).get('protocol') == 3:
        from .connector_v3.schema import CostActivity
        activity = CostActivity.model_validate(normalized).model_dump(mode='json')
        vault.put('cost_statement', key, {'snapshot_id': key, 'protocol': 3, 'activity': activity})
    elif historical_statement(snap.source) and activity is not None:
        activity = StatementActivity.model_validate(activity).model_dump(mode='json')
        # Separate versioned evidence enriches a duplicate PDF without rewriting it.
        vault.put('cost_statement', key, {'snapshot_id': key, 'activity': activity})


def consecutive(previous, current):
    day = previous + timedelta(days=1)
    while day < current:
        if day.weekday() < 5:
            return False
        day += timedelta(days=1)
    return previous < current


def statement_costs(vault):
    from .portfolio import holding_id
    result, accounts = {}, defaultdict(list)
    snapshots = vault.all('snapshot')
    superseded = {s.get('supersedes') for s in snapshots if s.get('supersedes')}
    for snap in snapshots:
        normalized=(snap.get('adapter') or {}).get('protocol')==3 and snap.get('summary',{}).get('statement_activity') is not None
        if (normalized or (historical_statement(snap['source']) and snap.get('method') != 'desktop')) and snap['id'] not in superseded:
            accounts[(snap.get('account_id') or snap['account'], snap.get('partition_id', 'holdings'))].append(snap)
    overrides = {}
    for entry in sorted(vault.all('override_history'), key=lambda e: e.get('at', '')):
        for change in (entry.get('previous'), entry.get('next')):
            if change and change.get('snapshot_id') and entry.get('holding'):
                overrides[entry['holding'], change['snapshot_id']] = change
    for snap_list in accounts.values():
        previous_day, previous = None, {}
        # One authoritative statement per day; revisions do not count as another trade day.
        by_day = {}
        for snap in sorted(snap_list, key=lambda s: s['fetched_at']):
            by_day[datetime.fromisoformat(snap['as_of']).date()] = snap
        for day, snap in sorted(by_day.items()):
            normalized=(snap.get('adapter') or {}).get('protocol')==3
            evidence = vault.get('cost_statement', snap['id'], {}).get('activity') or snap.get('summary', {}).get('statement_activity' if normalized else 'cost_activity')
            from .connector_v3.schema import CostActivity
            activity = (CostActivity if normalized else StatementActivity).model_validate(evidence) if evidence else None
            ledger = defaultdict(list)
            if activity and activity.complete:
                for trade in activity.trades:
                    # The legacy statement source has a single USD market.
                    key=(trade.market,trade.symbol,trade.currency) if normalized else ('legacy',trade.symbol,'USD')
                    ledger[key].append(StatementTrade.model_validate(trade.model_dump()))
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
                        instrument=(h.get('market',''),h['symbol'],h['currency']) if normalized else ('legacy',h['symbol'],h['currency'])
                        trades = ledger[instrument]
                        buy = next((t for t in trades if t.side == 'buy'), None)
                        sell = next((t for t in trades if t.side == 'sell'), None)
                        q = D(h['quantity'])
                        opening = q - (buy.quantity if buy else 0) + (sell.quantity if sell else 0)
                        prior = previous.get((h.get('market',''),h['symbol'],h['currency']))
                        if buy and sell:
                            note = '同日既买又卖但结单无成交时分，无法确定移动平均顺序。'
                        elif opening < 0:
                            note = '成交数量与期末持仓无法对平。'
                        elif opening == 0 and buy:
                            cost = str(buy.amount + buy.fee)
                            note = f"结单买入 {buy.amount} + 费用 {buy.fee} {h['currency']}；当日期初持仓为零。"
                        elif prior and previous_day and consecutive(previous_day, day) and prior[0] == opening and prior[1] is not None:
                            cost = D(prior[1])
                            if buy:
                                cost += buy.amount + buy.fee
                            if sell:
                                cost *= q / opening
                            cost = str(cost)
                            note = '连续结单按移动平均法维护；买入费用计入成本，卖出按比例结转剩余成本。'
                current[h.get('market',''),h['symbol'],h['currency']] = D(h['quantity']), cost
                result[snap['id'], h.get('market',''),h['symbol'],h['currency']] = {'cost': cost, 'cost_source': source if cost is not None else 'unknown', 'cost_note': note}
            previous, previous_day = current, day
    return result
