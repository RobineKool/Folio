"""Known amount allocation invariants, checked with exact rational arithmetic."""
from decimal import Decimal,Inexact,Rounded,localcontext
from fractions import Fraction
from itertools import permutations

import pytest

from backend.amount_allocation import allocate_amount

D=Decimal


def test_remainders_have_stable_keys_and_are_independent_of_input_order():
    expected={'a':D('.34'),'b':D('.33'),'c':D('.33')}
    for order in permutations('abc'):
        assert allocate_amount(D(1),{key:D(1) for key in order},scale=2)==expected


def test_source_amount_precision_is_preserved_and_zero_weights_get_zero():
    result=allocate_amount(D('1.001'),{'a':D(1),'b':D(1),'c':D(1),'zero':D(0)},scale=2)
    assert result=={'a':D('.334'),'b':D('.334'),'c':D('.333'),'zero':D(0)}
    assert allocate_amount(D(0),{'a':D(2),'b':D(1)})=={'a':D(0),'b':D(0)}
    assert allocate_amount(D('1e-36'),{'a':D(1),'b':D(2)})=={'a':D(0),'b':D('1e-36')}


@pytest.mark.parametrize('amount,weights',[
    ('80',{'funding':'1','earn':'2.01','spot':'1'}),
    ('12345678901234567890123456789012345',{'a':'1','b':'2','c':'3'}),
    ('0.00000000000000000000000000000000001',{'a':'1','b':'2'}),
    ('1.2345678901234567890123456789012345',{'a':'1e-35','b':'1','c':'99999999999999999999999999999999999'}),
])
def test_exact_conservation_and_proportional_error_bound_ignore_decimal_context(amount,weights):
    total=D(amount);weights={key:D(value) for key,value in weights.items()}
    with localcontext() as context:
        context.prec=2;context.traps[Inexact]=context.traps[Rounded]=True
        result=allocate_amount(total,weights)
    quantum=Fraction(10)**min(-35,total.as_tuple().exponent)
    assert sum((Fraction(value) for value in result.values()),Fraction())==Fraction(total)
    weight_total=sum((Fraction(value) for value in weights.values()),Fraction())
    for key,value in result.items():
        ideal=Fraction(total)*Fraction(weights[key])/weight_total
        assert value>=0 and abs(Fraction(value)-ideal)<quantum


def test_independently_confirmed_weight_sum_uses_exact_decimal_units():
    weights={'a':D('123456789012345678901234567890.12345'),'b':D('.00001')}
    assert allocate_amount(D(1),weights,expected_weight=D('123456789012345678901234567890.12346'))
    with pytest.raises(ValueError,match='confirmed total'):
        allocate_amount(D(1),weights,expected_weight=D('123456789012345678901234567890.12345'))


def test_maximum_bounded_weight_count_preserves_the_known_total():
    result=allocate_amount(D(35),{str(i):D(1) for i in range(2000)},expected_weight=D(2000))
    assert len(result)==2000 and set(result.values())=={D('.0175')}
    assert sum((Fraction(value) for value in result.values()),Fraction())==35


@pytest.mark.parametrize('total,weights,kwargs',[
    (None,{'a':D(1)},{}),(1.0,{'a':D(1)},{}),(D('-1'),{'a':D(1)},{}),
    (D('NaN'),{'a':D(1)},{}),(D(1),{'a':None},{}),(D(1),{'a':D('Infinity')},{}),
    (D(1),{'a':D('-1')},{}),(D(1),{'a':D(0)},{}),(D(1),{},{}),
    (D(1),{'a':D(1)},{'scale':True}),(D(1),{'a':D(1)},{'scale':101}),
    (D('1e-101'),{'a':D(1)},{}),(D(1),{'a':D('1e101')},{}),
    (D(1),{str(i):D(1) for i in range(2001)},{}),
])
def test_unknown_negative_nonfinite_and_unbounded_inputs_are_rejected(total,weights,kwargs):
    with pytest.raises(ValueError):allocate_amount(total,weights,**kwargs)
