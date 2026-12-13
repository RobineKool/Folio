"""Signed browser declarations. Data only; no platform code or guest script."""
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator, model_serializer

from .browser_network import BrowserNetworkPolicy
from .schema import Strict, Name, json_size

CAPABILITIES = frozenset({'browser.navigate', 'browser.wait', 'browser.read', 'browser.controls', 'browser.invoke', 'browser.scroll'})
TOKEN = re.compile(r'(?::scope|[.#]?[A-Za-z_][A-Za-z0-9_-]{0,79}|\[[A-Za-z_][A-Za-z0-9_-]{0,79}(?:="[A-Za-z0-9_ .:/-]{0,100}")?\])')


def selector(value, *, root=False):
    # A small, deterministic CSS subset. No engines, XPath, regex, functions,
    # sibling traversal, escaping or arbitrary pseudo selectors.
    if not isinstance(value, str) or not 1 <= len(value) <= 300 or value != value.strip():
        raise ValueError('Invalid selector')
    at = count = 0; first = True; anchored = False
    while at < len(value):
        match = TOKEN.match(value, at)
        if not match: raise ValueError('Unsupported selector')
        token = match.group(); count += 1
        if count > 20 or (not first and token[0] not in '.#['): raise ValueError('Invalid selector compound')
        if token.startswith(('.', '#')): anchored = True
        if token == ':scope' and root: raise ValueError('Unbounded root')
        at = match.end(); first = False
        if at < len(value) and value[at] in ' >':
            while at < len(value) and value[at] == ' ': at += 1
            if at < len(value) and value[at] == '>':
                at += 1
                while at < len(value) and value[at] == ' ': at += 1
            if at == len(value): raise ValueError('Trailing selector combinator')
            first = True
    if root and not anchored: raise ValueError('Root requires an id or class')
    return value


class DomGuard(Strict):
    selector: str
    present: bool = True
    text: str | None = Field(default=None, max_length=200)
    error: Literal['LOGIN_REQUIRED', 'SOURCE_CHANGED', 'INCOMPLETE'] = 'SOURCE_CHANGED'

    @field_validator('selector')
    @classmethod
    def bounded_selector(cls, value): return selector(value, root=True)

    @model_validator(mode='after')
    def valid(self):
        if not self.present and self.text is not None: raise ValueError('Absent guard cannot read text')
        return self


class BrowserPage(Strict):
    rule: Name
    guards: list[DomGuard] = Field(default_factory=list, max_length=12)
    responses: list[Name] = Field(default_factory=list,max_length=10)

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.responses))!=len(self.responses):raise ValueError('Duplicate query requirement')
        return self

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.responses:value.pop('responses',None)
        return value


class DomField(Strict):
    selector: str
    attribute: Literal['id', 'class', 'aria-label', 'title', 'alt', 'datetime'] | None = None
    required: bool = True
    max_chars: int = Field(default=1000, ge=1, le=4000)
    parent: bool = False

    @field_validator('selector')
    @classmethod
    def bounded_selector(cls, value): return selector(value)

    @model_validator(mode='after')
    def valid(self):
        if self.parent and (self.selector!=':scope' or self.attribute not in ('id','class')):
            raise ValueError('Parent metadata is limited to the row container id/class')
        return self


class DomView(Strict):
    page: Name
    root: str
    rows: str = ':scope'
    fields: dict[Name, DomField] = Field(min_length=1, max_length=20)
    max_rows: int = Field(default=100, ge=1, le=1000)

    @field_validator('root')
    @classmethod
    def bounded_root(cls, value): return selector(value, root=True)

    @field_validator('rows')
    @classmethod
    def bounded_rows(cls, value): return selector(value)


class DomControl(Strict):
    page: Name
    selector: str
    tag: Literal['button', 'a', 'div', 'section']
    label: str = Field(min_length=1, max_length=100)
    text: str | None = Field(default=None, min_length=1, max_length=200)
    actions: list[Literal['invoke', 'scroll']] = Field(min_length=1, max_length=2)
    target_page: Name | None = None
    scroll: Literal['forward', 'backward'] = 'forward'

    @field_validator('selector')
    @classmethod
    def bounded_selector(cls, value): return selector(value, root=True)

    @model_validator(mode='after')
    def valid(self):
        if len(set(self.actions)) != len(self.actions): raise ValueError('Duplicate action')
        if 'invoke' in self.actions:
            if self.tag not in ('button', 'a') or not self.text: raise ValueError('Invoke requires a named button/link')
            if (self.tag == 'a') != (self.target_page is not None): raise ValueError('Link requires a declared target page')
        elif self.target_page is not None: raise ValueError('Unused target page')
        if 'scroll' in self.actions and self.tag not in ('div', 'section'): raise ValueError('Scroll requires a container')
        return self


class BrowserDeclaration(Strict):
    version: Literal[1] = 1
    network: BrowserNetworkPolicy
    pages: dict[Name, BrowserPage] = Field(min_length=1, max_length=10)
    views: dict[Name, DomView] = Field(default_factory=dict, max_length=30)
    controls: dict[Name, DomControl] = Field(default_factory=dict, max_length=30)

    @model_validator(mode='after')
    def references(self):
        for page in self.pages.values():
            rule = self.network.rules.get(page.rule)
            if (rule is None or rule.prefix or rule.methods != ['GET'] or 'document' not in rule.resources
                    or rule.frames == 'child'):
                raise ValueError('Page requires an exact main document rule')
            for name in page.responses:
                query=self.network.rules.get(name)
                if (query is None or query.prefix or query.frames!='main'
                        or set(query.resources)-{'xhr','fetch'} or query.methods not in (['GET'],['POST'])
                        or query.origin!=rule.origin):raise ValueError('Page requires an exact same-origin source query')
        if any(v.page not in self.pages for v in [*self.views.values(), *self.controls.values()]):
            raise ValueError('Unknown page')
        if any(c.target_page is not None and c.target_page not in self.pages for c in self.controls.values()):
            raise ValueError('Unknown link target')
        json_size(self.model_dump(mode='json'), 64 * 1024)
        return self


class BrowserWait(Strict):
    page: Name
    milliseconds: int = Field(default=2000,ge=100,le=2000)
    settle_ms: int = Field(default=0,ge=0,le=2000)

    @model_validator(mode='after')
    def valid(self):
        if self.settle_ms>self.milliseconds:raise ValueError('Readiness stability exceeds wait window')
        return self


def validate_method(method, operations, capabilities):
    """Manifest reference check. This does not advertise a running driver."""
    browser_ops = [operations[name] for name in method.operations if operations[name].capability.startswith('browser.')]
    if method.browser is None:
        if browser_ops: raise ValueError('Missing browser declaration')
        return
    if method.kind != 'browser' or not browser_ops: raise ValueError('Unused browser declaration')
    declaration = BrowserDeclaration.model_validate(method.browser)
    if not {'browser.v1', *[op.capability for op in browser_ops]} <= set(capabilities):
        raise ValueError('Browser capabilities must be explicit')
    if any(page.responses for page in declaration.pages.values()) and 'browser.responses.v1' not in capabilities:
        raise ValueError('Document-local query requirements need browser.responses.v1')
    if any(rule.cache_query for rule in declaration.network.rules.values()) and 'browser.cache_query.v1' not in capabilities:
        raise ValueError('Static cache-token grammar needs browser.cache_query.v1')
    if any(rule.json_content_type is not None for rule in declaration.network.rules.values()) and 'browser.json_form.v1' not in capabilities:
        raise ValueError('Alternate strict JSON content type needs browser.json_form.v1')
    for operation in browser_ops:
        validate_operation(declaration, operation)


def validate_operation(declaration, operation):
    capability = operation.capability
    if capability not in CAPABILITIES: raise ValueError('Unknown browser operation')
    if capability=='browser.wait':
        spec=BrowserWait.model_validate(operation.spec)
        if spec.page not in declaration.pages or operation.parameters:raise ValueError('Invalid readiness request')
        return
    key = 'page' if capability == 'browser.navigate' else 'view' if capability == 'browser.read' else 'control'
    if set(operation.spec) != {key}: raise ValueError('Invalid browser operation reference')
    name = operation.spec[key]
    if not isinstance(name, str): raise ValueError('Invalid browser reference')
    values = declaration.pages if key == 'page' else declaration.views if key == 'view' else declaration.controls
    if name not in values: raise ValueError('Unknown browser reference')
    if capability == 'browser.navigate':
        required = declaration.network.rules[values[name].rule].query
        if operation.parameters != required: raise ValueError('Navigation parameters must match network declaration')
    elif capability in ('browser.invoke', 'browser.scroll'):
        field = operation.parameters.get('handle')
        if (set(operation.parameters) != {'handle'} or field.type != 'string' or not field.required
                or field.max_length > 100 or capability.split('.')[1] not in values[name].actions):
            raise ValueError('Action requires a bounded handle and declared action')
    elif operation.parameters: raise ValueError('Read operations accept no dynamic selectors')
