"""Host-owned pooled cash-cost reviews, explicit confirmation and continuation.

Activities must already carry private independent proof. No guest output grants
an opening basis. Financial records survive disconnect; portable authority does not.
"""
from decimal import Decimal,localcontext
from typing import Literal
import secrets

from pydantic import Field,field_validator,model_validator

from ..adapters.package import canonical,digest
from ..amount_allocation import allocate_amount
from ..models import Holding,now
from ..pooled_costs import Basis,Computation,Flow,Window,money,review,dedupe
from .schema import Strict,PackageId,Name,Digest
from .errors import ConnectorError

CURRENT='connector_cost_basis'
HISTORY='connector_cost_basis_history'
REPORT='connector_cost_report'
REPORT_HISTORY='connector_cost_report_history'
KINDS=(CURRENT,HISTORY,REPORT,REPORT_HISTORY)


class Owner(Strict):
    connection_id: str = Field(min_length=1,max_length=100)
    adapter_id: PackageId
    account_id: str = Field(min_length=1,max_length=100)
    publisher: Digest
    method: Name
    namespace: Name
    binding: Digest | None
    identity: Digest
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')


class PoolBasis(Owner):
    revision: str = Field(pattern=r'^[a-f0-9]{32}$')
    previous_revision: str | None = Field(default=None,pattern=r'^[a-f0-9]{32}$')
    data: Basis
    snapshot_ids: list[Digest] = Field(min_length=1,max_length=10)
    report_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    origin: Literal['history','manual','continued']
    at: str


class Row(Strict):
    computation: Computation
    blockers: list[Literal['authority_changed','source_gap','manual_cost','amount_limit','time_gap']] = Field(default_factory=list,max_length=5)
    used_counter: bool
    basis_revision: str | None = None

    @model_validator(mode='after')
    def coherent(self):
        if self.blockers and (self.computation.candidate_cost is not None or self.computation.continued):raise ValueError('Blocked pooled cost')
        return self


class Report(Owner):
    id: str = Field(pattern=r'^[a-f0-9]{32}$')
    at: str
    label: str = Field(min_length=1,max_length=100)
    provider: str = Field(min_length=1,max_length=100)
    account: str = Field(min_length=1,max_length=100)
    scopes: list[Name] = Field(min_length=1,max_length=10)
    quote_asset: str = Field(pattern=r'^[A-Z]{3,8}$')
    window: dict[str,int] = Field(min_length=2,max_length=2)
    snapshot_ids: list[Digest] = Field(default_factory=list,max_length=10)
    rows: list[Row] = Field(max_length=3000)
    events: list[Flow] = Field(max_length=100000)
    meters: dict = Field(default_factory=dict)

    @field_validator('window',mode='before')
    @classmethod
    def time_window(cls,value):return Window.model_validate(value).model_dump(mode='json')

    @field_validator('meters')
    @classmethod
    def counters(cls,value):
        if len(value)>3000 or any(type(asset) is not str or not 1<=len(asset)<=80 for asset in value):raise ValueError('Counter asset limit')
        result={asset:Basis.known_counters(counters) for asset,counters in value.items()}
        if sum(len(counters) for counters in result.values())>10000:raise ValueError('Counter count limit')
        return result

    @model_validator(mode='after')
    def coherent(self):
        if (len(set(self.scopes))!=len(self.scopes) or len(set(self.snapshot_ids))!=len(self.snapshot_ids) or
                self.snapshot_ids and len(self.snapshot_ids)!=len(self.scopes) or
                len({row.computation.asset for row in self.rows})!=len(self.rows) or
                any(row.computation.quote_asset!=self.quote_asset for row in self.rows)):
            raise ValueError('Invalid pooled report identity')
        self.events=dedupe(self.events)
        if any(not self.window['start']<=event.time<=self.window['end'] for event in self.events):raise ValueError('Unbound activity time')
        return self


class Confirm(Strict):
    report_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    connection_revision: str = Field(min_length=1,max_length=100)
    expected_basis_revision: str | None = Field(default=None,pattern=r'^[a-f0-9]{32}$')
    asset: str = Field(min_length=1,max_length=80)
    mode: Literal['history','manual']
    cost: str | None = None
    confirmed: Literal[True]

    @field_validator('confirmed',mode='before')
    @classmethod
    def consent(cls,value):
        if value is not True:raise ValueError('Explicit confirmation required')
        return value

    @field_validator('cost')
    @classmethod
    def amount(cls,value):
        if value is None:return None
        value=money(value)
        with localcontext() as exact:
            exact.prec=160
            Holding(symbol='validation',name='',currency='USD',quantity='1',cost=value)
        return value

    @model_validator(mode='after')
    def mode_amount(self):
        if (self.mode=='manual')!=(self.cost is not None):raise ValueError('Manual cost requires an explicit amount')
        return self


def key(connection,asset):return digest(canonical([connection,asset]))


def allocation(total,weights,quantity):
    return allocate_amount(Decimal(total),{key:Decimal(value) for key,value in weights.items()},expected_weight=Decimal(quantity))


def prefix(connection):return digest(canonical(connection))+':'


def capacity(vault,kind,connection):
    name=prefix(connection)
    count=vault.db.execute('SELECT COUNT(*) FROM records WHERE kind=? AND substr(id,1,?)=?',(kind,len(name),name)).fetchone()[0]
    if count>=1000:raise ConnectorError('LIMIT')


def owner(session,fingerprint):
    c=session['connection']
    return dict(connection_id=c['id'],adapter_id=c['adapter_id'],account_id=c['account_id'],publisher=session['publisher'],
        method=c['method'],namespace=session['namespace'],binding=session['binding'],identity=fingerprint,market=session['market'])


def session(vault,package,manifest,connection):
    from .authorization import require_task
    activity=(require_task(manifest,connection).proof or {}).get('activity')
    if not activity or not activity.get('costs'):return None
    from .credentials import generation
    from .package import permission_digest
    from .http_activity import POOLED_COSTS
    if POOLED_COSTS not in manifest.required_host_capabilities:raise ConnectorError('COMPATIBILITY')
    epoch=generation(vault,package,manifest,connection)
    namespace=manifest.methods[connection['method']].identity_namespace
    binding=digest(canonical([manifest.id,package.publisher,package.digest,permission_digest(manifest),connection['id'],
        connection['account_id'],connection['method'],namespace,connection['config'],activity,epoch]))
    return {'connection':connection,'publisher':package.publisher,'namespace':namespace,'binding':binding,
        'market':activity['costs']['market'],'activity':activity,'provider':manifest.name}


def bases(vault,connection):
    return {record['data']['asset']:record for record in vault.all(CURRENT) if record['connection_id']==connection}


def heads(vault,connection):return {asset:record['revision'] for asset,record in bases(vault,connection).items()}


def manual_state(vault,account):
    from ..portfolio import holding_id
    identifiers={holding_id(snapshot,holding) for snapshot in vault.all('snapshot')
        if snapshot.get('account_id') == account
        for holding in snapshot['holdings']}
    return digest(canonical([[ident,vault.get('override',ident),vault.get('pnl_override',ident)] for ident in sorted(identifiers)]))


def quantities(snapshots,market):
    amounts={};weights={}
    with localcontext() as exact:
        exact.prec=160
        for snapshot in snapshots:
            for holding in snapshot.holdings:
                if holding.market!=market or holding.quantity is None:continue
                asset=holding.symbol;amounts[asset]=amounts.get(asset,Decimal(0))+holding.quantity
                shares=weights.setdefault(asset,{})
                if snapshot.partition_id in shares:raise ConnectorError('EVIDENCE')
                shares[snapshot.partition_id]=format(holding.quantity,'f')
    return {asset:format(value,'f') for asset,value in amounts.items()},weights


def has_manual(vault,snapshots,market,asset):
    from ..portfolio import holding_id
    for snapshot in snapshots:
        raw=snapshot.model_dump(mode='json')
        for holding in raw['holdings']:
            if holding['market']!=market or holding['symbol']!=asset:continue
            ident=holding_id(raw,holding);manual=vault.get('pnl_override',ident)
            if manual and manual.get('mode') in ('total_cost','unit_cost'):return True
            override=vault.get('override',ident,{})
            from ..identities import current_key
            current=vault.get('current',current_key(raw),{})
            if 'cost' in override and override.get('snapshot_id')==current.get('id'):return True
    return False


def prepare(vault,session,fingerprint,snapshots,starting_heads,*,budget=lambda:None):
    budget()
    connection=session['connection'];audit=next((s.summary.get('pooled_activity') for s in snapshots if s.summary.get('pooled_activity')),None)
    if not audit or not audit.get('costs') or set(audit['scopes'])!=set(connection['scopes']):raise ConnectorError('EVIDENCE')
    if heads(vault,connection['id'])!=starting_heads:raise ConnectorError('CONFLICT')
    amounts,weights=quantities(snapshots,session['market']);records=bases(vault,connection['id']);rows=[];expected=owner(session,fingerprint)
    for asset in sorted(set(amounts)|set(records)):
        budget()
        raw=records.get(asset);basis=PoolBasis.model_validate(raw) if raw else None;blockers=[]
        if not audit['costs'].get('temporal_complete',False):blockers.append('time_gap')
        valid=bool(basis and all(getattr(basis,key)==value for key,value in expected.items()))
        if basis and not valid:blockers.append('authority_changed')
        if any(item['asset']==asset for source in audit['sources'] for item in source.get('queries',{}).get('unavailable',[])):
            blockers.append('source_gap')
        if has_manual(vault,snapshots,session['market'],asset):blockers.append('manual_cost')
        outcome=review(asset,amounts.get(asset,'0'),audit['events'],basis.data if valid else None,
            audit['costs']['meters'].get(asset,{}),audit['window'],reward_group=audit['costs']['reward_group'],quote_asset=audit['quote_asset'],budget=budget)
        computation=outcome.computation
        if computation.candidate_cost is not None and Decimal(computation.quantity)>0:
            try:allocation(computation.candidate_cost,weights.get(asset,{}),computation.quantity)
            except ValueError:blockers.append('amount_limit')
        if blockers:computation.candidate_cost=None;computation.continued=False
        rows.append(Row(computation=computation,blockers=blockers,used_counter=outcome.used_counter,basis_revision=basis.revision if basis else None))
    report=Report(**expected,id=secrets.token_hex(16),at=now(),label=audit['costs']['label'],provider=session['provider'],
        account=vault.get('account',connection['account_id'])['name'],scopes=audit['scopes'],quote_asset=audit['quote_asset'],
        window=audit['window'],rows=rows,events=audit['events'],meters=audit['costs']['meters'])
    budget()
    return report


def store_basis(vault,report,row,cost,origin):
    capacity(vault,HISTORY,report.connection_id)
    computation=row.computation
    if Decimal(computation.quantity)==0 and Decimal(cost)!=0:raise ConnectorError('INPUT')
    ident=key(report.connection_id,computation.asset);previous=vault.get(CURRENT,ident)
    record=PoolBasis(**report.model_dump(include=set(Owner.model_fields)),revision=secrets.token_hex(16),
        previous_revision=previous['revision'] if previous else None,
        data=Basis(asset=computation.asset,quote_asset=report.quote_asset,quantity=computation.quantity,cost=cost,
            through=report.window['end'],counters=report.meters.get(computation.asset,{})),snapshot_ids=report.snapshot_ids,
        report_id=report.id,origin=origin,at=now())
    value=record.model_dump(mode='json')
    vault.put(HISTORY,prefix(report.connection_id)+record.revision,value);vault.put(CURRENT,ident,value)
    return record


def commit(vault,report,saved,starting_heads):
    if heads(vault,report.connection_id)!=starting_heads:raise ConnectorError('CONFLICT')
    capacity(vault,REPORT_HISTORY,report.connection_id)
    report.snapshot_ids=[item['id'] for item in saved]
    if any((snapshot:=vault.get('snapshot',ident)).get('connection_id')!=report.connection_id or
            snapshot.get('account_id')!=report.account_id or snapshot.get('summary',{}).get('account_fingerprint')!=report.identity
            for ident in report.snapshot_ids):raise ConnectorError('CONFLICT')
    for row in report.rows:
        if row.computation.continued:store_basis(vault,report,row,row.computation.candidate_cost,'continued')
    value=report.model_dump(mode='json')
    vault.put(REPORT_HISTORY,prefix(report.connection_id)+report.id,value);vault.put(REPORT,report.connection_id,value)


def current(vault,report):
    from ..portfolio import latest_snapshots
    snapshots=latest_snapshots(vault,include_empty=True)
    return set(report.snapshot_ids)<={snapshot['id'] for snapshot in snapshots}


def confirm(vault,session,body):
    connection=session['connection'];raw=vault.get(REPORT,connection['id'])
    if not raw:raise ConnectorError('NOT_FOUND')
    report=Report.model_validate(raw)
    account=vault.get('account',connection['account_id'],{})
    if account.get('connector_identities',{}).get(report.namespace)!=report.identity:raise ConnectorError('IDENTITY')
    if (report.id!=body.report_id or report.binding!=session['binding'] or connection['revision']!=body.connection_revision or
            not current(vault,report)):raise ConnectorError('CONFLICT')
    row=next((row for row in report.rows if row.computation.asset==body.asset),None)
    if row is None:raise ConnectorError('INPUT')
    old=vault.get(CURRENT,key(connection['id'],body.asset))
    if (old['revision'] if old else None)!=body.expected_basis_revision:raise ConnectorError('CONFLICT')
    from ..models import Snapshot
    snapshots=[Snapshot.model_validate(vault.get('snapshot',ident)) for ident in report.snapshot_ids]
    if has_manual(vault,snapshots,session['market'],body.asset):raise ConnectorError('CONFLICT')
    cost=row.computation.candidate_cost if body.mode=='history' else body.cost
    if cost is None or body.mode=='history' and row.blockers:raise ConnectorError('INPUT')
    if Decimal(row.computation.quantity)<=0:raise ConnectorError('INPUT')
    _,weights=quantities(snapshots,session['market'])
    allocation(cost,weights[body.asset],row.computation.quantity)
    return store_basis(vault,report,row,cost,body.mode)


def describe(vault,report):
    value=report.model_dump(mode='json');value.pop('binding');value['stale']=not current(vault,report)
    records=bases(vault,report.connection_id)
    for row in value['rows']:
        basis=records.get(row['computation']['asset'])
        row['basis_revision']=basis['revision'] if basis else None
        row['applied_cost']=basis['data']['cost'] if basis and set(basis['snapshot_ids'])==set(report.snapshot_ids) else None
    return value


def applied_costs(vault,snapshots):
    from ..historical_costs import Member,Pool,applied_costs as project
    pools=[];by_id={snapshot['id']:snapshot for snapshot in snapshots}
    for value in vault.all(CURRENT):
        basis=PoolBasis.model_validate(value)
        if not set(basis.snapshot_ids)<=by_id.keys():continue
        selected=[by_id[ident] for ident in basis.snapshot_ids]
        if any(s.get('account_id')!=basis.account_id or s.get('connection_id')!=basis.connection_id or
                s.get('summary',{}).get('account_fingerprint')!=basis.identity or
                basis.binding is not None and s.get('summary',{}).get('pooled_authority')!=basis.binding for s in selected):continue
        members=[]
        for snapshot in selected:
            rows=[holding for holding in snapshot['holdings']
                if holding.get('market')==basis.market and holding['symbol']==basis.data.asset]
            if len(rows)>1 or rows and rows[0].get('quantity') is None:break
            members.append(Member(snapshot_id=snapshot['id'],platform_id=basis.adapter_id,
                account_id=basis.account_id,partition_id=snapshot.get('partition_id','holdings'),
                allocation_key=snapshot['id'],symbol=basis.data.asset,market=basis.market,
                quantity=Decimal(rows[0]['quantity']) if rows else None))
        else:
            pools.append(Pool(reference=key(basis.connection_id,basis.data.asset),quantity=Decimal(basis.data.quantity),
                cost=Decimal(basis.data.cost),currency=basis.data.quote_asset,members=tuple(members),cost_source='connector_pool',
                settlement_market=next((a['settlement_market'] for s in selected
                    if (a:=s.get('summary',{}).get('pooled_activity')) and a.get('quote_asset')==basis.data.quote_asset
                    and a.get('settlement_market')=='crypto'), None),
                note='已确认的合并池剩余现金成本，按数量精确分摊；收益不增加现金支出，不是税务成本。'))
    return project(pools,snapshots)


def portable(kind,ident,value):
    model=PoolBasis if kind in (CURRENT,HISTORY) else Report
    record=model.model_validate(value)
    if not record.snapshot_ids:raise ValueError('Uncommitted pooled cost record')
    expected=(key(record.connection_id,record.data.asset) if kind==CURRENT else
        record.connection_id if kind==REPORT else prefix(record.connection_id)+(record.revision if kind==HISTORY else record.id))
    if ident!=expected:raise ValueError('Invalid pooled cost record key')
    record.binding=None
    return record.model_dump(mode='json')


def clear(vault,connection):
    for kind in KINDS:
        for ident,payload in vault.db.execute('SELECT id,payload FROM records WHERE kind=?',(kind,)).fetchall():
            if vault._decode(kind,ident,payload).get('connection_id')==connection:vault.delete(kind,ident)
