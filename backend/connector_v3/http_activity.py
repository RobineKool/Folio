"""Signed interpretations of complete, repeated host-owned HTTP activity rows.

This proves the declared sources, not that a publisher declared every possible
economic event. It never confirms a baseline or grants automatic cost updates.
"""
from collections import Counter
from datetime import datetime,timezone
import re
from typing import Literal

from pydantic import Field,model_validator,model_serializer

from ..adapters.package import canonical,digest
from ..pooled_costs import Flow,Fee,Window,dedupe
from .schema import Strict,Name
from .errors import ConnectorError
from .position_reconstruction import timestamp,milliseconds

CAPABILITY='http.activity.v1'
TRANSFORMS='http.activity_transforms.v1'
POOLED_COSTS='portfolio.pooled_costs.v1'
TEMPORAL='http.pooled_temporal.v1'
OBSERVATION_TIME='workflow.observation_time.v1'
DAY=86400000
Kind=Literal['buy','sell','reward','deposit','withdraw','unsupported','transfer']


class ActivityWindows(Strict):
    start_argument: Name
    end_argument: Name
    seconds: int = Field(strict=True,ge=1,le=2678400)

    @model_validator(mode='after')
    def distinct(self):
        if self.start_argument==self.end_argument:raise ValueError('Distinct activity window arguments required')
        return self


class Direction(Strict):
    value: str | int | bool
    kind: Kind


class FeeSource(Strict):
    asset: Name
    quantity: Name

    @model_validator(mode='after')
    def distinct(self):
        if self.asset==self.quantity:raise ValueError('Distinct fee asset and quantity required')
        return self


class ActivityStatus(Strict):
    field: Name
    include: list[str | int | bool] = Field(min_length=1,max_length=20)
    exclude: list[str | int | bool] = Field(default_factory=list,max_length=20)

    @model_validator(mode='after')
    def distinct(self):
        values=[canonical([type(value).__name__,value]) for value in [*self.include,*self.exclude]]
        if len(values)!=len(set(values)):raise ValueError('Conflicting activity status')
        return self


class ExchangeLegs(Strict):
    from_asset: Name
    from_quantity: Name
    to_asset: Name
    to_quantity: Name

    @model_validator(mode='after')
    def distinct(self):
        if len(set(self.model_dump().values()))!=4:raise ValueError('Distinct exchange legs required')
        return self


class ActivitySource(Strict):
    # Operation-independent namespaces keep event identity stable across page
    # and lookback boundaries. A rule update remains bound to its package.
    operation: Name
    namespace: Name
    id: list[Name] = Field(default_factory=list,max_length=10)
    occurrences: bool = Field(default=False,strict=True)
    asset: Name | None = None
    asset_suffix: str = Field(default='',max_length=30,pattern=r'^[A-Z0-9]*$')
    time: Name
    time_format: Literal['milliseconds','utc_seconds'] = 'milliseconds'
    quantity: Name | None = None
    amount: Name | None = None
    kind: Kind | None = None
    side: Name | None = None
    directions: list[Direction] = Field(default_factory=list,max_length=20)
    fees: list[FeeSource] | None = Field(default=None,max_length=20)
    reward_group: Name | None = None
    within_pool: bool | None = Field(default=None,strict=True)
    status: ActivityStatus | None = None
    exchange: ExchangeLegs | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.time_format=='milliseconds':value.pop('time_format',None)
        if self.status is None:value.pop('status',None)
        if self.exchange is None:value.pop('exchange',None)
        return value

    @model_validator(mode='after')
    def roles(self):
        if bool(self.id)==self.occurrences or len(set(self.id))!=len(self.id):
            raise ValueError('Explicit event identity and direction required')
        if self.exchange:
            if any((self.asset,self.quantity,self.asset_suffix,self.amount,self.kind,self.side,self.directions,self.reward_group,self.within_pool is not None)):
                raise ValueError('Exchange legs replace single-asset activity semantics')
        elif (self.asset is None or self.quantity is None or (self.kind is None)==(self.side is None) or
                bool(self.side)!=bool(self.directions)):raise ValueError('Explicit asset and direction required')
        values=[canonical([type(d.value).__name__,d.value]) for d in self.directions]
        if len(values)!=len(set(values)):raise ValueError('Duplicate activity direction')
        kinds={self.kind} if self.kind else {d.kind for d in self.directions}
        if self.reward_group is not None and kinds!={'reward'}:raise ValueError('Reward group requires reward source')
        if self.within_pool is not None and kinds!={'transfer'}:raise ValueError('Pool role requires transfer source')
        if self.fees is not None and len({(f.asset,f.quantity) for f in self.fees})!=len(self.fees):
            raise ValueError('Duplicate fee source')
        return self


class RewardCounter(Strict):
    operation: Name
    asset: Name
    id: Name
    quantity: Name


class CostPool(Strict):
    label: str = Field(min_length=1,max_length=100)
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    reward_group: Name
    counters: list[RewardCounter] = Field(default_factory=list,max_length=10)
    temporal: Literal[True] | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.temporal is None:value.pop('temporal',None)
        return value


class HttpActivity(Strict):
    scopes: list[Name] = Field(min_length=1,max_length=10)
    quote_asset: str = Field(min_length=1,max_length=80)
    settlement_market: Literal['crypto'] | None = None
    lookback_days: int = Field(strict=True,ge=1,le=89)
    sources: list[ActivitySource] = Field(min_length=1,max_length=20)
    costs: CostPool | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.costs is None:value.pop('costs',None)
        return value

    @model_validator(mode='after')
    def distinct(self):
        if (len(set(self.scopes))!=len(self.scopes) or
                len({s.operation for s in self.sources})!=len(self.sources) or
                len({s.namespace for s in self.sources})!=len(self.sources)):
            raise ValueError('Distinct activity scopes, sources and namespaces required')
        return self


def validate(activity,proof,manifest,method):
    if activity is None:
        if any(rule.activity_windows for rule in proof.operations.values()):raise ValueError('Unbound activity windows')
        return
    from .http import HttpSpec
    from .http_evidence import quantity_wire
    if CAPABILITY not in manifest.required_host_capabilities or set(activity.scopes)-set(method.scopes):
        raise ValueError('Missing activity capability or scopes')
    names={s.operation for s in activity.sources}
    if any(not names<=set(proof.scopes[scope].evidence) for scope in activity.scopes):
        raise ValueError('Every pooled scope must depend on all activity sources')
    wires=set()
    inventory_wires={quantity_wire(HttpSpec.model_validate(manifest.operations[source.operation].spec))
        for scope in proof.scopes.values() for source in scope.inventory_sources()}
    identity=HttpSpec.model_validate(manifest.operations[proof.identity_operation].spec)
    for source in activity.sources:
        if source.operation not in proof.operations:raise ValueError('Missing activity operation')
        operation=manifest.operations[source.operation];rule=proof.operations[source.operation]
        spec=HttpSpec.model_validate(operation.spec)
        if (spec.origin!=identity.origin or
                (spec.auth.kind,spec.auth.key,spec.auth.secret)!=(identity.auth.kind,identity.auth.key,identity.auth.secret)):
            raise ValueError('Activity must use its framed account credential and origin')
        if (not rule.rows or rule.windows or rule.variable_fields or rule.accruals or spec.auth.kind=='none' or
                any(s.operation==source.operation for scope in proof.scopes.values() for s in scope.inventory_sources()) or
                any(scope.positions and scope.positions.operation==source.operation for scope in proof.scopes.values())):
            raise ValueError('Activity requires its own authenticated fixed rows')
        wire=quantity_wire(spec)
        if wire in wires or wire in inventory_wires:raise ValueError('Aliased activity source request')
        wires.add(wire)
        if rule.unique!=source.id:raise ValueError('Activity identity must match page identity')
        fields=spec.rows[rule.rows].fields
        if (source.exchange or source.status or source.time_format!='milliseconds') and TRANSFORMS not in manifest.required_host_capabilities:
            raise ValueError('Missing activity transform capability')
        roles=([*source.exchange.model_dump().values()] if source.exchange else
            [source.asset,source.quantity,*([source.side] if source.side else [])])
        required=[*source.id,source.time,*roles,*([source.status.field] if source.status else [])]
        optional=[*([source.amount] if source.amount else []),*(key for f in source.fees or [] for key in (f.asset,f.quantity))]
        if (any(key not in fields or fields[key].kind!='scalar' or fields[key].optional for key in required) or
                any(key not in fields or fields[key].kind!='scalar' for key in optional)):
            raise ValueError('Missing source event fields')
        # Reusing one source path as a quantity, direction, time or fee is not
        # independent evidence of those roles. ID fields may include time/asset.
        roles=[source.time,*roles,*([source.status.field] if source.status else []),*([source.amount] if source.amount else [])]
        paths=[fields[key].path for key in roles]
        fee_quantities=[fields[fee.quantity].path for fee in source.fees or []]
        assets=[fields[key].path for key in ([source.exchange.from_asset,source.exchange.to_asset] if source.exchange else [source.asset])]
        fee_assets=[fields[fee.asset].path for fee in source.fees or []]
        if (len(set(paths))!=len(paths) or len(set(fee_quantities))!=len(fee_quantities) or set(fee_quantities)&set(paths) or
                len(set(fee_assets))!=len(fee_assets) or set(fee_assets)&(set(paths)-set(assets) | set(fee_quantities))):
            raise ValueError('Aliased activity semantics')
        if rule.activity_windows and any(condition.when_operation==source.operation
                for operation in proof.operations.values() for condition in [*operation.checks,*operation.row_checks]):
            raise ValueError('Window metadata cannot control another assertion')
    if any(rule.activity_windows and name not in names for name,rule in proof.operations.items()):
        raise ValueError('Unbound activity window source')
    if activity.costs:
        if (POOLED_COSTS not in manifest.required_host_capabilities or
                not re.fullmatch(r'[A-Z]{3,8}',activity.quote_asset)):
            raise ValueError('Missing pooled cost capability or settlement currency')
        if activity.costs.temporal and {TEMPORAL,OBSERVATION_TIME}-set(manifest.required_host_capabilities):
            raise ValueError('Missing temporal activity capability')
        if any(not proof.scopes[scope].inventory_sources() for scope in activity.scopes):
            raise ValueError('Pooled costs require complete inventory scopes')
        counters=activity.costs.counters
        if len({counter.operation for counter in counters})!=len(counters):raise ValueError('Duplicate reward counter source')
        for counter in counters:
            if counter.operation not in proof.operations:raise ValueError('Missing reward counter operation')
            rule=proof.operations[counter.operation];spec=HttpSpec.model_validate(manifest.operations[counter.operation].spec)
            inventories=[source for scope in activity.scopes for source in proof.scopes[scope].inventory_sources()
                if source.operation==counter.operation]
            if (not inventories or rule.unique!=[counter.id] or any(source.symbol!=counter.asset for source in inventories) or
                    any(counter.operation not in proof.scopes[scope].evidence for scope in activity.scopes)):
                raise ValueError('Counter requires its complete balance source in every pool scope')
            fields=spec.rows[rule.rows].fields;keys=[counter.asset,counter.id,counter.quantity]
            if (len(set(keys))!=3 or any(key not in fields or fields[key].optional or fields[key].kind!='scalar' for key in keys) or
                    len({fields[key].path for key in keys})!=3 or
                    not any(pair.counter==counter.quantity for pair in rule.accruals)):
                raise ValueError('Counter must be independently checked against the accrued balance')


def intervals(activity,rule,end,*,start=None):
    start=max(0,end-activity.lookback_days*DAY) if start is None else start
    if type(start) is not int or start>end:raise ConnectorError('EVIDENCE')
    if not rule:return [None]
    result=[]
    while True:
        stop=min(start+rule.seconds*1000-1,end)
        result.append((start,stop))
        if len(result)>90:raise ConnectorError('LIMIT')
        if stop==end:return result
        start=stop+1  # Disjoint inclusive windows preserve legitimate multiplicity.


def source_time(source,value):
    if source.time_format=='milliseconds':return timestamp(value)
    if type(value) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}',value):
        raise ConnectorError('EVIDENCE')
    try:return milliseconds(datetime.strptime(value,'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc))
    except (ValueError,OverflowError):raise ConnectorError('EVIDENCE') from None


def events(source,rows,window,*,quote_asset=None,budget=lambda:None):
    """Missing optional fees remain unknown; no implicit zero or fiat conversion."""
    window=Window.model_validate(window);counts=Counter();result=[];seen={}
    for row in rows:
        budget()
        at=source_time(source,row[source.time])
        if at>window.end:raise ConnectorError('EVIDENCE')
        if source.status:
            actual=row[source.status.field]
            included=any(type(actual) is type(value) and actual==value for value in source.status.include)
            excluded=any(type(actual) is type(value) and actual==value for value in source.status.exclude)
            if not included and not excluded:raise ConnectorError('EVIDENCE')
            if excluded:continue
        kind=source.kind
        if kind is None and source.exchange is None:
            actual=row[source.side]
            choices=[d.kind for d in source.directions if type(actual) is type(d.value) and actual==d.value]
            if len(choices)!=1:raise ConnectorError('EVIDENCE')
            kind=choices[0]
        asset=row[source.asset] if source.asset else None
        if source.asset and (type(asset) is not str or not 1<=len(asset)<=80):raise ConnectorError('EVIDENCE')
        if source.asset_suffix:
            if not asset.endswith(source.asset_suffix) or len(asset)==len(source.asset_suffix):raise ConnectorError('EVIDENCE')
            asset=asset[:-len(source.asset_suffix)]
        fee_rows=None
        if source.fees is not None:
            if all(row.get(f.asset) is not None and row.get(f.quantity) is not None for f in source.fees):
                fee_rows=[Fee(asset=row[f.asset],quantity=row[f.quantity]) for f in source.fees]
        if source.occurrences:
            encoded=canonical(row);counts[encoded]+=1
            key=digest(canonical([row,counts[encoded]]))
        else:
            keys=[row[key] for key in source.id]
            if any(type(key) not in (str,int) or key=='' or type(key) is str and len(key)>200 for key in keys):
                raise ConnectorError('EVIDENCE')
            key=digest(canonical(keys))
        # Validate old rows too; time filtering must not hide conflicting IDs,
        # unknown directions or malformed fees in a fully scanned source.
        common={'id':source.namespace+':'+key,'time':at,'fees':fee_rows}
        if source.exchange:
            from ..pooled_costs import money
            from decimal import Decimal
            exchange=source.exchange;left=row[exchange.from_asset];right=row[exchange.to_asset]
            paid=money(row[exchange.from_quantity]);received=money(row[exchange.to_quantity])
            if (not quote_asset or any(type(asset) is not str or not 1<=len(asset)<=80 for asset in (left,right)) or
                    left==right or Decimal(paid)<=0 or Decimal(received)<=0):raise ConnectorError('EVIDENCE')
            if left==quote_asset:flows=[Flow(**common,asset=right,kind='buy',quantity=received,amount=paid)]
            elif right==quote_asset:flows=[Flow(**common,asset=left,kind='sell',quantity=paid,amount=received)]
            else:
                flows=[Flow(**{**common,'id':common['id']+':from'},asset=left,kind='unsupported',quantity=paid),
                    Flow(**{**common,'id':common['id']+':to','fees':[] if fee_rows is not None else None},
                        asset=right,kind='unsupported',quantity=received)]
        else:
            flows=[Flow(**common,asset=asset,kind=kind,quantity=row[source.quantity],
                amount=row.get(source.amount) if source.amount else None,reward_group=source.reward_group,within_pool=source.within_pool)]
        for flow in flows:
            if flow.id in seen and seen[flow.id]!=flow:raise ConnectorError('EVIDENCE')
            seen[flow.id]=flow
            if at>=window.start:result.append(flow)
    return dedupe(result)


def describe(activity,observed,acquired_at,receipts,*,budget=lambda:None,cutoff=None,temporal=None):
    end=milliseconds(acquired_at) if cutoff is None else cutoff;window=Window(start=max(0,end-activity.lookback_days*DAY),end=end)
    result=[];sources=[]
    for source in activity.sources:
        observation=observed[source.operation]
        result.extend(events(source,observation['rows'],window,quote_asset=activity.quote_asset,budget=budget))
        sources.append({'namespace':source.namespace,'operation':source.operation,'rows':len(observation['rows']),
            **({'queries':observation['queries']} if 'queries' in observation else {}),
            **({'scanned_rows':observation['scanned_rows']} if 'scanned_rows' in observation else {}),
            'observations':[{'sha256':receipts[ref]['data']['response_hash'],'at':receipts[ref]['at']}
                for ref in observation['refs']]})
    costs={}
    if activity.costs:
        from ..pooled_costs import money
        meters={}
        for counter in activity.costs.counters:
            for row in observed[counter.operation]['rows']:
                budget();asset=row[counter.asset];key=row[counter.id]
                if type(asset) is not str or not 1<=len(asset)<=80 or type(key) not in (str,int) or not 1<=len(str(key))<=100:
                    raise ConnectorError('EVIDENCE')
                values=meters.setdefault(asset,{})
                ident=counter.operation+':'+str(key)
                if ident in values:raise ConnectorError('EVIDENCE')
                values[ident]=money(row[counter.quantity])
        costs={'costs':{**activity.costs.model_dump(mode='json'),'meters':meters,
            **({'temporal_complete':True,'temporal_proof':temporal} if temporal is not None else {})}}
    return {'version':1,'window':window.model_dump(mode='json'),'scopes':activity.scopes,'quote_asset':activity.quote_asset,'settlement_market':activity.settlement_market,**costs,
        'events':[flow.model_dump(mode='json') for flow in dedupe(result)],'sources':sources,
        'policy':digest(canonical(activity.model_dump(mode='json')))}
