"""Protocol 2 candidates. Acquisition authority is host-owned, never parser-owned."""
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from typing import Literal
from pydantic import Field, model_validator
from .schema import Strict, ImportBatch
from ..models import Holding


class BatchV2(Strict):
    scope: str = Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')
    as_of: datetime
    kind: Literal['quantity', 'valued']
    evidence: list[str] = Field(min_length=1, max_length=30)
    holdings: list[Holding] = Field(max_length=1000)
    totals: dict[str, Decimal] = Field(default_factory=dict)
    empty_confirmed: bool = False
    warnings: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode='before')
    @classmethod
    def decimals(cls, value):
        ImportBatch.decimal_wire_format(value)
        # A parser cannot smuggle bookkeeping/approval fields through Holding's defaults.
        permitted = set(Holding.model_fields)
        if isinstance(value, dict):
            if any(set(h) - permitted for h in value.get('holdings', [])):
                raise ValueError('V2_HOLDING_FIELDS')
        return value

    @model_validator(mode='after')
    def check(self):
        if self.as_of.tzinfo is None or self.as_of > datetime.now(timezone.utc):
            raise ValueError('V2_DATE')
        if len({(h.market, h.symbol) for h in self.holdings}) != len(self.holdings):
            raise ValueError('V2_DUPLICATE_ASSET')
        if len(set(self.evidence)) != len(self.evidence):
            raise ValueError('V2_DUPLICATE_EVIDENCE')
        if not self.holdings and not self.empty_confirmed:
            raise ValueError('V2_EMPTY_EVIDENCE')
        if self.kind == 'quantity':
            if self.totals or any(h.value is not None or h.price is not None or h.cost is not None for h in self.holdings):
                raise ValueError('V2_QUANTITY_MUST_NOT_INVENT_VALUE')
        else:
            with localcontext() as context:
                context.prec=80
                ImportBatch.model_validate(dict(as_of=self.as_of, account_key='host-bound',
                    holdings=[h.model_dump(mode='json') for h in self.holdings],
                    totals={k:str(v) for k,v in self.totals.items()}, complete=True, empty_confirmed=self.empty_confirmed))
        return self


class ImportSet(Strict):
    protocol_version: Literal[2]
    batches: list[BatchV2] = Field(min_length=1, max_length=10)

    @model_validator(mode='after')
    def unique(self):
        if len({b.scope for b in self.batches}) != len(self.batches):
            raise ValueError('V2_DUPLICATE_SCOPE')
        return self


def parse_result(raw, protocol=1):
    return (ImportSet if protocol == 2 else ImportBatch).model_validate(raw)
