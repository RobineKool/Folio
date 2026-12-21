from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator


def now():
    return datetime.now(timezone.utc).isoformat()


Risk = Literal['low', 'medium', 'high', 'unclassified']
Category = Literal['cash', 'stock', 'etf', 'money_fund', 'bond_fund', 'mixed_fund', 'equity_fund', 'commodity_fund', 'crypto', 'stablecoin', 'other']


class Holding(BaseModel):
    market: str = Field(default='', max_length=30, pattern=r'^[a-z0-9_]*$')
    quote_approved: bool = True
    symbol: str = Field(min_length=1, max_length=80)
    name: str = Field(max_length=150)
    category: Category = 'other'
    risk: Risk = 'unclassified'
    currency: str = Field(pattern=r'^[A-Z]{3,8}$')
    quantity: Decimal | None = Field(ge=0, allow_inf_nan=False, max_digits=35)
    price: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False, max_digits=35)
    value: Decimal | None = Field(default=None, allow_inf_nan=False, max_digits=35)
    cost: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False, max_digits=35)
    settled: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    price_as_of: str | None = None
    note: str = Field(default='', max_length=500)

    @model_validator(mode='after')
    def derive_value(self):
        if self.quantity is None and (self.value is None or self.price is not None or self.settled is not None):
            raise ValueError('份额未知时必须提供来源市值，不能填写单价或已交收份额。')
        if self.value is None and self.price is not None:
            self.value = self.quantity * self.price
        if self.value is not None and self.value < 0:
            if not (self.symbol == 'ROUNDING.' + self.currency and self.category == 'other'
                    and self.quantity == 1 and self.price is None and self.cost is None
                    and self.value >= Decimal('-.01')):
                raise ValueError('持仓市值不能为负；仅允许单列不超过 0.01 的结单舍入差额。')
        if self.category == 'cash':
            self.cost = None
        return self


class Snapshot(BaseModel):
    source: str = Field(min_length=1, max_length=120, pattern=r'^[a-zA-Z0-9_.:-]+$')
    platform_id: str | None = None
    account_id: str | None = None
    partition_id: str = 'holdings'
    connection_id: str | None = None
    adapter: dict | None = None
    supersedes: str | None = None
    account: str = Field(min_length=1, max_length=100)
    as_of: datetime
    holdings: list[Holding] = Field(max_length=1000)
    liabilities: dict[str, Decimal] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    source_hash: str | None = None
    method: str = 'manual'
    fetched_at: str = Field(default_factory=now)
    summary: dict = Field(default_factory=dict)

    @model_validator(mode='after')
    def unknown_quantity(self):
        source_value = self.method == 'connector' and self.adapter and self.adapter.get('protocol') == 3 and self.summary.get('kind') == 'value'
        from .legacy_portfolio import historical_web
        if any(h.quantity is None for h in self.holdings) and not (source_value or historical_web(self.source, self.method)):
            raise ValueError('仅核验过的来源市值快照支持未知份额。')
        return self

    @field_validator('as_of')
    @classmethod
    def tz(cls, value):
        if value.tzinfo is None:
            raise ValueError('日期必须含时区')
        return value

    @field_validator('holdings')
    @classmethod
    def unique_symbols(cls, value):
        if len({(h.market, h.symbol) for h in value}) != len(value):
            raise ValueError('同一账户内标的代码不能重复，请先合并同一标的。')
        return value

    @field_validator('liabilities')
    @classmethod
    def debts(cls, values):
        if any(not v.is_finite() or v < 0 for v in values.values()):
            raise ValueError('负债必须是非负有限数字')
        return values


class Schedule(BaseModel):
    mode: Literal['off', 'interval', 'daily'] = 'off'
    minutes: int = Field(default=30, ge=1, le=10080)
    times: list[str] = Field(default_factory=lambda: ['09:00'], max_length=24)
    timezone: str = 'Asia/Hong_Kong'
    catch_up: bool = True

    @field_validator('times')
    @classmethod
    def valid_times(cls, values):
        import re
        if not values or any(not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', x) for x in values):
            raise ValueError('时间格式为 HH:MM')
        return sorted(set(values))

    @field_validator('timezone')
    @classmethod
    def valid_zone(cls, value):
        from zoneinfo import ZoneInfo
        ZoneInfo(value)
        return value
