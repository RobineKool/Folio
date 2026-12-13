"""Bounded publisher-defined instrument identities, without regex execution.

Rules interpret codes; host receipts still prove every source amount. Unknown
codes stay in their original namespace and cannot opt themselves into quotes.
"""
from typing import Annotated

from pydantic import Field,model_validator

from ..adapters.package import canonical,digest
from ..models import Category
from .errors import ConnectorError
from .schema import Strict

CAPABILITY='http.instruments.v1'
Code=Annotated[str,Field(min_length=1,max_length=80)]


class InstrumentType(Strict):
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    category: Category
    currency: str = Field(default='USD',pattern=r'^[A-Z]{3,8}$')


class Instrument(InstrumentType):
    symbol: Code | None = None


class InstrumentPrefix(InstrumentType):
    prefix: str = Field(max_length=79)
    strip_prefix: bool = Field(default=False,strict=True)
    first_characters: str = Field(min_length=1,max_length=94)
    characters: str = Field(min_length=1,max_length=94)
    min_length: int = Field(default=1,strict=True,ge=1,le=80)
    max_length: int = Field(default=80,strict=True,ge=1,le=80)

    @model_validator(mode='after')
    def valid(self):
        if self.min_length>self.max_length or self.strip_prefix and not self.prefix:
            raise ValueError('Invalid prefix transformation')
        for text in (self.first_characters,self.characters):
            if len(set(text))!=len(text) or any(not 33<=ord(c)<=126 for c in text):
                raise ValueError('Character sets require distinct printable ASCII')
        if not set(self.first_characters)<=set(self.characters):raise ValueError('First characters outside alphabet')
        return self

    def selector(self):
        value=self.model_dump(exclude={'market','category','currency'})
        for name in ('first_characters','characters'):value[name]=''.join(sorted(value[name]))
        return value

    def symbol_for(self,source):
        if not source.startswith(self.prefix):return None
        symbol=source[len(self.prefix):] if self.strip_prefix else source
        if not self.min_length<=len(symbol)<=self.max_length:return None
        if symbol[0] not in self.first_characters or any(c not in self.characters for c in symbol):return None
        return symbol


def enabled(rule):return bool(rule.instruments or rule.instrument_prefixes)


def normalize(rule,source):
    if enabled(rule):
        exact=rule.instruments.get(source)
        if exact:
            return {'market':exact.market,'symbol':exact.symbol or source,'name':exact.symbol or source,
                'category':exact.category,'currency':exact.currency},True
        candidates=[p for p in rule.instrument_prefixes if source.startswith(p.prefix)]
        longest=max((len(p.prefix) for p in candidates),default=-1)
        # A reserved, more specific prefix does not fall through to a broad
        # classifier when its declared alphabet/length check fails.
        matches=[(p,symbol) for p in candidates if len(p.prefix)==longest and (symbol:=p.symbol_for(source)) is not None]
        if len(matches)>1:raise ConnectorError('EVIDENCE')
        if matches:
            prefix,symbol=matches[0]
            return {'market':prefix.market,'symbol':symbol,'name':symbol,'category':prefix.category,'currency':prefix.currency},True
    return {'market':rule.market if source in rule.assets else rule.unknown_market,'symbol':rule.assets.get(source,source),
        'name':source,'category':rule.category,'currency':'USD'},False


def policy(rule):
    return digest(canonical({'instruments':{key:value.model_dump(mode='json') for key,value in rule.instruments.items()},
        'prefixes':[value.model_dump(mode='json') for value in rule.instrument_prefixes],
        'unknown_market':rule.unknown_market,'category':rule.category}))


def describe(batch):
    return {'instrument_mapping':batch._instrument_mapping} if batch._instrument_mapping else {}
