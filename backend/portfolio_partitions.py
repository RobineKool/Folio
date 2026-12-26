"""Read-only account partition projections. Ledger IDs, cost locks and quote scopes stay separate."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, localcontext

from .connector_v3.partitions import account_partition
from .identities import stable
from .row_kinds import is_reconciliation


def _sum(values):
    if any(v is None for v in values):
        return None
    return format(sum(map(Decimal,values)), 'f')


def _combined(rows, base):
    def total(key):
        return _sum([h.get(key) for h in rows])

    result = {key:total(key) for key in ('quantity','value','base_value','weight','base_cost',
                                         'unrealized','pnl_basis','cost_unrealized')}
    quantity = Decimal(result['quantity'])
    cost = total('cost') if len({h['cost_currency'] for h in rows})==1 else None
    basis, profit = result['pnl_basis'], result['unrealized']
    rate = Decimal(profit)/Decimal(basis)*100 if profit is not None and basis and Decimal(basis)>0 else None
    result.update(
        partition_members=[h['id'] for h in rows],
        partition_label='总览 · '+' + '.join(dict.fromkeys(h['partition_name'] for h in rows)),
        as_of=min((h['as_of'] for h in rows),key=datetime.fromisoformat),
        cost=cost, unit_cost=str(Decimal(cost)/quantity) if cost is not None and quantity>0 else None,
        cost_source='partitions' if cost is not None else 'unknown', cost_note='各分区独立核对，缺少任一项时合计未知。',
        unrealized_percent=str(rate) if rate is not None else None,
        pnl_amount=profit, pnl_currency=base, pnl_source='partitions' if profit is not None else 'unknown',
        pnl_rate_estimated=any(h['pnl_rate_estimated'] for h in rows),
        pnl_needs_review=any(h['pnl_needs_review'] for h in rows), pnl_manual=None,
        price_stale=any(h['price_stale'] for h in rows),
        price=rows[0]['price'] if len({h['price'] for h in rows})==1 else None,
        threshold_values={c:_sum([h['threshold_values'][c] for h in rows]) for c in rows[0]['threshold_values']})
    return result


def annotate(holdings, snapshots, base, manifests):
    """Overlay verified additive quantities only. Never combine accounts or source valuations."""
    by_id = {s['id']:s for s in snapshots if s.get('method') == 'connector'
             and s.get('account_id') and s.get('platform_id')}
    # Count signed display groups even if a physical source has no visible rows.
    projections = {}
    for ident, snap in by_id.items():
        summary = snap.get('summary') or {}
        scope = summary.get('connector_scope')
        if not scope:
            continue
        platform = snap['platform_id']
        part, label = account_partition(manifests.get(platform, {}), scope, summary)
        projections[ident] = {'partition_key': stable('display', platform, snap['account_id'], part),
                              'partition_name': label}
    groups = defaultdict(list)
    for row in holdings:
        ident = row['snapshot_id']
        if ident not in projections or row['excluded'] or row['hidden_by_default']:
            continue
        snap = by_id[ident]
        platform = snap['platform_id']
        summary = snap['summary']
        row.update(projections[ident])
        if (summary.get('kind') != 'quantity' or row['quantity'] is None or is_reconciliation(row)
                or summary.get('identity_kind') != 'stable' or not summary.get('identity_namespace')
                or not summary.get('account_fingerprint')):
            continue
        key = (platform, snap['account_id'], summary.get('identity_namespace'), summary['account_fingerprint'],
               row['instrument_id'], row['currency'])
        groups[key].append(row)
    with localcontext() as ctx:
        ctx.prec = 80
        for rows in groups.values():
            if len(rows) > 1 and len({h['partition_key'] for h in rows}) == len(rows):
                rows.sort(key=lambda row: row['partition_key'])
                rows[0]['partition_total'] = _combined(rows, base)
    return projections
