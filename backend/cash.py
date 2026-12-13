"""Independently versioned external cash accounts, with immutable snapshots."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, Field, field_validator
from .models import Snapshot, Holding
from .portfolio import save_snapshot


class CashBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    currency: Literal['CNY', 'USD', 'HKD', 'SGD', 'EUR']
    balance: Decimal = Field(ge=0, max_digits=24, allow_inf_nan=False)
    as_of: datetime
    note: str = Field(default='', max_length=300)
    version: str | None = Field(default=None, max_length=40)

    @field_validator('as_of')
    @classmethod
    def date_valid(cls, value):
        if value.tzinfo is None or value > datetime.now(timezone.utc):
            raise ValueError('余额日期必须带时区且不能晚于现在。')
        return value

    @field_validator('name')
    @classmethod
    def name_valid(cls, value):
        if not value.strip():
            raise ValueError('请输入账户名称。')
        return value.strip()


class CashConflict(ValueError):
    pass


def save_cash(vault, body, key=None):
    with vault.lock:
        if key:
            old = vault.get('cash_account', key)
            if not old or old['version'] != body.version:
                raise CashConflict('现金账户已更新，请刷新后重新编辑。')
            if old['currency'] != body.currency:
                raise CashConflict('已有账户不能更换币种；请另建现金账户。')
            if body.as_of < datetime.fromisoformat(old['as_of']):
                raise CashConflict('余额日期不能早于上次记录。')
        else:
            key = uuid.uuid4().hex
        version = uuid.uuid4().hex
        record = {**body.model_dump(mode='json'), 'id': key, 'version': version}
        snapshot = Snapshot(source='cash', account=key, as_of=body.as_of,
                            holdings=[Holding(symbol='CASH.' + body.currency, name=body.name,
                                              category='cash', risk='low', currency=body.currency,
                                              quantity=body.balance, price=1, note=body.note)],
                            method='cash', source_hash=version,
                            summary={'cash_account_id': key, 'cash_name': body.name})
        saved = save_snapshot(vault, snapshot)
        vault.put('cash_account', key, record)
        return saved
