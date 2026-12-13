"""Cash-cost arithmetic for a pool of fungible positions.

Inputs must already be independently acquired and reconciled to their owner.
This module performs no I/O, selects no platform, and grants no confirmation.
Known zero fees are [], while missing fee evidence remains None.
"""
import re
from collections import defaultdict
from decimal import Decimal,localcontext,ROUND_HALF_EVEN
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator

MAX_TIME=9007199254740991


def money(value):
    if (type(value) is not str or len(value)>72 or
            not re.fullmatch(r'(?:0|[1-9]\d*)(?:\.\d+)?',value)):
        raise ValueError('Expected a finite nonnegative decimal string')
    return value.rstrip('0').rstrip('.') if '.' in value else value


def text(value):
    return money(format(value,'f'))


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',validate_default=True)


class Fee(Strict):
    asset: str = Field(min_length=1,max_length=80)
    quantity: str
    _money=field_validator('quantity')(money)


class Flow(Strict):
    id: str = Field(min_length=1,max_length=200)
    time: int = Field(strict=True,ge=0,le=MAX_TIME)
    asset: str = Field(min_length=1,max_length=80)
    kind: Literal['buy','sell','reward','deposit','withdraw','unsupported','transfer']
    quantity: str
    amount: str | None = None
    fees: list[Fee] | None = Field(default=None,max_length=20)
    reward_group: str | None = Field(default=None,pattern=r'^[a-z][a-z0-9_]{0,39}$')
    within_pool: bool | None = Field(default=None,strict=True)

    _quantity=field_validator('quantity')(money)

    @field_validator('amount')
    @classmethod
    def optional_money(cls,value):return None if value is None else money(value)

    @model_validator(mode='after')
    def roles(self):
        if self.fees is not None:
            if len({fee.asset for fee in self.fees})!=len(self.fees):raise ValueError('Duplicate fee currency')
            self.fees=sorted(self.fees,key=lambda fee:fee.asset)
        if self.reward_group is not None and self.kind!='reward':raise ValueError('Reward group on a non-reward')
        if self.within_pool is not None and self.kind!='transfer':raise ValueError('Transfer role on a non-transfer')
        return self


class Basis(Strict):
    asset: str = Field(min_length=1,max_length=80)
    quote_asset: str = Field(min_length=1,max_length=80)
    quantity: str
    cost: str
    through: int = Field(strict=True,ge=0,le=MAX_TIME)
    counters: dict[str,str] = Field(default_factory=dict,max_length=2000)
    _money=field_validator('quantity','cost')(money)

    @field_validator('counters')
    @classmethod
    def known_counters(cls,value):
        if (type(value) is not dict or len(value)>2000 or
                any(type(key) is not str or not 1<=len(key)<=150 for key in value)):raise ValueError('Invalid counter identifier')
        return {key:money(amount) for key,amount in value.items()}

    @model_validator(mode='after')
    def empty(self):
        if Decimal(self.quantity)==0 and Decimal(self.cost)!=0:raise ValueError('Positive cost on an empty basis')
        return self


class Window(Strict):
    start: int = Field(strict=True,ge=0,le=MAX_TIME)
    end: int = Field(strict=True,ge=0,le=MAX_TIME)

    @model_validator(mode='after')
    def ordered(self):
        if self.start>self.end:raise ValueError('Reversed history window')
        return self


IssueCode=Literal['ambiguous_order','cross_asset_fee','unexplained_flow','unknown_fee','foreign_fee',
    'unknown_amount','invalid_trade','missing_opening','settlement_asset','quantity_gap','expired_basis']


class Issue(Strict):
    code: IssueCode
    event: str | None = None


class Computation(Strict):
    asset: str
    quote_asset: str
    quantity: str
    # Accounted quantity is a partial subtotal when quantity_complete is false.
    # It must never be displayed as a known total or used as a new baseline.
    accounted_quantity: str
    quantity_complete: bool
    candidate_cost: str | None
    trades: int
    rewards: str
    fees: dict[str,str]
    issues: list[Issue]
    continued: bool

    _amounts=field_validator('quantity','accounted_quantity','rewards')(money)

    @field_validator('candidate_cost')
    @classmethod
    def optional_cost(cls,value):return None if value is None else money(value)

    @field_validator('fees')
    @classmethod
    def known_fees(cls,value):return {asset:money(amount) for asset,amount in value.items()}

    @model_validator(mode='after')
    def coherent(self):
        if self.candidate_cost is not None and (self.issues or not self.quantity_complete or
                Decimal(self.quantity)!=Decimal(self.accounted_quantity)):raise ValueError('Unproved candidate cost')
        if self.continued and self.candidate_cost is None:raise ValueError('Unknown cost cannot continue')
        return self


class Review(Strict):
    computation: Computation
    used_counter: bool
    basis_expired: bool


def dedupe(events,*,budget=lambda:None):
    if len(events)>100000:raise ValueError('Activity count limit')
    seen={}
    for value in events:
        budget()
        event=Flow.model_validate(value)
        if event.id in seen and seen[event.id]!=event:raise ValueError('Conflicting event identifier')
        seen[event.id]=event
    return sorted(seen.values(),key=lambda event:(event.time,event.id))


def reconstruct(asset,closing,events,basis=None,*,quote_asset,budget=lambda:None):
    closing=Decimal(money(closing));events=dedupe(events,budget=budget)
    basis=Basis.model_validate(basis) if basis is not None else None
    if basis and (basis.asset!=asset or basis.quote_asset!=quote_asset):raise ValueError('Cost basis identity mismatch')
    quantity=Decimal(basis.quantity) if basis else Decimal(0)
    cost=Decimal(basis.cost) if basis else Decimal(0)
    after=basis.through if basis else -1
    issues=[];fees=defaultdict(Decimal);rewards=Decimal(0);complete=True
    def issue(code,event=None):issues.append(Issue(code=code,event=event))
    selected=[event for event in events if event.time>after]
    trades=sum(event.asset==asset and event.kind in ('buy','sell') for event in selected)
    directions=defaultdict(set)
    for event in selected:
        budget()
        if event.asset==asset and event.kind in ('buy','sell'):directions[event.time].add(event.kind)
    if any(len(sides)>1 for sides in directions.values()):issue('ambiguous_order')
    with localcontext() as exact:
        exact.prec=160
        for event in selected:
            budget()
            if event.fees is None:
                # An unknown fee currency can consume another asset in the pool.
                issue('unknown_fee',event.id);complete=False
                continue
            if event.asset!=asset:
                if any(fee.asset==asset and Decimal(fee.quantity)>0 for fee in event.fees):
                    issue('cross_asset_fee',event.id);complete=False
                continue
            if event.kind in ('deposit','withdraw','unsupported'):
                issue('unexplained_flow',event.id);complete=False;continue
            if event.kind=='transfer':
                if event.within_pool is not True or any(Decimal(fee.quantity)>0 for fee in event.fees):
                    issue('unexplained_flow',event.id);complete=False
                continue
            for fee in event.fees:
                if Decimal(fee.quantity)>0:fees[fee.asset]+=Decimal(fee.quantity)
            if any(Decimal(fee.quantity)>0 and fee.asset not in (asset,quote_asset) for fee in event.fees):
                issue('foreign_fee',event.id);complete=False;continue
            amounts={fee.asset:Decimal(fee.quantity) for fee in event.fees}
            base_fee=amounts.get(asset,Decimal(0));quote_fee=amounts.get(quote_asset,Decimal(0))
            amount=Decimal(event.amount) if event.amount is not None else None
            units=Decimal(event.quantity)
            if event.kind=='reward':
                if base_fee or quote_fee:issue('unexplained_flow',event.id);complete=False;continue
                quantity+=units;rewards+=units
            elif event.kind=='buy':
                acquired=units-base_fee
                if acquired<=0 or amount is not None and amount<=0:
                    issue('invalid_trade',event.id);complete=False;continue
                quantity+=acquired
                if amount is None:issue('unknown_amount',event.id);continue
                # Preserve the existing cash-cost method's 28 significant-digit
                # arithmetic explicitly. Quantity reconciliation stays exact.
                with localcontext() as cash:
                    cash.prec=28;cash.rounding=ROUND_HALF_EVEN
                    cost+=amount+quote_fee
            elif event.kind=='sell':
                disposed=units+base_fee
                if disposed<=0:issue('invalid_trade',event.id);complete=False;continue
                if disposed>quantity or quantity==0:issue('missing_opening',event.id);complete=False;continue
                remaining=quantity-disposed
                with localcontext() as cash:
                    cash.prec=28;cash.rounding=ROUND_HALF_EVEN
                    cost*=remaining/quantity
                quantity=remaining
                if amount is None:issue('unknown_amount',event.id)
        if asset==quote_asset:issue('settlement_asset')
        if quantity!=closing:issue('quantity_gap')
        return Computation(asset=asset,quote_asset=quote_asset,quantity=text(closing),accounted_quantity=text(quantity),
            quantity_complete=complete,candidate_cost=text(cost) if not issues else None,trades=trades,rewards=text(rewards),
            fees={key:text(value) for key,value in sorted(fees.items())},issues=issues,continued=bool(basis and not issues))


def with_counter_checkpoint(asset,events,basis,meters,end,*,reward_group,quote_asset,budget=lambda:None):
    events=dedupe(events,budget=budget);basis=Basis.model_validate(basis) if basis is not None else None
    if basis and (basis.asset!=asset or basis.quote_asset!=quote_asset):raise ValueError('Counter basis identity mismatch')
    if type(end) is not int or not 0<=end<=MAX_TIME:raise ValueError('Invalid counter cutoff')
    if basis and basis.through>end:raise ValueError('Counter cutoff precedes confirmed basis')
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,39}',reward_group):raise ValueError('Invalid reward group')
    meters=Basis.known_counters(meters)
    if any(event.time>end for event in events):raise ValueError('Future event in counter window')
    relevant=[event for event in events if event.asset==asset]
    def neutral_transfer(event):
        return event.kind=='transfer' and event.within_pool is True and event.fees is not None and all(Decimal(fee.quantity)==0 for fee in event.fees)
    def cross_fee(event):
        return event.fees is None or event.asset!=asset and any(fee.asset==asset and Decimal(fee.quantity)>0 for fee in event.fees)
    with localcontext() as exact:
        exact.prec=160
        if basis is None and meters:
            if (any(event.kind=='buy' for event in relevant) and all(event.kind in ('buy','reward') or neutral_transfer(event) for event in relevant)
                    and not any(cross_fee(event) for event in events)):
                if any(event.kind=='reward' and (event.reward_group is None or any(Decimal(fee.quantity)>0 for fee in event.fees)) for event in relevant):
                    return events,False
                posted=sum((Decimal(event.quantity) for event in relevant if event.kind=='reward' and event.reward_group==reward_group),Decimal(0))
                cumulative=sum((Decimal(value) for value in meters.values()),Decimal(0))
                if cumulative>=posted:
                    selected=[event for event in events if not (event.asset==asset and event.kind=='reward' and event.reward_group==reward_group)]
                    selected.append(Flow(id='counter:'+reward_group+':'+asset+':'+str(end),asset=asset,time=end,kind='reward',
                        quantity=text(cumulative),fees=[],reward_group=reward_group))
                    return dedupe(selected),True
        if basis is None or not basis.counters or set(basis.counters)!=set(meters):return events,False
        if any(event.time>basis.through and (event.asset==asset and event.kind not in ('buy','reward') and not neutral_transfer(event) or cross_fee(event)) for event in events):
            return events,False
        if any(event.time>basis.through and event.kind=='reward' and
                (event.reward_group is None or any(Decimal(fee.quantity)>0 for fee in event.fees)) for event in relevant):return events,False
        deltas=[Decimal(meters[key])-Decimal(value) for key,value in basis.counters.items()]
        if any(delta<0 for delta in deltas):return events,False
        selected=[event for event in events if not (event.asset==asset and event.kind=='reward' and
            event.reward_group==reward_group and event.time>basis.through)]
        selected.append(Flow(id='counter:'+reward_group+':'+asset+':'+str(end),asset=asset,time=end,kind='reward',
            quantity=text(sum(deltas,Decimal(0))),fees=[],reward_group=reward_group))
        return dedupe(selected),True


def review(asset,closing,events,basis,meters,window,*,reward_group,quote_asset,budget=lambda:None):
    window=Window.model_validate(window);events=dedupe(events,budget=budget)
    if any(not window.start<=event.time<=window.end for event in events):raise ValueError('Event outside acquired history')
    original=Basis.model_validate(basis) if basis is not None else None
    if original and (original.asset!=asset or original.quote_asset!=quote_asset):raise ValueError('Review basis identity mismatch')
    expired=bool(original and not window.start<=original.through<=window.end)
    active=None if expired else original
    selected,used=with_counter_checkpoint(asset,events,active,meters,window.end,reward_group=reward_group,quote_asset=quote_asset,budget=budget)
    computed=reconstruct(asset,closing,selected,active,quote_asset=quote_asset,budget=budget)
    if used and active is None and computed.candidate_cost is None:
        computed=reconstruct(asset,closing,events,active,quote_asset=quote_asset,budget=budget);used=False
    if expired:
        computed.candidate_cost=None;computed.continued=False;computed.issues=[Issue(code='expired_basis')]
    return Review(computation=computed,used_counter=used,basis_expired=expired)
