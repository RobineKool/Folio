"""Reconstruct quantity portfolios from all host-owned API receipts.

Publisher rules define financial semantics; only the host determines which
requests actually happened, validates complete pagination and repeated reads,
and compares the reconstructed inventory with the Wasm candidate.
"""
from decimal import Decimal, localcontext
import re
import time
from typing import Literal

from pydantic import Field, model_validator, model_serializer

from ..adapters.package import canonical
from .errors import ConnectorError
from .http import HttpSpec, PARAMETER, select
from .schema import Strict, Name, Result, Identity, Batch, CandidateHolding, money_string
from ..models import Category
from .instrument_evidence import Instrument,InstrumentPrefix,Code,enabled as instrument_mapping,normalize as normalize_instrument,policy as instrument_policy,CAPABILITY as INSTRUMENTS
from .position_reconstruction import TimeWindows,PositionReconstruction
from .http_activity import HttpActivity,ActivityWindows
from .http_activity_pages import ScanPages,InventoryQueries
from .http_activity_split import SplitWindows
from .position_quotes import QuantityQuote


class ApiCondition(Strict):
    field: str = Field(min_length=1,max_length=200)
    kind: Literal['one_of','zero','equal_decimal']
    values: list[str | int | bool | None] = Field(default_factory=list,max_length=30)
    other: str = Field(default='',max_length=200)
    when_operation: Name | None = None
    when_field: str = Field(default='',max_length=200)
    when_values: list[str | int | bool | None] = Field(default_factory=list,max_length=20)

    @model_validator(mode='after')
    def valid(self):
        if self.kind=='one_of' and not self.values or self.kind=='equal_decimal' and not self.other:
            raise ValueError('Missing assertion')
        if bool(self.when_operation)!=bool(self.when_field) or bool(self.when_operation)!=bool(self.when_values):
            raise ValueError('Incomplete assertion condition')
        return self


class ApiRowCondition(ApiCondition):
    kind: Literal['one_of','zero','equal_decimal','zero_or_empty']


class NumberedPages(Strict):
    argument: Name
    total_field: Name
    size_parameter: str = Field(pattern=PARAMETER,max_length=60)
    first: int = Field(default=1,strict=True,ge=0,le=1)
    page_field: Name | None = None


class ApiAccrual(Strict):
    quantity: Name
    counter: Name

    @model_validator(mode='after')
    def valid(self):
        if self.quantity==self.counter:raise ValueError('Accrual needs independent source fields')
        return self


class ApiOperation(Strict):
    rows: Name | None = None
    checks: list[ApiCondition] = Field(default_factory=list,max_length=50)
    row_checks: list[ApiRowCondition] = Field(default_factory=list,max_length=50)
    subject: Name | None = None
    cursor_field: Name | None = None
    cursor_argument: Name | None = None
    numbered_pages: NumberedPages | None = None
    max_pages: int = Field(default=1,ge=1,le=100)
    unique: list[Name] = Field(default_factory=list,max_length=10)
    # Market-valued, mutually reconciled metadata only. Inventory, identity,
    # pagination and guard-control fields can never be excluded from repeat checks.
    variable_fields: list[Name] = Field(default_factory=list,max_length=10)
    accruals: list[ApiAccrual] = Field(default_factory=list,max_length=10)
    windows: TimeWindows | None = None
    activity_windows: ActivityWindows | None = None
    scan_pages: ScanPages | None = None
    for_each: InventoryQueries | None = None
    split_windows: SplitWindows | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.accruals:value.pop('accruals',None)
        if self.windows is None:value.pop('windows',None)
        if self.activity_windows is None:value.pop('activity_windows',None)
        if self.scan_pages is None:value.pop('scan_pages',None)
        if self.for_each is None:value.pop('for_each',None)
        if self.split_windows is None:value.pop('split_windows',None)
        return value

    @model_validator(mode='after')
    def valid(self):
        if (bool(self.cursor_field)!=bool(self.cursor_argument) or
                sum(bool(rule) for rule in (self.cursor_field,self.numbered_pages,self.scan_pages,self.split_windows))>1 or
                not any((self.cursor_field,self.numbered_pages,self.scan_pages)) and self.max_pages!=1):
            raise ValueError('Invalid pagination')
        if self.numbered_pages and not self.rows:raise ValueError('Numbered pages require rows')
        if self.row_checks and not self.rows or self.unique and not self.rows:
            raise ValueError('Row assertions without rows')
        if len(set(self.variable_fields))!=len(self.variable_fields):raise ValueError('Duplicate variable field')
        fields=[f for pair in self.accruals for f in (pair.quantity,pair.counter)]
        if len(set(fields))!=len(fields) or self.accruals and (not self.rows or not self.unique):
            raise ValueError('Accrual requires disjoint fields and identified rows')
        if self.windows and not self.numbered_pages:raise ValueError('Position windows require complete numbered pages')
        if self.activity_windows and not (self.numbered_pages or self.scan_pages or self.split_windows):raise ValueError('Activity windows require complete pages')
        if self.windows and self.activity_windows:raise ValueError('Distinct history roles required')
        if self.for_each and not self.scan_pages:raise ValueError('Inventory queries require complete scans')
        return self


class ApiCatalog(Strict):
    operation: Name
    key: Name
    row_key: Name
    symbol: Name
    checks: list[ApiCondition] = Field(default_factory=list,max_length=20)


class ApiQuantitySource(Strict):
    operation: Name
    symbol: Name
    quantities: list[Name] = Field(min_length=1,max_length=10)
    catalog: ApiCatalog | None = None
    group: Name | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.group is None:value.pop('group',None)
        return value

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.quantities))!=len(self.quantities):raise ValueError('Repeated quantity component')
        return self


class ApiScope(Strict):
    operation: Name | None = None
    evidence: list[Name] = Field(min_length=1,max_length=30)
    symbol: Name | None = None
    quantity: Name | None = None
    unique: list[Name] = Field(default_factory=list,max_length=10)
    sources: list[ApiQuantitySource] = Field(default_factory=list,max_length=10)
    aggregate: bool = False
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    unknown_market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    category: Category
    assets: dict[str,str] = Field(default_factory=dict,max_length=300)
    instruments: dict[Code,Instrument] = Field(default_factory=dict,max_length=300)
    instrument_prefixes: list[InstrumentPrefix] = Field(default_factory=list,max_length=20)
    warnings: list[str] = Field(default_factory=list,max_length=12)
    catalog: ApiCatalog | None = None
    positions: PositionReconstruction | None = None
    include_markets: list[str] = Field(default_factory=list,max_length=20)
    exclude_markets: list[str] = Field(default_factory=list,max_length=20)
    quote: QuantityQuote | None = None

    @model_validator(mode='after')
    def valid(self):
        if self.positions:
            if (self.sources or self.unique or self.aggregate or self.assets or instrument_mapping(self) or self.quote or self.include_markets or self.exclude_markets or
                    any(v is not None for v in (self.operation,self.symbol,self.quantity,self.catalog))):
                raise ValueError('Position reconstruction replaces quantity sources')
            return self
        if self.include_markets or self.exclude_markets:
            if (not instrument_mapping(self) or bool(self.include_markets)==bool(self.exclude_markets) or
                    len(set(self.include_markets))!=len(self.include_markets) or len(set(self.exclude_markets))!=len(self.exclude_markets) or
                    any(not re.fullmatch(r'[a-z][a-z0-9_]{0,29}',m) for m in [*self.include_markets,*self.exclude_markets])):
                raise ValueError('Filters require mapped inventories and one distinct market selector')
        if instrument_mapping(self):
            if self.assets or not self.sources:raise ValueError('Instrument rules require explicit sources and replace legacy assets')
            selectors=[canonical(p.selector()) for p in self.instrument_prefixes]
            if len(set(selectors))!=len(selectors):raise ValueError('Duplicate instrument selector')
        if self.sources:
            if any(v is not None for v in (self.operation,self.symbol,self.quantity,self.catalog)) or self.unique:
                raise ValueError('Mixed quantity source modes')
            if len({s.operation for s in self.sources})!=len(self.sources):raise ValueError('Repeated quantity source')
        elif self.operation is None or self.symbol is None or self.quantity is None or not self.unique:
            raise ValueError('Missing quantity source')
        return self

    def inventory_sources(self):
        if self.positions:return []
        return self.sources or [ApiQuantitySource(operation=self.operation,symbol=self.symbol,
            quantities=[self.quantity],catalog=self.catalog)]

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.instruments:value.pop('instruments',None)
        if not self.instrument_prefixes:value.pop('instrument_prefixes',None)
        if self.positions is None:value.pop('positions',None)
        if not self.include_markets:value.pop('include_markets',None)
        if not self.exclude_markets:value.pop('exclude_markets',None)
        if self.quote is None:value.pop('quote',None)
        return value


def quantity_wire(spec):
    """Same request under another operation/projection name is not a new source."""
    value=spec.model_dump(mode='json',exclude={'fields','rows','max_bytes'})
    value['parameters']=sorted(spec.parameters)
    value['headers']={name.lower():v for name,v in value['headers'].items()}
    for field in ('key_header','signature_header','timestamp_header'):
        value['auth'][field]=value['auth'][field].lower()
    for field in ('clock_recovery','external_clock'):value['auth'].pop(field,None)
    return canonical(value)


class HttpPortfolioProof(Strict):
    kind: Literal['http_portfolio']
    identity_operation: Name
    identity_field: Name
    identity_checks: list[ApiCondition] = Field(min_length=1,max_length=20)
    operations: dict[Name,ApiOperation] = Field(min_length=1,max_length=40)
    scopes: dict[Name,ApiScope] = Field(min_length=1,max_length=10)
    # Fixed protocol requirement: independent reads on both sides of inventory.
    repeat_inventory: Literal[True] = True
    activity: HttpActivity | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.activity is None:value.pop('activity',None)
        return value


def validate(proof,manifest,method):
    value=HttpPortfolioProof.model_validate(proof)
    from .http_activity import validate as validate_activity
    validate_activity(value.activity,value,manifest,method)
    from .http_activity_pages import validate as validate_scans
    validate_scans(value,manifest,method)
    from .http_activity_split import validate as validate_splits
    validate_splits(value,manifest,method)
    api_operations={n for n in method.operations if manifest.operations[n].capability=='http.request'}
    from .position_quotes import operations as quote_operations
    quotes=quote_operations(proof)
    if (set(value.scopes)!=set(method.scopes) or set(value.operations)|{value.identity_operation}|quotes!=api_operations or
            quotes&({value.identity_operation}|set(value.operations))):
        raise ValueError('Incomplete API coverage')
    for name in method.operations:
        if manifest.operations[name].capability.startswith('checkpoint.'):continue
        if manifest.operations[name].capability=='portfolio.baseline.read':continue
        if name in quotes:continue
        if manifest.operations[name].capability!='http.request':raise ValueError('Not HTTP')
        spec=HttpSpec.model_validate(manifest.operations[name].spec)
        if name==value.identity_operation:
            if spec.auth.kind=='none' or value.identity_field not in spec.fields:raise ValueError('Identity requires authenticated evidence')
            if spec.parameters:raise ValueError('Identity request cannot choose account')
        else:
            rule=value.operations[name]
            if rule.rows and rule.rows not in spec.rows:raise ValueError('Missing rows')
            if rule.cursor_field and (rule.cursor_field not in spec.fields or set(manifest.operations[name].parameters)!={rule.cursor_argument}):
                raise ValueError('Missing cursor')
            for condition in rule.row_checks:
                if condition.kind!='zero_or_empty':continue
                field=spec.rows[rule.rows].fields.get(condition.field)
                if ('http.conditional_empty.v1' not in manifest.required_host_capabilities or
                        not field or field.optional or field.kind!='scalar' or
                        not condition.when_operation or condition.when_operation==name):
                    raise ValueError('Conditional empty requires a mandatory scalar and independent mode')
                control=HttpSpec.model_validate(manifest.operations[condition.when_operation].spec).fields.get(condition.when_field)
                if not control or control.optional or control.kind!='scalar':
                    raise ValueError('Conditional empty requires a mandatory control field')
            numbered=rule.numbered_pages
            if numbered:
                if 'http.numbered_pages.v1' not in manifest.required_host_capabilities:raise ValueError('Missing capability version')
                arguments=manifest.operations[name].parameters
                expected={numbered.argument}
                window_rule=rule.windows or rule.activity_windows
                if window_rule:expected.update((window_rule.start_argument,window_rule.end_argument))
                if (len(expected)!=(3 if window_rule else 1) or set(arguments)!=expected or set(spec.parameters.values())!=expected or
                        len(spec.parameters)!=len(expected) or
                        numbered.size_parameter not in spec.constants):raise ValueError('Unverifiable numbered request')
                if window_rule:
                    from .position_reconstruction import CAPABILITY,MAX_MILLISECONDS
                    if rule.windows and CAPABILITY not in manifest.required_host_capabilities:raise ValueError('Missing position history capability')
                    for argument in (window_rule.start_argument,window_rule.end_argument):
                        field=arguments[argument]
                        if field.type!='integer' or not field.required or field.minimum!=0 or field.maximum!=MAX_MILLISECONDS:
                            raise ValueError('Invalid history timestamp argument')
                parameter=arguments[numbered.argument];size=spec.constants[numbered.size_parameter]
                if (parameter.type!='integer' or not parameter.required or parameter.minimum>numbered.first or
                        parameter.maximum<numbered.first+rule.max_pages-1 or type(size) is not int or not 1<=size<=1000):
                    raise ValueError('Invalid numbered request bounds')
                counters=[numbered.total_field,*([numbered.page_field] if numbered.page_field else [])]
                if (len(set(counters))!=len(counters) or rule.subject in counters or
                        any(f not in spec.fields or spec.fields[f].optional or spec.fields[f].kind!='scalar' for f in counters)):
                    raise ValueError('Invalid numbered response counters')
                row_fields=spec.rows[rule.rows].fields
                if not rule.unique and not (value.activity and any(s.operation==name and s.occurrences for s in value.activity.sources)):
                    raise ValueError('Numbered pages require identified rows')
                if any(f not in row_fields or row_fields[f].optional or row_fields[f].kind!='scalar' for f in rule.unique):
                    raise ValueError('Numbered pages require stable row keys')
                if numbered.page_field and any(c.field.split('.')[0]==numbered.page_field or c.other.split('.')[0]==numbered.page_field
                        for c in rule.checks):raise ValueError('Page echo is checked independently')
                if numbered.page_field and any(c.when_operation==name and c.when_field.split('.')[0]==numbered.page_field
                        for op in value.operations.values() for c in [*op.checks,*op.row_checks]):
                    raise ValueError('Page echo cannot control assertions')
            if not rule.cursor_field and not numbered and not rule.scan_pages and not rule.split_windows and spec.parameters:raise ValueError('Unverifiable request parameters')
            if rule.variable_fields:
                if 'http.variable_fields.v1' not in manifest.required_host_capabilities:raise ValueError('Missing capability version')
                changing=set(rule.variable_fields)
                reconciled=set()
                for condition in rule.checks:
                    if (condition.kind=='equal_decimal' and condition.field!=condition.other
                            and {condition.field,condition.other}<=changing):
                        reconciled.update((condition.field,condition.other))
                    elif condition.field in changing or condition.other in changing:
                        raise ValueError('Variable field requires a complete equality pair')
                protected={rule.subject,rule.cursor_field}
                if numbered:protected.update((numbered.total_field,numbered.page_field))
                if changing!=reconciled or changing & protected:
                    raise ValueError('Unreconciled or identity variable field')
                if any(f not in spec.fields or spec.fields[f].kind!='scalar' for f in changing):
                    raise ValueError('Variable field is not scalar metadata')
                if any(c.when_operation==name and c.when_field.split('.')[0] in changing
                       for op in value.operations.values() for c in [*op.checks,*op.row_checks]):
                    raise ValueError('Variable field controls an assertion')
        if any(c.when_operation for c in value.identity_checks):raise ValueError('Conditional identity checks')
    for name,rule in value.operations.items():
        if not rule.accruals:continue
        if 'http.accrual.v1' not in manifest.required_host_capabilities or name==value.identity_operation:
            raise ValueError('Missing accrual capability or invalid framing')
        spec=HttpSpec.model_validate(manifest.operations[name].spec)
        fields=spec.rows[rule.rows].fields
        sources=[s for scope in value.scopes.values() for s in scope.inventory_sources() if s.operation==name]
        if not sources:raise ValueError('Accrual must explain inventory')
        identifying={*rule.unique,*(s.symbol for s in sources),*(s.catalog.row_key for s in sources if s.catalog)}
        protected={fields[f].path for f in identifying}
        paths=[]
        for pair in rule.accruals:
            if (any(pair.quantity not in s.quantities or pair.counter in s.quantities for s in sources) or
                    {pair.quantity,pair.counter}&identifying or
                    any(f not in fields or fields[f].optional or fields[f].kind!='scalar' for f in (pair.quantity,pair.counter))):
                raise ValueError('Accrual needs mandatory quantity and separate counter')
            paths.extend(fields[f].path for f in (pair.quantity,pair.counter))
        if len(paths)!=len(set(paths)) or set(paths)&protected:raise ValueError('Aliased accrual field')
    for scope,rule in value.scopes.items():
        if manifest.scopes[scope].kind!='quantity' or set(rule.evidence)-value.operations.keys():
            raise ValueError('Invalid scope evidence')
        if len(rule.evidence)!=len(set(rule.evidence)):raise ValueError('Duplicate dependencies')
        from .position_reconstruction import validate as validate_positions
        validate_positions(rule,scope,manifest,method,value)
        if (rule.include_markets or rule.exclude_markets) and 'http.inventory_filters.v1' not in manifest.required_host_capabilities:
            raise ValueError('Missing inventory filter capability')
        if rule.quote:
            from .position_quotes import validate as validate_quote,QUANTITY_CAPABILITY
            if QUANTITY_CAPABILITY not in manifest.required_host_capabilities or len(rule.inventory_sources())!=1:
                raise ValueError('Quantity quotes need a single independently verified inventory')
            validate_quote(rule.quote,manifest,method,manifest.operations[rule.inventory_sources()[0].operation],scope)
        if rule.sources and 'http.quantity_sources.v1' not in manifest.required_host_capabilities:raise ValueError('Missing capability version')
        if instrument_mapping(rule) and INSTRUMENTS not in manifest.required_host_capabilities:raise ValueError('Missing instrument capability')
        requests=set()
        for source in rule.inventory_sources():
            if source.group and 'portfolio.representations.v1' not in manifest.required_host_capabilities:
                raise ValueError('Missing representation capability')
            if source.operation not in rule.evidence:raise ValueError('Missing inventory source')
            source_rule=value.operations[source.operation]
            if source_rule.rows is None:raise ValueError('Missing inventory')
            catalog=source.catalog
            if catalog and catalog.operation not in rule.evidence:raise ValueError('Missing catalog')
            if not rule.sources:continue
            if source.operation==value.identity_operation or catalog and catalog.operation==value.identity_operation:
                raise ValueError('Identity framing cannot replace an inventory or catalog operation')
            spec=HttpSpec.model_validate(manifest.operations[source.operation].spec)
            wire=quantity_wire(spec)
            if wire in requests:raise ValueError('Aliased quantity source request')
            requests.add(wire)
            keys=source_rule.unique
            fields=spec.rows[source_rule.rows].fields
            identifying=[source.symbol,*keys,*([catalog.row_key] if catalog else [])]
            required=[*source.quantities,*identifying]
            if (not keys or len(set(keys))!=len(keys) or set(source.quantities)&set(identifying) or
                    any(f not in fields or fields[f].optional or fields[f].kind!='scalar' for f in required)):
                raise ValueError('Quantity sources require mandatory scalar components and row keys')
            paths=[fields[f].path for f in source.quantities]
            if len(set(paths))!=len(paths) or set(paths)&{fields[f].path for f in identifying}:
                raise ValueError('Aliased quantity component projection')
            if catalog:
                catalog_rule=value.operations[catalog.operation]
                if catalog_rule.rows is None:raise ValueError('Missing catalog rows')
                catalog_spec=HttpSpec.model_validate(manifest.operations[catalog.operation].spec)
                fields=catalog_spec.rows[catalog_rule.rows].fields
                if any(f not in fields or fields[f].optional or fields[f].kind!='scalar' for f in (catalog.key,catalog.symbol)):
                    raise ValueError('Missing catalog key or symbol')
                if any(c.when_operation and c.when_operation not in rule.evidence for c in catalog.checks):
                    raise ValueError('Missing catalog condition dependency')
        for name in rule.evidence:
            for condition in [*value.operations[name].checks,*value.operations[name].row_checks]:
                if condition.when_operation and condition.when_operation not in rule.evidence:raise ValueError('Missing condition dependency')
        for relation in [*manifest.scopes[scope].representations,*manifest.scopes[scope].representation_prefixes]:
            target=value.scopes[relation.target_scope]
            if relation.group and relation.group not in {s.group for s in target.inventory_sources()}:
                raise ValueError('Missing representation quantity group')
    for name,rule in value.operations.items():
        if rule.windows:
            if (not any(s.positions and s.positions.operation==name for s in value.scopes.values()) or
                    any(name in s.evidence and (not s.positions or s.positions.operation!=name) for s in value.scopes.values())):
                raise ValueError('Unbound history window operation')
            if any(c.when_operation==name for op in value.operations.values() for c in [*op.checks,*op.row_checks]):
                raise ValueError('Window metadata cannot control another assertion')
    return value


def decimal(value):
    if not isinstance(value,str):raise ConnectorError('EVIDENCE')
    try:
        money_string(value)
        result=Decimal(value)
        if result<0:raise ValueError('Negative quantity')
        return result
    except Exception:raise ConnectorError('EVIDENCE') from None


def check(source,conditions,observed):
    for condition in conditions:
        if condition.when_operation:
            actual=select(observed[condition.when_operation]['metadata'],condition.when_field)
            if not any(type(actual) is type(v) and actual==v for v in condition.when_values):continue
        actual=select(source,condition.field)
        if condition.kind=='one_of':valid=any(type(actual) is type(v) and actual==v for v in condition.values)
        elif condition.kind=='zero':valid=decimal(actual)==0
        elif condition.kind=='zero_or_empty':valid=actual=='' or decimal(actual)==0
        else:valid=decimal(actual)==decimal(select(source,condition.other))
        if not valid:raise ConnectorError('EVIDENCE')


def page_counter(value):
    # Exact integers or canonical decimal strings only; never bools, floats,
    # signs, whitespace, leading zeroes or unbounded integer conversion.
    if type(value) is str:
        if not value.isascii() or not value.isdigit() or len(value)>5 or str(int(value))!=value:
            raise ConnectorError('INCOMPLETE')
        value=int(value)
    if type(value) is not int or value<0:raise ConnectorError('INCOMPLETE')
    if value>10000:raise ConnectorError('LIMIT')
    return value


def check_accruals(rule,first,second,*,budget=lambda:None):
    """Only exact positive growth explained by an independent cumulative counter.

    Every other observed field and row membership still undergoes the original
    repeat comparison. No tolerances, rate estimates or cross-row offsets.
    """
    if not rule.accruals:return
    def index(rows):
        result={}
        for row in rows:
            budget();keys=[row[n] for n in rule.unique]
            if any(type(k) not in (str,int) or k=='' for k in keys):raise ConnectorError('INCOMPLETE')
            key=canonical(keys)
            if key in result:raise ConnectorError('INCOMPLETE')
            result[key]=row
        return result
    a,b=index(first),index(second)
    if a.keys()!=b.keys():raise ConnectorError('INCOMPLETE')
    with localcontext() as context:
        context.prec=160
        for key in a:
            for pair in rule.accruals:
                budget()
                q0,q1=decimal(a[key][pair.quantity]),decimal(b[key][pair.quantity])
                c0,c1=decimal(a[key][pair.counter]),decimal(b[key][pair.counter])
                if q1<q0 or c1<c0 or q1-q0!=c1-c0:raise ConnectorError('INCOMPLETE')


def collect_fixed(name,value,manifest,basis,output,take,subject,activity_sources,budget,activity,*,history_start=None,history_end=None):
    from .position_reconstruction import windows,timestamp,milliseconds
    rule=value.operations[name];rows=[];metadata=None;refs=[]
    numbered=rule.numbered_pages
    size=manifest.operations[name].spec['constants'][numbered.size_parameter] if numbered else None
    from .http_activity import intervals as activity_intervals
    intervals=(windows(basis['start'],basis['end'],rule.windows.seconds) if rule.windows else
        activity_intervals(activity,rule.activity_windows,history_end if history_end is not None else milliseconds(output.acquired_at),start=history_start) if rule.activity_windows else [None])
    window_metadata=[]
    position=value.scopes[basis['scope']].positions if rule.windows else None
    for interval in intervals:
        window_rows=[];window_meta=None;cursor='';visited=set();unique=set()
        for page in range(rule.max_pages):
            arguments=({numbered.argument:numbered.first+page} if numbered else
                       {rule.cursor_argument:cursor} if rule.cursor_argument else {})
            window_rule=rule.windows or rule.activity_windows
            if interval:arguments.update({window_rule.start_argument:interval[0],window_rule.end_argument:interval[1]})
            ref,data=take(name,arguments);refs.append(ref)
            if rule.subject and str(data[rule.subject])!=subject:raise ConnectorError('IDENTITY')
            meta={k:v for k,v in data.items() if k not in (rule.rows,rule.cursor_field,numbered.page_field if numbered else None)}
            if window_meta is not None and canonical(window_meta)!=canonical(meta):raise ConnectorError('INCOMPLETE')
            window_meta=meta
            batch=data[rule.rows] if rule.rows else []
            if not isinstance(batch,list) or len(rows)+len(window_rows)+len(batch)>10000:raise ConnectorError('LIMIT')
            if numbered:
                total=page_counter(data[numbered.total_field])
                if (total>size*rule.max_pages or
                        numbered.page_field and page_counter(data[numbered.page_field])!=numbered.first+page or
                        len(batch)!=min(size,max(0,total-len(window_rows)))):raise ConnectorError('INCOMPLETE')
            for row in batch:
                budget()
                keys=[row[n] for n in rule.unique]
                if numbered and any(type(key) not in (str,int) or key=='' for key in keys):raise ConnectorError('INCOMPLETE')
                key=canonical(keys) if rule.unique else canonical(row)
                if rule.windows:
                    if (not interval[0]<=timestamp(row[position.executed_at])<=interval[1] or
                            timestamp(row[position.updated_at])>milliseconds(output.receipts[ref]['at'])):
                        raise ConnectorError('EVIDENCE')
                else:
                    source=activity_sources.get(name)
                    from .http_activity import source_time
                    if source and (source_time(source,row[source.time])>milliseconds(output.receipts[ref]['at']) or
                            interval and not interval[0]<=source_time(source,row[source.time])<=interval[1]):
                        raise ConnectorError('EVIDENCE')
                    if key in unique and not (source and source.occurrences):raise ConnectorError('INCOMPLETE')
                unique.add(key)
            window_rows.extend(batch)
            if numbered:
                if len(window_rows)==total:break
                continue
            if not rule.cursor_field:break
            cursor=data[rule.cursor_field]
            if cursor in ('',None):break
            if not isinstance(cursor,str) or len(cursor)>500 or cursor in visited or not batch:raise ConnectorError('INCOMPLETE')
            visited.add(cursor)
        else:raise ConnectorError('INCOMPLETE')
        rows.extend(window_rows);window_metadata.append(window_meta)
    metadata=window_metadata if rule.windows or rule.activity_windows else window_metadata[0]
    return {'metadata':metadata,'rows':rows,'refs':refs}


def reconstruct(proof,manifest,output,*,cancel=None):
    deadline=min(output.deadline or float('inf'),time.monotonic()+30)
    def budget():
        if cancel is not None and cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
    budget()
    value=validate(proof,manifest,manifest.methods[output.method])
    supplied=Result.model_validate(output.result)
    selected=[s for s in value.scopes if s in {b.scope for b in supplied.batches}]
    if set(selected)!={b.scope for b in supplied.batches} or supplied.history:raise ConnectorError('EVIDENCE')
    required=sorted({n for s in selected for n in value.scopes[s].evidence})
    activity=value.activity if value.activity and set(selected)&set(value.activity.scopes) else None
    if activity and not set(activity.scopes)<=set(selected):raise ConnectorError('EVIDENCE')
    activity_sources={s.operation:s for s in activity.sources} if activity else {}
    from .position_reconstruction import baseline,windows,timestamp,milliseconds,holding_rows
    basis=baseline(value,manifest,manifest.methods[output.method],selected,output)
    receipts=[(ref,r) for ref,r in output.receipts.items() if manifest.operations[r['operation']].capability=='http.request'];index=0

    def take(name,arguments):
        nonlocal index
        budget()
        if index>=len(receipts):raise ConnectorError('INCOMPLETE')
        ref,receipt=receipts[index];index+=1
        if receipt['operation']!=name or canonical(receipt.get('arguments',{}))!=canonical(arguments):raise ConnectorError('EVIDENCE')
        data=receipt['data']
        if not isinstance(data.get('response'),dict) or not isinstance(data.get('response_hash'),str) or len(data['response_hash'])!=64:
            raise ConnectorError('EVIDENCE')
        return ref,data['response']

    first_ref,identity=take(value.identity_operation,{})
    check(identity,value.identity_checks,{})
    subject=identity[value.identity_field]
    if type(subject) not in (str,int) or not str(subject) or len(str(subject))>200:raise ConnectorError('IDENTITY')
    subject=str(subject)
    runs=[];anchors=[]
    temporal=bool(activity and activity.costs and activity.costs.temporal)
    activity_names={source.operation for source in activity.sources} if temporal else set()
    for _ in range(2):
        observed={}
        # Collect before conditional assertions, so operation names don't encode
        # dependency ordering and publishers cannot hide absent dependencies.
        fixed=[name for name in required if name not in activity_names and not (value.operations[name].scan_pages or value.operations[name].split_windows)]
        scans=[name for name in required if name in activity_names or value.operations[name].scan_pages or value.operations[name].split_windows]
        for name in fixed:
            observed[name]=collect_fixed(name,value,manifest,basis,output,take,subject,activity_sources,budget,activity)
        if temporal:
            anchor=max(milliseconds(output.receipts[ref]['at']) for name in fixed for ref in observed[name]['refs'])
            if anchor<milliseconds(output.acquired_at) or anchors and anchor<anchors[0]:raise ConnectorError('EVIDENCE')
            anchors.append(anchor)
        # Query sets can only use complete fixed inventories and their catalogs.
        # Check those assertions before consuming any derived request receipt.
        if scans:
            for name in fixed:
                rule=value.operations[name];data=observed[name]
                for metadata in data['metadata'] if rule.windows or rule.activity_windows else [data['metadata']]:check(metadata,rule.checks,observed)
                for row in data['rows']:budget();check(row,rule.row_checks,observed)
            from .http_activity_pages import collect as scan_activity
            from .http_activity_split import collect as split_activity
            for name in scans:
                rule=value.operations[name]
                limits={'history_start':max(0,anchors[0]-activity.lookback_days*86400000),'history_end':anchors[-1]} if temporal else {}
                if not rule.scan_pages and not rule.split_windows:
                    observed[name]=collect_fixed(name,value,manifest,basis,output,take,subject,activity_sources,budget,activity,**limits)
                else:
                    collect_activity=scan_activity if rule.scan_pages else split_activity
                    observed[name]=collect_activity(name,rule,value,manifest,observed,take=take,
                        subject=subject,receipts=output.receipts,acquired_at=output.acquired_at,budget=budget,**limits)
        for name in required:
            rule=value.operations[name];data=observed[name]
            for metadata in data['metadata'] if rule.windows or rule.activity_windows or rule.scan_pages or rule.split_windows else [data['metadata']]:check(metadata,rule.checks,observed)
            for row in data['rows']:
                budget();check(row,rule.row_checks,observed)
        runs.append(observed)
    final_ref,last_identity=take(value.identity_operation,{})
    check(last_identity,value.identity_checks,{})
    if str(last_identity[value.identity_field])!=subject:raise ConnectorError('IDENTITY')
    if index!=len(receipts):raise ConnectorError('EVIDENCE')
    for name in required:check_accruals(value.operations[name],runs[0][name]['rows'],runs[1][name]['rows'],budget=budget)
    temporal_proof=None
    if temporal:
        from .pooled_temporal import compare as compare_temporal
        temporal_proof=compare_temporal(activity,value,runs,anchors,budget=budget)
    def state(run):
        return {n:{'metadata':canonical(d['metadata'] if value.operations[n].windows or value.operations[n].activity_windows or value.operations[n].scan_pages or value.operations[n].split_windows else {k:v for k,v in d['metadata'].items() if k not in value.operations[n].variable_fields}),
                   'queries':canonical(d.get('queries',{})),
                   'split_states':canonical(d.get('split_states',[])),
                   'rows':sorted(canonical({k:v for k,v in r.items() if k not in
                       {f for pair in value.operations[n].accruals for f in (pair.quantity,pair.counter)}}) for r in d['rows'])} for n,d in run.items()}
    a,b=state(runs[0]),state(runs[1])
    if temporal:
        for name in activity_names:a.pop(name);b.pop(name)
    if a!=b:raise ConnectorError('INCOMPLETE')
    batches=[]
    for scope in selected:
        rule=value.scopes[scope];quantities={};groups={}
        if rule.positions:
            holdings,audit=holding_rows(rule.positions,rule,basis,runs[1][rule.positions.operation]['rows'],budget=budget)
            refs=[basis['ref'],*(ref for name in rule.evidence for ref in runs[1][name]['refs'])]
            batch=Batch(scope=scope,kind='quantity',as_of=output.acquired_at,timestamp_kind='retrieved',holdings=holdings,
                evidence=refs,empty_evidence=refs[-1] if not holdings else None,warnings=rule.warnings)
            batch._position_reconstruction=audit;batches.append(batch)
            continue
        with localcontext() as context:
            # Wire amounts have at most 72 characters. Even opposite endpoint
            # scales plus 10 sources * 10,000 rows * 10 components fit 160 digits.
            context.prec=160 if rule.sources else 80
            for source in rule.inventory_sources():
                seen=set();catalog={};catalog_rule=source.catalog
                if catalog_rule:
                    for row in runs[1][catalog_rule.operation]['rows']:
                        budget();key=row[catalog_rule.key]
                        if not isinstance(key,str) or not key or key in catalog:raise ConnectorError('EVIDENCE')
                        catalog[key]=row
                keys=value.operations[source.operation].unique if rule.sources else rule.unique
                for row in runs[1][source.operation]['rows']:
                    budget();identifiers=[row[n] for n in keys]
                    if rule.sources and any(type(k) not in (str,int) or k=='' for k in identifiers):raise ConnectorError('INCOMPLETE')
                    key=canonical(identifiers)
                    if key in seen:raise ConnectorError('INCOMPLETE')
                    seen.add(key)
                    symbol=row[source.symbol];amount=sum((decimal(row[f]) for f in source.quantities),Decimal(0))
                    if not isinstance(symbol,str) or not symbol or len(symbol)>80:raise ConnectorError('EVIDENCE')
                    if catalog_rule:
                        product=catalog.get(row[catalog_rule.row_key])
                        if product is None or product[catalog_rule.symbol]!=symbol:raise ConnectorError('EVIDENCE')
                        check(product,catalog_rule.checks,runs[1])
                    if symbol in quantities and not rule.aggregate:raise ConnectorError('EVIDENCE')
                    quantities[symbol]=quantities.get(symbol,Decimal(0))+amount
                    if source.group:
                        values=groups.setdefault(source.group,{})
                        values[symbol]=values.get(symbol,Decimal(0))+amount
        def quantity_text(amount):
            text=format(amount,'f')
            return text.rstrip('0').rstrip('.') if rule.sources and '.' in text else text
        holdings=[];normalized={};sources={}
        for symbol,amount in sorted(quantities.items()):
            budget()
            if amount==0:continue
            identity,mapped=normalize_instrument(rule,symbol);key=identity['market']+':'+identity['symbol']
            if ((rule.include_markets and identity['market'] not in rule.include_markets) or identity['market'] in rule.exclude_markets):continue
            if key in sources:raise ConnectorError('EVIDENCE')
            sources[key]={'symbol':symbol,'quantity':quantity_text(amount),'mapped':mapped}
            normalized[symbol]=key
            holdings.append(CandidateHolding(**identity,quantity=quantity_text(amount)))
        refs=[ref for name in rule.evidence for ref in runs[1][name]['refs']]
        batch=Batch(scope=scope,kind='quantity',as_of=output.acquired_at,timestamp_kind='retrieved',
            holdings=holdings,evidence=refs,empty_evidence=refs[-1] if not holdings else None,warnings=rule.warnings)
        batch._quantity_groups={name:{normalized[symbol]:quantity_text(amount)
            for symbol,amount in values.items() if amount>0 and symbol in normalized} for name,values in groups.items()}
        if instrument_mapping(rule):batch._instrument_mapping={'version':1,'policy':instrument_policy(rule),'sources':sources}
        batches.append(batch)
    if activity:
        from .http_activity import describe
        anchor=next(batch for batch in batches if batch.scope==activity.scopes[0])
        anchor._pooled_activity=describe(activity,runs[1],output.acquired_at,output.receipts,budget=budget,
            cutoff=anchors[-1] if temporal else None,temporal=temporal_proof)
    return Result(identity=Identity(kind='stable',value=subject,evidence=[first_ref,final_ref]),batches=batches)


def verify(proof,manifest,output,*,cancel=None):
    from .evidence import same_batch
    try:
        expected=reconstruct(proof,manifest,output,cancel=cancel)
        actual=Result.model_validate(output.result)
        if actual.identity!=expected.identity or len(actual.batches)!=len(expected.batches):raise ConnectorError('EVIDENCE')
        by_scope={b.scope:b for b in expected.batches}
        if any(b.scope not in by_scope or not same_batch(b,by_scope[b.scope]) for b in actual.batches):raise ConnectorError('EVIDENCE')
        return expected
    except ConnectorError:raise
    except Exception:raise ConnectorError('EVIDENCE') from None
