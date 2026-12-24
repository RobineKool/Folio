"""Versioned, data-only connector contract; no bookkeeping authority in guest output."""
import re
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator, model_serializer

from ..adapters.package import canonical
from ..adapters.schema import version
from ..models import Category, Holding, Risk

Name = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')]
Digest = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
Capability = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$', max_length=100)]
PackageId = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+$', max_length=100)]
PathName = Annotated[str, Field(pattern=r'^[a-zA-Z0-9_./-]{1,120}$')]
MAX_STATE = 8 * 1024 * 1024


def json_size(value, maximum=MAX_STATE):
    """Reject non-JSON objects, non-finite numbers, deep or oversized state/specs."""
    def visit(node, depth=0):
        if depth > 32:
            raise ValueError('JSON nesting limit')
        if node is None or type(node) in (str, bool, int):
            return
        if isinstance(node, list):
            for item in node:
                visit(item, depth + 1)
        elif isinstance(node, dict) and all(isinstance(k, str) for k in node):
            for item in node.values():
                visit(item, depth + 1)
        else:
            # Wire money is a decimal string. Floats are intentionally not accepted.
            raise ValueError('Non-JSON or floating point value')
    visit(value)
    if len(canonical(value)) > maximum:
        raise ValueError('JSON size limit')
    return value


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', validate_default=True)


class ConfigField(Strict):
    label: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=1000)
    type: Literal['string', 'integer', 'boolean', 'choice'] = 'string'
    required: bool = False
    default: str | int | bool | None = None
    choices: list[str] = Field(default_factory=list, max_length=100)
    max_length: int = Field(default=300, ge=1, le=2000)
    minimum: int = -2147483648
    maximum: int = 2147483647

    def check_value(self, value):
        if self.type in ('string', 'choice'):
            if not isinstance(value, str) or len(value) > self.max_length or (self.required and not value.strip()):
                raise ValueError('Invalid string parameter')
            if self.type == 'choice' and value not in self.choices:
                raise ValueError('Invalid choice')
        elif self.type == 'integer':
            if type(value) is not int or not self.minimum <= value <= self.maximum:
                raise ValueError('Invalid integer parameter')
        elif type(value) is not bool:
            raise ValueError('Invalid boolean parameter')
        return value

    @model_validator(mode='after')
    def valid(self):
        if self.minimum > self.maximum or (self.type == 'choice' and not self.choices):
            raise ValueError('Invalid parameter definition')
        if len(set(self.choices)) != len(self.choices) or any(len(s) > self.max_length for s in self.choices):
            raise ValueError('Invalid choices')
        if self.default is not None:
            self.check_value(self.default)
        return self


class CredentialField(Strict):
    label: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=500)


def configured(fields, values):
    if not isinstance(values, dict) or set(values) - set(fields):
        raise ValueError('Undeclared parameter')
    result = {}
    for name, spec in fields.items():
        value = values.get(name, spec.default)
        if value is None:
            if spec.required:
                raise ValueError('Missing required parameter')
        else:
            result[name] = spec.check_value(value)
    return result


class Operation(Strict):
    capability: Capability
    purpose: str = Field(min_length=3, max_length=500)
    # Each capability driver must validate its own immutable spec before execution.
    # A declared operation does not install a driver or grant unsupported capability.
    spec: dict[str, Any] = Field(default_factory=dict, max_length=40)
    parameters: dict[Name, ConfigField] = Field(default_factory=dict, max_length=20)

    @field_validator('spec')
    @classmethod
    def valid_spec(cls, value):
        return json_size(value, 64 * 1024)


class HoldingMatch(Strict):
    market: str | None = Field(default=None,pattern=r'^[a-z0-9_]{0,30}$')
    category: Category | None = None
    currency: str | None = Field(default=None,pattern=r'^[A-Z]{3,8}$')
    symbol_prefix: str | None = Field(default=None,min_length=1,max_length=80)

    @model_validator(mode='after')
    def constrained(self):
        if all(v is None for v in self.model_dump().values()):raise ValueError('Unbounded holding selector')
        return self


class Coverage(Strict):
    label: str = Field(min_length=1,max_length=100)
    holdings: list[HoldingMatch] = Field(default_factory=list,max_length=20)
    remaining_holdings: bool = False
    liabilities: list[str] = Field(default_factory=list,max_length=30)
    scopes: list[Name] = Field(default_factory=list,max_length=10)

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.scopes:value.pop('scopes',None)
        return value

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.scopes))!=len(self.scopes):raise ValueError('Duplicate coverage scope')
        if self.remaining_holdings and self.holdings:raise ValueError('Ambiguous remainder')
        if not (self.remaining_holdings or self.holdings or self.liabilities):raise ValueError('Empty coverage')
        if len(set(self.liabilities))!=len(self.liabilities) or any(not re.fullmatch(r'[A-Z]{3,8}',v) for v in self.liabilities):
            raise ValueError('Invalid liability coverage')
        return self


class Representation(Strict):
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    symbol: str = Field(min_length=1,max_length=80)
    target_scope: Name
    target_market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    target_symbol: str = Field(min_length=1,max_length=80)
    group: Name | None = None
    label: str = Field(min_length=1,max_length=100)
    max_age_seconds: int = Field(default=86400,strict=True,ge=1,le=86400)


class RepresentationPrefix(Strict):
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    prefix: str = Field(min_length=1,max_length=20,pattern=r'^[A-Za-z0-9._:-]+$')
    target_scope: Name
    target_market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    group: Name
    label: str = Field(min_length=1,max_length=100)
    min_suffix: int = Field(default=2,strict=True,ge=1,le=30)
    max_suffix: int = Field(default=28,strict=True,ge=1,le=30)
    max_age_seconds: int = Field(default=86400,strict=True,ge=1,le=86400)
    suffix_first: str | None = Field(default=None,min_length=1,max_length=94)
    suffix_characters: str | None = Field(default=None,min_length=1,max_length=94)
    exclude_symbols: list[str] = Field(default_factory=list,max_length=100)

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.suffix_first is None:value.pop('suffix_first',None)
        if self.suffix_characters is None:value.pop('suffix_characters',None)
        if not self.exclude_symbols:value.pop('exclude_symbols',None)
        return value

    @model_validator(mode='after')
    def bounds(self):
        if self.min_suffix>self.max_suffix:raise ValueError('Invalid receipt suffix bounds')
        if self.suffix_first is not None and self.suffix_characters is None:
            raise ValueError('Suffix start charset requires suffix_characters')
        if self.suffix_characters is not None:
            if any(not 33<=ord(ch)<=126 for ch in self.suffix_characters):
                raise ValueError('Invalid receipt suffix charset')
            if self.suffix_first is not None and not set(self.suffix_first)<=set(self.suffix_characters):
                raise ValueError('Invalid receipt suffix start charset')
        if (len(set(self.exclude_symbols))!=len(self.exclude_symbols)
                or any(not 1<=len(s)<=80 or any(not 33<=ord(ch)<=126 for ch in s) for s in self.exclude_symbols)):
            raise ValueError('Invalid receipt exclusion symbol')
        return self


class Scope(Strict):
    label: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=1000)
    kind: Literal['quantity', 'value', 'quantity_value']
    covers: list[Name] = Field(default_factory=list,max_length=20)
    identity_partition: Name | None = None
    representations: list[Representation] = Field(default_factory=list,max_length=100)
    representation_prefixes: list[RepresentationPrefix] = Field(default_factory=list,max_length=10)
    storage_partition: Name | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.representations:value.pop('representations',None)
        if not self.representation_prefixes:value.pop('representation_prefixes',None)
        if self.storage_partition is None:value.pop('storage_partition',None)
        return value


class PositionBaseline(Strict):
    scope: Name
    label: str = Field(min_length=1,max_length=100)
    description: str = Field(default='',max_length=1000)
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    currency: str = Field(pattern=r'^[A-Z]{3,8}$')
    categories: list[Category] = Field(min_length=1,max_length=10)
    max_age_days: int = Field(default=366,strict=True,ge=1,le=366)
    max_holdings: int = Field(default=1000,strict=True,ge=1,le=1000)

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.categories))!=len(self.categories):raise ValueError('Duplicate baseline category')
        return self


class SecurityRules(Strict):
    """Bounded alphabet, precision and classification for a verified table."""
    first: str = Field(min_length=1, max_length=94)
    alphabet: str = Field(min_length=1, max_length=94)
    max_length: int = Field(strict=True, ge=1, le=80)
    category: Category
    categories: dict[str, Category] = Field(default_factory=dict, max_length=300)
    risk: Risk
    quantity_places: int = Field(strict=True, ge=0, le=35)
    price_places: int = Field(strict=True, ge=0, le=35)
    value_places: int = Field(strict=True, ge=0, le=18)

    def accepts(self, code):
        return (0 < len(code) <= self.max_length and code[0] in self.first
                and all(ch in self.alphabet for ch in code))

    @model_validator(mode='after')
    def valid(self):
        if (not set(self.first) <= set(self.alphabet)
                or any(not 33 <= ord(ch) <= 126 for ch in self.alphabet)
                or any(not self.accepts(code) for code in self.categories)
                or 'cash' in (self.category, *self.categories.values())):
            raise ValueError('Invalid security rule')
        return self

    def classify(self, symbol, quantity, price, value):
        if not self.accepts(symbol):
            raise ValueError('Unexpected instrument code')
        for amount, digits in ((quantity,self.quantity_places), (price,self.price_places), (value,self.value_places)):
            if amount != amount.quantize(Decimal(1).scaleb(-digits)):
                raise ValueError('Amount exceeds declared precision')
        return self.categories.get(symbol, self.category)


class CostPolicy(Strict):
    mode: Literal['confirmed_equal_quantity.v1', 'statement_activity.v1']
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    closures: list[str] = Field(default_factory=list, max_length=366)
    confirmation_note: str = Field(default='', max_length=300)

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        value = handler(self)
        if not self.confirmation_note:
            value.pop('confirmation_note', None)
        return value

    @model_validator(mode='after')
    def valid(self):
        from datetime import date
        if (self.mode == 'statement_activity.v1') != bool(self.weekdays):
            raise ValueError('Only an activity ledger declares a trading week')
        if (not set(self.weekdays) <= set(range(7)) or len(self.weekdays) != len(set(self.weekdays))
                or (self.closures and not self.weekdays) or len(set(self.closures)) != len(self.closures)
                or any(date.fromisoformat(day).isoformat() != day for day in self.closures)):
            raise ValueError('Invalid trading calendar')
        return self


class Method(Strict):
    # Signed, static UI guidance. Never taken from a run's observations/errors.
    start_page: str = Field(default='', max_length=60)
    label: str = Field(min_length=1, max_length=100)
    kind: Literal['file', 'mail', 'api', 'browser', 'desktop']
    identity_namespace: Name = 'account'
    scopes: list[Name] = Field(min_length=1, max_length=10)
    default_scopes: list[Name] = Field(default_factory=list,max_length=10)
    operations: list[Name] = Field(min_length=1, max_length=50)
    config: dict[Name, ConfigField] = Field(default_factory=dict, max_length=20)
    progress: dict[Name, str] = Field(default_factory=dict, max_length=30)
    # Signed evidence declarations are interpreted only by host verifiers.
    # A guest cannot choose or replace this proof in its returned result.
    proof: dict[str, Any] | None = None
    # Optional, behavior-bearing browser declaration. Empty preserves old grants.
    browser: dict[str, Any] | None = None
    baseline: PositionBaseline | None = None
    cost_policy: CostPolicy | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.baseline is None:value.pop('baseline',None)
        if self.cost_policy is None:value.pop('cost_policy',None)
        return value

    @field_validator('proof')
    @classmethod
    def bounded_proof(cls,value):
        return json_size(value,64*1024) if value is not None else None

    @field_validator('browser')
    @classmethod
    def bounded_browser(cls,value):
        return json_size(value,64*1024) if value is not None else None

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.scopes)) != len(self.scopes) or len(set(self.operations)) != len(self.operations):
            raise ValueError('Duplicate method reference')
        if len(set(self.default_scopes))!=len(self.default_scopes) or set(self.default_scopes)-set(self.scopes):
            raise ValueError('Invalid default scope selection')
        if any(not 1 <= len(v) <= 200 for v in self.progress.values()):
            raise ValueError('Invalid progress label')
        return self


class Software(Strict):
    name: str = Field(min_length=1, max_length=100)
    methods: list[Name] = Field(min_length=1, max_length=20)
    environment: str = Field(min_length=1, max_length=200)
    verified_versions: list[str] = Field(default_factory=list, max_length=30)
    note: str = Field(default='', max_length=1000)

    @field_validator('verified_versions')
    @classmethod
    def valid_versions(cls, value):
        if any(not 1 <= len(v) <= 80 for v in value):
            raise ValueError('Invalid software version')
        return value


class Manifest(Strict):
    format_version: Literal[2] = 2
    protocol_version: Literal[3] = 3
    id: PackageId
    name: str = Field(min_length=1, max_length=100)
    author: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=1000)
    license: str = Field(min_length=1, max_length=100)
    version: str
    min_app: str = '0.5.0'
    entry: PathName = 'connector.wasm'
    required_host_capabilities: list[Capability] = Field(default_factory=lambda:['workflow.v1'], min_length=1, max_length=30)
    scopes: dict[Name, Scope] = Field(min_length=1, max_length=10)
    coverage: dict[Name,Coverage] = Field(default_factory=dict,max_length=20)
    methods: dict[Name, Method] = Field(min_length=1, max_length=20)
    operations: dict[Name, Operation] = Field(min_length=1, max_length=50)
    credentials: dict[Name, CredentialField] = Field(default_factory=dict, max_length=10)
    software: list[Software] = Field(default_factory=list, max_length=10)
    tests: list[PathName] = Field(min_length=1, max_length=30)
    source_url: str = Field(default='', max_length=1000)
    update_url: str | None = Field(default=None, max_length=1000)
    changes: str = Field(default='', max_length=2000)

    @field_validator('version', 'min_app')
    @classmethod
    def valid_version(cls, value):
        version(value)
        return value

    @model_validator(mode='after')
    def references(self):
        if len(set(self.tests)) != len(self.tests) or len(set(self.required_host_capabilities)) != len(self.required_host_capabilities):
            raise ValueError('Duplicate reference')
        if 'workflow.v1' not in self.required_host_capabilities:
            raise ValueError('Missing execution capability')
        for path in [self.entry, *self.tests]:
            if path.startswith('/') or '..' in path.split('/') or '//' in path:
                raise ValueError('Invalid package path')
        for method in self.methods.values():
            if set(method.scopes) - self.scopes.keys() or set(method.operations) - self.operations.keys():
                raise ValueError('Unknown method reference')
            proof = method.proof or {}
            if (proof.get('kind') == 'browser_portfolio' and 'read_order' in proof
                    and 'browser.read_order.v1' not in self.required_host_capabilities):
                raise ValueError('Missing browser read order capability')
            if (proof.get('kind') == 'desktop_positions'
                    and 'portfolio.security_rules.v1' not in self.required_host_capabilities):
                raise ValueError('Missing instrument classification capability')
            if method.cost_policy:
                if 'portfolio.cost_policy.v1' not in self.required_host_capabilities:
                    raise ValueError('Missing cost policy capability')
                if (method.kind not in ('file','mail') or
                        any(self.scopes[s].kind != 'quantity_value' for s in method.scopes)):
                    raise ValueError('Cost evidence requires units and value on a verified statement')
                if method.cost_policy.mode == 'statement_activity.v1' and not any(
                        self.operations[op].capability == 'file.read_text'
                        and isinstance(proof := self.operations[op].spec.get('proof'), dict)
                        and proof.get('activity') for op in method.operations):
                    raise ValueError('Activity evidence required')
            baseline_ops=[self.operations[o] for o in method.operations if self.operations[o].capability=='portfolio.baseline.read']
            if method.baseline:
                if (method.kind!='api' or method.baseline.scope not in method.scopes or len(baseline_ops)!=1 or
                        {'portfolio.baseline.v1','portfolio.baseline.read'}-set(self.required_host_capabilities) or
                        baseline_ops[0].spec!={'scope':method.baseline.scope} or baseline_ops[0].parameters):
                    raise ValueError('Invalid baseline access declaration')
            elif baseline_ops:raise ValueError('Baseline access requires a method declaration')
            from .browser_spec import validate_method
            validate_method(method, self.operations, self.required_host_capabilities)
        for name,operation in self.operations.items():
            proof=operation.spec.get('proof')
            if (operation.capability == 'file.read_text' and isinstance(proof,dict) and 'security' in proof
                    and 'portfolio.security_rules.v1' not in self.required_host_capabilities):
                raise ValueError('Missing statement classification capability')
            if operation.capability!='file.read_text' or not isinstance(proof,dict) or proof.get('kind')!='paged_portfolio':continue
            if 'file.paged_portfolio.v1' not in self.required_host_capabilities:raise ValueError('Missing paginated proof capability')
            for method in self.methods.values():
                if name not in method.operations:continue
                scope=proof.get('scope')
                if (method.kind not in ('file','mail') or method.scopes!=[scope]
                        or self.scopes[scope].kind!='quantity_value'):raise ValueError('Invalid paginated proof coverage')
        if any(unit.scopes for unit in self.coverage.values()):
            if 'portfolio.scoped_coverage.v1' not in self.required_host_capabilities:raise ValueError('Missing scoped coverage capability')
            if any(set(unit.scopes)-self.scopes.keys() for unit in self.coverage.values()):raise ValueError('Unknown coverage scope')
        for name in self.scopes:
            if sum(v.remaining_holdings for v in self.coverage.values() if not v.scopes or name in v.scopes)>1:
                raise ValueError('Multiple remainder scopes')
        for scope in self.scopes.values():
            if scope.storage_partition and 'portfolio.storage_partitions.v1' not in self.required_host_capabilities:
                raise ValueError('Missing storage partition capability')
            if len(set(scope.covers))!=len(scope.covers) or set(scope.covers)-self.coverage.keys():
                raise ValueError('Invalid coverage reference')
            if bool(self.coverage)!=bool(scope.covers):raise ValueError('Every scope needs explicit coverage')
            if scope.identity_partition and scope.identity_partition not in self.scopes:raise ValueError('Unknown identity partition')
        for unit in self.coverage:
            definition=self.coverage[unit]
            if definition.scopes and set(definition.scopes)!={name for name,s in self.scopes.items() if unit in s.covers}:
                raise ValueError('Coverage scope consent mismatch')
            partitions={scope.identity_partition or name for name,scope in self.scopes.items() if unit in scope.covers}
            if len(partitions)!=1:raise ValueError('Overlapping sources must use the same holding identity')
        if any(set(s.methods) - self.methods.keys() for s in self.software):
            raise ValueError('Unknown software method')
        from .representations import validate_manifest
        validate_manifest(self)
        return self


class WireManifest(Manifest):
    """Templates may infer versions. Every document entering the host must name both."""
    format_version: Literal[2]
    protocol_version: Literal[3]


def money_string(value):
    if value is None:
        return value
    if not re.fullmatch(r'-?(?:0|[1-9]\d*)(?:\.\d+)?', value) or len(value) > 72:
        raise ValueError('Money must be a finite decimal string')
    return value


class ReportedReturns(Strict):
    daily_label: str = Field(min_length=1,max_length=80)
    cumulative_label: str = Field(min_length=1,max_length=80)
    daily: str | None = None
    cumulative: str | None = None
    percent: str | None = None
    unit_cost: str | None = None
    unavailable: bool = False

    _money = field_validator('daily','cumulative','percent','unit_cost')(money_string)

    @model_validator(mode='after')
    def valid(self):
        if self.daily is None and self.cumulative is None and not self.unavailable:
            raise ValueError('Missing reported amount')
        if self.unavailable and any(v is not None for v in (self.daily,self.cumulative,self.percent,self.unit_cost)):
            raise ValueError('Unavailable returns cannot include amounts')
        if self.percent is not None and self.cumulative is None:
            raise ValueError('Rate needs reported cumulative amount')
        if self.unit_cost is not None and Decimal(self.unit_cost)<0:
            raise ValueError('Invalid reported unit cost')
        return self

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.unavailable:value.pop('unavailable',None)
        return value


class ReportedTotals(Strict):
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    daily_label: str = Field(min_length=1,max_length=80)
    cumulative_label: str = Field(min_length=1,max_length=80)
    daily: str | None = None
    cumulative: str | None = None

    _money = field_validator('daily','cumulative')(money_string)


class CandidateHolding(Strict):
    market: str = Field(default='', max_length=30, pattern=r'^[a-z0-9_]*$')
    symbol: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=150)
    category: Category = 'other'
    risk: Risk = 'unclassified'
    currency: str = Field(pattern=r'^[A-Z]{3,8}$')
    quantity: str | None = None
    price: str | None = None
    value: str | None = None
    cost: str | None = None
    settled: str | None = None
    price_as_of: datetime | None = None
    note: str = Field(default='',max_length=500)
    reported_returns: ReportedReturns | None = None

    @field_validator('quantity', 'price', 'value', 'cost', 'settled')
    @classmethod
    def decimal_string(cls, value):
        return money_string(value)

    @model_validator(mode='after')
    def valid_holding(self):
        # Pydantic's decimal digit check normalizes under the ambient context.
        # A default precision of 28 can hide an overlong exact wire amount.
        with localcontext() as context:
            context.prec=160
            Holding.model_validate(self.model_dump(mode='json',exclude={'reported_returns'}))
        if self.price_as_of is not None and (self.price_as_of.tzinfo is None or self.price_as_of>datetime.now(timezone.utc)):
            raise ValueError('Invalid price timestamp')
        if self.category=='cash' and self.reported_returns is not None:
            raise ValueError('Cash has no position return')
        return self


class ActivityTrade(Strict):
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    symbol: str = Field(pattern=r'^[A-Z][A-Z0-9.\-]{0,39}$')
    side: Literal['buy','sell']
    quantity: str
    amount: str
    fee: str

    _money = field_validator('quantity','amount','fee')(money_string)

    @model_validator(mode='after')
    def positive(self):
        if Decimal(self.quantity)<=0 or Decimal(self.amount)<=0 or Decimal(self.fee)<0:
            raise ValueError('Invalid activity amount')
        return self


class CostActivity(Strict):
    version: Literal[1] = 1
    complete: bool
    reason: str = Field(min_length=1,max_length=300)
    trades: list[ActivityTrade] = Field(default_factory=list,max_length=1000)

    @model_validator(mode='after')
    def aggregated(self):
        keys=[(t.market,t.symbol,t.currency,t.side) for t in self.trades]
        if len(set(keys))!=len(keys) or (not self.complete and self.trades):
            raise ValueError('Unverified or duplicate activity')
        return self


class Batch(Strict):
    # Independent verifiers populate this after checking host receipts. It is
    # never accepted or serialized as a guest-controlled result field.
    _quantity_groups: dict[str,dict[str,str]] = PrivateAttr(default_factory=dict)
    _instrument_mapping: dict = PrivateAttr(default_factory=dict)
    _position_reconstruction: dict = PrivateAttr(default_factory=dict)
    _adjustments: set[str] = PrivateAttr(default_factory=set)
    _position_quotes: dict = PrivateAttr(default_factory=dict)
    _pooled_activity: dict = PrivateAttr(default_factory=dict)
    scope: Name
    kind: Literal['quantity', 'value', 'quantity_value']
    as_of: datetime
    timestamp_kind: Literal['source', 'retrieved']
    holdings: list[CandidateHolding] = Field(max_length=1000)
    totals: dict[str, str] = Field(default_factory=dict, max_length=30)
    liabilities: dict[str, str] = Field(default_factory=dict, max_length=30)
    evidence: list[str] = Field(min_length=1, max_length=100)
    empty_evidence: str | None = None
    # Source observations and a market-revalued position must remain distinct.
    valuation: Literal['market','source'] = 'market'
    warnings: list[str] = Field(default_factory=list,max_length=12)
    # Source activities are evidence for the host's cost engine, never an
    # instruction to change balances or override a user-confirmed cost.
    cost_activity: CostActivity | None = None
    reported_totals: ReportedTotals | None = None

    @model_validator(mode='after')
    def valid_batch(self):
        if self.as_of.tzinfo is None or self.as_of > datetime.now(timezone.utc):
            raise ValueError('Invalid source timestamp')
        if any(not 1<=len(w)<=500 for w in self.warnings):
            raise ValueError('Invalid source warning')
        if (self.kind=='quantity' and self.valuation=='source') or (self.valuation!='source' and any(h.reported_returns for h in self.holdings)):
            raise ValueError('Reported valuation needs source amounts')
        if self.reported_totals and (self.valuation!='source' or self.reported_totals.currency not in self.totals):
            raise ValueError('Source return totals require their own currency and valuation')
        if len({(h.market,h.symbol) for h in self.holdings}) != len(self.holdings):
            raise ValueError('Duplicate holding')
        if len(set(self.evidence)) != len(self.evidence) or any(len(e)>100 for e in self.evidence):
            raise ValueError('Invalid evidence reference')
        if self.empty_evidence and self.empty_evidence not in self.evidence:
            raise ValueError('Empty proof must be in evidence')
        if not self.holdings and (not self.empty_evidence or self.empty_evidence not in self.evidence):
            raise ValueError('Empty inventory needs acquisition evidence')
        for values in (self.totals,self.liabilities):
            for currency, amount in values.items():
                if not re.fullmatch(r'[A-Z]{3,8}',currency) or CandidateHolding.decimal_string(amount) is None or Decimal(amount)<0:
                    raise ValueError('Invalid total')
        if self.kind == 'quantity':
            if self.totals or self.liabilities or any(h.quantity is None or any(v is not None for v in (h.price,h.value,h.cost,h.reported_returns)) for h in self.holdings):
                raise ValueError('Quantity-only result invents valuation')
        else:
            if any(h.value is None or (self.kind=='value' and any(v is not None for v in (h.quantity,h.price,h.cost))) or (self.kind=='quantity_value' and h.quantity is None) for h in self.holdings):
                raise ValueError('Missing value or invented unknowns')
            sums = {}
            with localcontext() as ctx:
                ctx.prec = 80
                for h in self.holdings:
                    sums[h.currency] = sums.get(h.currency,Decimal(0)) + Decimal(h.value)
                if not self.totals or set(sums)-self.totals.keys() or any(sums.get(c,Decimal(0)) != Decimal(v) for c,v in self.totals.items()):
                    raise ValueError('Totals mismatch')
        return self


    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if self.reported_totals is None:value.pop('reported_totals',None)
        return value


class Identity(Strict):
    # A publisher assertion, not a host-verified identity. Stage 2 must verify
    # this against acquisition receipts before binding or merging an account.
    kind: Literal['stable', 'weak']
    value: str = Field(min_length=1, max_length=200)
    evidence: list[str] = Field(min_length=1, max_length=100)


class Result(Strict):
    identity: Identity
    batches: list[Batch] = Field(min_length=1, max_length=10)
    history: list[Batch] = Field(default_factory=list,max_length=100)

    @model_validator(mode='after')
    def unique_scopes(self):
        if len({b.scope for b in self.batches}) != len(self.batches):
            raise ValueError('Duplicate scope')
        current={b.scope:b for b in self.batches}
        keys=set()
        for batch in self.history:
            key=(batch.scope,batch.as_of)
            if (batch.scope not in current or batch.timestamp_kind!='source' or
                    current[batch.scope].timestamp_kind!='source' or batch.as_of>=current[batch.scope].as_of or key in keys):
                raise ValueError('Invalid historical coverage')
            keys.add(key)
        return self


class Request(Strict):
    operation: Name
    arguments: dict[str, Any] = Field(default_factory=dict, max_length=20)


class GuestError(Strict):
    code: Literal['IDENTITY', 'INCOMPLETE', 'LOGIN_REQUIRED', 'SOURCE_CHANGED', 'START_PAGE']


class Step(Strict):
    state: dict[str, Any] = Field(default_factory=dict)
    progress: Name | None = None
    request: Request | None = None
    result: Result | None = None
    error: GuestError | None = None

    @model_validator(mode='after')
    def outcome(self):
        if sum(x is not None for x in (self.request,self.result,self.error)) != 1:
            raise ValueError('Exactly one step outcome required')
        json_size(self.state)
        return self
