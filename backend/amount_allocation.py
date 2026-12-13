"""Exact apportionment of a known amount; no platform or currency rules.

All arithmetic uses bounded integer decimal units. Largest remainders receive
the residual units, with stable string keys breaking ties. This is allocation
precision, never evidence that an unknown cost or fee is zero.
"""
from decimal import Decimal


def _parts(value):
    if not isinstance(value,Decimal) or not value.is_finite() or value<0:
        raise ValueError('Expected a finite nonnegative Decimal')
    sign,digits,exponent=value.as_tuple()
    if len(digits)>100 or not -100<=exponent<=100:
        raise ValueError('Decimal allocation limit')
    coefficient=0
    for digit in digits:coefficient=coefficient*10+digit
    return coefficient,exponent


def allocate_amount(total,weights,*,expected_weight=None,scale=35):
    """Return known proportional amounts, conserving total exactly.

    ``scale`` is the minimum decimal-place precision (0..100). Any finer
    precision of total is preserved. Individual shares can round to zero below
    that quantum; absent/unknown inputs are rejected. An optional independently
    verified weight sum must match exactly, irrespective of Decimal context.
    """
    coefficient,exponent=_parts(total)
    if (type(scale) is not int or not 0<=scale<=100 or not isinstance(weights,dict)
            or not 1<=len(weights)<=2000
            or any(not isinstance(key,str) or not 1<=len(key)<=200 for key in weights)):
        raise ValueError('Invalid allocation declaration')
    parts={key:_parts(value) for key,value in weights.items()}
    weight_exponent=min(exp for _,exp in parts.values())
    units={key:number*10**(exp-weight_exponent) for key,(number,exp) in parts.items()}
    weight_total=sum(units.values())
    if not weight_total:raise ValueError('Positive allocation weight required')
    if expected_weight is not None:
        expected_number,expected_exponent=_parts(expected_weight)
        common=min(weight_exponent,expected_exponent)
        if weight_total*10**(weight_exponent-common)!=expected_number*10**(expected_exponent-common):
            raise ValueError('Allocation weights do not match confirmed total')
    amount_exponent=min(-scale,exponent)
    amount_units=coefficient*10**(exponent-amount_exponent)
    shares={key:divmod(amount_units*weight,weight_total) for key,weight in units.items()}
    residual=amount_units-sum(quotient for quotient,_ in shares.values())
    winners=set(sorted(shares,key=lambda key:(-shares[key][1],key))[:residual])
    return {key:Decimal((0,tuple(int(digit) for digit in str(shares[key][0]+(key in winners))),amount_exponent))
        for key in sorted(shares)}
