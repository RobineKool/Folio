"""Publisher-declared fill reconstruction from a confirmed local baseline.

The baseline is a user assertion. Complete, repeated HTTP history is the only
external fill evidence. This module has no platform or publisher branches.
"""
from datetime import datetime,timezone
from decimal import Decimal,localcontext

from pydantic import Field,model_validator,model_serializer

from ..adapters.package import canonical,digest
from .schema import Strict,Name,CandidateHolding,money_string
from .errors import ConnectorError
from .baselines import BaselineObservation,check_data
from .position_quotes import PositionQuote

CAPABILITY='http.position_reconstruction.v1'
MAX_MILLISECONDS=9007199254740991
EPOCH=datetime(1970,1,1,tzinfo=timezone.utc)


class TimeWindows(Strict):
    start_argument: Name
    end_argument: Name
    seconds: int = Field(default=604800,strict=True,ge=1,le=604800)

    @model_validator(mode='after')
    def distinct(self):
        if self.start_argument==self.end_argument:raise ValueError('Distinct window arguments required')
        return self


class PositionReconstruction(Strict):
    operation: Name
    baseline_operation: Name
    id: Name
    symbol: Name
    side: Name
    quantity: Name
    executed_at: Name
    updated_at: Name
    buy: str = Field(min_length=1,max_length=30)
    sell: str = Field(min_length=1,max_length=30)
    currency: str = Field(pattern=r'^[A-Z]{3,8}$')
    quote: PositionQuote | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.quote is None:value.pop('quote',None)
        return value

    @model_validator(mode='after')
    def distinct(self):
        names=[self.id,self.symbol,self.side,self.quantity,self.executed_at,self.updated_at]
        if len(set(names))!=len(names) or self.buy==self.sell:raise ValueError('Distinct fill semantics required')
        return self


def milliseconds(value):
    if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
    if not isinstance(value,datetime) or value.tzinfo is None:raise ConnectorError('EVIDENCE')
    delta=value.astimezone(timezone.utc)-EPOCH
    result=(delta.days*86400+delta.seconds)*1000+delta.microseconds//1000
    if not 0<=result<=MAX_MILLISECONDS:raise ConnectorError('EVIDENCE')
    return result


def timestamp(value):
    if type(value) is str:
        if not value.isascii() or not value.isdigit() or len(value)>16 or str(int(value))!=value:
            raise ConnectorError('EVIDENCE')
        value=int(value)
    if type(value) is not int or not 0<=value<=MAX_MILLISECONDS:raise ConnectorError('EVIDENCE')
    return value


def windows(start,end,seconds):
    if start>end:raise ConnectorError('BASELINE')
    result=[]
    while True:
        stop=min(start+seconds*1000,end)
        result.append((start,stop))
        if len(result)>54:raise ConnectorError('LIMIT')
        if stop==end:return result
        start=stop  # Inclusive boundary; execution IDs are deduplicated later.


def validate(rule,scope,manifest,method,proof):
    position=rule.positions
    if not position:return
    declaration=method.baseline
    if (CAPABILITY not in manifest.required_host_capabilities or not declaration or declaration.scope!=scope or
            declaration.market!=rule.market or declaration.currency!=position.currency or rule.category not in declaration.categories or
            position.operation not in rule.evidence or position.baseline_operation not in method.operations):
        raise ValueError('Position reconstruction requires its declared baseline and history')
    baseline=manifest.operations[position.baseline_operation]
    if baseline.capability!='portfolio.baseline.read' or baseline.spec!={'scope':scope}:
        raise ValueError('Invalid position baseline operation')
    from .http import HttpSpec
    operation=manifest.operations[position.operation];history=proof.operations[position.operation]
    from .position_quotes import validate as validate_quote
    validate_quote(position.quote,manifest,method,operation,scope)
    spec=HttpSpec.model_validate(operation.spec)
    if not history.windows or not history.numbered_pages or spec.auth.kind=='none' or history.accruals or history.variable_fields:
        raise ValueError('Position history requires authenticated bounded windows and full pages')
    if declaration.max_age_days*86400>history.windows.seconds*54:raise ValueError('History window coverage exceeds limit')
    required=[position.id,position.symbol,position.side,position.quantity,position.executed_at,position.updated_at]
    fields=spec.rows[history.rows].fields
    if (history.unique!=[position.id,position.updated_at] or
            any(f not in fields or fields[f].optional or fields[f].kind!='scalar' for f in required) or
            len({fields[f].path for f in required})!=len(required)):
        raise ValueError('Position history requires separate mandatory fill fields')
    if any(name!=scope and any(s.operation==position.operation for s in other.inventory_sources())
            for name,other in proof.scopes.items()):raise ValueError('History cannot replace a wallet inventory')


def baseline(proof,manifest,method,selected,output):
    active=[(s,proof.scopes[s]) for s in selected if proof.scopes[s].positions]
    receipts=[(ref,r) for ref,r in output.receipts.items() if manifest.operations[r['operation']].capability=='portfolio.baseline.read']
    if not active:
        if receipts:raise ConnectorError('EVIDENCE')
        return None
    if len(active)!=1 or len(receipts)!=1:raise ConnectorError('EVIDENCE')
    scope,rule=active[0];ref,receipt=receipts[0]
    if (receipt['operation']!=rule.positions.baseline_operation or receipt.get('arguments') or
            receipt['complete'] is not False or receipt['empty'] is not False or next(iter(output.receipts))!=ref):
        raise ConnectorError('EVIDENCE')
    observation=BaselineObservation.model_validate(receipt['data'])
    at=datetime.fromisoformat(output.acquired_at.replace('Z','+00:00'))
    check_data(observation.baseline,method.baseline.model_dump(mode='json'),at=at)
    return {'scope':scope,'ref':ref,'value':observation,'start':milliseconds(observation.baseline.as_of),
        'end':milliseconds(at)}


def holding_rows(position,rule,basis,rows,*,budget=lambda:None):
    """Validate every revision, then apply the latest execution once in order."""
    latest={};versions={}
    for row in rows:
        budget()
        ident=row[position.id];symbol=row[position.symbol]
        if (type(ident) not in (str,int) or not str(ident) or len(str(ident))>200 or
                type(symbol) is not str or not symbol or len(symbol)>80 or row[position.side] not in (position.buy,position.sell)):
            raise ConnectorError('EVIDENCE')
        money_string(row[position.quantity]);quantity=Decimal(row[position.quantity])
        if quantity<=0:raise ConnectorError('EVIDENCE')
        executed=timestamp(row[position.executed_at]);updated=timestamp(row[position.updated_at])
        if updated<executed or not basis['start']<=executed<=basis['end']:raise ConnectorError('EVIDENCE')
        key=str(ident)
        version=(key,updated);payload=canonical(row)
        if version in versions and versions[version]!=payload:raise ConnectorError('INCOMPLETE')
        versions[version]=payload
        if key in latest:
            previous=latest[key]
            revision=timestamp(previous[position.updated_at])
            if updated<=revision:continue
        latest[key]=row
    positions={h.symbol:h.model_dump(mode='json') for h in basis['value'].baseline.holdings}
    with localcontext() as context:
        context.prec=160
        for ident,row in sorted(latest.items(),key=lambda item:(timestamp(item[1][position.executed_at]),item[0])):
            budget()
            if timestamp(row[position.executed_at])<=basis['start']:continue
            symbol=row[position.symbol]
            holding=positions.setdefault(symbol,{'market':rule.market,'symbol':symbol,'name':symbol,
                'category':rule.category,'currency':position.currency,'quantity':'0','cost':None})
            quantity=Decimal(holding['quantity'])+Decimal(row[position.quantity])*(1 if row[position.side]==position.buy else -1)
            if quantity<0:raise ConnectorError('BASELINE')
            text=format(quantity,'f');holding['quantity']=text.rstrip('0').rstrip('.') if '.' in text else text
            holding['cost']=None  # Incomplete fee/corporate-action data cannot establish cost.
    positive=[value for _,value in sorted(positions.items()) if Decimal(value['quantity'])>0]
    # Quantity batches cannot carry guest-supplied cost. The host alone applies
    # unchanged, user-confirmed remaining cost after independent verification.
    costs={value['market']+':'+value['symbol']:value['cost'] for value in positive if value['cost'] is not None}
    holdings=[CandidateHolding.model_validate({**value,'cost':None}) for value in positive]
    if len(holdings)>1000:raise ConnectorError('LIMIT')
    audit={'version':1,'baseline_revision':basis['value'].revision,'baseline_as_of':basis['value'].baseline.as_of.isoformat(),
        'through':basis['end'],'fills':len(latest),'history_hash':digest(canonical(sorted(latest.items()))),'remaining_costs':costs}
    return holdings,audit
