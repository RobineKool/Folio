"""Host-mediated HTTPS for isolated browser contexts; never guest observations.

The renderer must fulfill intercepted requests from this transport, never call
route.continue_/fetch or let Chromium resolve the service a second time. Only
the Windows host advertises the bounded browser worker and its DOM proof path.
"""
import copy
import re
import ssl
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
from typing import Literal
from urllib.parse import parse_qsl, urlsplit

import httpx
from pydantic import Field, model_validator, model_serializer

from ..adapters.network import public_target
from ..adapters.package import canonical, read_json
from ..adapters.transport import tls_context
from ..network import resolve_proxy
from .browser_sessions import StoragePolicy, _origin
from .errors import ConnectorError
from .schema import ConfigField, Name, Strict, configured, json_size

Resource = Literal['document', 'xhr', 'fetch', 'script', 'stylesheet', 'image', 'font']
MAX_REQUESTS = 400
MAX_BYTES = 64 * 1024 * 1024
MAX_IN_FLIGHT = 4
PIN_LIFETIME_SECONDS = 30
MAX_BODY = 64 * 1024
BASE_HEADERS = {'accept', 'accept-language', 'content-type', 'user-agent', 'origin', 'referer'}
HOP_HEADERS = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
               'te', 'trailer', 'transfer-encoding', 'upgrade'}
HEADER_NAME = r'[A-Za-z][A-Za-z0-9-]{0,59}'
PARAMETER_NAME = r'[A-Za-z_][A-Za-z0-9_.-]{0,59}'


def _path(value):
    return (isinstance(value, str) and len(value) <= 500
            and re.fullmatch(r'/[A-Za-z0-9._~/-]*', value) is not None
            and '//' not in value and not {'.', '..'} & set(value.split('/')))


class BrowserRule(Strict):
    purpose: str = Field(min_length=3, max_length=500)
    origin: str = Field(max_length=250)
    path: str = Field(max_length=500)
    prefix: bool = False
    methods: list[Literal['GET', 'HEAD', 'POST']] = Field(default_factory=lambda: ['GET'], min_length=1, max_length=3)
    resources: list[Resource] = Field(min_length=1, max_length=7)
    interactive_only: bool = False
    frames: Literal['main', 'child', 'any'] = 'main'
    query: dict[str, ConfigField] = Field(default_factory=dict, max_length=30)
    query_constants: dict[str, str] = Field(default_factory=dict, max_length=20)
    encoding: Literal['none', 'form', 'json'] = 'none'
    json_content_type: Literal['application/x-www-form-urlencoded'] | None = None
    body: dict[str, ConfigField] = Field(default_factory=dict, max_length=30)
    body_constants: dict[str, str | int | bool] = Field(default_factory=dict, max_length=20)
    credentials: bool = False
    # Explicit site-origin authentication headers, never proxy/transport headers.
    credential_headers: list[str] = Field(default_factory=list, max_length=10)
    mime_types: list[str] = Field(min_length=1, max_length=12)
    max_bytes: int = Field(default=2 * 1024 * 1024, ge=1, le=4 * 1024 * 1024)
    cache_query: bool = False

    @model_validator(mode='after')
    def valid(self):
        if _origin(self.origin) != self.origin or not _path(self.path):
            raise ValueError('Exact HTTPS origin and canonical path required')
        if (len(set(self.methods)) != len(self.methods) or len(set(self.resources)) != len(self.resources)
                or len(set(self.mime_types)) != len(self.mime_types)):
            raise ValueError('Duplicate network declaration')
        if self.prefix and (len(self.path)<3 or not self.path.endswith('/') or 'POST' in self.methods or self.credentials
                            or set(self.resources) - {'script', 'stylesheet', 'image', 'font'}):
            raise ValueError('Prefixes are only for GET/HEAD static resources')
        if self.encoding == 'none' and (self.body or self.body_constants):
            raise ValueError('Body without an encoding')
        if self.encoding != 'none' and self.methods != ['POST']:
            raise ValueError('Body rules must exclusively declare POST')
        if self.json_content_type is not None and self.encoding!='json':
            raise ValueError('Alternate JSON content type requires strict JSON encoding')
        if 'POST' in self.methods and self.encoding == 'none':
            raise ValueError('POST needs an explicit body contract')
        if self.encoding=='form' and any(type(v) is not str for v in self.body_constants.values()):
            raise ValueError('Form constants are textual')
        if self.cache_query and (self.credentials or 'POST' in self.methods or
                set(self.resources)-{'script','stylesheet','image','font'} or self.query or self.query_constants):
            raise ValueError('Bare cache tokens are limited to public static resources')
        for schema, constants in ((self.query, self.query_constants), (self.body, self.body_constants)):
            if set(schema) & set(constants) or any(not re.fullmatch(PARAMETER_NAME, name) for name in [*schema, *constants]):
                raise ValueError('Conflicting or invalid parameter names')
            if any(len(str(value)) > 2000 for value in constants.values()):
                raise ValueError('Oversized constant')
        custom = [name.lower() for name in self.credential_headers]
        if (len(set(custom)) != len(custom) or (custom and not self.credentials)
                or any(not re.fullmatch(HEADER_NAME, name) or name.lower() in
                       BASE_HEADERS | HOP_HEADERS | {'host', 'cookie', 'set-cookie', 'content-length', 'accept-encoding', 'authorization'}
                       for name in self.credential_headers)):
            raise ValueError('Invalid credential header declaration')
        if any(not re.fullmatch(r'[a-z0-9.+-]+/[a-z0-9.+-]+', mime) for mime in self.mime_types):
            raise ValueError('Exact media types required')
        json_size(self.model_dump(mode='json'), 32 * 1024)
        return self

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.cache_query:value.pop('cache_query',None)
        if self.json_content_type is None:value.pop('json_content_type',None)
        return value


class BrowserNetworkPolicy(Strict):
    rules: dict[Name, BrowserRule] = Field(min_length=1, max_length=60)
    storage_origins: list[str] = Field(default_factory=list, max_length=30)
    cookie_domains: list[str] = Field(default_factory=list, max_length=60)

    @model_validator(mode='after')
    def valid(self):
        self.storage_policy()
        if set(self.storage_origins) != {rule.origin for rule in self.rules.values() if rule.credentials}:
            raise ValueError('Storage origin requires declared credential use')
        json_size(self.model_dump(mode='json'), 64 * 1024)
        return self

    def storage_policy(self):
        if not self.storage_origins and not self.cookie_domains:return None
        return StoragePolicy(tuple(self.storage_origins), tuple(self.cookie_domains))


@dataclass(frozen=True)
class BrowserRequest:
    # URLs, bodies and headers can contain authentication. repr never includes them.
    url: str = field(repr=False)
    method: str
    resource: str
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    body: bytes = field(default=b'', repr=False)
    child_frame: bool = False
    popup: bool = False
    download: bool = False
    service_worker: bool = False


@dataclass(frozen=True)
class BrowserResponse:
    rule: str
    status: int
    headers: tuple[tuple[str, str], ...] = field(repr=False)
    body: bytes = field(repr=False)


def _fields(values, schema, constants, *, textual):
    if not isinstance(values, dict) or set(values) - schema.keys() - constants.keys():
        raise ValueError('Undeclared request parameter')
    if any(name not in values or type(values[name]) is not type(value) or values[name] != value
           for name, value in constants.items()):
        raise ValueError('Missing or changed constant')
    arguments = {name: value for name, value in values.items() if name not in constants}
    if textual:
        for name, value in list(arguments.items()):
            if schema[name].type == 'integer':
                if not re.fullmatch(r'-?(?:0|[1-9][0-9]{0,9})', value):
                    raise ValueError('Invalid integer')
                arguments[name] = int(value)
            elif schema[name].type == 'boolean':
                if value not in ('true', 'false'):
                    raise ValueError('Invalid boolean')
                arguments[name] = value == 'true'
    configured(schema, arguments)


def _pairs(raw):
    if re.search(r'%(?![0-9a-fA-F]{2})', raw):
        raise ValueError('Malformed percent encoding')
    pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                      encoding='utf-8', errors='strict', max_num_fields=60)
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate parameters')
    return result


def authorize(policy, request, *, interactive):
    """Select exactly one signed rule; no arbitrary URL is returned to a guest."""
    try:
        if (not isinstance(request.url, str) or not 1 <= len(request.url) <= 8192
                or any(ord(c) < 33 or ord(c) == 127 for c in request.url)
                or '\\' in request.url or request.popup or request.download or request.service_worker
                or request.resource not in ('document', 'xhr', 'fetch', 'script', 'stylesheet', 'image', 'font')):
            raise ValueError('Forbidden browser channel')
        parsed = urlsplit(request.url)
        if (parsed.scheme != 'https' or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443) or parsed.fragment or '%' in parsed.netloc or not _path(parsed.path or '/')):
            raise ValueError('Invalid destination')
        origin = _origin('https://' + (parsed.hostname or ''))
        headers = {}
        if (not isinstance(request.headers, dict) or len(request.headers) > 100
                or type(request.body) is not bytes or len(request.body) > MAX_BODY):
            raise ValueError('Oversized request')
        for name, value in request.headers.items():
            key = name.lower()
            if (not re.fullmatch(HEADER_NAME, name) or key in headers or not isinstance(value, str)
                    or len(value) > 16384 or any(ord(c) < 32 or ord(c) == 127 or ord(c)>255 for c in value)):
                raise ValueError('Invalid request header')
            headers[key] = value
        if sum(len(k) + len(v) for k, v in headers.items()) > 64 * 1024:
            raise ValueError('Oversized request headers')
        matches = []
        for name, rule in policy.rules.items():
            if (rule.origin != origin or request.method not in rule.methods or request.resource not in rule.resources
                    or (rule.interactive_only and not interactive)
                    or (rule.frames == 'main' and request.child_frame) or (rule.frames == 'child' and not request.child_frame)
                    or not ((parsed.path or '/').startswith(rule.path) if rule.prefix else (parsed.path or '/') == rule.path)):
                continue
            try:
                if rule.cache_query:
                    # A fixed cache-token grammar, never an arbitrary query
                    # regex or a free-form authenticated request parameter.
                    if parsed.query and not re.fullmatch(r'(?:[A-Fa-f0-9]{8,64}(?:_[12])?|_[12])',parsed.query):
                        raise ValueError('Invalid public cache token')
                else:_fields(_pairs(parsed.query), rule.query, rule.query_constants, textual=True)
                mime = headers.get('content-type', '').split(';', 1)[0].strip().lower()
                if rule.encoding == 'none':
                    if request.body:
                        raise ValueError('Unexpected body')
                elif rule.encoding == 'form':
                    if mime != 'application/x-www-form-urlencoded' and (request.body or mime):
                        raise ValueError('Unexpected form type')
                    _fields(_pairs(request.body.decode('utf-8')), rule.body, rule.body_constants, textual=True)
                else:
                    if mime != (rule.json_content_type or 'application/json'):
                        raise ValueError('Unexpected JSON type')
                    _fields(read_json(request.body), rule.body, rule.body_constants, textual=False)
            except Exception:
                continue
            matches.append((name, rule))
        if len(matches) != 1:
            raise ValueError('Unapproved or ambiguous request')
        name, rule = matches[0]
        allowed = BASE_HEADERS | ({'cookie', 'authorization', *[s.lower() for s in rule.credential_headers]} if rule.credentials else set())
        outgoing = {k: v for k, v in headers.items() if k in allowed}
        initiators = {candidate.origin for candidate in policy.rules.values()}
        if 'origin' in outgoing and outgoing['origin'] not in initiators:
            raise ValueError('Unapproved initiator origin')
        if 'referer' in outgoing:
            ref = urlsplit(outgoing['referer'])
            ref_origin = _origin('https://' + (ref.hostname or ''))
            if ref.scheme != 'https' or ref_origin not in initiators or ref.port not in (None, 443) or ref.username is not None:
                raise ValueError('Unapproved referrer')
            # Never leak a signed URL/query to an otherwise allowed asset host.
            outgoing['referer'] = ref_origin + '/'
        outgoing['accept-encoding'] = 'identity'
        return name, rule, outgoing
    except Exception:
        raise ConnectorError('AUTHORIZATION') from None


class _ConnectionPhase:
    """Host-only transport events; never retain request/exception contents."""
    def __init__(self):
        self.failed=False
        self.sent=False

    def trace(self,event,info):
        if event in ('connection.connect_tcp.failed','connection.start_tls.failed','proxy.start_tls.failed'):
            self.failed=True
        elif event in ('http11.send_request_headers.started','http2.send_request_headers.started'):
            # HTTP CONNECT only establishes the configured proxy tunnel. Unknown
            # request shapes fail closed instead of being assumed unsent.
            if getattr(info.get('request'),'method',None)!=b'CONNECT':self.sent=True


def _certificate_error(error):
    seen=set()
    for _ in range(12):
        if error is None:return False
        if id(error) in seen:return True
        if isinstance(error,ssl.SSLCertVerificationError):return True
        seen.add(id(error));error=error.__cause__ or error.__context__
    return True  # Unknown/deep exception chains are not transient evidence.


class _RendererCookiesOnly(CookieJar):
    def extract_cookies(self, response, request):
        # Set-Cookie is filtered and delivered to the isolated renderer. HTTPX
        # must never attach a previous response's cookies to a later request.
        pass


class _OriginConnection:
    """One browser run, signed origin and proxy route. Never share TLS by IP alone."""
    def __init__(self, proxy, https_dns):
        self.proxy = proxy
        self.https_dns = https_dns
        self.lock = threading.Lock()
        self.client = None
        self.pin = None
        self.expires = 0

    def prepare(self, url, deadline, budget):
        with self.lock:
            budget()
            if self.pin is None or time.monotonic() >= self.expires:
                target, hostname = public_target(url, proxy=self.proxy, deadline=deadline, https_dns=self.https_dns)
                self.pin = (urlsplit(target).netloc, hostname)
                self.expires = time.monotonic() + PIN_LIFETIME_SECONDS
            address, hostname = self.pin
            if self.client is None:
                self.client = httpx.Client(
                    follow_redirects=False, trust_env=False, proxy=self.proxy,
                    verify=tls_context(hostname) if self.proxy else True,
                    limits=httpx.Limits(max_connections=MAX_IN_FLIGHT,
                                        max_keepalive_connections=MAX_IN_FLIGHT, keepalive_expiry=15),
                )
                self.client.cookies = _RendererCookiesOnly()
            return self.client, urlsplit(url)._replace(netloc=address).geturl(), hostname

    def close(self):
        if self.client is not None:
            self.client.close()


@contextmanager
def _response(client,request,target,hostname,headers,*,deadline,budget):
    for attempt in range(2):
        phase=_ConnectionPhase();received=False
        try:
            budget()
            with client.stream(request.method,target,headers={**headers,'Host':hostname},content=request.body,
                    timeout=max(.001,deadline-time.monotonic()),
                    extensions={'sni_hostname':hostname,'trace':phase.trace}) as response:
                received=True
                yield response
                return
        except (httpx.ConnectError,httpx.ConnectTimeout) as error:
            budget()
            if attempt or received or phase.sent or not phase.failed or _certificate_error(error):raise
            # Retry only a traced pre-request TCP/TLS failure, using the same
            # validated IP, hostname, credentials and remaining request budget.


def fetch(request, rule_name, rule, headers, *, connection_for, deadline, cancel):
    """Run only inside the bounded browser worker (including blocked DNS/reads).

    No browser/HTTP redirects, ambient proxies or client cookie jar are reused.
    Response authentication remains in this host-only object until fulfillment.
    """
    request_deadline=min(deadline,time.monotonic()+20)
    def budget():
        if cancel.is_set():
            raise ConnectorError('CANCELLED')
        stamp=time.monotonic()
        if stamp >= deadline:
            raise ConnectorError('TIMEOUT')
        # A single optional asset timing out is a failed resource, not the end
        # of the whole browser run. Preserve the outer deadline's distinction.
        if stamp >= request_deadline:raise ConnectorError('HTTP')
    try:
        budget()
        connection = connection_for(rule.origin)
        client, target, hostname = connection.prepare(request.url, request_deadline, budget)
        with _response(client,request,target,hostname,headers,deadline=request_deadline,budget=budget) as response:
            budget()
            # Reject before Chromium can follow a redirect or start a download.
            if not 200 <= response.status_code <= 599 or 300 <= response.status_code < 400:
                raise ConnectorError('HTTP')
            disposition = response.headers.get('content-disposition', '').lower()
            if 'attachment' in disposition or 'filename' in disposition:
                raise ConnectorError('AUTHORIZATION')
            mime = response.headers.get('content-type', '').split(';', 1)[0].strip().lower()
            if response.status_code != 204 and request.method != 'HEAD' and mime not in rule.mime_types:
                raise ConnectorError('SOURCE_CHANGED')
            outgoing = []
            if sum(len(k) + len(v) for k, v in response.headers.raw) > 64 * 1024:
                raise ConnectorError('LIMIT')
            hop = HOP_HEADERS | {part.strip().lower() for value in response.headers.get_list('connection')
                                  for part in value.split(',')}
            # Preserve duplicate Set-Cookie headers. The renderer is responsible
            # for delivering these to this isolated context, never to Wasm.
            for raw_name, raw_value in response.headers.raw:
                name = raw_name.decode('ascii').lower()
                value = raw_value.decode('latin1')
                if not re.fullmatch(HEADER_NAME, name) or any(ord(c) < 32 or ord(c) == 127 for c in value):
                    raise ConnectorError('HTTP')
                if name in hop | {'content-encoding', 'content-length'}:
                    continue
                if name == 'set-cookie' and not rule.credentials:
                    continue
                outgoing.append((name, value))
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                budget()
                size += len(chunk)
                if size > rule.max_bytes:
                    raise ConnectorError('LIMIT')
                chunks.append(chunk)
            budget()
            return BrowserResponse(rule_name, response.status_code, tuple(outgoing), b''.join(chunks))
    except ConnectorError:
        raise
    except Exception:
        # httpx exceptions can carry cookies, signed URLs or response snippets.
        raise ConnectorError('HTTP') from None


class BrowserNetwork:
    """One run's immutable signed policy and shared request/byte budgets."""
    def __init__(self, policy, *, interactive=False, network=None):
        # Keep validated bytes, so mutating a caller's Pydantic object does not
        # change the policy halfway through a request or browser session.
        checked = BrowserNetworkPolicy.model_validate(policy)
        self._policy = canonical(checked.model_dump(mode='json'))
        self.interactive = interactive
        self.network = copy.deepcopy(network)
        self.lock = threading.RLock()
        self.requests = self.bytes = self.in_flight = self.reserved = 0
        self.closed = False
        self._cancel = threading.Event()
        self._connections = {}

    def _connection_for(self, origin):
        with self.lock:
            if self.closed:
                raise ConnectorError('CANCELLED')
            proxy = resolve_proxy(self.network)
            key = (origin, proxy)
            if key not in self._connections:
                self._connections[key] = _OriginConnection(proxy, (self.network or {}).get('mode') == 'tun')
            return self._connections[key]

    def acquire(self, request, *, deadline, cancel):
        with self.lock:
            if self.closed or cancel.is_set():
                raise ConnectorError('CANCELLED')
            if time.monotonic() >= deadline:
                raise ConnectorError('TIMEOUT')
            policy = BrowserNetworkPolicy.model_validate_json(self._policy)
            name, rule, headers = authorize(policy, request, interactive=self.interactive)
            if (self.requests >= MAX_REQUESTS or self.in_flight >= MAX_IN_FLIGHT
                    or self.bytes + self.reserved + rule.max_bytes > MAX_BYTES):
                raise ConnectorError('LIMIT')
            self.requests += 1
            self.in_flight += 1
            self.reserved += rule.max_bytes
            closed=self._cancel
            class Cancellation:
                def is_set(self):return cancel.is_set() or closed.is_set()
            cancellation=Cancellation()
        try:
            response = fetch(request, name, rule, headers, connection_for=self._connection_for,
                             deadline=deadline, cancel=cancellation)
            with self.lock:
                if self.closed or cancel.is_set():
                    raise ConnectorError('CANCELLED')
                if time.monotonic() >= deadline:
                    raise ConnectorError('TIMEOUT')
                self.bytes += len(response.body)
            return response
        finally:
            with self.lock:
                self.in_flight -= 1
                self.reserved -= rule.max_bytes
                if self.closed and not self.in_flight:
                    self._close_connections()

    def _close_connections(self):
        for connection in self._connections.values():
            connection.close()
        self._connections.clear()

    def close(self):
        with self.lock:
            self.closed = True
            self._cancel.set()
            self.network = None
            if not self.in_flight:
                self._close_connections()
