"""Signed, bounded HTTPS operations. Credentials and signatures stay in the host.

No platform, publisher or policy-registry branches belong in this driver. The
existing egress transport pins public IPs and verifies the original TLS name;
an isolated worker bounds DNS, proxy, TLS and streaming waits as one operation.
"""
import base64
import hmac
import ipaddress
import re
import time
from urllib.parse import quote, unquote, urlencode, urlsplit

from pydantic import Field, model_validator, model_serializer
from typing import Literal

from ..adapters.package import canonical, digest, read_json
from .broker import Observation
from .errors import ConnectorError
from .isolate import RunWorker
from .schema import Name, Strict, configured, json_size

HEADER = r'^[A-Za-z][A-Za-z0-9-]{0,59}$'
PARAMETER = r'^[A-Za-z][A-Za-z0-9_]{0,59}$'
JSON_PATH = r'^(?:\$|[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)$'
FORBIDDEN_HEADERS = {'host', 'connection', 'content-length', 'transfer-encoding',
                     'cookie', 'set-cookie', 'proxy-authorization', 'proxy-connection',
                     'accept-encoding', 'upgrade', 'trailer', 'te'}


def header_name(value):
    if value and (not re.fullmatch(HEADER, value) or value.lower() in FORBIDDEN_HEADERS):
        raise ValueError('Invalid HTTP header')


class HttpField(Strict):
    path: str = Field(pattern=JSON_PATH, max_length=200)
    optional: bool = False
    kind: Literal['scalar','length','keys'] = 'scalar'


class HttpRows(Strict):
    path: str = Field(pattern=JSON_PATH, max_length=200)
    fields: dict[Name, HttpField] = Field(min_length=1, max_length=60)
    optional: bool = False
    max_rows: int = Field(default=1000, ge=1, le=10000)


class HttpResponseError(Strict):
    field: str = Field(pattern=r'^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$', max_length=200)
    values: list[str | int | bool] = Field(min_length=1, max_length=20)
    reason: Literal[
        'API_CREDENTIALS', 'API_PERMISSION', 'API_IP', 'API_REGION', 'API_COMPLIANCE',
        'API_RATE_LIMIT', 'API_TIMESTAMP', 'API_READ_ONLY', 'API_ACCOUNT_MODE',
    ]

    @model_validator(mode='after')
    def valid(self):
        if any(isinstance(v, str) and len(v) > 100 for v in self.values):
            raise ValueError('Response error match value too long')
        if len({(type(v), v) for v in self.values}) != len(self.values):
            raise ValueError('Duplicate response error value')
        return self


class SignPart(Strict):
    source: Literal['literal', 'timestamp', 'key', 'query', 'body', 'method', 'path']
    value: str = Field(default='', max_length=200)

    @model_validator(mode='after')
    def valid(self):
        if self.source != 'literal' and self.value:
            raise ValueError('Only literal tokens have values')
        return self


class ClockRecovery(Strict):
    error: str = Field(pattern=r'^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$',max_length=200)
    equals: int
    server_time: str = Field(pattern=r'^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$',max_length=200)


class ExternalClock(Strict):
    path: str = Field(pattern=r'^/[A-Za-z0-9_/-]*$',max_length=250)
    server_time: str = Field(pattern=r'^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$',max_length=200)
    error: str = Field(pattern=r'^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$',max_length=200)
    equals: int = Field(strict=True,ge=-2147483648,le=2147483647)
    status: int = Field(default=400,strict=True)
    max_bytes: int = Field(default=65536,ge=1,le=65536)

    @model_validator(mode='after')
    def valid(self):
        if '//' in self.path or self.status not in (400,401):raise ValueError('Invalid public clock source')
        return self


class HttpAuth(Strict):
    kind: Literal['none', 'header', 'bearer', 'hmac_sha256'] = 'none'
    key: Name | None = None
    secret: Name | None = None
    key_header: str = ''
    signature_header: str = ''
    signature_parameter: str = Field(default='', pattern=r'^(?:[A-Za-z][A-Za-z0-9_]{0,59})?$')
    timestamp_header: str = ''
    timestamp_parameter: str = Field(default='', pattern=r'^(?:[A-Za-z][A-Za-z0-9_]{0,59})?$')
    parts: list[SignPart] = Field(default_factory=list, max_length=20)
    digest_encoding: Literal['hex', 'base64'] = 'hex'
    clock_recovery: ClockRecovery | None = None
    external_clock: ExternalClock | None = None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        # Credential-purpose hashes for existing declarations must not change.
        if self.external_clock is None:value.pop('external_clock',None)
        return value

    @model_validator(mode='after')
    def valid(self):
        names = [self.key_header, self.signature_header, self.timestamp_header]
        for name in names:
            header_name(name)
        present = [s.lower() for s in names if s]
        if self.clock_recovery and (self.kind!='hmac_sha256' or not any(p.source=='timestamp' for p in self.parts)):
            raise ValueError('Clock recovery requires timestamp authentication')
        if self.external_clock and (self.kind!='hmac_sha256' or self.clock_recovery or
                not (self.timestamp_header or self.timestamp_parameter) or
                not any(p.source=='timestamp' or p.source=='query' and self.timestamp_parameter for p in self.parts)):
            raise ValueError('External clock requires signed timestamp authentication')
        if len(set(present)) != len(present):
            raise ValueError('Conflicting authentication headers')
        if self.kind == 'none':
            if any((self.key, self.secret, *names, self.parts, self.signature_parameter, self.timestamp_parameter)):
                raise ValueError('Authentication on a public operation')
        elif self.kind in ('header', 'bearer'):
            if (not self.key or not self.key_header or self.secret or self.parts or
                    self.signature_header or self.signature_parameter or self.timestamp_header or self.timestamp_parameter):
                raise ValueError('Invalid key injection')
            if self.kind == 'bearer' and self.key_header.lower() != 'authorization':
                raise ValueError('Bearer requires Authorization')
        elif (not self.secret or not self.parts or
              bool(self.signature_header) == bool(self.signature_parameter) or
              (bool(self.key) != bool(self.key_header)) or
              ('key' in [p.source for p in self.parts] and not self.key) or
              (self.timestamp_parameter and self.timestamp_parameter == self.signature_parameter)):
            raise ValueError('Invalid HMAC recipe')
        return self


class HttpSpec(Strict):
    origin: str = Field(max_length=250)
    path: str = Field(pattern=r'^/[A-Za-z0-9_/-]*$', max_length=250)
    method: Literal['GET', 'POST'] = 'GET'
    encoding: Literal['query', 'json'] = 'query'
    constants: dict[str, str | int | bool] = Field(default_factory=dict, max_length=30)
    # Wire parameter -> declared operation argument. No arbitrary URL/header input.
    parameters: dict[str, Name] = Field(default_factory=dict, max_length=20)
    headers: dict[str, str] = Field(default_factory=dict, max_length=10)
    auth: HttpAuth = Field(default_factory=HttpAuth)
    fields: dict[Name, HttpField] = Field(default_factory=dict, max_length=60)
    rows: dict[Name, HttpRows] = Field(default_factory=dict, max_length=10)
    response_errors: list[HttpResponseError] = Field(default_factory=list, max_length=20)
    max_bytes: int = Field(default=2*1024*1024, ge=1, le=2*1024*1024)

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        value = handler(self)
        if not self.response_errors:
            value.pop('response_errors', None)
        return value

    def requires_structure(self):
        fields=[*self.fields.values(),*(field for row in self.rows.values() for field in row.fields.values())]
        return any(row.path=='$' for row in self.rows.values()) or any(field.path=='$' or field.kind=='keys' for field in fields)

    @model_validator(mode='after')
    def valid(self):
        parsed = urlsplit(self.origin)
        if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443)
                or parsed.path or parsed.query or parsed.fragment or not parsed.hostname or
                parsed.netloc != parsed.hostname or
                not re.fullmatch(r'[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9]+(?:[a-z0-9-]*[a-z0-9])?)+', parsed.hostname)):
            raise ValueError('An exact public HTTPS origin is required')
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError('Private origin')
        if '//' in self.path or (self.method == 'GET' and self.encoding != 'query'):
            raise ValueError('Invalid request encoding or path')
        if not self.fields and not self.rows or set(self.fields) & set(self.rows):
            raise ValueError('Explicit, disjoint response fields are required')
        names = [*self.constants, *self.parameters]
        if (len(set(names)) != len(names) or any(not re.fullmatch(PARAMETER, n) for n in names)
                or len(set(self.parameters.values())) != len(self.parameters)):
            raise ValueError('Invalid request parameters')
        for name in (self.auth.timestamp_parameter, self.auth.signature_parameter):
            if name and (name in names or self.encoding != 'query'):
                raise ValueError('Authentication parameter collision')
        auth_headers = {s.lower() for s in (self.auth.key_header, self.auth.signature_header, self.auth.timestamp_header) if s}
        seen = set()
        for name, value in self.headers.items():
            header_name(name)
            if (name.lower() in auth_headers | seen or name.lower() == 'authorization'
                    or not value.isascii() or any(ord(c) < 32 or ord(c) > 126 for c in value) or len(value) > 300):
                raise ValueError('Invalid static header')
            seen.add(name.lower())
        for value in self.constants.values():
            if len(str(value)) > 500:
                raise ValueError('Request value too long')
        return self


def select(source, path):
    if path=='$':return source
    for part in path.split('.'):
        if isinstance(source, dict):
            source = source[part]
        elif isinstance(source, list) and part.isascii() and part.isdigit():
            source = source[int(part)]
        else:
            raise KeyError(part)
    return source


def _reflects(value,sensitive):
    if not sensitive:return False
    decoded=unquote(value)
    return any(secret in value or secret in decoded or quote(secret,safe='') in value for secret in sensitive)


def check_response_errors(source, rules):
    """Fail fast with a fixed host-owned diagnostic when an API returns a declared error."""
    for rule in rules:
        try:
            actual = select(source, rule.field)
        except (KeyError, IndexError, TypeError):
            continue
        if any(type(actual) is type(v) and actual == v for v in rule.values):
            raise ConnectorError('HTTP', http_reason=rule.reason)


def project(source, spec, *, sensitive=()):
    remaining=spec.max_bytes
    def fields(value, rules):
        nonlocal remaining
        result = {}
        for name, rule in rules.items():
            try:
                item = select(value, rule.path)
            except (KeyError, IndexError, TypeError):
                if rule.optional:
                    continue
                raise ConnectorError('EVIDENCE') from None
            if rule.kind == 'length':
                if not isinstance(item, list):raise ConnectorError('EVIDENCE')
                item = len(item)
            elif rule.kind=='keys':
                if not isinstance(item,dict):raise ConnectorError('EVIDENCE')
                names=list(item)
                if len(names)>60 or any(not isinstance(name,str) or len(name)>200 for name in names):
                    raise ConnectorError('LIMIT')
                # Check decoded names before host JSON encoding can escape a
                # reflected credential. Only names, never object values, leave.
                if any(_reflects(name,sensitive) for name in names):raise ConnectorError('EVIDENCE')
                item=canonical(sorted(names)).decode('utf-8')
            if type(item) not in (str, int, bool, type(None)) or (isinstance(item, str) and len(item) > 2000):
                raise ConnectorError('LIMIT')
            # Count a lower bound while expanding rows, so repeated projections
            # cannot build an oversized object before the final exact check.
            remaining-=len(canonical({name:item}))-1
            if remaining<0:raise ConnectorError('LIMIT')
            result[name] = item
        return result
    result = fields(source, spec.fields)
    for name, rule in spec.rows.items():
        try:
            rows = select(source, rule.path)
        except (KeyError, IndexError, TypeError):
            if rule.optional:
                continue
            raise ConnectorError('EVIDENCE') from None
        if not isinstance(rows, list) or len(rows) > rule.max_rows:
            raise ConnectorError('LIMIT')
        result[name] = [fields(row, rule.fields) for row in rows]
    json_size(result, spec.max_bytes)
    return result


def request(spec, arguments, credentials, *, timestamp=None):
    """Encode once, sign those exact bytes, and return host-only request material."""
    if set(arguments) != set(spec.parameters.values()):
        raise ConnectorError('OPERATION')
    values = {**spec.constants, **{n: arguments[a] for n, a in spec.parameters.items()}}
    timestamp = str(int(time.time()*1000) if timestamp is None else timestamp)
    auth = spec.auth
    key, secret = '', ''
    for field in (auth.key, auth.secret):
        if field:
            value = credentials.get(field)
            if (not isinstance(value, str) or not 1 <= len(value) <= 2000 or not value.isascii()
                    or any(ord(c) < 33 or ord(c) > 126 for c in value)):
                raise ConnectorError('CREDENTIALS')
    if auth.key:
        key = credentials[auth.key]
    if auth.secret:
        secret = credentials[auth.secret]
    if auth.timestamp_parameter:
        values[auth.timestamp_parameter] = timestamp
    query = urlencode(sorted(values.items()), quote_via=quote, safe='') if spec.encoding == 'query' else ''
    content = canonical(values) if spec.encoding == 'json' else b''
    headers = dict(spec.headers)
    if content:
        headers['Content-Type'] = 'application/json'
    if auth.key_header:
        headers[auth.key_header] = ('Bearer ' if auth.kind == 'bearer' else '') + key
    if auth.timestamp_header:
        headers[auth.timestamp_header] = timestamp
    signature = ''
    if auth.kind == 'hmac_sha256':
        tokens = {'timestamp': timestamp, 'key': key, 'query': query, 'body': content.decode(),
                  'method': spec.method, 'path': spec.path}
        message = ''.join(p.value if p.source == 'literal' else tokens[p.source] for p in auth.parts)
        raw = hmac.digest(secret.encode(), message.encode(), 'sha256')
        signature = raw.hex() if auth.digest_encoding == 'hex' else base64.b64encode(raw).decode()
        if auth.signature_header:
            headers[auth.signature_header] = signature
        else:
            query += ('&' if query else '') + urlencode({auth.signature_parameter: signature}, quote_via=quote)
    return {'url': spec.origin + spec.path + ('?' + query if query else ''), 'headers': headers,
            'content': content, 'sensitive': [v for v in (key, secret, signature) if v]}


def acquire(spec, arguments, credentials, network, deadline, clock=None, recovery_allowed=True, request_budget=200, *, session=None):
    """Fixed worker job: no vault, callbacks from guests, or arbitrary Python."""
    from ..adapters.network import fetch,fetch_response
    try:
        spec = HttpSpec.model_validate(spec)
        transport = {} if session is None else {'session':session}
        sensitive=[]
        attempts=[]
        recovered=False
        count=0;last_request=None;clock_hashes=[];statuses=[]
        external=spec.auth.external_clock
        if type(request_budget) is not int or not 1<=request_budget<=200:raise ConnectorError('LIMIT')
        # Validate credentials and arguments before even the unsigned preflight.
        request(spec,arguments,credentials)
        def start_request():
            nonlocal count,last_request
            if count>=request_budget:raise ConnectorError('LIMIT')
            if last_request is not None:
                wait=max(0,last_request+.1-time.monotonic())
                if wait:time.sleep(min(wait,max(0,deadline-time.monotonic())))
            if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
            count+=1;last_request=time.monotonic()
        def synchronize():
            nonlocal last_request
            start_request()
            _,body=fetch_response(spec.origin+external.path,method='GET',headers={},network=network,
                limit=external.max_bytes,deadline=deadline,**transport)
            last_request=time.monotonic()
            server_time=select(read_json(body),external.server_time)
            if type(server_time) is not int or not 946684800000<=server_time<=4102444800000:
                raise ConnectorError('HTTP')
            clock_hashes.append(digest(body))
            return {'server_time':server_time,'received':time.monotonic()}
        if external and clock is None:clock=synchronize()
        def timestamp():
            return None if clock is None else clock['server_time']+int((time.monotonic()-clock['received'])*1000)
        def refresh():
            fresh = request(spec, arguments, credentials,timestamp=timestamp())
            sensitive.extend(fresh['sensitive'])
            return fresh['headers']
        def refresh_request():
            fresh=request(spec,arguments,credentials,timestamp=timestamp())
            sensitive.extend(fresh['sensitive'])
            return fresh
        refresh_headers = refresh if spec.auth.kind == 'hmac_sha256' and not spec.auth.signature_parameter and not spec.auth.timestamp_parameter else None
        for attempt in range(2):
            start_request()
            material=request(spec,arguments,credentials,timestamp=timestamp())
            sensitive.extend(material['sensitive'])
            if external:
                status,raw=fetch_response(spec.origin+spec.path,method=spec.method,network=network,limit=spec.max_bytes,
                    deadline=deadline,error_status=external.status,refresh_request=refresh_request,**transport)
                last_request=time.monotonic()
                statuses.append(status);attempts.append(digest(raw));source=read_json(raw)
                if status!=200:
                    try:error=select(source,external.error)
                    except (KeyError,IndexError,TypeError):error=None
                    if recovery_allowed and attempt==0 and type(error) is int and error==external.equals:
                        clock=synchronize();recovered=True
                        continue
                    raise ConnectorError('HTTP',http_reason='HTTP_'+str(status))
                break
            raw = fetch(material['url'], method=spec.method, headers=material['headers'],
                        content=material['content'], network=network, limit=spec.max_bytes,
                        deadline=deadline, refresh_headers=refresh_headers,**transport)
            last_request=time.monotonic()
            attempts.append(digest(raw))
            source=read_json(raw)
            recovery=spec.auth.clock_recovery
            if recovery and recovery_allowed and attempt==0:
                try:error=select(source,recovery.error)
                except (KeyError,IndexError,TypeError):error=None
                if type(error) is int and error==recovery.equals:
                    try:
                        server_time=select(source,recovery.server_time)
                    except (KeyError,IndexError,TypeError):
                        server_time=None
                    if type(server_time) is not int or not 946684800000<=server_time<=4102444800000:
                        check_response_errors(source, spec.response_errors)
                        raise ConnectorError('HTTP')
                    clock={'server_time':server_time,'received':time.monotonic()};recovered=True
                    continue
            break
        check_response_errors(source, spec.response_errors)
        result = project(source, spec,sensitive=sensitive)
        # A service may reflect credentials or the signed URL in an otherwise
        # allowed field. Such a response is rejected, never exposed to Wasm.
        def strings(value):
            if isinstance(value,str):yield value
            elif isinstance(value,dict):
                for item in value.values():yield from strings(item)
            elif isinstance(value,list):
                for item in value:yield from strings(item)
        if any(_reflects(value,sensitive) for value in strings(result)):
            raise ConnectorError('EVIDENCE')
        data={'response':result,'response_hash':digest(raw),'attempt_hashes':attempts}
        if external:data.update(clock_hashes=clock_hashes,attempt_statuses=statuses)
        return {'data':data,'clock':clock if recovered or external else None,'recovered':recovered,
                'request_count':count,'last_request':last_request}
    except ConnectorError:
        raise
    except Exception as exc:
        from ..adapters.package import AdapterError
        reason=''
        if isinstance(exc,AdapterError):
            match=re.match(r'^API_(HTTP_\d{3}|DNS|DNS_TIMEOUT|DNS_CONNECT|FAKE_IP|PROXY|TIMEOUT|TLS)[：:]',str(exc))
            if match:reason=match.group(1)
        raise ConnectorError('HTTP',http_reason=reason) from None


class HttpBroker:
    capabilities = frozenset({'http.request', 'http.v1', 'http.structure.v1', 'http.numbered_pages.v1','http.quantity_sources.v1', 'http.instruments.v1', 'http.variable_fields.v1','http.conditional_empty.v1','http.accrual.v1', 'http.response_errors.v1', 'auth.header.v1', 'auth.bearer.v1', 'auth.hmac_sha256.v1', 'auth.clock.v1','auth.external_clock.v1'})
    simulation = False

    def __init__(self, credentials=None, network=None):
        self.worker=RunWorker('http')
        self.credentials = dict(credentials or {})
        self.network = network
        self.closed = False
        self.calls = 0
        self.last_call = None
        self.clocks={}
        self.recovered=False

    def validate(self, operation):
        if operation.capability != 'http.request':
            raise ConnectorError('UNAVAILABLE')
        try:
            spec = HttpSpec.model_validate(operation.spec)
            if set(spec.parameters.values()) != set(operation.parameters):
                raise ValueError('Undeclared request argument')
        except Exception:
            raise ConnectorError('OPERATION') from None

    def execute(self, operation, arguments, *, deadline, cancel):
        self.validate(operation)
        try:
            arguments = configured(operation.parameters, arguments)
        except Exception:
            raise ConnectorError('OPERATION') from None
        if self.closed:
            raise ConnectorError('AUTHORIZATION')
        if cancel.is_set():
            raise ConnectorError('CANCELLED')
        if time.monotonic() >= deadline:
            raise ConnectorError('TIMEOUT')
        if self.calls >= 200:
            raise ConnectorError('LIMIT')
        # Per-run pacing also applies to retries. Wait is interruptible.
        if self.last_call is not None:
            wait = max(0, self.last_call + .1 - time.monotonic())
            if cancel.wait(min(wait, max(0, deadline-time.monotonic()))):
                raise ConnectorError('CANCELLED')
        if time.monotonic() >= deadline:
            raise ConnectorError('TIMEOUT')
        self.calls += 1
        self.last_call = time.monotonic()
        spec=HttpSpec.model_validate(operation.spec)
        clock_key=(spec.origin,digest(canonical(spec.auth.external_clock.model_dump()))) if spec.auth.external_clock else spec.origin
        from .isolate import execute
        value = execute('http', {'spec': operation.spec, 'arguments': arguments,
            'credentials': self.credentials, 'network': self.network, 'deadline': deadline,
            'clock':self.clocks.get(clock_key),'recovery_allowed':not self.recovered,'request_budget':201-self.calls},
            deadline=deadline, cancel=cancel, worker=self.worker)
        if value.get('clock') is not None:
            self.clocks[clock_key]=value['clock']
        self.recovered=self.recovered or value.get('recovered',value.get('clock') is not None)
        self.calls+=value.get('request_count',1)-1
        if value.get('last_request') is not None:self.last_call=value['last_request']
        # HTTP success is never by itself proof of a complete inventory.
        return Observation(value['data'], complete=False, empty=False)

    def renew_failed_worker(self):
        """Prepare a fresh transport for the next independent request only."""
        if not self.closed and self.worker.closed:
            # Spawn remains lazy. Keep the run's budget, pacing and clock state.
            self.worker=RunWorker('http')

    def close(self):
        self.credentials.clear()
        self.clocks.clear()
        self.network = None
        self.closed = True
        self.worker.close()
