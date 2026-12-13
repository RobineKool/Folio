"""Confirmed historical totals have no authority over future acquisitions."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest

from backend.historical_costs import Member, Pool, allocation, applied_costs


def example(quantities=('1', '1', '1'), cost='37.0041', quantity='3'):
    members = []
    snapshots = []
    for index, amount in enumerate(quantities):
        snapshot = dict(id=str(index), platform_id='independent.historical', account_id='account-'+str(index),
            partition_id='partition-'+str(index), holdings=[])
        if amount is not None:
            snapshot['holdings'].append(dict(market='shares', symbol='SHARE', quantity=amount))
        snapshots.append(snapshot)
        members.append(Member(snapshot_id=snapshot['id'], platform_id=snapshot['platform_id'],
            account_id=snapshot['account_id'], partition_id=snapshot['partition_id'], allocation_key=str(index),
            market='shares' if amount is not None else None, symbol='SHARE',
            quantity=Decimal(amount) if amount is not None else None))
    return Pool(reference='historical-review:one', quantity=Decimal(quantity), cost=Decimal(cost), currency='HKD',
        members=tuple(members), cost_source='confirmed_history', note='Synthetic reviewed remaining cost.'), snapshots


def test_different_historical_accounts_keep_exact_known_total_currency_and_original_records():
    pool, snapshots = example()
    before = deepcopy(snapshots)
    values = applied_costs([pool], snapshots)
    assert len(values) == 3
    assert {row['cost_currency'] for row in values.values()} == {'HKD'}
    assert {row['cost_source'] for row in values.values()} == {'confirmed_history'}
    assert sum(Fraction(row['cost']) for row in values.values()) == Fraction('37.0041')
    assert values == applied_costs([replace(pool, members=tuple(reversed(pool.members)))], list(reversed(snapshots)))
    assert snapshots == before


@pytest.mark.parametrize('field,value', [('snapshot_id', 'new-id'), ('account_id', 'other-account'),
    ('platform_id', 'different.platform'), ('partition_id', 'different-partition')])
def test_changed_reference_invalidates_all_members_even_with_identical_quantities(field, value):
    pool, snapshots = example()
    pool = replace(pool, members=(replace(pool.members[0], **{field: value}), *pool.members[1:]))
    assert allocation(pool, snapshots) == {}


@pytest.mark.parametrize('change', ['missing', 'unknown', 'negative', 'nan', 'namespace', 'duplicate', 'redistribution', 'another-head'])
def test_missing_ambiguous_or_changed_inventory_never_allocates_a_partial_pool(change):
    pool, snapshots = example()
    if change == 'missing':
        snapshots.pop()
    elif change in ('unknown', 'negative', 'nan'):
        snapshots[0]['holdings'][0]['quantity'] = {'unknown': None, 'negative': '-1', 'nan': 'NaN'}[change]
    elif change == 'namespace':
        snapshots[0]['holdings'][0]['market'] = 'different'
    elif change == 'duplicate':
        snapshots[0]['holdings'].append(deepcopy(snapshots[0]['holdings'][0]))
    elif change == 'redistribution':
        snapshots[0]['holdings'][0]['quantity'] = '0'
        snapshots[1]['holdings'][0]['quantity'] = '2'
    else:
        snapshots.append({**deepcopy(snapshots[0]), 'id': 'later-head'})
    assert applied_costs([pool], snapshots) == {}


@pytest.mark.parametrize('cost', ['0', '80'])
def test_complete_absent_or_zero_member_remains_distinct_from_missing_inventory(cost):
    pool, snapshots = example(('2', '0', None), cost=cost, quantity='2')
    values = allocation(pool, snapshots)
    assert len(values) == 2
    assert Decimal(values['0', 'shares', 'SHARE']['cost']) == Decimal(cost)
    assert Decimal(values['1', 'shares', 'SHARE']['cost']) == 0
    assert ('2', 'shares', 'SHARE') not in values
    snapshots[2]['holdings'] = [dict(market='other', symbol='SHARE', quantity='0')]
    assert allocation(pool, snapshots) == {}


def test_exact_weight_check_is_independent_of_decimal_context():
    pool, snapshots = example(('123456789012345678901234567890.12345', '.00001', '0'),
        cost='80', quantity='123456789012345678901234567890.12346')
    with localcontext() as context:
        context.prec = 6
        values = allocation(pool, snapshots)
        assert sum(Fraction(row['cost']) for row in values.values()) == 80
        assert allocation(replace(pool, quantity=Decimal('123456789012345678901234567900')), snapshots) == {}


def test_known_namespace_does_not_confuse_same_symbol_in_a_different_market():
    pool, snapshots = example(('2', None, '0'), cost='80', quantity='2')
    snapshots[0]['holdings'].append(dict(market='other', symbol='SHARE', quantity='100'))
    snapshots[1]['holdings'].append(dict(market='other', symbol='SHARE', quantity='200'))
    qualified = replace(pool, members=tuple(replace(member, market='shares') for member in pool.members))
    values = allocation(qualified, snapshots)
    assert len(values) == 2 and {key[1] for key in values} == {'shares'}
    assert sum(Fraction(row['cost']) for row in values.values()) == 80
    # Legacy evidence without a market-qualified absence cannot make this claim.
    assert allocation(pool, snapshots) == {}


@pytest.mark.parametrize('change', ['same-snapshot', 'same-key', 'different-symbol', 'no-members', 'duplicate-input'])
def test_invalid_or_ambiguous_pool_references_fail_closed(change):
    pool, snapshots = example()
    if change == 'duplicate-input':
        snapshots.append(deepcopy(snapshots[0]))
    elif change == 'no-members':
        pool = replace(pool, members=())
    else:
        field, value = {'same-snapshot': ('snapshot_id', '0'), 'same-key': ('allocation_key', '0'),
            'different-symbol': ('symbol', 'OTHER')}[change]
        pool = replace(pool, members=(pool.members[0], replace(pool.members[1], **{field: value}), pool.members[2]))
    assert allocation(pool, snapshots) == {}


def test_conflicting_pools_do_not_overwrite_or_partially_allocate_either_claim():
    pool, snapshots = example()
    second = replace(pool, reference='different-confirmation', cost=Decimal('90'), members=pool.members[:1], quantity=Decimal('1'))
    assert applied_costs([pool, second], snapshots) == applied_costs([second, pool], snapshots) == {}
    independent, other = example(('1', '1', '1'), cost='12')
    renamed = tuple(replace(member, snapshot_id='other-'+member.snapshot_id, account_id='other-'+member.account_id)
        for member in independent.members)
    independent = replace(independent, members=renamed)
    other = [{**snapshot, 'id': 'other-'+snapshot['id'], 'account_id': 'other-'+snapshot['account_id']} for snapshot in other]
    assert len(applied_costs([pool, second, independent], snapshots+other)) == 3


@pytest.mark.parametrize('field,value', [('cost', Decimal('NaN')), ('cost', Decimal('-1')),
    ('quantity', Decimal('0')), ('cost', Decimal('1e-101'))])
def test_invalid_or_unrepresentable_confirmed_amount_is_unknown(field, value):
    pool, snapshots = example()
    assert allocation(replace(pool, **{field: value}), snapshots) == {}
