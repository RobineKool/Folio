"""Independent balance evidence from host-owned desktop observations.

Publisher declarations choose labels and accounting meaning. The host checks
the actual bounded trees, independent totals, repeated readings and identity;
it never accepts the guest's `complete` flag. The protocol 3 import service
uses this proof before preview and commit. No platform page is built in here.
"""
import re
from decimal import Decimal,localcontext
from typing import Literal

from pydantic import Field,model_validator

from .desktop import Selector
from .errors import ConnectorError
from .schema import Strict,Name,Batch,Identity,Result,money_string


class AccountLabel(Strict):
    prefixes: list[str] = Field(min_length=1,max_length=4)
    suffix: str = Field(default='',max_length=80)
    minimum_digits: int = Field(default=5,ge=1,le=64)
    maximum_digits: int = Field(default=20,ge=1,le=64)

    @model_validator(mode='after')
    def valid(self):
        if (self.minimum_digits>self.maximum_digits or len(set(self.prefixes))!=len(self.prefixes)
                or any(not 1<=len(p)<=100 for p in self.prefixes)):
            raise ValueError('Invalid account label')
        return self


class BalanceProof(Strict):
    kind: Literal['desktop_balances']
    scope: Name
    identity_operation: Name
    observation_operation: Name
    identity: AccountLabel
    start: Selector
    end: Selector
    headers: list[str] = Field(min_length=1,max_length=10)
    fields: dict[Name,str] = Field(min_length=2,max_length=30)
    # Required second derivation from independent fields, not a self-reported
    # complete bit or comparison of an amount with itself.
    components: list[Name] = Field(min_length=1,max_length=10)
    crosscheck: dict[Name,Literal[-1,1]] = Field(min_length=1,max_length=10)
    tolerance: str = '0.03'
    equal_tolerance: str = '0.02'
    zeros: list[Name] = Field(default_factory=list,max_length=10)
    equal_pairs: list[tuple[Name,Name]] = Field(default_factory=list,max_length=10)
    # Explicitly declared valuation fields may move with quotes between reads.
    # Each observation must still reconcile independently; cash components and
    # required zero balances can never be exempted from stability checks.
    variable_fields: list[Name] = Field(default_factory=list,max_length=30)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    name: str = Field(min_length=1,max_length=150)
    note: str = Field(default='',max_length=500)
    warnings: list[str] = Field(default_factory=list,max_length=12)

    @model_validator(mode='after')
    def valid(self):
        if self.identity_operation==self.observation_operation:raise ValueError('Separate identity observations required')
        if self.start.kind!='TextControl' or not self.start.name or self.end.kind!='TextControl' or not self.end.name:
            raise ValueError('Explicit text boundaries required')
        if self.start==self.end or self.headers[0]!=self.start.name:raise ValueError('Invalid boundaries')
        if len(set(self.fields.values()))!=len(self.fields) or len(set(self.components))!=len(self.components):
            raise ValueError('Duplicate field or component')
        referenced={*self.components,*self.crosscheck,*self.zeros,*(name for pair in self.equal_pairs for name in pair)}
        if referenced-self.fields.keys() or set(self.components)&self.crosscheck.keys():
            raise ValueError('Crosscheck must use different declared fields')
        if any(a==b for a,b in self.equal_pairs):raise ValueError('Self comparison')
        variable=set(self.variable_fields)
        valuation={*self.crosscheck,*(name for pair in self.equal_pairs for name in pair)}
        if (len(variable)!=len(self.variable_fields) or variable-valuation or
                variable & {*self.components,*self.zeros}):
            raise ValueError('Only independent valuation fields may vary')
        if any(not 1<=len(s)<=200 for s in [*self.headers,*self.fields.values()]) or any(not 1<=len(s)<=500 for s in self.warnings):
            raise ValueError('Invalid labels')
        for tolerance in (self.tolerance,self.equal_tolerance):
            if money_string(tolerance) is None or not Decimal(0)<=Decimal(tolerance)<=Decimal(1):
                raise ValueError('Invalid rounding tolerance')
        return self


def number(text):
    # Exact displayed decimal amounts, no locale guessing or exponential input.
    if (not isinstance(text,str) or len(text)>40 or
            not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?',text)):
        raise ConnectorError('EVIDENCE')
    result=Decimal(text.replace(',',''))
    if result<0:raise ConnectorError('EVIDENCE')
    return result


def account(spec,nodes):
    found=[]
    for node in nodes:
        if node.get('kind')!='TextControl' or node.get('offscreen') or not node.get('enabled'):continue
        name=node.get('name','')
        for prefix in spec.prefixes:
            if not name.startswith(prefix) or not name.endswith(spec.suffix):continue
            value=name[len(prefix):len(name)-len(spec.suffix) if spec.suffix else None].strip()
            if spec.minimum_digits<=len(value)<=spec.maximum_digits and value.isascii() and value.isdecimal():
                found.append(value)
    if len(found)!=1:raise ConnectorError('IDENTITY')
    return found[0]


def balances(spec,nodes):
    starts=[i for i,n in enumerate(nodes) if spec.start.matches(n)]
    ends=[i for i,n in enumerate(nodes) if spec.end.matches(n)]
    if len(starts)!=1 or len(ends)!=1 or starts[0]>=ends[0]:raise ConnectorError('EVIDENCE')
    selected=[n for n in nodes[starts[0]:ends[0]] if n.get('kind')=='TextControl']
    if any(n.get('offscreen') or not n.get('enabled') for n in selected):raise ConnectorError('EVIDENCE')
    names=[n.get('name','') for n in selected]
    if names[:len(spec.headers)]!=spec.headers:raise ConnectorError('EVIDENCE')
    values={}
    for field,label in spec.fields.items():
        matches=[i for i,name in enumerate(names) if name==label]
        if len(matches)!=1 or matches[0]+1>=len(names):raise ConnectorError('EVIDENCE')
        values[field]=number(names[matches[0]+1])
    with localcontext() as context:
        context.prec=80
        total=sum((values[key] for key in spec.components),Decimal(0))
        independent=sum((values[key]*sign for key,sign in spec.crosscheck.items()),Decimal(0))
        tolerance=Decimal(spec.tolerance)
        if (abs(total-independent)>tolerance or any(values[key]!=0 for key in spec.zeros)
                or any(abs(values[a]-values[b])>Decimal(spec.equal_tolerance) for a,b in spec.equal_pairs)):
            raise ConnectorError('EVIDENCE')
    return values,total


def verify_balances(spec,manifest,output,*,acquired_at):
    """Compare a candidate to independent source amounts. Caller supplies the
    host run timestamp, not a timestamp chosen from the guest's result.

    Kept separate until all desktop proof kinds and service wiring are ready.
    A successful return is still not a commit token or a persisted permission.
    """
    try:
        spec=BalanceProof.model_validate(spec)
        if output.simulation:raise ConnectorError('EVIDENCE')
        for name in (spec.identity_operation,spec.observation_operation):
            if manifest.operations[name].capability!='desktop.read':raise ConnectorError('EVIDENCE')
        identities=[];observations=[];read_refs=[]
        for index,(ref,receipt) in enumerate(output.receipts.items()):
            operation=receipt['operation']
            if manifest.operations[operation].capability=='desktop.read':read_refs.append(ref)
            if operation in (spec.identity_operation,spec.observation_operation):
                nodes=receipt['data']['nodes']
                if not isinstance(nodes,list) or not 1<=len(nodes)<=12000:raise ConnectorError('EVIDENCE')
                if operation==spec.identity_operation:identities.append((index,account(spec.identity,nodes)))
                else:observations.append((index,nodes))
        if len(identities)<2 or len(observations)<2 or len(set(value for _,value in identities))!=1:
            raise ConnectorError('IDENTITY')
        # A package cannot cherry-pick old successful reads while ignoring a
        # changed last observation. Navigation's earlier intermediate pages may
        # lack the panel; the final two readings must both be complete.
        first,last=observations[-2:]
        if not identities[0][0]<first[0]<last[0]<identities[-1][0]:raise ConnectorError('IDENTITY')
        before,total=balances(spec,first[1]);after,latest_total=balances(spec,last[1])
        if total!=latest_total or any(before[key]!=after[key] for key in before if key not in spec.variable_fields):
            raise ConnectorError('EVIDENCE')
        amount=format(total,'f')
        expected=Result(identity=Identity(kind='stable',value=identities[0][1],evidence=read_refs),batches=[
            Batch(scope=spec.scope,kind='quantity_value',as_of=acquired_at,timestamp_kind='retrieved',
                holdings=[{'symbol':'CASH.'+spec.currency,'name':spec.name,'category':'cash','currency':spec.currency,
                    'quantity':amount,'price':'1','value':amount,'note':spec.note}],totals={spec.currency:amount},
                evidence=read_refs,valuation='source',warnings=spec.warnings)])
        if Result.model_validate(output.result)!=expected:raise ConnectorError('EVIDENCE')
        return expected
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None
