"""Read-only projection of confirmed pooled amounts onto immutable holdings.

Historical evidence is not an execution grant or an opening basis. Callers must
decode their stored format into explicit references; this module knows no
platform, source format, credential, connector method or account identity recipe.
"""
from dataclasses import dataclass
from decimal import Decimal

from .amount_allocation import allocate_amount


@dataclass(frozen=True)
class Member:
    snapshot_id: str
    platform_id: str
    account_id: str
    partition_id: str
    allocation_key: str
    symbol: str
    market: str
    # None denotes known absence, never a holding with an unknown quantity.
    quantity: Decimal | None


@dataclass(frozen=True)
class Pool:
    reference: str
    quantity: Decimal
    cost: Decimal
    currency: str
    members: tuple[Member, ...]
    cost_source: str
    note: str
    settlement_market: str | None = None


def allocation(pool, snapshots):
    """Return a complete allocation, or no result if any reference is stale.

    Members may refer to several historical local accounts. This neither merges
    those accounts nor establishes that a future credential has the same owner.
    Missing inventories, changed quantities and ambiguous rows invalidate the
    whole pool, including when the remaining quantities still have the same sum.
    """
    if (not 1 <= len(pool.members) <= 10 or
            len({member.snapshot_id for member in pool.members}) != len(pool.members) or
            len({member.allocation_key for member in pool.members}) != len(pool.members) or
            len({member.symbol for member in pool.members}) != 1):
        return {}
    by_id = {}
    heads = {}
    for snapshot in snapshots:
        if snapshot['id'] in by_id:
            return {}
        by_id[snapshot['id']] = snapshot
        heads.setdefault((snapshot.get('platform_id'), snapshot.get('account_id'),
            snapshot.get('partition_id', 'holdings')), set()).add(snapshot['id'])
    weights = {}
    positions = {}
    for member in pool.members:
        snapshot = by_id.get(member.snapshot_id)
        location = member.platform_id, member.account_id, member.partition_id
        if (not snapshot or
                (snapshot.get('platform_id'), snapshot.get('account_id'), snapshot.get('partition_id', 'holdings')) != location or
                heads.get(location) != {member.snapshot_id}):
            return {}
        if not member.market:
            return {}
        rows = [holding for holding in snapshot['holdings'] if holding['symbol'] == member.symbol
            and holding.get('market') == member.market]
        if member.quantity is None:
            if rows:
                return {}
            continue
        if len(rows) != 1 or rows[0].get('quantity') is None:
            return {}
        try:
            actual = Decimal(rows[0]['quantity'])
        except (ArithmeticError, TypeError, ValueError):
            return {}
        if not actual.is_finite() or actual != member.quantity:
            return {}
        weights[member.allocation_key] = member.quantity
        positions[member.allocation_key] = member.snapshot_id, member.market, member.symbol
    try:
        amounts = allocate_amount(pool.cost, weights, expected_weight=pool.quantity)
    except ValueError:
        return {}
    return {positions[key]: {'cost': format(amount, 'f'), 'cost_currency': pool.currency,
        'cost_source': pool.cost_source, 'cost_note': pool.note,
        **({'settlement_market':pool.settlement_market} if pool.settlement_market else {})} for key, amount in amounts.items()}


def applied_costs(pools, snapshots):
    """Project disjoint historical pools; conflicting claims remain unknown."""
    allocations = []
    counts = {}
    for pool in pools:
        values = allocation(pool, snapshots)
        allocations.append(values)
        for key in values:
            counts[key] = counts.get(key, 0) + 1
    return {key: value for values in allocations if all(counts[key] == 1 for key in values)
        for key, value in values.items()}
