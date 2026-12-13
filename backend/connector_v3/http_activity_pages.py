"""Complete numeric-ID/offset scans and inventory-derived request sets.

All arguments are reconstructed from host observations. No guest-supplied
symbol list or progress marker can establish a complete activity source.
"""
from decimal import Decimal,localcontext
from typing import Literal

from pydantic import Field,model_validator

from ..adapters.package import canonical
from .schema import Strict,Name
from .errors import ConnectorError

CAPABILITY='http.activity_pages.v1'
MAX_CURSOR=9223372036854775807


class ScanPages(Strict):
    argument: Name
    size_parameter: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,59}$')
    kind: Literal['id','offset']
    id_field: Name | None = None

    @model_validator(mode='after')
    def roles(self):
        if (self.kind=='id')!=(self.id_field is not None):raise ValueError('ID cursor requires its source field')
        return self


class InventoryQueries(Strict):
    argument: Name
    scopes: list[Name] = Field(min_length=1,max_length=10)
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    suffix: str = Field(min_length=1,max_length=30,pattern=r'^[A-Z0-9]+$')
    exclude: list[str] = Field(default_factory=list,max_length=30)
    catalog_operation: Name
    catalog_field: Name
    row_field: Name
    max_items: int = Field(default=30,strict=True,ge=1,le=30)

    @model_validator(mode='after')
    def distinct(self):
        if (len(set(self.scopes))!=len(self.scopes) or len(set(self.exclude))!=len(self.exclude) or
                any(not 1<=len(asset)<=80 for asset in self.exclude)):raise ValueError('Invalid inventory query set')
        return self


def cursor(value):
    if type(value) is str:
        if (not value.isascii() or not value.isdigit() or len(value)>19 or
                len(value)>1 and value.startswith('0')):raise ConnectorError('INCOMPLETE')
        value=int(value)
    if type(value) is not int or not 0<=value<=MAX_CURSOR:raise ConnectorError('INCOMPLETE')
    return value


def validate(proof,manifest,method):
    from .http import HttpSpec
    active={name:rule for name,rule in proof.operations.items() if rule.scan_pages or rule.for_each}
    if not active:return
    if CAPABILITY not in manifest.required_host_capabilities or proof.activity is None:
        raise ValueError('Numeric activity scans require their declared capability and activity')
    sources={source.operation:source for source in proof.activity.sources}
    for name,rule in active.items():
        source=sources.get(name)
        if source is None or rule.scan_pages is None or rule.numbered_pages or rule.cursor_field or rule.windows:
            raise ValueError('Unbound activity scan')
        operation=manifest.operations[name];spec=HttpSpec.model_validate(operation.spec);scan=rule.scan_pages
        expected={scan.argument}
        if rule.activity_windows:expected.update((rule.activity_windows.start_argument,rule.activity_windows.end_argument))
        query=rule.for_each
        if query:expected.add(query.argument)
        if (len(expected)!=1+2*bool(rule.activity_windows)+bool(query) or set(operation.parameters)!=expected or
                set(spec.parameters.values())!=expected or len(spec.parameters)!=len(expected)):
            raise ValueError('Unverifiable scan arguments')
        field=operation.parameters[scan.argument]
        if field.type!='integer' or not field.required or field.minimum!=0 or field.maximum!=MAX_CURSOR or field.default is not None:
            raise ValueError('Invalid numeric cursor bounds')
        size=spec.constants.get(scan.size_parameter)
        if type(size) is not int or not 1<=size<=1000:raise ValueError('Fixed scan size required')
        fields=spec.rows[rule.rows].fields
        if not rule.unique or source.occurrences:raise ValueError('Scans require stable source event keys')
        if scan.id_field and (scan.id_field not in rule.unique or scan.id_field not in fields or
                fields[scan.id_field].optional or fields[scan.id_field].kind!='scalar'):
            raise ValueError('Numeric cursor must be a mandatory event key')
        if scan.id_field:
            expected_keys=[*([rule.for_each.row_field] if rule.for_each else []),scan.id_field]
            protected=[source.time,*([*source.exchange.model_dump().values()] if source.exchange else [source.asset,source.quantity]),*([source.side] if source.side else []),
                *([source.amount] if source.amount else []),*([source.status.field] if source.status else []),
                *(key for fee in source.fees or [] for key in (fee.asset,fee.quantity))]
            if rule.unique!=expected_keys or fields[scan.id_field].path in {fields[key].path for key in protected}:
                raise ValueError('ID cursor must identify a whole event independently of its financial fields')
        if rule.activity_windows:
            from .position_reconstruction import MAX_MILLISECONDS
            for key in (rule.activity_windows.start_argument,rule.activity_windows.end_argument):
                field=operation.parameters[key]
                if (field.type!='integer' or not field.required or field.minimum!=0 or field.maximum!=MAX_MILLISECONDS or
                        field.default is not None):raise ValueError('Invalid activity window bounds')
        if query:
            field=operation.parameters[query.argument]
            if (field.type!='string' or not field.required or field.default is not None or field.max_length>110 or
                    query.row_field not in rule.unique or query.row_field not in fields or
                    fields[query.row_field].optional or fields[query.row_field].kind!='scalar' or
                    set(query.scopes)!=set(proof.activity.scopes) or query.suffix!=proof.activity.quote_asset or
                    source.asset!=query.row_field or source.asset_suffix!=query.suffix):
                raise ValueError('Invalid inventory-derived query')
            catalog=proof.operations.get(query.catalog_operation)
            if (catalog is None or query.catalog_operation in active or catalog.rows is None or
                    catalog.unique!=[query.catalog_field] or catalog.windows or catalog.activity_windows or catalog.split_windows):
                raise ValueError('Independent fixed symbol catalog required')
            catalog_spec=HttpSpec.model_validate(manifest.operations[query.catalog_operation].spec)
            field=catalog_spec.rows[catalog.rows].fields.get(query.catalog_field)
            if field is None or field.optional or field.kind!='scalar':raise ValueError('Missing catalog symbol field')
            for scope in proof.activity.scopes:
                if query.catalog_operation not in proof.scopes[scope].evidence:raise ValueError('Missing catalog dependency')
            for scope in query.scopes:
                inventory=proof.scopes[scope]
                if inventory.positions or any(item.operation in active for item in inventory.inventory_sources()):
                    raise ValueError('Query dependencies must be complete fixed inventories')
        if any(condition.when_operation in active for candidate in proof.operations.values()
                for condition in [*candidate.checks,*candidate.row_checks]):
            raise ValueError('Scan metadata cannot control another assertion')


def queries(rule,proof,observed,*,budget=lambda:None):
    if not rule:return {'requests':[{}],'unavailable':[]}
    from .http_evidence import decimal
    from .instrument_evidence import normalize
    catalog=set()
    for row in observed[rule.catalog_operation]['rows']:
        budget();symbol=row[rule.catalog_field]
        if type(symbol) is not str or not 1<=len(symbol)<=110 or symbol in catalog:raise ConnectorError('EVIDENCE')
        catalog.add(symbol)
    assets=set()
    with localcontext() as exact:
        exact.prec=160
        for scope in rule.scopes:
            declaration=proof.scopes[scope]
            for source in declaration.inventory_sources():
                for row in observed[source.operation]['rows']:
                    budget();raw=row[source.symbol]
                    if type(raw) is not str or not 1<=len(raw)<=80:raise ConnectorError('EVIDENCE')
                    if sum((decimal(row[key]) for key in source.quantities),Decimal(0))==0:continue
                    identity,_=normalize(declaration,raw)
                    if identity['market']==rule.market and identity['symbol'] not in rule.exclude:assets.add(identity['symbol'])
    result=[{rule.argument:asset+rule.suffix} for asset in sorted(assets) if asset+rule.suffix in catalog]
    if len(result)>rule.max_items:raise ConnectorError('LIMIT')
    return {'requests':result,'unavailable':[{'asset':asset,'query':asset+rule.suffix}
        for asset in sorted(assets) if asset+rule.suffix not in catalog]}


def collect(name,rule,proof,manifest,observed,*,take,subject,receipts,acquired_at,budget,history_start=None,history_end=None):
    from .http_activity import intervals,source_time
    from .http_evidence import check
    from .position_reconstruction import milliseconds
    source=next(source for source in proof.activity.sources if source.operation==name)
    scan=rule.scan_pages;size=manifest.operations[name].spec['constants'][scan.size_parameter]
    query_set=queries(rule.for_each,proof,observed,budget=budget)
    rows=[];refs=[];metadata=[]
    for query in query_set['requests']:
        if rule.for_each:manifest.operations[name].parameters[rule.for_each.argument].check_value(query[rule.for_each.argument])
        for interval in intervals(proof.activity,rule.activity_windows,history_end if history_end is not None else milliseconds(acquired_at),start=history_start):
            next_id=0;seen=set();numeric_ids=set();meta=None
            for _ in range(rule.max_pages):
                arguments={**query,scan.argument:next_id}
                if interval:arguments.update({rule.activity_windows.start_argument:interval[0],rule.activity_windows.end_argument:interval[1]})
                ref,data=take(name,arguments);refs.append(ref)
                if rule.subject and str(data[rule.subject])!=subject:raise ConnectorError('IDENTITY')
                current={key:value for key,value in data.items() if key!=rule.rows}
                check(current,rule.checks,observed)
                if meta is not None and canonical(current)!=canonical(meta):raise ConnectorError('INCOMPLETE')
                meta=current;batch=data[rule.rows]
                if not isinstance(batch,list) or len(batch)>size:raise ConnectorError('INCOMPLETE')
                if len(rows)+len(batch)>10000:raise ConnectorError('LIMIT')
                highest=-1
                for row in batch:
                    budget();check(row,rule.row_checks,observed)
                    keys=[row[key] for key in rule.unique]
                    if any(type(key) not in (str,int) or key=='' for key in keys):raise ConnectorError('INCOMPLETE')
                    key=canonical(keys)
                    if key in seen:raise ConnectorError('INCOMPLETE')
                    seen.add(key)
                    if rule.for_each and row[rule.for_each.row_field]!=query[rule.for_each.argument]:raise ConnectorError('EVIDENCE')
                    at=source_time(source,row[source.time])
                    if at>milliseconds(receipts[ref]['at']) or interval and not interval[0]<=at<=interval[1]:raise ConnectorError('EVIDENCE')
                    if scan.kind=='id':
                        ident=cursor(row[scan.id_field])
                        if ident<next_id or ident in numeric_ids:raise ConnectorError('INCOMPLETE')
                        numeric_ids.add(ident)
                        highest=max(highest,ident)
                rows.extend(batch)
                if len(batch)<size:break
                next_id=highest+1 if scan.kind=='id' else next_id+size
                if next_id>MAX_CURSOR:raise ConnectorError('LIMIT')
            else:raise ConnectorError('INCOMPLETE')
            metadata.append(meta)
    return {'metadata':metadata,'rows':rows,'refs':refs,'queries':query_set}
