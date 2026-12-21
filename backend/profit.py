"""Choose one P&L per holding; an explicit manual amount survives snapshots."""
from decimal import Decimal, InvalidOperation, localcontext
from typing import Literal
import uuid
from pydantic import BaseModel, Field, model_validator
from .models import now


class ProfitOverride(BaseModel):
    mode: Literal['amount', 'unit_cost', 'total_cost'] = 'amount'
    amount: Decimal = Field(allow_inf_nan=False, max_digits=35)
    currency: str = Field(pattern=r'^[A-Z]{3,10}$')
    snapshot_id: str
    quantity: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    at: str

    @model_validator(mode='after')
    def validate_cost(self):
        if self.mode != 'amount' and self.amount < 0:
            raise ValueError('成本不能为负数。')
        if self.mode == 'unit_cost' and (self.quantity is None or self.quantity <= 0):
            raise ValueError('未知数量不能保存单位成本。')
        return self


def save_manual_profit(vault, holding, mode, amount):
    previous = vault.get('pnl_override', holding['id'])
    value = None if amount is None else ProfitOverride(mode=mode, amount=amount,
        currency=holding['currency'], snapshot_id=holding['snapshot_id'],
        quantity=holding['quantity'], at=now()).model_dump(mode='json')
    with vault.transaction():
        vault.put('pnl_override_history', uuid.uuid4().hex,
                  {'holding': holding['id'], 'previous': previous, 'next': value, 'at': now()})
        if value is None:
            vault.delete('pnl_override', holding['id'])
        else:
            vault.put('pnl_override', holding['id'], value)


def apply_manual_cost(holding, manual):
    if not manual or manual.get('currency') != holding['currency'] or manual['mode'] == 'amount':
        return
    cost = number(manual['amount'])
    if manual['mode'] == 'unit_cost':
        if holding['quantity'] is None:
            return
        with localcontext() as context:
            context.prec = 72
            cost *= Decimal(holding['quantity'])
    holding.update(cost=str(cost), cost_currency=holding['currency'], cost_source='manual',
                   cost_note='手动' + ('成本价' if manual['mode'] == 'unit_cost' else '总成本') + '已锁定，同步不会覆盖。')


def number(value):
    try:
        result = Decimal(value)
        return result if result.is_finite() else None
    except (TypeError, ValueError, InvalidOperation):
        return None


def resolve_profit(holding, manual, convert, base, cost_gain, base_cost):
    h = holding
    amount, currency, source = cost_gain, base, 'cost' if cost_gain is not None else 'unknown'
    basis, estimated, note = base_cost, False, h['cost_note']
    review = False
    eligible = not (h['excluded'] or h['hidden_by_default'] or h['category'] == 'cash' or h['symbol'].startswith('ROUNDING'))
    reported = h.get('reported_returns') or {}
    platform_gain = number(reported.get('cumulative'))
    if eligible and platform_gain is not None:
        amount, currency, source = platform_gain, h['currency'], 'platform'
        note = (reported.get('provider') or (h.get('reported_returns_source') or {}).get('provider') or '来源平台') + '同步的' + reported.get('cumulative_label', '累计盈亏') + '。'
    if eligible and manual and manual.get('currency') == h['currency']:
        review = number(manual.get('quantity')) != number(h['quantity'])
        if manual.get('mode', 'amount') == 'amount':
            amount, currency, source = number(manual.get('amount')), manual['currency'], 'manual'
            note = '手动盈亏金额已锁定；同步和行情更新不会覆盖。'
        else:
            amount, currency, source, basis = cost_gain, base, 'manual_cost', base_cost
            note = h['cost_note']
        note += '持仓数量已变化，请核对。' if review else ''
    gain = convert(amount, currency)
    platform_rate = number(reported.get('percent')) if source == 'platform' else None
    if source in ('platform', 'manual') and platform_rate is None:
        # This is only a return-rate denominator, never a persisted cost basis.
        value = number(h['value'])
        basis = convert(value - amount, currency) if value is not None and amount is not None else None
        estimated = True
        note += '参考收益率按盈亏 ÷（市值 − 盈亏）计算，不作为成本依据。'
    if not eligible or (h['category'] == 'cash' and source not in ('platform', 'manual')):
        amount = gain = basis = None
        source, note = 'none', '现金或对账记录不计算持仓盈亏。'
    ratio = gain / basis * 100 if gain is not None and basis is not None and basis > 0 else None
    # Original-currency amounts/rates remain usable while FX is unavailable.
    if source in ('platform', 'manual') and number(h['value']) is not None and amount is not None:
        native_basis = number(h['value']) - amount
        ratio = amount / native_basis * 100 if native_basis > 0 else None
    if platform_rate is not None and source == 'platform':
        ratio = platform_rate
        estimated = False
        note += '收益率采用客户端显示值；成本按客户端购买均价与数量记录。'
    return {'unrealized': str(gain) if gain is not None else None,
            'unrealized_percent': str(ratio) if ratio is not None else None,
            'pnl_amount': str(amount) if amount is not None else None, 'pnl_currency': currency,
            'pnl_basis': str(basis) if basis is not None and basis > 0 else None,
            'pnl_source': source, 'pnl_note': note, 'pnl_rate_estimated': estimated,
            'pnl_needs_review': review, 'pnl_manual': manual,
            'cost_unrealized': str(cost_gain) if cost_gain is not None else None}
