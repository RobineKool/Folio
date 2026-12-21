"""Ledger row roles belong to the verified snapshot, never a ticker prefix."""
from decimal import Decimal, InvalidOperation

from .legacy_portfolio import historical_adjustment


def is_adjustment(snapshot, holding):
    if (holding.get('market') or holding.get('category') != 'other'
            or holding.get('price') is not None or holding.get('cost') is not None):
        return False
    try:
        if (Decimal(holding.get('quantity')) != 1 or
                not 0 < abs(Decimal(holding.get('value'))) <= Decimal('.01')):
            return False
    except (TypeError, ValueError, InvalidOperation):
        return False
    table = snapshot.get('summary', {}).get('asset_table') or {}
    if 'adjustments' in table:
        return (snapshot.get('method') == 'connector'
                and (snapshot.get('adapter') or {}).get('protocol') == 3
                and holding['symbol'] in table['adjustments'])
    return historical_adjustment(snapshot) and holding['symbol'] == 'ROUNDING.' + holding['currency']
