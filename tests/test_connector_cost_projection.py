"""New-protocol ownership checks precede the common historical projection."""
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction

import pytest

from backend.connector_v3 import cost_pools
from backend.vault import Vault


@pytest.fixture
def confirmed(tmp_path):
    vault = Vault(tmp_path, test_key=b'P'*32)
    owner = dict(connection_id='synthetic-history', adapter_id='third.party.shares', account_id='shared-account',
        publisher='c'*64, method='history', namespace='owner', binding='b'*64, identity='f'*64, market='shares')
    snapshots = [dict(id=str(index+1)*64, platform_id=owner['adapter_id'], account_id=owner['account_id'],
        connection_id=owner['connection_id'], partition_id='part'+str(index),
        summary={'account_fingerprint': owner['identity'], 'pooled_authority': owner['binding']},
        holdings=[dict(market='shares', symbol='SHARE', quantity='1')]) for index in range(3)]
    basis = cost_pools.PoolBasis(**owner, revision='d'*32,
        data={'asset': 'SHARE', 'quote_asset': 'HKD', 'quantity': '3', 'cost': '37.0041', 'through': 1},
        snapshot_ids=[snapshot['id'] for snapshot in snapshots], report_id='e'*32, origin='manual', at='2026-10-25T00:00:00Z')
    vault.put(cost_pools.CURRENT, cost_pools.key(owner['connection_id'], 'SHARE'), basis.model_dump(mode='json'))
    yield vault, snapshots
    vault.db.close()


def test_new_protocol_uses_exact_total_and_namespace_without_reconstructing_or_granting_authority(confirmed):
    vault, snapshots = confirmed
    snapshots[0]['holdings'].append(dict(market='another_market', symbol='SHARE', quantity='100'))
    before = deepcopy(vault.all(cost_pools.CURRENT))
    result = cost_pools.applied_costs(vault, snapshots)
    assert len(result) == 3 and {key[1] for key in result} == {'shares'}
    assert sum(Fraction(row['cost']) for row in result.values()) == Fraction('37.0041')
    assert {row['cost_currency'] for row in result.values()} == {'HKD'}
    assert {row['cost_source'] for row in result.values()} == {'connector_pool'}
    assert vault.all(cost_pools.CURRENT) == before
    assert not vault.all(cost_pools.REPORT) and not vault.all('connector_connection')


@pytest.mark.parametrize('change', ['account', 'platform', 'connection', 'identity', 'authority', 'missing', 'unknown-quantity'])
def test_stale_or_wrong_owner_cannot_receive_even_part_of_a_known_pool(confirmed, change):
    vault, snapshots = confirmed
    if change in ('account', 'platform', 'connection'):
        snapshots[0][change+'_id'] = 'different-owner'
    elif change in ('identity', 'authority'):
        snapshots[0]['summary'][{'identity': 'account_fingerprint', 'authority': 'pooled_authority'}[change]] = 'a'*64
    elif change == 'missing':
        snapshots.pop()
    else:
        snapshots[0]['holdings'][0]['quantity'] = None
    assert cost_pools.applied_costs(vault, snapshots) == {}


def test_portable_financial_amount_keeps_identity_and_connection_checks_without_creating_a_live_basis(confirmed):
    vault, snapshots = confirmed
    key = cost_pools.key('synthetic-history', 'SHARE')
    value = vault.get(cost_pools.CURRENT, key)
    value = cost_pools.portable(cost_pools.CURRENT, key, value)
    assert value['binding'] is None
    vault.put(cost_pools.CURRENT, key, value)
    snapshots[0]['summary'].pop('pooled_authority')
    assert sum(Fraction(row['cost']) for row in cost_pools.applied_costs(vault, snapshots).values()) == Fraction('37.0041')
    snapshots[0]['summary']['account_fingerprint'] = 'a'*64
    assert cost_pools.applied_costs(vault, snapshots) == {}
    assert vault.get(cost_pools.CURRENT, key)['binding'] is None


def test_qualified_absence_is_complete_and_never_mistaken_for_an_unknown_quantity(confirmed):
    vault, snapshots = confirmed
    key = cost_pools.key('synthetic-history', 'SHARE')
    basis = vault.get(cost_pools.CURRENT, key)
    basis['data']['quantity'] = '2'
    vault.put(cost_pools.CURRENT, key, basis)
    snapshots[2]['holdings'] = [dict(market='another_market', symbol='SHARE', quantity='100')]
    result = cost_pools.applied_costs(vault, snapshots)
    assert len(result) == 2 and sum(Fraction(row['cost']) for row in result.values()) == Fraction('37.0041')
    snapshots[2]['holdings'].append(dict(market='shares', symbol='SHARE', quantity=None))
    assert cost_pools.applied_costs(vault, snapshots) == {}


def test_explicit_zero_cost_is_known_without_becoming_an_absent_amount(confirmed):
    vault, snapshots = confirmed
    key = cost_pools.key('synthetic-history', 'SHARE')
    basis = vault.get(cost_pools.CURRENT, key)
    basis['data']['cost'] = '0'
    vault.put(cost_pools.CURRENT, key, basis)
    result = cost_pools.applied_costs(vault, snapshots)
    assert len(result) == 3 and all(Decimal(row['cost']) == 0 for row in result.values())
