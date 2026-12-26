"""Host-owned realized P&L journal. Never infer sales from inventory changes."""
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictBool, field_serializer, field_validator, model_validator

from .models import now
from .portfolio import dashboard

KIND = 'realized_pnl'
Key = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]
Currency = Annotated[str, Field(pattern=r'^[A-Z]{3,8}$')]
Price = Annotated[Decimal, Field(ge=0, allow_inf_nan=False, max_digits=35)]
# A product of two 35-digit values, less fees and allocated cost, can span both scales.
Amount = Annotated[Decimal, Field(allow_inf_nan=False, max_digits=142)]


class Target(BaseModel, extra='forbid'):
    holding_id: str = Field(min_length=1, max_length=200)
    snapshot_id: str = Field(min_length=1, max_length=200)


class Location(Target):
    source: str
    account_id: str
    account: str
    partition_id: str
    partition_label: str
    symbol: str
    category: str


class Sale(BaseModel, extra='forbid'):
    quantity: Amount = Field(gt=0)
    price: Price
    fee: Price
    allocated_cost: Amount = Field(ge=0)


class Details(BaseModel, extra='forbid'):
    day: date
    name: str = Field(min_length=1, max_length=150)
    currency: Currency
    amount: Amount
    note: str = Field(default='', max_length=500)

    @field_serializer('amount', when_used='json')
    def decimal_text(self, amount):
        # Keep tiny values readable by the same plain-decimal editor on every round trip.
        return format(amount, 'f') if amount else '0'

    @field_validator('name')
    @classmethod
    def clean_name(cls, value):
        if not value.strip():
            raise ValueError('请填写标的。')
        return value.strip()


class Entry(Details):
    id: Key
    version: Key
    created_at: datetime
    location: Location | None
    sale: Sale | None = None
    edited: StrictBool = False
    voided: StrictBool = False

    @model_validator(mode='after')
    def check_source(self):
        if self.created_at.tzinfo is None or (self.sale and not self.location):
            raise ValueError('记录来源或时间无效。')
        return self


class Create(Details):
    id: Key
    target: Target | None = None
    allow_duplicate: StrictBool = False


class Edit(Details):
    version: Key
    allow_duplicate: StrictBool = False


class Void(BaseModel, extra='forbid'):
    version: Key


class Reduction(BaseModel, extra='forbid'):
    id: Key
    day: date
    price: Price
    fee: Price
    confirmed: StrictBool
    allow_duplicate: StrictBool = False


def location(h):
    if h['excluded'] or h['hidden_by_default'] or h['category'] == 'cash' or h.get('row_kind') == 'adjustment':
        raise HTTPException(400, '请选择当前有效的非现金持仓。')
    return Location(holding_id=h['id'], **{k: h[k] for k in Location.model_fields if k != 'holding_id'})


def _same_trade(row, entry):
    if (row['voided'] or row['id'] == entry.id or row['day'] != entry.day.isoformat()
            or row['currency'] != entry.currency or Decimal(row['amount']) != entry.amount):
        return False
    if entry.location and row['location']:
        return entry.location.holding_id == row['location']['holding_id']
    names = {row['name'].casefold()}
    if row['location']:
        names.add(row['location']['symbol'].casefold())
    return entry.name.casefold() in names or bool(entry.location and entry.location.symbol.casefold() in names)


def _save(vault, entry, allow_duplicate, *, creating=True):
    if entry.day > date.today():
        raise HTTPException(422, '发生日期不能晚于今天。')
    if creating and vault.get(KIND, entry.id):
        raise HTTPException(409, '此记录已提交，请刷新查看，勿重复保存。')
    if not allow_duplicate and any(_same_trade(row, entry) for row in vault.all(KIND)):
        return {'duplicate': True}
    row = entry.model_dump(mode='json')
    vault.put(KIND, entry.id, row)
    return {'entry': row}


def record_reduction(vault, h, body: Reduction, remaining, previous_cost_at):
    """Caller owns the cost transaction. Recompute the basis independently of the client."""
    # Unmatched receipts are visible, but their units do not represent sales of the underlying.
    if h['icon'] == 'receipt':
        raise HTTPException(400, '凭证份额变化不能用于推算已实现盈亏。请核实成交后单独记账。')
    previous = h.get('pnl_manual') or {}
    if (not body.confirmed or not previous_cost_at or previous_cost_at != previous.get('at')
            or not h['pnl_needs_review'] or previous.get('mode') not in ('unit_cost', 'total_cost')
            or previous.get('currency') != h['currency'] or h.get('cost_currency') != h['currency']
            or previous.get('quantity') is None or h['quantity'] is None):
        raise HTTPException(409, '请重新核对上次成本，并确认本次只有卖出。')
    before, after = Decimal(previous['quantity']), Decimal(h['quantity'])
    if not 0 < after < before:
        raise HTTPException(400, '仅部分减仓可同时记录，已清仓请手动补记。')
    with localcontext() as ctx:
        ctx.prec = 160
        value = Decimal(previous['amount'])
        if previous['mode'] == 'unit_cost':
            total, expected = value * before, value * after
        else:
            # Match remainingAverageCost: round half up to the ledger's 35-digit budget.
            total = value
            proportional = total * after / before
            places = max(0, 35 - max(0, proportional.adjusted() + 1))
            expected = proportional.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
            if proportional and not expected:
                raise HTTPException(422, '剩余成本精度超出范围，请手动核对。')
        if remaining != expected:
            raise HTTPException(409, '联记只支持持仓均价不变，请重新核对剩余成本。')
        quantity, allocated = before - after, total - expected
        net = quantity * body.price - allocated - body.fee
        sale = Sale(quantity=quantity, price=body.price, fee=body.fee, allocated_cost=allocated)
    entry = Entry(id=body.id, version=uuid4().hex, created_at=now(), day=body.day,
                  name=h['name'].strip() or h['symbol'], currency=h['currency'], amount=net,
                  location=location(h), sale=sale)
    return _save(vault, entry, body.allow_duplicate)


def _current(vault, key, version):
    row = vault.get(KIND, key)
    if not row or row['voided'] or row['version'] != version:
        raise HTTPException(409, '记录已变更或作废，请刷新后重试。')
    return row


def realized_router(vault):
    router = APIRouter(prefix='/api/realized-pnl')

    @router.get('')
    def entries():
        rows = [row for row in vault.all(KIND) if not row['voided']]
        return sorted(rows, key=lambda row: (row['day'], row['created_at'], row['id']), reverse=True)

    @router.post('')
    def create(body: Create):
        with vault.transaction():
            link = None
            if body.target:
                target = body.target
                h = next((h for h in dashboard(vault)['holdings'] if h['id'] == target.holding_id
                          and h['snapshot_id'] == target.snapshot_id), None)
                if not h or h['currency'] != body.currency:
                    raise HTTPException(409, '持仓已更新，请重新选择具体持仓。')
                link = location(h)
            fields = body.model_dump(include=set(Details.model_fields))
            if link:
                fields['name'] = h['name'].strip() or h['symbol']
            entry = Entry(**fields, id=body.id, location=link, created_at=now(), version=uuid4().hex)
            return _save(vault, entry, body.allow_duplicate)

    @router.post('/{key}')
    def edit(key: Key, body: Edit):
        with vault.transaction():
            row = _current(vault, key, body.version)
            if row['location'] and (body.name != row['name'] or body.currency != row['currency']):
                raise HTTPException(400, '关联记录的标的和币种不可更改。')
            row.update(body.model_dump(include=set(Details.model_fields)), edited=True, version=uuid4().hex)
            return _save(vault, Entry.model_validate(row), body.allow_duplicate, creating=False)

    @router.post('/{key}/void')
    def void(key: Key, body: Void):
        with vault.transaction():
            row = _current(vault, key, body.version)
            # Keep the ID so merging a pre-void backup cannot bring this entry back.
            row.update(voided=True, version=uuid4().hex)
            vault.put(KIND, key, row)
            return {'ok': True}

    return router
