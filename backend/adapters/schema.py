from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator
from ..models import Holding, Schedule
from ..statement_costs import StatementActivity

APP_VERSION = '0.5.5'


def version(value):
    import re
    if not re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', value):
        raise ValueError('版本必须为主版本.次版本.修订版本。')
    return tuple(map(int, value.split('.')))


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Access(Strict):
    data: Literal['document_text', 'api_response', 'mail_credentials', 'pdf_password', 'api_credentials']
    purpose: str = Field(min_length=3, max_length=300)
    required: bool = True
    persisted: bool = False


class Parser(Strict):
    kind: Literal['rules', 'wasm']
    entry: str = Field(pattern=r'^[a-zA-Z0-9_./-]{1,120}$')


class ConfigField(Strict):
    key: str = Field(pattern=r'^[a-z][a-z0-9_]{0,39}$')
    label: str = Field(min_length=1, max_length=80)
    default: str = Field(default='', max_length=300)


class Manifest(Strict):
    format_version: Literal[1] = 1
    protocol_version: Literal[1, 2] = 1
    id: str = Field(pattern=r'^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+$', max_length=100)
    name: str = Field(min_length=1, max_length=100)
    author: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=1000)
    license: str = Field(min_length=1, max_length=100)
    source_url: str = Field(default='', max_length=500)
    version: str
    min_app: str = '0.3.0'
    # Protocols 1 and 2 remain compatible through the 0.4 release series.
    # An explicitly declared upper bound still takes precedence.
    max_app: str = '0.4.99'
    parser: Parser
    capabilities: list[Literal['file_pdf', 'file_csv', 'mail', 'api']] = Field(min_length=1, max_length=4)
    access: list[Access] = Field(min_length=1, max_length=5)
    config: list[ConfigField] = Field(default_factory=list, max_length=20)
    api_policy: str | None = Field(default=None, max_length=100)
    api_policy_hash: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    policy_file: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9_./-]{1,120}$')
    operations: list[str] = Field(default_factory=list, max_length=30)
    scopes: list[str] = Field(default_factory=list, max_length=10)
    selectable_scopes: bool = False
    update_url: str | None = Field(default=None, max_length=1000)
    changes: str = Field(default='', max_length=2000)
    tests: list[str] = Field(min_length=1, max_length=30)

    @field_validator('version', 'min_app', 'max_app')
    @classmethod
    def valid_version(cls, value):
        version(value)
        return value

    @model_validator(mode='after')
    def compatible(self, info: ValidationInfo):
        import re
        if self.selectable_scopes and (self.protocol_version != 2 or version(self.min_app) < (0,3,2)):
            raise ValueError('可选同步范围需要协议 2 和主程序 0.3.2。')
        if self.protocol_version == 2 and (self.capabilities != ['api'] or not self.scopes):
            raise ValueError('协议 2 目前仅支持声明覆盖范围的 API 包。')
        if len(set(self.scopes)) != len(self.scopes) or any(not re.fullmatch(r'[a-z][a-z0-9_]{0,39}', s) for s in self.scopes):
            raise ValueError('覆盖范围声明无效。')
        if self.protocol_version == 1 and self.scopes:
            raise ValueError('多范围导入需要解析协议 2。')
        if self.policy_file and self.protocol_version != 2:
            raise ValueError('随包安装独立接口策略需要协议 2。')
        if version(self.min_app) > version(self.max_app):
            raise ValueError('适配包版本范围无效。')
        historical = info.context and info.context.get('purpose') == 'historical_metadata'
        if not historical and not version(self.min_app) <= version(APP_VERSION) <= version(self.max_app):
            raise ValueError('适配包与当前应用版本不兼容。')
        if len(set(self.capabilities)) != len(self.capabilities):
            raise ValueError('能力声明重复。')
        actual = {x.data for x in self.access}
        required = set()
        if 'file_pdf' in self.capabilities or 'mail' in self.capabilities:
            required |= {'document_text', 'pdf_password'}
        if 'file_csv' in self.capabilities:
            required.add('document_text')
        if 'mail' in self.capabilities:
            required.add('mail_credentials')
        if 'api' in self.capabilities:
            required |= {'api_response', 'api_credentials'}
            if not self.api_policy or not self.api_policy_hash or not self.operations:
                raise ValueError('API 适配必须引用已核验接口策略。')
        if actual != required or len(actual) != len(self.access):
            raise ValueError('数据访问声明与实际能力不一致。')
        if any(x.persisted for x in self.access):
            raise ValueError('首版不保存原始文档、响应或凭证到适配包。')
        if len({f.key for f in self.config}) != len(self.config):
            raise ValueError('配置字段重复。')
        return self


class ImportBatch(Strict):
    as_of: datetime
    account_key: str = Field(min_length=1, max_length=200)
    holdings: list[Holding] = Field(max_length=1000)
    liabilities: dict[str, Decimal] = Field(default_factory=dict)
    totals: dict[str, Decimal]
    complete: Literal[True]
    empty_confirmed: bool = False
    warnings: list[str] = Field(default_factory=list, max_length=20)
    cost_activity: StatementActivity | None = None
    valuation: Literal['statement', 'host_quotes'] = 'statement'
    flexible_amounts: dict[str, Decimal] = Field(default_factory=dict)
    flexible_reward_meters: dict[str, dict[str, Decimal]] = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def decimal_wire_format(cls, value):
        if not isinstance(value, dict):
            return value
        for holding in value.get('holdings', []):
            for key in ('quantity', 'price', 'value', 'cost', 'settled'):
                number = holding.get(key)
                if number is not None and not isinstance(number, str):
                    raise ValueError('金额和数量必须通过十进制字符串传输。')
        for field in ('totals', 'liabilities'):
            if any(not isinstance(v, str) for v in value.get(field, {}).values()):
                raise ValueError('金额必须通过十进制字符串传输。')
        return value

    @model_validator(mode='after')
    def checked(self):
        if any(h.quantity is None for h in self.holdings):
            raise ValueError('适配包必须提供持仓数量。')
        if self.as_of.tzinfo is None or self.as_of > datetime.now(timezone.utc):
            raise ValueError('持仓时间必须带时区且不晚于现在。')
        if len({(h.market, h.symbol) for h in self.holdings}) != len(self.holdings):
            raise ValueError('同一市场的标的重复。')
        if not self.holdings and not self.empty_confirmed:
            raise ValueError('缺少明确空仓证据。')
        for value in [*self.liabilities.values(), *self.totals.values()]:
            if not value.is_finite() or value < 0:
                raise ValueError('汇总金额无效。')
        values = {}
        for holding in self.holdings:
            if holding.value is None:
                if self.valuation == 'host_quotes':
                    continue
                raise ValueError('自动导入必须提供可对账的市值。')
            values[holding.currency] = values.get(holding.currency, Decimal(0)) + holding.value
        if self.valuation == 'host_quotes':
            if self.totals:
                raise ValueError('主程序估值不能同时自报汇总金额。')
            return self
        if not self.totals or set(values) - set(self.totals):
            raise ValueError('缺少各币种汇总金额。')
        for currency, total in self.totals.items():
            if values.get(currency, Decimal(0)) != total:
                raise ValueError('持仓合计与来源汇总不一致。')
        return self


class ConnectionBody(Strict):
    adapter_id: str
    account_id: str
    partition_id: str = 'holdings'
    partition_map: dict[str, str] = Field(default_factory=dict, max_length=10)
    kind: Literal['mail', 'api']
    sender: str = Field(default='', max_length=180)
    subject: str = Field(default='', max_length=180)
    schedule: Schedule = Field(default_factory=Schedule)
    parameters: dict[str, str] = Field(default_factory=dict)
    expected_revision: str | None = None
