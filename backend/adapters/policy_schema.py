"""Maintainer-reviewed, data-only API contracts. Unknown capabilities fail closed."""
import re
from typing import Literal
from urllib.parse import urlsplit
from pydantic import Field, model_validator, field_validator, ValidationError
from .schema import Strict, version, APP_VERSION
from .package import AdapterError
from ..models import Category

NAME = r'^[a-z][a-z0-9_]{0,39}$'
PATH = r'^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$'


class Auth(Strict):
    kind: Literal['none', 'header', 'bearer', 'bybit_v5_hmac', 'binance_hmac']
    header: str | None = Field(default=None, pattern=r'^[A-Za-z][A-Za-z0-9-]{0,60}$')
    recv_window: int = Field(default=5000, ge=1000, le=10000)

    @model_validator(mode='after')
    def checked(self):
        if self.kind == 'header' and (not self.header or self.header.lower() in ('host','connection','content-length','cookie')):
            raise ValueError('凭证头无效。')
        if self.kind != 'header' and self.header:
            raise ValueError('此认证方式不接受自定义头。')
        return self


class Assertion(Strict):
    path: str = Field(pattern=PATH, max_length=200)
    equals: str | int | bool


class GuardWhen(Strict):
    operation: str = Field(pattern=NAME)
    path: str = Field(pattern=NAME)
    values: list[str | int | bool] = Field(min_length=1, max_length=20)


class Guard(Strict):
    path: str = Field(pattern=PATH, max_length=200)
    kind: Literal['zero', 'one_of', 'equal_decimal', 'length']
    values: list[str | int | bool] = Field(default_factory=list, max_length=20)
    other: str | None = Field(default=None, pattern=PATH, max_length=200)
    length: int | None = Field(default=None, ge=0, le=1000)
    error: Literal['API_ACCOUNT_MODE', 'API_DEBT', 'API_DERIVATIVES', 'API_STAKING', 'API_COVERAGE']
    when: GuardWhen | None = None

    @model_validator(mode='after')
    def checked(self):
        if self.kind == 'one_of' and not self.values or self.kind == 'equal_decimal' and not self.other or self.kind == 'length' and self.length is None:
            raise ValueError('缺少核验条件。')
        return self


class Parameter(Strict):
    source: Literal['config','response','epoch_ms','window_start_ms']
    key: str = Field(default='', max_length=80)
    operation: str = Field(default='', max_length=40)
    path: str = Field(default='', max_length=200)
    choices: list[str] = Field(default_factory=list, max_length=100)
    lookback_days: int = Field(default=1, ge=0, le=366)
    max_length: int = Field(default=100, ge=1, le=200)

    @model_validator(mode='after')
    def checked(self):
        if self.source == 'config' and (not re.fullmatch(NAME,self.key) or not self.choices):
            raise ValueError('配置参数必须限定枚举。')
        if self.source == 'response' and (not re.fullmatch(NAME,self.operation) or not re.fullmatch(PATH,self.path)):
            raise ValueError('响应参数必须引用已核验字段。')
        if any(len(c)>self.max_length for c in self.choices):
            raise ValueError('配置枚举超长。')
        return self


class Pagination(Strict):
    kind: Literal['cursor','page']
    parameter: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    next: str | None = Field(default=None, pattern=PATH, max_length=200)
    total: str | None = Field(default=None, pattern=PATH, max_length=200)
    max_pages: int = Field(default=30, ge=1, le=100)

    @model_validator(mode='after')
    def checked(self):
        if (self.kind=='cursor' and not self.next) or (self.kind=='page' and not self.total):
            raise ValueError('缺少分页终止证据。')
        return self


class Operation(Strict):
    method: Literal['GET','POST']
    path: str = Field(pattern=r'^/[A-Za-z0-9_/-]+$', max_length=200)
    encoding: Literal['query','json'] = 'query'
    read_only_basis: str = Field(min_length=10,max_length=1000)
    constants: dict[str,str | int] = Field(default_factory=dict,max_length=20)
    parameters: dict[str,Parameter] = Field(default_factory=dict,max_length=10)
    checks: list[Assertion] = Field(min_length=1,max_length=20)
    subject_path: str | None = Field(default=None,pattern=PATH,max_length=200)
    rows: str | None = Field(default=None,pattern=PATH,max_length=200)
    fields: dict[str,str] = Field(default_factory=dict,max_length=30)
    metadata: dict[str,str] = Field(default_factory=dict,max_length=20)
    pagination: Pagination | None = None
    max_rows: int = Field(default=1000,ge=1,le=5000)
    # Only a reviewed endpoint with all-asset semantics can certify an empty inventory.
    empty_is_complete: bool = False
    public: bool = False
    guards: list[Guard] = Field(default_factory=list, max_length=20)
    row_guards: list[Guard] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def checked(self):
        if self.path.startswith('//') or (self.method=='GET' and self.encoding!='query'):
            raise ValueError('请求路径或编码无效。')
        if self.public and self.method != 'GET' or self.row_guards and not self.rows:
            raise ValueError('公开查询或行核验配置无效。')
        if set(self.constants)&set(self.parameters):
            raise ValueError('参数来源重复。')
        names=[*self.constants,*self.parameters]
        if any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,39}',n) for n in names):
            raise ValueError('参数名无效。')
        if any(isinstance(v,bool) or len(str(v))>200 for v in self.constants.values()):
            raise ValueError('固定参数无效。')
        for output,path in {**self.fields,**self.metadata}.items():
            if not re.fullmatch(NAME,output) or not re.fullmatch(PATH,path):
                raise ValueError('响应白名单无效。')
        if self.fields and not self.rows or self.pagination and not self.rows:
            raise ValueError('缺少行路径。')
        if self.pagination and self.pagination.parameter in names:
            raise ValueError('分页参数不得被其他来源覆盖。')
        return self

    def dependencies(self):
        """References are always to cropped metadata, never raw or identity responses."""
        return [(p.operation, p.path) for p in self.parameters.values() if p.source == 'response'] + [
            (g.when.operation, g.when.path) for g in [*self.guards, *self.row_guards] if g.when]


class Identity(Strict):
    operation: str = Field(pattern=NAME)
    subject: str = Field(pattern=PATH,max_length=200)
    read_only: Assertion


class CatalogGuard(Strict):
    operation: str = Field(pattern=NAME)
    key: str = Field(pattern=NAME)
    row_key: str = Field(pattern=NAME)
    symbol: str = Field(pattern=NAME)
    guards: list[Guard] = Field(min_length=1, max_length=10)


class Inventory(Strict):
    operation: str = Field(pattern=NAME)
    evidence: list[str] = Field(min_length=1,max_length=20)
    label: str = Field(min_length=1,max_length=120)
    description: str = Field(min_length=10,max_length=1000)
    kind: Literal['quantity','valued'] = 'quantity'
    symbol: str = Field(pattern=NAME)
    quantity: str = Field(pattern=NAME)
    value: str | None = Field(default=None,pattern=NAME)
    total: str | None = Field(default=None,pattern=NAME)
    currency: str = Field(default='USD',pattern=r'^[A-Z]{3,8}$')
    category: Category = 'crypto'
    market: str = Field(pattern=r'^[a-z][a-z0-9_]{0,29}$')
    unknown_market: str = Field(pattern=r'^unmapped_[a-z0-9_]{1,21}$')
    # Explicit reviewed identities; unlisted symbols are kept, never priced automatically.
    assets: dict[str,str] = Field(default_factory=dict,max_length=1000)
    aggregate: bool = False
    unique: list[str] = Field(default_factory=list, max_length=3)
    catalog: CatalogGuard | None = None
    warnings: list[str] = Field(default_factory=list, max_length=5)

    @model_validator(mode='after')
    def checked(self):
        if self.kind=='valued' and (not self.value or not self.total):
            raise ValueError('带市值的范围必须指定行市值和汇总。')
        if self.aggregate and (not self.unique or self.kind != 'quantity'):
            raise ValueError('聚合数量需要独立的持仓身份字段。')
        if any(not re.fullmatch(NAME, key) for key in self.unique) or any(len(w)>500 for w in self.warnings):
            raise ValueError('聚合字段或提示无效。')
        if self.market==self.unknown_market or any(not re.fullmatch(r'[A-Za-z0-9._-]{1,40}',s) for s in [*self.assets,*self.assets.values()]):
            raise ValueError('标的映射无效。')
        if len(set(self.assets.values())) != len(self.assets) or len(set(self.evidence))!=len(self.evidence):
            raise ValueError('标的或证据映射重复。')
        return self


class Policy(Strict):
    format_version: Literal[2]
    id: str = Field(pattern=r'^[a-z][a-z0-9_.-]{2,99}$')
    version: str
    min_app: str = '0.3.1'
    service: str = Field(pattern=r'^[a-z][a-z0-9_.-]{2,99}$')
    origin: str = Field(max_length=200)
    auth: Auth
    read_only_basis: str = Field(min_length=10,max_length=2000)
    identity: Identity
    operations: dict[str,Operation] = Field(min_length=1,max_length=30)
    scopes: dict[str,Inventory] = Field(min_length=1,max_length=10)
    max_seconds: int = Field(default=120,ge=1,le=180)
    changes: str = Field(default='',max_length=2000)
    repeat_inventory: bool = False

    @field_validator('version','min_app')
    @classmethod
    def valid_version(cls,value):
        version(value);return value

    @model_validator(mode='after')
    def checked(self):
        origin=urlsplit(self.origin)
        if (origin.scheme!='https' or not origin.hostname or origin.username or origin.password or origin.port not in (None,443)
                or origin.path or origin.query or origin.fragment or '%' in origin.netloc or '\\' in self.origin):
            raise ValueError('策略仅允许固定公共 HTTPS 服务根地址。')
        if version(self.min_app)>version(APP_VERSION):
            raise ValueError('需要新版主程序能力。')
        if (self.repeat_inventory or any(o.guards or o.row_guards or o.public or o.max_rows>1000 for o in self.operations.values()) or
                any(s.aggregate or s.unique or s.catalog or s.warnings for s in self.scopes.values())) and version(self.min_app)<(0,3,2):
            raise ValueError('扩展核验需要主程序 0.3.2。')
        if any(g.when for o in self.operations.values() for g in [*o.guards, *o.row_guards]) and version(self.min_app)<(0,3,3):
            raise ValueError('按元数据条件核验需要主程序 0.3.3。')
        if any(not re.fullmatch(NAME,n) for n in [*self.operations,*self.scopes]):
            raise ValueError('操作或范围标识无效。')
        if self.identity.operation not in self.operations:
            raise ValueError('缺少身份预检。')
        ident=self.operations[self.identity.operation]
        if ident.fields or ident.metadata or ident.rows or ident.pagination or ident.parameters or ident.dependencies():
            raise ValueError('身份预检不得传给解析器或依赖其他操作。')
        visited=set()
        def visit(name,stack):
            if name not in self.operations or name in stack:raise ValueError('操作依赖必须为有限无环图。')
            if name in visited:return
            for dependency,path in self.operations[name].dependencies():
                visit(dependency,stack|{name})
                if dependency==self.identity.operation or path not in self.operations[dependency].metadata:
                    raise ValueError('依赖仅允许引用已裁剪的普通操作元数据。')
            visited.add(name)
        for name in self.operations:visit(name,set())
        for scope in self.scopes.values():
            if scope.catalog and any(g.when for g in scope.catalog.guards):
                raise ValueError('产品目录核验不支持跨操作条件。')
            if scope.operation not in scope.evidence or set(scope.evidence)-set(self.operations) or self.identity.operation in scope.evidence:
                raise ValueError('范围覆盖证据无效。')
            operation=self.operations[scope.operation]
            if not {scope.symbol,scope.quantity}<=set(operation.fields) or not operation.rows:
                raise ValueError('缺少持仓字段白名单。')
            if not set(scope.unique)<=set(operation.fields):
                raise ValueError('缺少聚合身份字段。')
            if scope.catalog and (scope.catalog.operation not in scope.evidence or not {scope.catalog.key,scope.catalog.symbol}<=self.operations[scope.catalog.operation].fields.keys() or scope.catalog.row_key not in operation.fields):
                raise ValueError('缺少产品目录核验证据。')
            if scope.kind=='valued' and (scope.value not in operation.fields or scope.total not in operation.metadata):
                raise ValueError('缺少金额字段白名单。')
        return self


def validate(value):
    try:
        return Policy.model_validate(value)
    except ValidationError as exc:
        error=AdapterError('POLICY_SCHEMA：接口策略格式或所需核心能力不受支持。')
        error.paths=[list(e['loc']) for e in exc.errors()]
        raise error from None
    except Exception:
        raise AdapterError('POLICY_SCHEMA：接口策略格式或所需核心能力不受支持。') from None
