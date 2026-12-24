"""Reconstruct positions from bounded host UI trees and signed table declarations.

The package declares labels and column meanings. It cannot replace missing rows,
identity or accounting evidence with its own success flag. No platform selectors
or special publisher privileges belong in this verifier.
"""
from decimal import Decimal, localcontext
import re

from pydantic import Field, model_validator

from .desktop import NumberName, Selector
from .desktop_evidence import AccountLabel, account
from .errors import ConnectorError
from .evidence import same_batch
from .schema import Strict, Name, Batch, Identity, Result, money_string


CLOSED_POSITIONS_CAPABILITY = 'desktop.closed_positions.v1'


class PositionGroup(Strict):
    operation: Name
    selected: NumberName
    count: NumberName


class GroupCountCheck(Strict):
    """Bounded declarative relationship between overview counts, tab badges and rows."""
    members: list[int] = Field(min_length=1, max_length=8)
    allow_zero_count: bool = False
    selected_uses_members: bool = True


from .schema import SecurityRules


class PositionProof(Strict):
    security: SecurityRules
    kind: str = Field(pattern=r'^desktop_positions$')
    scope: Name
    identity_operation: Name
    identity: AccountLabel
    count_operation: Name
    refresh_operation: Name
    groups: list[PositionGroup] = Field(min_length=1, max_length=8)
    excluded_counts: list[NumberName] = Field(default_factory=list, max_length=10)
    # Declarative group-count modes; legacy boolean flags compile to the same rules.
    count_modes: list[list[GroupCountCheck]] | None = Field(default=None, min_length=1, max_length=4)
    allow_first_total: bool = False
    allow_zero_secondary_badge: bool = False
    omit_closed_positions: bool = False
    name_headers: list[str] = Field(min_length=1, max_length=20)
    value_headers: list[str] = Field(min_length=1, max_length=30)
    name_column: int = Field(ge=0, le=19)
    columns: dict[Name, int] = Field(min_length=9, max_length=9)
    empty_label: str = Field(min_length=1, max_length=100)
    number_prefixes: list[str] = Field(default_factory=list, max_length=10)
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    note: str = Field(default='', max_length=500)
    daily_label: str = Field(min_length=1, max_length=80)
    cumulative_label: str = Field(min_length=1, max_length=80)
    warnings: list[str] = Field(default_factory=list, max_length=12)
    value_tolerance: str = '0.02'
    price_rounding: str = '0.005'

    @model_validator(mode='after')
    def valid(self):
        operations=[self.identity_operation,self.count_operation,self.refresh_operation,*(g.operation for g in self.groups)]
        if len(set(operations))!=len(operations):raise ValueError('Separate evidence operations required')
        if set(self.columns)!={'symbol','quantity','currency','value','price','unit_cost','daily','cumulative','percent'}:
            raise ValueError('Missing position column')
        if (len(set(self.columns.values()))!=len(self.columns) or
                any(not 0<=i<len(self.value_headers) for i in self.columns.values()) or
                self.name_column>=len(self.name_headers)):
            raise ValueError('Invalid position column')
        if self.allow_zero_secondary_badge and not self.allow_first_total:raise ValueError('Invalid count mode')
        if self.count_modes is not None:
            if self.allow_first_total or self.allow_zero_secondary_badge:
                raise ValueError('Choose either declarative count_modes or legacy count flags')
            size = len(self.groups)
            for mode in self.count_modes:
                if len(mode) != size:
                    raise ValueError('Count mode must match group count')
                covered = set()
                for rule in mode:
                    if len(set(rule.members)) != len(rule.members) or any(not 0 <= m < size for m in rule.members):
                        raise ValueError('Invalid group member index')
                    if not rule.allow_zero_count:
                        covered.update(rule.members)
                if covered != set(range(size)):
                    raise ValueError('Every group must be verified by a non-zero count rule')
        names=[*(g.count.model_dump_json() for g in self.groups),*(n.model_dump_json() for n in self.excluded_counts)]
        if len(set(names))!=len(names):raise ValueError('Duplicate inventory group')
        if len({g.selected.model_dump_json() for g in self.groups})!=len(self.groups):raise ValueError('Duplicate selection')
        if any(not 1<=len(s)<=200 for s in [*self.name_headers,*self.value_headers,*self.number_prefixes]):
            raise ValueError('Invalid label')
        if any(not 1<=len(s)<=500 for s in self.warnings):raise ValueError('Invalid warning')
        for value in (self.value_tolerance,self.price_rounding):
            if money_string(value) is None or not Decimal(0)<=Decimal(value)<=Decimal(1):raise ValueError('Invalid rounding')
        return self

    def resolved_count_modes(self):
        if self.count_modes is not None:
            return self.count_modes
        n = len(self.groups)
        modes = [[GroupCountCheck(members=[i]) for i in range(n)]]
        if self.allow_first_total and n >= 2:
            modes.append([
                GroupCountCheck(members=list(range(n))),
                *(GroupCountCheck(members=[i], allow_zero_count=self.allow_zero_secondary_badge) for i in range(1, n)),
            ])
        return modes


def visible(node):
    return node.get('enabled') is True and node.get('offscreen') is False


def count(nodes,template):
    selector=Selector(kind='TextControl',number_name=template)
    found=[n for n in nodes if selector.matches(n)]
    if len(found)!=1 or not visible(found[0]):raise ConnectorError('EVIDENCE')
    name=found[0]['name'];suffix=template.suffix
    value=int(name[len(template.prefix):len(name)-len(suffix) if suffix else None])
    if value>1000:raise ConnectorError('EVIDENCE')
    return value


def decimal(spec,value,*,percent=False):
    if not isinstance(value,str):raise ConnectorError('EVIDENCE')
    value=value.strip()
    for prefix in spec.number_prefixes:
        if value.startswith(prefix):
            value=value[len(prefix):].strip();break
    if percent:
        if not value.endswith('%'):raise ConnectorError('EVIDENCE')
        value=value[:-1]
    if len(value)>35 or not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?',value):
        raise ConnectorError('EVIDENCE')
    return Decimal(value.replace(',',''))


def table_rows(spec,nodes,group):
    badge=count(nodes,group.selected)
    tables=[n for n in nodes if n.get('kind')=='TableControl']
    if not tables:
        empty=[n for n in nodes if n.get('kind')=='TextControl' and n.get('name')==spec.empty_label]
        if len(empty)!=1 or not visible(empty[0]):raise ConnectorError('EVIDENCE')
        return badge,[]
    if len(tables)!=4:raise ConnectorError('EVIDENCE')
    children={}
    for n in nodes:children.setdefault(n.get('parent'),[]).append(n)
    matrices=[]
    for table in tables:
        if not visible(table):raise ConnectorError('EVIDENCE')
        matrix=[];pending=list(reversed(children.get(table['handle'],[])));seen=set()
        while pending:
            row=pending.pop();handle=row['handle']
            if handle in seen:raise ConnectorError('EVIDENCE')
            seen.add(handle)
            cells=children.get(handle,[])
            if row['kind']=='DataItemControl' and cells and all(c['kind']=='DataItemControl' for c in cells):
                # Offscreen rows can still be exposed in a complete UIA table;
                # completeness is proved by independent group counts, not a
                # viewport filter. Disabled or missing cells are never trusted.
                if not row.get('enabled') or any(not c.get('enabled') for c in cells):raise ConnectorError('EVIDENCE')
                matrix.append([c['name'] for c in cells])
            pending.extend(reversed(cells))
        matrices.append(matrix)
    names_header,values_header,names,values=matrices
    if names_header!=[spec.name_headers] or values_header!=[spec.value_headers]:raise ConnectorError('EVIDENCE')
    if not names or len(names)>1000 or len(names)!=len(values):raise ConnectorError('EVIDENCE')
    result=[]
    for left,right in zip(names,values):
        if len(left)!=len(spec.name_headers) or len(right)!=len(spec.value_headers):raise ConnectorError('EVIDENCE')
        row={'name':left[spec.name_column],**{key:right[i] for key,i in spec.columns.items()}}
        # Check each observation independently, including the first one. Keep
        # the raw row for badge counts and the consecutive-read comparison.
        if spec.omit_closed_positions and decimal(spec,row['quantity'])==0 and decimal(spec,row['value'])!=0:
            raise ConnectorError('EVIDENCE')
        result.append(row)
    return badge,result


def verify_positions(spec,manifest,output,*,acquired_at):
    try:
        spec=PositionProof.model_validate(spec)
        if output.simulation:raise ConnectorError('EVIDENCE')
        reads=[spec.identity_operation,spec.count_operation,*(g.operation for g in spec.groups)]
        if any(manifest.operations[o].capability!='desktop.read' for o in reads):raise ConnectorError('EVIDENCE')
        if manifest.operations[spec.refresh_operation].capability!='desktop.invoke':raise ConnectorError('EVIDENCE')
        identities=[];observations={o:[] for o in reads};read_refs=[]
        for index,(ref,r) in enumerate(output.receipts.items()):
            if manifest.operations[r['operation']].capability=='desktop.read':read_refs.append(ref)
            if r['operation'] in observations:
                nodes=r['data']['nodes']
                if not isinstance(nodes,list) or not 1<=len(nodes)<=12000:raise ConnectorError('EVIDENCE')
                if len({n['handle'] for n in nodes})!=len(nodes):raise ConnectorError('EVIDENCE')
                # Every declared table/count read must identify the same account.
                identities.append((index,account(spec.identity,nodes)))
                observations[r['operation']].append((index,nodes))
        bounds=observations[spec.identity_operation];counts=observations[spec.count_operation]
        if len(bounds)<2 or len(counts)<2 or len({a for _,a in identities})!=1:raise ConnectorError('IDENTITY')
        inventories=[]
        for _,nodes in counts:
            inventories.append([count(nodes,g.count) for g in spec.groups])
            if any(count(nodes,c)!=0 for c in spec.excluded_counts):raise ConnectorError('EVIDENCE')
        if any(c!=inventories[0] for c in inventories):raise ConnectorError('EVIDENCE')
        groups=[];badges=[];all_receipts=list(output.receipts.values())
        previous=counts[0][0]
        for g in spec.groups:
            samples=observations[g.operation]
            if len(samples)<2:raise ConnectorError('EVIDENCE')
            first,last=samples[-2:]
            if not bounds[0][0]<previous<first[0]<last[0]<counts[-1][0]<bounds[-1][0]:raise ConnectorError('EVIDENCE')
            # No navigation or refresh between the confirming reads. Require a
            # successful explicit refresh before the first observation.
            if last[0]!=first[0]+1:raise ConnectorError('EVIDENCE')
            refresh=all_receipts[first[0]-1]
            if refresh['operation']!=spec.refresh_operation or refresh['data'].get('performed') is not True:
                raise ConnectorError('EVIDENCE')
            a,rows_a=table_rows(spec,first[1],g);b,rows_b=table_rows(spec,last[1],g)
            stable=lambda rows:[tuple(row[k] for k in ('name','symbol','quantity','currency','unit_cost')) for row in rows]
            if a!=b or stable(rows_a)!=stable(rows_b):raise ConnectorError('EVIDENCE')
            badges.append(b);groups.append(rows_b);previous=last[0]
        sizes=[len(rows) for rows in groups];counts=inventories[0]
        def mode_matches(mode):
            for i, rule in enumerate(mode):
                expected_count = sum(sizes[m] for m in rule.members)
                expected_badge = expected_count if rule.selected_uses_members else sizes[i]
                if badges[i] != expected_badge:
                    return False
                if counts[i] != expected_count and not (rule.allow_zero_count and counts[i] == 0):
                    return False
            return True
        if not any(mode_matches(mode) for mode in spec.resolved_count_modes()):
            raise ConnectorError('EVIDENCE')
        holdings=[];total=Decimal(0);seen=set()
        with localcontext() as ctx:
            ctx.prec=80
            for rows in groups:
                for row in rows:
                    if (not spec.security.accepts(row['symbol']) or row['symbol'] in seen
                            or not 1<=len(row['name'])<=150 or row['currency']!=spec.currency):
                        raise ConnectorError('EVIDENCE')
                    seen.add(row['symbol'])
                    values={k:decimal(spec,row[k],percent=k=='percent') for k in ('quantity','price','value','unit_cost','daily','cumulative','percent')}
                    q=values['quantity'];value=values['value'];price=values['price'];unit=values['unit_cost']
                    if min(q,price,value,unit)<0 or abs(value-q*price)>Decimal(spec.value_tolerance)+q*Decimal(spec.price_rounding):
                        raise ConnectorError('EVIDENCE')
                    if q==0:
                        if not spec.omit_closed_positions:raise ConnectorError('EVIDENCE')
                        continue
                    total+=value
                    holdings.append({'symbol':row['symbol'],'name':row['name'],'market':spec.market,
                        'category':spec.security.classify(row['symbol'],q,price,value),'risk':spec.security.risk,'currency':spec.currency,
                        'quantity':format(q,'f'),'price':format(price,'f'),'value':format(value,'f'),'cost':format(q*unit,'f'),'note':spec.note,
                        'reported_returns':{'daily_label':spec.daily_label,'cumulative_label':spec.cumulative_label,
                            **{k:format(values[k],'f') for k in ('daily','cumulative','percent','unit_cost')}}})
        # A blank desktop inventory alone is insufficient permission to clear.
        if not holdings:raise ConnectorError('EVIDENCE')
        expected=Result(identity=Identity(kind='stable',value=identities[0][1],evidence=read_refs),batches=[
            Batch(scope=spec.scope,kind='quantity_value',as_of=acquired_at,timestamp_kind='retrieved',holdings=holdings,
                  totals={spec.currency:format(total,'f')},evidence=read_refs,valuation='source',warnings=spec.warnings)])
        candidate=Result.model_validate(output.result)
        if (candidate.history or candidate.identity!=expected.identity or len(candidate.batches)!=1
                or not same_batch(candidate.batches[0],expected.batches[0])):
            raise ConnectorError('EVIDENCE')
        return expected
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None
