"""Independent fixed cash-cost oracles; no platform, accounts or live sources."""
import copy
import inspect
import json
from decimal import Decimal,localcontext
from pathlib import Path

import pytest
from pydantic import ValidationError


def test_cost_arithmetic_checks_caller_budget_before_processing_every_acquired_event():
    from backend.pooled_costs import reconstruct
    calls=[]
    def budget():
        calls.append(True)
        if len(calls)==50:raise RuntimeError('Synthetic cost deadline')
    events=[dict(id=str(index),time=index,asset='TEST',kind='reward',quantity='0.01',fees=[]) for index in range(1000)]
    with pytest.raises(RuntimeError,match='Synthetic cost deadline'):
        reconstruct('TEST','10',events,quote_asset='USDT',budget=budget)
    assert len(calls)==50

from backend import pooled_costs as core


def event(kind='buy',quantity='1',amount='100',fees=(),*,id='e1',time=1,asset='AAA',group=None,within=None):
    return core.Flow(id=id,time=time,asset=asset,kind=kind,quantity=quantity,amount=amount,
        fees=None if fees is None else [dict(asset=key,quantity=value) for key,value in fees],reward_group=group,within_pool=within)


def basis(quantity='2',cost='80',through=2,counters=None):
    return core.Basis(asset='AAA',quote_asset='Q',quantity=quantity,cost=cost,through=through,counters=counters or {})


def compute(events,closing,opening=None):return core.reconstruct('AAA',closing,events,opening,quote_asset='Q')


def codes(row):return {issue.code for issue in row.issues}


def test_base_and_quote_fees_partial_sale_reward_and_duplicate_match_fixed_cash_oracle():
    buy=event(quantity='10',amount='100',fees=[('AAA','1')])
    events=[buy,buy,event(quantity='1',amount='20',fees=[('Q','1')],id='b2',time=2),
        event('sell','2','50',id='s1',time=3),event('reward','1',None,id='r1',time=4)]
    row=compute(events,'9')
    assert (row.quantity,row.accounted_quantity,row.candidate_cost,row.trades,row.rewards)==('9','9','96.8',3,'1')
    assert row.fees=={'AAA':'1','Q':'1'} and not row.continued and row.quantity_complete


def test_multiple_explicit_fees_and_internal_pool_transfer_do_not_create_new_principal():
    events=[event(quantity='10',amount='100',fees=[('AAA','2'),('Q','4')]),
        event('transfer','8',None,id='t',time=2,within=True),event('sell','3','50',fees=[('AAA','1')],id='s',time=3)]
    row=compute(events,'4')
    assert row.candidate_cost=='52' and row.fees=={'AAA':'3','Q':'4'} and row.trades==2


@pytest.mark.parametrize('fees,expected,complete',[(None,None,False),([], '100',True),([('AAA','0')],'100',True)])
def test_missing_fee_evidence_is_distinct_from_explicit_zero(fees,expected,complete):
    row=compute([event(fees=fees)],'1')
    assert row.candidate_cost==expected and row.quantity_complete==complete
    assert ('unknown_fee' in codes(row))==(fees is None)


@pytest.mark.parametrize('kind',['buy','sell'])
def test_unknown_trade_amount_does_not_become_zero(kind):
    row=compute([event(kind,amount=None,time=3)],'3' if kind=='buy' else '1',basis())
    assert row.candidate_cost is None and 'unknown_amount' in codes(row)
    assert row.quantity_complete and row.accounted_quantity==row.quantity


@pytest.mark.parametrize('kind,within,fees',[
    ('deposit',None,()),('withdraw',None,()),('unsupported',None,()),
    ('transfer',None,()),('transfer',False,()),('transfer',True,[('AAA','0.1')]),
])
def test_unexplained_flow_never_silently_continues(kind,within,fees):
    row=compute([event(kind,fees=fees,within=within,time=3)],'2',basis())
    assert row.candidate_cost is None and not row.continued and not row.quantity_complete
    assert 'unexplained_flow' in codes(row)


def test_third_asset_fee_and_unknown_fee_on_another_asset_block_the_affected_pool():
    row=compute([event(fees=[('BBB','1')])],'1')
    assert row.candidate_cost is None and row.fees=={'BBB':'1'} and 'foreign_fee' in codes(row)
    row=compute([event(asset='BBB',time=3,fees=[('AAA','1')])],'1',basis())
    assert row.candidate_cost is None and 'cross_asset_fee' in codes(row)
    row=compute([event(asset='BBB',time=3,fees=None)],'2',basis())
    assert row.candidate_cost is None and 'unknown_fee' in codes(row)


def test_baseline_cutoff_is_inclusive_and_new_cost_needs_exact_quantity():
    events=[event(quantity='99',time=2),event(quantity='1',amount='29',fees=[('Q','1')],id='new',time=3)]
    row=compute(events,'3',basis(cost='70'))
    assert row.candidate_cost=='100' and row.continued and row.trades==1
    mismatch=compute(events,'3.0000000000000000000000000000000001',basis(cost='70'))
    assert mismatch.candidate_cost is None and 'quantity_gap' in codes(mismatch)


@pytest.mark.parametrize('precision',[6,28,80,160])
def test_exact_quantities_and_fixed_cash_method_are_independent_of_ambient_context(precision):
    events=[event(quantity='3',amount='100'),event('sell','1','40',id='s1',time=2)]
    with localcontext() as context:
        context.prec=precision
        row=compute(events,'2')
        assert row.candidate_cost=='66.66666666666666666666666667'
        assert row.accounted_quantity=='2'
        events.append(event('sell','0.5','20',id='s2',time=3))
        assert Decimal(compute(events,'1.5').candidate_cost)==Decimal('50')
        tiny=compute([event(quantity='1',amount='1'),event(quantity='0.0000000000000000000000000000000001',amount='1',id='tiny',time=2)],
            '1.0000000000000000000000000000000001')
        assert tiny.candidate_cost=='2'


def test_same_millisecond_both_sides_and_missing_opening_are_not_guessed():
    row=compute([event(quantity='2'),event('sell','1','50',id='s')],'1')
    assert row.candidate_cost is None and 'ambiguous_order' in codes(row)
    row=compute([event('sell','1','50')],'1')
    assert row.candidate_cost is None and 'missing_opening' in codes(row)


def test_event_identity_is_financial_exact_and_order_invariant():
    first=event(quantity='1.00',fees=[('Q','0.00')])
    second=event(quantity='1',fees=[('Q','0')])
    assert len(core.dedupe([first,second]))==1
    with pytest.raises(ValueError,match='Conflicting'):core.dedupe([first,event(quantity='2')])
    with pytest.raises(ValueError,match='Conflicting'):core.dedupe([first,event(fees=None)])
    assert compute([event(id='b',time=2),event(id='a')],'2')==compute([event(id='a'),event(id='b',time=2)],'2')


def test_shared_engine_has_no_platform_or_currency_dispatch():
    row=core.reconstruct('COIN','2',[event(quantity='2',amount='90',asset='COIN')],quote_asset='EUR')
    assert row.candidate_cost=='90' and row.quote_asset=='EUR'
    assert core.reconstruct('Q','1',[event(asset='Q')],quote_asset='Q').candidate_cost is None
    source=inspect.getsource(core)
    assert 'binance' not in source.lower() and 'USDT' not in source and 'connectors' not in source


def test_reward_counter_replaces_only_the_declared_group_not_identifier_prefixes():
    events=[event('reward','0.01',None,id='opaque1',time=3,group='yield'),
        event('reward','0.02',None,id='reward:flexible:misleading',time=4,group='other'),
        event(quantity='1',amount='39',fees=[('Q','1')],id='buy',time=5)]
    selected,used=core.with_counter_checkpoint('AAA',events,basis(counters={'product':'0.1'}),{'product':'0.15'},6,
        reward_group='yield',quote_asset='Q')
    row=compute(selected,'3.07',basis(counters={'product':'0.1'}))
    assert used and row.candidate_cost=='120' and row.rewards=='0.07' and row.continued
    assert len([e for e in selected if e.id=='reward:flexible:misleading'])==1


@pytest.mark.parametrize('change',['reset','different','sale','deposit','unknown_fee','third_fee','unknown_group','reward_fee','counter_missing'])
def test_counter_changes_and_uncovered_disposals_cannot_force_quantity_to_match(change):
    opening=basis(counters={'product':'0.1'});meters={'product':'0.15'};events=[]
    if change=='reset':meters={'product':'0.01'}
    elif change=='different':meters={'other':'0.15'}
    elif change=='sale':events=[event('sell',time=3)]
    elif change=='deposit':events=[event('deposit',time=3)]
    elif change=='unknown_fee':events=[event(time=3,fees=None,asset='BBB')]
    elif change=='third_fee':events=[event(time=3,asset='BBB',fees=[('AAA','1')])]
    elif change=='unknown_group':events=[event('reward',time=3)]
    elif change=='reward_fee':events=[event('reward',time=3,group='yield',fees=[('AAA','0.1')])]
    elif change=='counter_missing':opening=basis()
    _,used=core.with_counter_checkpoint('AAA',events,opening,meters,6,reward_group='yield',quote_asset='Q')
    assert not used


def test_counter_initial_proposal_falls_back_to_dated_records_when_lifetime_total_does_not_match():
    events=[event(quantity='2',amount='80'),event('reward','0.1',None,id='posted',time=2,group='yield')]
    row=core.review('AAA','2.1',events,None,{'product':'0.5'},{'start':0,'end':3},reward_group='yield',quote_asset='Q')
    assert not row.used_counter and row.computation.candidate_cost=='80' and not row.computation.continued
    row=core.review('AAA','2.12',events,None,{'product':'0.12'},{'start':0,'end':3},reward_group='yield',quote_asset='Q')
    assert row.used_counter and row.computation.candidate_cost=='80' and not row.computation.continued


def test_neutral_internal_transfer_does_not_invalidate_a_proven_cumulative_counter():
    events=[event('transfer','2',None,time=3,within=True)]
    row=core.review('AAA','2.05',events,basis(counters={'product':'0.1'}),{'product':'0.15'},
        {'start':0,'end':4},reward_group='yield',quote_asset='Q')
    assert row.used_counter and row.computation.continued and row.computation.candidate_cost=='80'


def test_expired_baseline_never_silently_restarts_and_inputs_are_unchanged():
    events=[event(quantity='1',time=6).model_dump()];opening=basis(through=2).model_dump();meters={'product':'0.1'}
    before=copy.deepcopy((events,opening,meters))
    row=core.review('AAA','1',events,opening,meters,{'start':3,'end':7},reward_group='yield',quote_asset='Q')
    assert row.basis_expired and row.computation.candidate_cost is None and not row.computation.continued
    assert codes(row.computation)=={'expired_basis'} and (events,opening,meters)==before
    with pytest.raises(ValueError):core.review('AAA','1',events,opening,{}, {'start':0,'end':5},reward_group='yield',quote_asset='Q')


@pytest.mark.parametrize('value',[None,True,1,1.2,'-1','1e2','NaN','Infinity',' 1','1 ','01','.1','1.','9'*73])
def test_money_wire_rejects_unknowns_numbers_and_unbounded_or_ambiguous_values(value):
    with pytest.raises(ValueError):core.money(value)


@pytest.mark.parametrize('change',['timestamp_bool','duplicate_fee','foreign_reward_role','foreign_transfer_role','empty_basis_cost','extra','basis_asset','basis_quote'])
def test_strict_input_identity_and_role_contracts(change):
    if change=='timestamp_bool':
        with pytest.raises(ValidationError):event(time=True)
    elif change=='duplicate_fee':
        with pytest.raises(ValidationError):event(fees=[('AAA','0'),('AAA','1')])
    elif change=='foreign_reward_role':
        with pytest.raises(ValidationError):event(group='yield')
    elif change=='foreign_transfer_role':
        with pytest.raises(ValidationError):event(within=True)
    elif change=='empty_basis_cost':
        with pytest.raises(ValidationError):basis(quantity='0')
    elif change=='extra':
        with pytest.raises(ValidationError):core.Flow.model_validate({**event().model_dump(),'confirmed':True})
    else:
        opening=basis().model_dump();opening['asset' if change=='basis_asset' else 'quote_asset']='OTHER'
        with pytest.raises(ValueError):core.review('AAA','2',[],opening,{}, {'start':0,'end':3},reward_group='yield',quote_asset='Q')


@pytest.mark.parametrize('meters',[None,[],{'product':None},{'product':True},{'product':'1e3'},{'':'1'},{'x'*151:'1'},{str(i):'0' for i in range(2001)}])
def test_counter_wire_is_bounded_and_never_infers_missing_zero(meters):
    with pytest.raises(ValueError):core.with_counter_checkpoint('AAA',[],None,meters,3,reward_group='yield',quote_asset='Q')
