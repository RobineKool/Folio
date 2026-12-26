"""Ledger row roles belong to the verified snapshot, never a ticker prefix."""
from decimal import Decimal, InvalidOperation


def is_reconciliation(row):
    """Use host-verified roles for receipts and rounding rows, independent of display metadata."""
    return row.get('is_receipt') is True or row.get('row_kind') == 'adjustment'


def check_adjustments(snapshot):
    # Even a small negative value must be a separately verified difference.
    for row in snapshot['holdings']:
        if (row.get('value') is not None and Decimal(row['value']) < 0
                and not is_adjustment(snapshot, row)):
            raise ValueError('缺少负数调整行的核验依据。')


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
    return False
