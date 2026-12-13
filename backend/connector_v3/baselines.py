"""Confirmed local position baselines, scoped to a connection and authority.

User assertions are not remote evidence. Guests can read only the baseline
declared for their own selected scope; they cannot create or confirm one.
"""
from datetime import datetime,timezone,timedelta
from typing import Literal
from decimal import Decimal
import csv
import io
import secrets
import time

from pydantic import Field,field_validator,model_validator

from ..adapters.package import canonical,digest
from ..models import Category,now
from .broker import Observation
from .errors import ConnectorError
from .schema import Strict,Name,Digest,PackageId,CandidateHolding,money_string,json_size

CURRENT='connector_baseline'
HISTORY='connector_baseline_history'
CAPABILITIES=frozenset({'portfolio.baseline.v1','portfolio.baseline.read'})


class BaselineHolding(Strict):
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    symbol: str = Field(min_length=1,max_length=80)
    name: str = Field(min_length=1,max_length=150)
    category: Category
    currency: str = Field(pattern=r'^[A-Z]{3,8}$')
    quantity: str = Field(min_length=1,max_length=72)
    cost: str | None = Field(default=None,max_length=72)

    @field_validator('quantity','cost')
    @classmethod
    def money(cls,value):
        if value is None:return value
        money_string(value)
        if Decimal(value)<0:raise ValueError('Negative baseline amount')
        text=format(Decimal(value),'f')
        return text.rstrip('0').rstrip('.') if '.' in text else text

    @model_validator(mode='after')
    def valid(self):
        CandidateHolding.model_validate(self.model_dump())
        if Decimal(self.quantity)==0 and self.cost is not None and Decimal(self.cost)>0:
            raise ValueError('An empty position cannot have positive remaining cost')
        return self


class BaselineData(Strict):
    as_of: datetime
    holdings: list[BaselineHolding] = Field(max_length=1000)
    complete: Literal[True]

    @field_validator('complete',mode='before')
    @classmethod
    def consent(cls,value):
        if type(value) is not bool or not value:raise ValueError('Explicit complete baseline confirmation required')
        return value

    @field_validator('as_of',mode='before')
    @classmethod
    def timestamp_wire(cls,value):
        if not isinstance(value,(str,datetime)) or isinstance(value,str) and ('T' not in value or len(value)>80):
            raise ValueError('Baseline time must be an explicit ISO timestamp')
        return value

    @field_validator('as_of')
    @classmethod
    def aware(cls,value):
        if value.tzinfo is None:raise ValueError('Baseline needs a timezone')
        return value.astimezone(timezone.utc)

    @model_validator(mode='after')
    def unique(self):
        if len({(h.market,h.symbol) for h in self.holdings})!=len(self.holdings):raise ValueError('Duplicate baseline holding')
        return self


class BaselineBody(BaselineData):
    connection_revision: str = Field(min_length=1,max_length=100)
    expected_revision: str | None = Field(default=None,min_length=1,max_length=100)


class BaselineClear(Strict):
    connection_revision: str = Field(min_length=1,max_length=100)
    expected_revision: str = Field(min_length=1,max_length=100)


class BaselineObservation(Strict):
    baseline: BaselineData
    revision: str = Field(pattern=r'^[0-9a-f]{32}$')


class BaselineRecord(Strict):
    connection_id: str = Field(min_length=1,max_length=100)
    adapter_id: PackageId
    account_id: str = Field(min_length=1,max_length=100)
    publisher: Digest
    method: Name
    namespace: Name
    scope: Name
    revision: str = Field(pattern=r'^[0-9a-f]{32}$')
    binding: Digest | None = None
    identity: Digest | None = None
    confirmed_at: datetime
    bound_at: datetime | None = None
    retired_at: datetime | None = None
    retired_reason: str | None = Field(default=None,pattern=r'^(replaced|cleared|disconnected)$')
    data: BaselineData


class BaselineSpec(Strict):
    scope: Name


def definition(manifest,connection):
    method=manifest.methods.get(connection['method'])
    value=method.baseline if method else None
    if not value or value.scope not in connection['scopes']:raise ConnectorError('AUTHORIZATION')
    return value


def session(vault,package,manifest,connection,account,*,require_credentials=True):
    value=definition(manifest,connection)
    from .credentials import generation,uses
    from .package import permission_digest
    epoch=None
    if uses(manifest,connection['method']):
        try:epoch=generation(vault,package,manifest,connection)
        except ConnectorError:
            if require_credentials:raise
    return {'connection':connection,'package_digest':package.digest,'publisher':package.publisher,
        'permissions':permission_digest(manifest),
        'namespace':manifest.methods[connection['method']].identity_namespace,
        'definition':value.model_dump(mode='json'),'credential_epoch':epoch,'account':account}


def authority(session):
    c=session['connection']
    return digest(canonical([c['adapter_id'],session['publisher'],session['permissions'],c['account_id'],c['id'],
        c['method'],session['namespace'],session['definition'],c['config'],session['credential_epoch']]))


def owner(record,session):
    c=session['connection']
    return (record.connection_id==c['id'] and record.adapter_id==c['adapter_id'] and record.publisher==session['publisher']
        and record.account_id==c['account_id'] and record.method==c['method'] and record.namespace==session['namespace']
        and record.scope==session['definition']['scope'])


def check_data(data,declaration,*,at=None):
    at=at or datetime.now(timezone.utc)
    if data.as_of>at or at-data.as_of>timedelta(days=declaration['max_age_days']):raise ConnectorError('BASELINE')
    if len(data.holdings)>declaration['max_holdings']:raise ConnectorError('LIMIT')
    if any(h.market!=declaration['market'] or h.currency!=declaration['currency'] or h.category not in declaration['categories'] for h in data.holdings):
        raise ConnectorError('BASELINE')


def parse_csv(content,declaration):
    """Draft only; parsing cannot confirm or persist a baseline."""
    if len(content)>2*1024*1024:raise ConnectorError('LIMIT')
    try:
        reader=csv.DictReader(io.StringIO(content.decode('utf-8-sig')),strict=True)
        columns=reader.fieldnames or []
        used={'market','symbol','name','category','currency','quantity','cost'}
        ignored={'risk','price','value','note'}
        if (not {'symbol','quantity'}<=set(columns) or len(set(columns))!=len(columns) or
                set(columns)-used-ignored):raise ValueError('Invalid CSV columns')
        holdings=[];ignored_values=False
        for row in reader:
            if None in row or any(value is None for value in row.values()):raise ValueError('Incomplete CSV row')
            clean={k:v.strip() for k,v in row.items()}
            ignored_values=ignored_values or any(clean.get(k) for k in ignored)
            item=BaselineHolding(market=clean.get('market') or declaration['market'],symbol=clean['symbol'],
                name=clean.get('name') or clean['symbol'],category=clean.get('category') or declaration['categories'][0],
                currency=clean.get('currency') or declaration['currency'],quantity=clean['quantity'],cost=clean.get('cost') or None)
            if item.market!=declaration['market'] or item.currency!=declaration['currency'] or item.category not in declaration['categories']:
                raise ValueError('Baseline holding outside declared scope')
            holdings.append(item)
            if len(holdings)>declaration['max_holdings']:raise ConnectorError('LIMIT')
        if len({(h.market,h.symbol) for h in holdings})!=len(holdings):raise ValueError('Duplicate holding')
        return {'holdings':[h.model_dump(mode='json') for h in holdings],'ignored_valuation_columns':bool(ignored_values)}
    except ConnectorError:raise
    except Exception:raise ConnectorError('INPUT') from None


def current(vault,session):
    try:record=BaselineRecord.model_validate(vault.get(CURRENT,session['connection']['id']))
    except Exception:raise ConnectorError('BASELINE') from None
    if not owner(record,session) or record.binding!=authority(session):raise ConnectorError('BASELINE')
    check_data(record.data,session['definition'])
    bound=identity(session['account'],session['namespace'])
    if record.identity and record.identity!=bound:raise ConnectorError('IDENTITY')
    return record


def identity(account,namespace):
    return account.get('connector_identities',{}).get(namespace) or (account.get('connector_identity') if namespace=='account' else None)


def history_prefix(connection):return digest(canonical([connection]))+':'


def history_key(connection,revision):return history_prefix(connection)+revision


def view(vault,session):
    """Only same-owner data is editable; no guest access to stale authority."""
    raw=vault.get(CURRENT,session['connection']['id'])
    record=None
    if raw:
        try:
            candidate=BaselineRecord.model_validate(raw)
            if owner(candidate,session):record=candidate
        except Exception:pass
    valid=False
    try:current(vault,session);valid=True
    except ConnectorError:pass
    return {'definition':session['definition'],'revision':raw.get('revision') if raw else None,
        'data':record.data.model_dump(mode='json') if record else None,'valid':valid,
        'identity_bound':bool(record and record.identity),'confirmed_at':record.confirmed_at.isoformat() if record else None}


def store(vault,session,body):
    c=session['connection'];old=vault.get(CURRENT,c['id'])
    if (old.get('revision') if old else None)!=body.expected_revision:raise ConnectorError('CONFLICT')
    data=BaselineData.model_validate(body.model_dump(include={'as_of','holdings','complete'}))
    check_data(data,session['definition'])
    prefix=history_prefix(c['id'])
    count=vault.db.execute('SELECT COUNT(*) FROM records WHERE kind=? AND substr(id,1,?)=?',(HISTORY,len(prefix),prefix)).fetchone()[0]
    if count>=1000:raise ConnectorError('LIMIT')
    record=BaselineRecord(connection_id=c['id'],adapter_id=c['adapter_id'],account_id=c['account_id'],publisher=session['publisher'],
        method=c['method'],namespace=session['namespace'],scope=session['definition']['scope'],revision=secrets.token_hex(16),
        binding=authority(session),identity=identity(session['account'],session['namespace']),
        confirmed_at=now(),data=data)
    value=record.model_dump(mode='json')
    if old:retire(vault,old,'replaced')
    vault.put(HISTORY,history_key(c['id'],record.revision),value);vault.put(CURRENT,c['id'],value)
    return record


def bind(vault,session,revision,fingerprint):
    record=current(vault,session)
    if record.revision!=revision:raise ConnectorError('CONFLICT')
    if record.identity and record.identity!=fingerprint:raise ConnectorError('IDENTITY')
    if record.identity is None:
        record.identity=fingerprint;record.bound_at=datetime.now(timezone.utc)
        vault.put(CURRENT,record.connection_id,record.model_dump(mode='json'))
        vault.put(HISTORY,history_key(record.connection_id,record.revision),record.model_dump(mode='json'))


def retire(vault,value,reason):
    record=BaselineRecord.model_validate(value)
    record.retired_at=datetime.now(timezone.utc);record.retired_reason=reason
    vault.put(HISTORY,history_key(record.connection_id,record.revision),record.model_dump(mode='json'))


def clear(vault,connection):
    vault.delete(CURRENT,connection)
    prefix=history_prefix(connection)
    for key, in vault.db.execute('SELECT id FROM records WHERE kind=? AND substr(id,1,?)=?',(HISTORY,len(prefix),prefix)).fetchall():
        vault.delete(HISTORY,key)


def detach(vault,connection):
    value=vault.get(CURRENT,connection)
    if value:retire(vault,value,'disconnected');vault.delete(CURRENT,connection)


def portable(kind,ident,value):
    record=BaselineRecord.model_validate(value)
    if ident!=(record.connection_id if kind==CURRENT else history_key(record.connection_id,record.revision)):raise ValueError('Invalid baseline key')
    record.binding=None
    return record.model_dump(mode='json')


class BaselineBroker:
    capabilities=CAPABILITIES
    simulation=False

    def __init__(self,vault,session=None):self.vault=vault;self.session=session;self.closed=False

    def validate(self,operation):
        try:
            BaselineSpec.model_validate(operation.spec)
            if operation.capability!='portfolio.baseline.read' or operation.parameters:raise ValueError('Invalid baseline read')
        except Exception:raise ConnectorError('OPERATION') from None

    def execute(self,operation,arguments,*,deadline,cancel):
        self.validate(operation)
        if self.closed or not self.session or arguments:raise ConnectorError('AUTHORIZATION')
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        context=self.session;c=context['connection']
        if operation.spec['scope']!=context['definition']['scope']:raise ConnectorError('AUTHORIZATION')
        with self.vault.transaction():
            active=self.vault.get('connector_connection',c['id']);package=self.vault.get('connector_package',c['adapter_id'],{})
            if not active or active['revision']!=c['revision'] or not package.get('enabled') or package.get('active')!=context['package_digest']:
                raise ConnectorError('CONFLICT')
            record=current(self.vault,context)
            data=BaselineObservation(baseline=record.data,revision=record.revision).model_dump(mode='json')
            json_size(data,2*1024*1024)
            return Observation(data,complete=False,empty=False)

    def close(self):self.session=None;self.closed=True
