"""Signed, paginated quantity/value documents without an invented unit price.

All labels and source patterns are package data. Pattern compilation/evaluation
belongs only in the bounded verifier, never in installation or the web server.
"""
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field, model_validator

from .errors import ConnectorError
from .schema import Batch, Category, Identity, Name, Strict
from .text_evidence import Capture, Section, amount, one, section

CAPABILITY='file.paged_portfolio.v1'


class Precision(Strict):
    minimum: int = Field(ge=0,le=28)
    maximum: int = Field(ge=0,le=28)

    @model_validator(mode='after')
    def valid(self):
        if self.minimum>self.maximum:raise ValueError('Invalid precision range')
        return self


class CategoryRule(Strict):
    contains: str = Field(min_length=1,max_length=100)
    category: Category


class PagedPortfolioProof(Strict):
    kind: Literal['paged_portfolio']
    scope: Name
    page_pattern: str = Field(min_length=1,max_length=2000)
    document: Capture
    identity: Capture
    timestamp_pattern: str = Field(min_length=1,max_length=2000)
    timezone_minutes: int = Field(ge=-720,le=840)
    total: Capture
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    required: list[str] = Field(min_length=1,max_length=20)
    positions: Section
    positions_match: Literal['unique','first'] = 'unique'
    headers: list[str] = Field(default_factory=list,max_length=40)
    row_start_pattern: str = Field(min_length=1,max_length=2000)
    row_pattern: str = Field(min_length=1,max_length=4000)
    name_reject_pattern: str = Field(default='',max_length=2000)
    name_whitespace: Literal['collapse','remove'] = 'collapse'
    quantity_precision: Precision
    value_precision: Precision
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    category: Category = 'other'
    category_rules: list[CategoryRule] = Field(default_factory=list,max_length=20)
    note: str = Field(default='',max_length=500)
    warnings: list[str] = Field(default_factory=list,max_length=10)
    max_pages: int = Field(default=30,ge=1,le=30)
    max_rows: int = Field(default=1000,ge=1,le=1000)

    @model_validator(mode='after')
    def declarations(self):
        if self.positions.start==self.positions.end:raise ValueError('Invalid section')
        for values,limit in ((self.required,200),(self.headers,150),(self.warnings,500)):
            if any(not 1<=len(v)<=limit for v in values) or len(set(values))!=len(values):
                raise ValueError('Invalid or duplicate source marker')
        if len({r.contains for r in self.category_rules})!=len(self.category_rules):
            raise ValueError('Duplicate classification rule')
        return self


def _pattern(value,groups,flags=re.M):
    result=re.compile(value,flags)
    if set(result.groupindex)!=set(groups):raise ConnectorError('EVIDENCE')
    return result


def _amount(value,precision):
    result=amount(value)
    decimals=max(0,-result.as_tuple().exponent)
    if result<0 or not precision.minimum<=decimals<=precision.maximum:raise ConnectorError('EVIDENCE')
    return result


def _matches(pattern,text,maximum):
    result=[]
    for match in pattern.finditer(text):
        if len(result)>=maximum:raise ConnectorError('EVIDENCE')
        result.append(match)
    return result


def reconstruct(proof,observation,receipt):
    """Only in the bounded host worker (or a synthetic, direct unit test)."""
    try:
        spec=PagedPortfolioProof.model_validate(proof)
        pages=observation['pages']
        if (not isinstance(pages,list) or not 1<=len(pages)<=spec.max_pages
                or any(not isinstance(p,str) for p in pages)
                or sum(map(len,pages))>1_000_000):raise ConnectorError('LIMIT')
        if observation.get('text')!='\n'.join(pages):raise ConnectorError('EVIDENCE')
        pages=[unicodedata.normalize('NFKC',p).replace('\r','') for p in pages]
        page_pattern=_pattern(spec.page_pattern,{'page','total'})
        document_pattern=re.compile(spec.document.pattern,re.M)
        serial=None;parts=[]
        for index,page in enumerate(pages,1):
            numbers=_matches(page_pattern,page,1)
            if (len(numbers)!=1 or numbers[0].group('page')!=str(index)
                    or numbers[0].group('total')!=str(len(pages))):raise ConnectorError('EVIDENCE')
            current=one(spec.document,page)
            if not current or (serial is not None and serial!=current):raise ConnectorError('EVIDENCE')
            serial=current
            parts.append(document_pattern.sub('',page_pattern.sub('',page)))
        text='\n'.join(parts)
        if any(marker not in text for marker in spec.required):raise ConnectorError('EVIDENCE')
        identity=Identity(kind='stable',value=one(spec.identity,text),evidence=[receipt])
        time_pattern=_pattern(spec.timestamp_pattern,{'year','month','day','hour','minute','second'})
        dates=_matches(time_pattern,text,1)
        if len(dates)!=1:raise ConnectorError('EVIDENCE')
        fields=dates[0].groupdict()
        if any(v is None or not re.fullmatch(r'[0-9]{1,4}',v) for v in fields.values()):raise ConnectorError('EVIDENCE')
        stamp=datetime(**{k:int(v) for k,v in fields.items()},
            tzinfo=timezone(timedelta(minutes=spec.timezone_minutes)))
        if spec.positions_match=='unique':body=section(spec.positions,text)
        else:
            begin=text.find(spec.positions.start)
            end=text.find(spec.positions.end,begin+len(spec.positions.start))
            if begin<0 or end<begin+len(spec.positions.start):raise ConnectorError('EVIDENCE')
            body=text[begin+len(spec.positions.start):end]
        body='\n'.join(line.strip() for line in body.splitlines() if line.strip() not in spec.headers).strip()
        starts=_matches(re.compile(spec.row_start_pattern,re.M),body,spec.max_rows)
        if not starts or starts[0].start()!=0 or len(starts)>spec.max_rows:raise ConnectorError('EVIDENCE')
        pattern=_pattern(spec.row_pattern,{'serial','name','symbol','quantity','value'},re.S)
        reject=re.compile(spec.name_reject_pattern) if spec.name_reject_pattern else None
        with localcontext() as ctx:
            ctx.prec=80
            total=_amount(one(spec.total,text),spec.value_precision)
            holdings=[]
            for i,start in enumerate(starts):
                block=body[start.start():starts[i+1].start() if i+1<len(starts) else len(body)].strip()
                match=pattern.fullmatch(block)
                if not match:raise ConnectorError('EVIDENCE')
                row=match.groupdict()
                if (any(v is None for v in row.values()) or not re.fullmatch(r'[0-9]{1,10}',row['serial'])
                        or int(row['serial'])!=i+1):raise ConnectorError('EVIDENCE')
                name=re.sub(r'\s+','' if spec.name_whitespace=='remove' else ' ',row['name']).strip()
                if not 1<=len(name)<=150 or (reject and reject.search(name)):raise ConnectorError('EVIDENCE')
                quantity=_amount(row['quantity'],spec.quantity_precision)
                value=_amount(row['value'],spec.value_precision)
                if quantity==0 and value!=0:raise ConnectorError('EVIDENCE')
                category=next((r.category for r in spec.category_rules if r.contains in name),spec.category)
                holdings.append({'symbol':row['symbol'],'name':name,'market':spec.market,'currency':spec.currency,
                    'category':category,'risk':'unclassified','quantity':format(quantity,'f'),
                    'value':format(value,'f'),'note':spec.note})
            if sum((Decimal(h['value']) for h in holdings),Decimal(0))!=total:raise ConnectorError('EVIDENCE')
            batch=Batch(scope=spec.scope,kind='quantity_value',as_of=stamp,timestamp_kind='source',valuation='source',
                holdings=holdings,totals={spec.currency:format(total,'f')},warnings=spec.warnings,evidence=[receipt])
            return identity,batch
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None
