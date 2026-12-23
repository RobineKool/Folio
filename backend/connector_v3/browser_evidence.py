"""Independent value-portfolio proof from fixed, host-owned DOM observations.

Publisher patterns/financial semantics stay in the signed method. Reconstruction
runs in the bounded verification worker; neither regex nor guest-selected proof
executes in the application server. No browser cookie or script is accepted here.
"""
import re
import threading
import time
import unicodedata
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field, model_validator

from ..models import Category, Risk
from .browser_spec import BrowserDeclaration
from .errors import ConnectorError
from .schema import Strict, Name, Result, Identity, Batch, CandidateHolding, ReportedReturns, ReportedTotals
from .text_evidence import Capture


class Cell(Strict):
    field: Name
    capture: Capture | None = None
    optional: bool = False


class Number(Cell):
    unknown: list[str] = Field(default_factory=list,max_length=10)
    scale: int | None = Field(default=None,ge=0,le=8)

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.unknown))!=len(self.unknown) or any(len(v)>50 for v in self.unknown):
            raise ValueError('Invalid unknown markers')
        return self


class Check(Strict):
    cell: Cell
    values: list[str | None] = Field(min_length=1,max_length=20)


class Returns(Strict):
    daily: Number
    cumulative: Number
    daily_label: str = Field(min_length=1,max_length=80)
    cumulative_label: str = Field(min_length=1,max_length=80)


class Group(Strict):
    when: Check | None = None
    checks: list[Check] = Field(default_factory=list,max_length=20)
    symbol: Cell
    name: Cell
    value: Number
    market: str = Field(default='',max_length=30,pattern=r'^[a-z0-9_]*$')
    category: Category = 'other'
    risk: Risk = 'unclassified'
    note: str = Field(default='',max_length=500)
    returns: Returns | None = None


class BrowserPortfolioProof(Strict):
    kind: Literal['browser_portfolio']
    scope: Name
    identity_operation: Name
    identity: Cell
    identity_kind: Literal['weak','stable'] = 'weak'
    summary_operation: Name
    total: Number
    count: Number | None = None
    summary_checks: list[Check] = Field(default_factory=list,max_length=20)
    reported_totals: Returns | None = None
    table_operation: Name
    groups: list[Group] = Field(min_length=1,max_length=10)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    allow_empty: bool = False
    empty: Check | None = None
    warnings: list[str] = Field(default_factory=list,max_length=12)
    read_order: Literal['summary_first','inventory_first'] = 'summary_first'
    settle_ms: int = Field(default=500,ge=500,le=2000)

    @model_validator(mode='after')
    def valid(self):
        if len({self.identity_operation,self.summary_operation,self.table_operation})!=3:
            raise ValueError('Independent identity, summary and inventory reads required')
        if self.allow_empty and (self.count is None or self.empty is None):
            raise ValueError('Empty inventory needs count and explicit marker')
        if self.count and self.count.scale!=0:raise ValueError('Count must be an integer')
        if any(not 1<=len(v)<=500 for v in self.warnings):raise ValueError('Invalid warning')
        return self


def _cells(value):
    if isinstance(value,Cell):yield value
    elif isinstance(value,Strict):
        for name in type(value).model_fields:yield from _cells(getattr(value,name))
    elif isinstance(value,list):
        for item in value:yield from _cells(item)


def validate(proof, manifest, method):
    spec=BrowserPortfolioProof.model_validate(proof)
    declared=BrowserDeclaration.model_validate(method.browser)
    if (method.kind!='browser' or method.scopes!=[spec.scope] or manifest.scopes[spec.scope].kind!='value'
            or 'browser.portfolio.v1' not in manifest.required_host_capabilities):
        raise ValueError('Unsupported browser proof/coverage')
    summary=[spec.total,spec.count,*spec.summary_checks,spec.reported_totals,spec.empty]
    page=None
    for name,cells in ((spec.identity_operation,[spec.identity]),(spec.summary_operation,summary),(spec.table_operation,spec.groups)):
        if name not in method.operations:raise ValueError('Undeclared observation')
        operation=manifest.operations[name]
        if operation.capability!='browser.read':raise ValueError('Not a DOM read')
        view=declared.views[operation.spec['view']]
        required={cell.field for cell in _cells(cells)}
        if required!=set(view.fields):raise ValueError('Each captured field must have an explicit proof role')
        if name!=spec.table_operation and (view.rows!=':scope' or view.max_rows!=1):
            raise ValueError('Scalar proof needs a unique container')
        if page is not None and view.page!=page:raise ValueError('Mixed browser pages')
        page=view.page
    return spec,declared


class Reader:
    def __init__(self):self.patterns={}

    def cell(self, cell, row):
        value=row[cell.field]
        if value is None:
            if cell.optional:return None
            raise ConnectorError('EVIDENCE')
        value=unicodedata.normalize('NFKC',value).strip()
        if cell.capture:
            capture=cell.capture
            pattern=self.patterns.setdefault(capture.pattern,re.compile(capture.pattern,re.S|re.M))
            if capture.group not in pattern.groupindex:raise ConnectorError('EVIDENCE')
            found=pattern.fullmatch(value)
            if not found or found[capture.group] is None:raise ConnectorError('EVIDENCE')
            value=found[capture.group].strip()
        return value

    def number(self, spec, row):
        value=self.cell(spec,row)
        if value is None or value in spec.unknown:return None
        fraction=r'\.[0-9]{1,8}' if spec.scale is None else r'\.[0-9]{'+str(spec.scale)+'}'
        suffix='(?:'+fraction+')?' if spec.scale is None else '' if spec.scale==0 else fraction
        if len(value)>72 or not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)'+suffix,value):
            raise ConnectorError('EVIDENCE')
        return Decimal(value.replace(',',''))

    def check(self, check, row):return self.cell(check.cell,row) in check.values

    def returns(self, spec, row, currency=None):
        daily=self.number(spec.daily,row);cumulative=self.number(spec.cumulative,row)
        values={'daily_label':spec.daily_label,'cumulative_label':spec.cumulative_label,
            'daily':format(daily,'f') if daily is not None else None,
            'cumulative':format(cumulative,'f') if cumulative is not None else None}
        if currency:return ReportedTotals(currency=currency,**values)
        return ReportedReturns(**values,unavailable=daily is None and cumulative is None)


def _observation(receipt, view, name):
    value=receipt['data']
    if (set(value)!={'page','view','document','items'} or value['page']!=view.page or value['view']!=name
            or not isinstance(value['document'],str) or not re.fullmatch(r'[a-f0-9]{32}',value['document'])
            or not isinstance(value['items'],list) or len(value['items'])>view.max_rows
            or receipt.get('complete') is not False or receipt.get('empty') is not False):
        raise ConnectorError('EVIDENCE')
    for row in value['items']:
        if not isinstance(row,dict) or set(row)!=set(view.fields):raise ConnectorError('EVIDENCE')
        for field,data in row.items():
            if data is None:
                if view.fields[field].required:raise ConnectorError('EVIDENCE')
            elif not isinstance(data,str) or len(data)>view.fields[field].max_chars:raise ConnectorError('EVIDENCE')
    return value


def _reconstruct(proof, manifest, method, receipts, acquired_at, *, deadline, cancel):
    """Only inside isolate's bounded worker (or a synthetic unit test)."""
    spec,declared=validate(proof,manifest,method)
    def budget():
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
    budget();reader=Reader()
    ordered=list(receipts.items())
    reads=[(ref,r) for ref,r in ordered if manifest.operations[r['operation']].capability=='browser.read']
    body = [spec.summary_operation, spec.table_operation]
    if spec.read_order == 'inventory_first':
        body.reverse()
    pattern=[spec.identity_operation,*body,spec.identity_operation]*2
    if [r['operation'] for ref,r in reads]!=pattern:raise ConnectorError('EVIDENCE')
    ticks=[r.get('monotonic_ms') for ref,r in reads]
    if any(type(v) is not int for v in ticks) or ticks!=sorted(ticks):raise ConnectorError('EVIDENCE')
    if ticks[4]-ticks[3]<spec.settle_ms:raise ConnectorError('INCOMPLETE')
    first=next(i for i,(ref,r) in enumerate(ordered) if ref==reads[0][0])
    for ref,r in ordered[first:]:
        capability=manifest.operations[r['operation']].capability
        if capability in ('browser.invoke','browser.scroll','browser.navigate') or (
                capability=='browser.wait' and r['data'].get('ready') is not True):raise ConnectorError('EVIDENCE')
    observations=[]
    for ref,r in reads:
        budget();view_name=manifest.operations[r['operation']].spec['view'];view=declared.views[view_name]
        observations.append(_observation(r,view,view_name))
    if len({data['document'] for data in observations})!=1:raise ConnectorError('IDENTITY')
    identities=[]
    for index in (0,3,4,7):
        rows=observations[index]['items']
        if len(rows)!=1:raise ConnectorError('IDENTITY')
        raw=rows[0][spec.identity.field]
        if spec.identity_kind=='stable' and (raw is None or any(c in raw for c in '*•●…×')):raise ConnectorError('IDENTITY')
        identities.append(reader.cell(spec.identity,rows[0]))
    if not identities[0] or len(set(identities))!=1:raise ConnectorError('IDENTITY')
    if any(observations[i]!=observations[i+4] for i in range(4)):raise ConnectorError('INCOMPLETE')
    summary=observations[4+pattern.index(spec.summary_operation)]['items']
    if len(summary)!=1:raise ConnectorError('EVIDENCE')
    summary=summary[0];total=reader.number(spec.total,summary)
    if total is None or total<0 or any(not reader.check(check,summary) for check in spec.summary_checks):raise ConnectorError('EVIDENCE')
    table=observations[4+pattern.index(spec.table_operation)]['items']
    if spec.count and reader.number(spec.count,summary)!=len(table):raise ConnectorError('INCOMPLETE')
    if not table and (not spec.allow_empty or total!=0 or not reader.check(spec.empty,summary)):
        raise ConnectorError('INCOMPLETE')
    holdings=[]
    with localcontext() as ctx:
        ctx.prec=80
        for row in table:
            budget();groups=[group for group in spec.groups if group.when is None or reader.check(group.when,row)]
            if len(groups)!=1:raise ConnectorError('INCOMPLETE')
            group=groups[0]
            if any(not reader.check(check,row) for check in group.checks):raise ConnectorError('EVIDENCE')
            value=reader.number(group.value,row)
            if value is None or value<0:raise ConnectorError('EVIDENCE')
            holdings.append(CandidateHolding(symbol=reader.cell(group.symbol,row),name=reader.cell(group.name,row),
                currency=spec.currency,market=group.market,category=group.category,risk=group.risk,value=format(value,'f'),
                note=group.note,reported_returns=reader.returns(group.returns,row) if group.returns else None))
        if sum((Decimal(h.value) for h in holdings),Decimal(0))!=total:raise ConnectorError('INCOMPLETE')
    refs=[ref for ref,r in reads]
    budget()
    return Result(identity=Identity(kind=spec.identity_kind,value=identities[0],evidence=refs),batches=[Batch(
        scope=spec.scope,kind='value',as_of=acquired_at,timestamp_kind='retrieved',holdings=holdings,
        totals={spec.currency:format(total,'f')},valuation='source',warnings=spec.warnings,evidence=refs,
        empty_evidence=refs[6] if not holdings else None,
        reported_totals=reader.returns(spec.reported_totals,summary,spec.currency) if spec.reported_totals else None)])


def reconstruct(*args,**kwargs):
    try:return _reconstruct(*args,**kwargs)
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None


def verify(proof, manifest, output, *, cancel=None):
    from .isolate import execute
    from .evidence import same_batch
    try:
        candidate=Result.model_validate(output.result)
        if candidate.history:raise ConnectorError('EVIDENCE')
        result=execute('browser_evidence',{'proof':proof,'manifest':manifest.model_dump(mode='json'),
            'method':output.method,'receipts':output.receipts,'acquired_at':output.acquired_at},
            deadline=min(output.deadline or float('inf'),time.monotonic()+30),cancel=cancel or threading.Event())
        expected=Result.model_validate(result)
        if (candidate.identity!=expected.identity or len(candidate.batches)!=1
                or not same_batch(candidate.batches[0],expected.batches[0])):raise ConnectorError('EVIDENCE')
        return expected
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None
