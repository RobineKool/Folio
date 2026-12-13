"""Host-only browser session custody; not a guest capability or identity proof.

The service stages state until independently verified financial commit. The
Windows host exposes only signed browser operations, never session custody.
No personal profile or storage-state file is used. A lease remains held until
the owning worker confirms that the browser process tree has actually closed.
"""
import copy
import json
import math
import os
import secrets
import threading
import time
import weakref
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from ..adapters.package import canonical, digest
from .authorization import Authorization
from .errors import ConnectorError
from .schema import configured

PREFIX = 'connector-browser:'
MAX_STORAGE = 2 * 1024 * 1024
MAX_AGE = 7 * 86400


def _origin(value):
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.port not in (None, 443) or parsed.path not in ('', '/')
                or parsed.query or parsed.fragment or '\\' in value or '%' in parsed.netloc):
            raise ValueError()
        host = parsed.hostname.encode('idna').decode('ascii')
        # Literal IPs (including IPv6), localhost and wildcard domains are not a
        # browser-session origin. Public DNS/IP pinning is the network driver's job.
        import ipaddress
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError()
        if len(host) > 253 or len(host.split('.')) < 2 or any(
                not part or len(part) > 63 or part.startswith('-') or part.endswith('-')
                or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in part)
                for part in host.split('.')):
            raise ValueError()
        return 'https://' + host
    except Exception:
        raise ConnectorError('OPERATION') from None


@dataclass(frozen=True)
class StoragePolicy:
    """Only host-validated, signed policy may construct this custody boundary."""
    origins: tuple[str, ...]
    cookie_domains: tuple[str, ...]

    def __post_init__(self):
        if (type(self.origins) is not tuple or type(self.cookie_domains) is not tuple
                or any(type(v) is not str for v in (*self.origins, *self.cookie_domains))
                or not 1 <= len(self.origins) <= 30 or len(set(self.origins)) != len(self.origins)
                or any(_origin(v) != v for v in self.origins)
                or not 1 <= len(self.cookie_domains) <= 60
                or len(set(self.cookie_domains)) != len(self.cookie_domains)):
            raise ConnectorError('OPERATION')
        hosts = [urlsplit(v).hostname for v in self.origins]
        for domain in self.cookie_domains:
            if (not isinstance(domain, str) or domain.startswith('..')
                    or _origin('https://' + domain.lstrip('.')) != 'https://' + domain.lstrip('.')
                    or not any(host == domain.lstrip('.') or (domain.startswith('.') and host.endswith(domain)) for host in hosts)):
                raise ConnectorError('OPERATION')

    def capture(self,value):
        """Select the declared custody subset from a fresh browser snapshot.

        Public resources can set additional cookies. They are protected from
        observation export, but must not be persisted or replayed as part of
        this connection. Restored/supplied storage still uses strict storage().
        """
        try:
            if (not isinstance(value,dict) or set(value)!={'cookies','origins'}
                    or not isinstance(value['cookies'],list) or len(value['cookies'])>1000
                    or not isinstance(value['origins'],list) or len(value['origins'])>30
                    or len(json.dumps(value,ensure_ascii=False,allow_nan=False).encode())>MAX_STORAGE):
                raise ValueError()
            if (any(not isinstance(c,dict) or not isinstance(c.get('domain'),str) for c in value['cookies'])
                    or any(not isinstance(o,dict) or not isinstance(o.get('origin'),str) for o in value['origins'])):
                raise ValueError()
            selected={'cookies':[c for c in value['cookies'] if c['domain'] in self.cookie_domains],
                'origins':[o for o in value['origins'] if o['origin'] in self.origins]}
            return self.storage(selected)
        except Exception:
            raise ConnectorError('INPUT') from None

    def storage(self, value):
        """Accept only the cookie/local-storage subset emitted by storage_state()."""
        try:
            if not isinstance(value, dict) or set(value) != {'cookies', 'origins'}:
                raise ValueError()
            if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode()) > MAX_STORAGE:
                raise ValueError()
            cookies, origins = value['cookies'], value['origins']
            if not isinstance(cookies, list) or len(cookies) > 1000 or not isinstance(origins, list) or len(origins) > 30:
                raise ValueError()
            seen = set()
            for cookie in cookies:
                keys = {'name', 'value', 'domain', 'path', 'expires', 'httpOnly', 'secure', 'sameSite'}
                if not isinstance(cookie, dict) or set(cookie) - (keys | {'partitionKey'}) or keys - set(cookie):
                    raise ValueError()
                if cookie['domain'] not in self.cookie_domains:
                    raise ValueError()
                if any(not isinstance(cookie[k], str) or len(cookie[k]) > limit or any(c in cookie[k] for c in '\r\n\x00')
                       for k, limit in [('name', 1024), ('value', 65536), ('path', 2048)]):
                    raise ValueError()
                if (not cookie['name'] or not cookie['path'].startswith('/')
                        or type(cookie['expires']) not in (int, float) or not math.isfinite(cookie['expires'])
                        or cookie['expires'] < -1 or type(cookie['httpOnly']) is not bool
                        or type(cookie['secure']) is not bool or cookie['sameSite'] not in ('Strict', 'Lax', 'None')
                        or ('partitionKey' in cookie and cookie['partitionKey'] not in self.origins)):
                    raise ValueError()
                key = (cookie['domain'], cookie['path'], cookie['name'], cookie.get('partitionKey'))
                if key in seen:
                    raise ValueError()
                seen.add(key)
            seen = set()
            for origin in origins:
                if (not isinstance(origin, dict) or set(origin) != {'origin', 'localStorage'}
                        or origin['origin'] not in self.origins or origin['origin'] in seen
                        or not isinstance(origin['localStorage'], list) or len(origin['localStorage']) > 2000):
                    raise ValueError()
                seen.add(origin['origin'])
                names = set()
                for item in origin['localStorage']:
                    if (not isinstance(item, dict) or set(item) != {'name', 'value'}
                            or any(not isinstance(item[k], str) or len(item[k]) > limit
                                   for k, limit in [('name', 1024), ('value', 65536)])
                            or not item['name'] or item['name'] in names):
                        raise ValueError()
                    names.add(item['name'])
            return copy.deepcopy(value)
        except Exception:
            # Neither validation failures nor reprs may include a token/cookie.
            raise ConnectorError('INPUT') from None


@dataclass(frozen=True)
class SessionAuthority:
    connection_id: str
    account_id: str
    adapter_id: str
    package_digest: str
    publisher: str
    revision: str
    binding: str
    connection_binding: str
    policy: StoragePolicy | None = field(repr=False)


def authority(package, connection, policy=None):
    """Derive custody from the fixed signed method, never caller-chosen origins."""
    try:
        manifest, _ = package.contents()
        selected = manifest.methods[connection['method']]
        from .browser_spec import BrowserDeclaration
        declared = BrowserDeclaration.model_validate(selected.browser).network.storage_policy()
        if policy is not None and policy != declared:
            raise ValueError()
        policy = declared
        grant = Authorization.accept(package, accepted_digest=package.digest,
            accepted_permissions=connection['grant']['permissions'], connection_id=connection['id'],
            account_id=connection['account_id'], method=connection['method'], scopes=connection['scopes'],
            browser_actions=connection['grant'].get('browser_actions',False))
        expected = json.loads(json.dumps(grant.wire()))
        actual = json.loads(json.dumps(Authorization(**connection['grant']).wire()))
        if (manifest.id != connection['adapter_id'] or selected.kind != 'browser'
                or connection['kind'] != 'browser' or expected != actual
                or configured(selected.config, connection['config']) != connection['config']):
            raise ValueError()
        binding = digest(canonical([expected, connection['config'], connection['partition_map'], asdict(policy) if policy else None]))
        return SessionAuthority(connection['id'], connection['account_id'], manifest.id, package.digest,
                                package.publisher, connection['revision'], binding, _connection_binding(connection), policy)
    except Exception:
        raise ConnectorError('AUTHORIZATION') from None


def _locked_file(vault, connection):
    """OS lock: distinct managers/processes cannot open the same session together.

    The zero-byte marker contains no session information. Never unlink it on
    release: doing so would let a new inode bypass a still-open process's lock.
    """
    directory = vault.directory / '.connector-browser-locks'
    directory.mkdir(exist_ok=True)
    path = directory / (digest(connection.encode()) + '.lock')
    handle = path.open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            # msvcrt can lock a byte beyond EOF; the marker remains empty.
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError:
        handle.close()
        raise ConnectorError('BUSY') from None


def _account_binding(account):
    return digest(canonical([account.get('fingerprint'), account.get('connector_identity'),
                             account.get('connector_identities', {})]))


def _connection_binding(connection):
    # Check even accidental database edits that forgot to rotate the revision.
    return digest(canonical({k: connection.get(k) for k in ('id', 'adapter_id', 'account_id',
        'method', 'kind', 'scopes', 'config', 'partition_map', 'grant')}))


@dataclass(eq=False)
class SessionLease:
    authority: SessionAuthority
    generation: str
    account_binding: str
    deadline: float
    cancel: object = field(repr=False)
    storage: dict | None = field(repr=False)
    _file: object = field(repr=False)
    _close_browser: object = field(default=None, repr=False)
    released: bool = False

    def attach_browser(self, closer):
        """Trusted driver callback; close the browser before releasing its lock."""
        if self.released or self._close_browser is not None:
            raise ConnectorError('CONFLICT')
        self._close_browser = closer

    def close(self):
        if self.released:
            return
        # A failing close must retain exclusivity; the bounded driver must kill
        # its worker and call close again after process death has been confirmed.
        if self._close_browser is not None:
            try:
                self._close_browser()
            except Exception:
                raise ConnectorError('BUSY') from None
            self._close_browser = None
        self.storage = None
        self._file.close()
        self.released = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class BrowserSessions:
    def __init__(self, vault):
        self.vault = vault
        self.lock = threading.RLock()
        self.leases = []
        self.stages=weakref.WeakSet()
        self.closed = False

    def _current(self, auth):
        connection = self.vault.get('connector_connection', auth.connection_id)
        package = self.vault.get('connector_package', auth.adapter_id, {})
        account = self.vault.get('account', auth.account_id)
        if (not connection or connection['revision'] != auth.revision
                or connection['account_id'] != auth.account_id or connection['adapter_id'] != auth.adapter_id
                or _connection_binding(connection) != auth.connection_binding
                or not package.get('enabled') or package.get('active') != auth.package_digest
                or package.get('publisher') != auth.publisher or not account or account['platform_id'] != auth.adapter_id):
            raise ConnectorError('CONFLICT')
        return account

    def begin(self, auth, *, interactive, deadline, cancel,reuse=False):
        with self.vault.lock,self.lock:
            self._limits(deadline, cancel)
            handle = _locked_file(self.vault, auth.connection_id)
            try:
                with self.vault.transaction():
                    account = self._current(auth)
                    account_binding = _account_binding(account)
                    key = PREFIX + auth.connection_id
                    record = self.vault.get('secret', key, {})
                    valid = (record.get('binding') == auth.binding and record.get('storage') is not None
                             and record.get('account_binding') == account_binding and record.get('expires', 0) > time.time())
                    if (interactive and not reuse) or not valid:
                        record = {'binding': auth.binding, 'account_binding': account_binding,
                                  'generation': secrets.token_hex(32), 'storage': None, 'expires': 0}
                        self.vault.put('secret', key, record)
                    elif reuse:
                        # Keep the confirmed initial state, but invalidate every
                        # earlier preview before another acquisition can log in
                        # or rotate cookies. Generation is resource continuity.
                        record={**record,'generation':secrets.token_hex(32)}
                        self.vault.put('secret',key,record)
                    if not interactive and not valid and auth.policy is not None:
                        # Persist invalidation even though no lease will open.
                        unavailable = True
                    else:
                        unavailable = False
                        storage = auth.policy.storage(record['storage']) if auth.policy and record['storage'] is not None else None
                if unavailable:
                    raise ConnectorError('LOGIN_REQUIRED')
                self._limits(deadline, cancel)
                lease = SessionLease(auth, record['generation'], account_binding, deadline, cancel, storage, handle)
                self.leases = [v for v in self.leases if not v.released] + [lease]
                return lease
            except BaseException:
                handle.close()
                raise

    def _limits(self, deadline, cancel):
        if self.closed or cancel.is_set():
            raise ConnectorError('CANCELLED')
        if time.monotonic() >= deadline:
            raise ConnectorError('TIMEOUT')

    def check(self, lease):
        self._limits(lease.deadline, lease.cancel)
        if lease.released or lease not in self.leases:
            raise ConnectorError('CONFLICT')
        account = self._current(lease.authority)
        record = self.vault.get('secret', PREFIX + lease.authority.connection_id, {})
        if (record.get('generation') != lease.generation or record.get('binding') != lease.authority.binding
                or _account_binding(account) != lease.account_binding):
            raise ConnectorError('CONFLICT')

    def save(self, lease, storage):
        """Host only, after user consent and successful source/identity verification.

        A lease/generation is resource continuity, never stable account identity.
        The eventual preview commit must separately verify its generation.
        """
        with self.vault.lock,self.lock, self.vault.transaction():
            self.check(lease)
            if lease.authority.policy is None:raise ConnectorError('AUTHORIZATION')
            value = lease.authority.policy.storage(storage)
            self.vault.put('secret', PREFIX + lease.authority.connection_id, {
                'binding': lease.authority.binding, 'account_binding': lease.account_binding,
                'generation': lease.generation, 'expires': int(time.time()) + MAX_AGE, 'storage': value})

    def assert_generation(self, auth, generation):
        """Preview commit guard; call inside the same vault transaction as commit."""
        account = self._current(auth)
        record = self.vault.get('secret', PREFIX + auth.connection_id, {})
        if (record.get('generation') != generation or record.get('binding') != auth.binding
                or record.get('account_binding') != _account_binding(account)
                or record.get('storage') is None or record.get('expires', 0) <= time.time()):
            raise ConnectorError('CONFLICT')

    def invalidate(self, connection_id):
        with self.vault.lock,self.lock, self.vault.transaction():
            for lease in self.leases:
                if lease.authority.connection_id == connection_id and not lease.released:
                    lease.cancel.set()
            for stage in self.stages:
                if stage.authority.connection_id==connection_id:
                    stage.cancel.set();stage.storage=None
            self.vault.delete('secret', PREFIX + connection_id)

    def close(self):
        with self.vault.lock,self.lock:
            self.closed = True
            for stage in self.stages:stage.cancel.set();stage.storage=None
            for lease in self.leases:
                if not lease.released:
                    lease.cancel.set()
            failed = False
            for lease in self.leases:
                try:
                    lease.close()
                except Exception:
                    failed = True
            if failed:
                raise ConnectorError('BUSY') from None

    def stage(self,lease,storage,*,automatic):
        """Private in-memory state; only a successful import can confirm it."""
        with self.vault.lock,self.lock:
            self.check(lease)
            value=lease.authority.policy.storage(storage) if lease.authority.policy else None
            stage=SessionStage(lease.authority,lease.generation,lease.account_binding,value,automatic,
                time.monotonic()+900,lease.cancel)
            self.stages.add(stage)
            return stage

    def expire_stages(self):
        with self.vault.lock,self.lock:
            for stage in self.stages:
                if time.monotonic()>=stage.expires:stage.storage=None

    @contextmanager
    def committing(self,stage,*,retain=False):
        """Hold the vault transaction across financial writes and session rebind.

        The service updates account identity and connection revision inside this
        context. Only their behavior/authority must remain unchanged on exit.
        """
        if stage is None:
            if retain:raise ConnectorError('AUTHORIZATION')
            yield;return
        with self.vault.lock,self.lock,self.vault.transaction():
            if self.closed or stage.cancel.is_set():raise ConnectorError('CANCELLED')
            if time.monotonic()>=stage.expires:raise ConnectorError('EXPIRED')
            account=self._current(stage.authority)
            record=self.vault.get('secret',PREFIX+stage.authority.connection_id,{})
            if (record.get('generation')!=stage.generation or record.get('binding')!=stage.authority.binding
                    or _account_binding(account)!=stage.account_binding):raise ConnectorError('CONFLICT')
            if stage.automatic and stage.authority.policy and (
                    record.get('storage') is None or record.get('expires',0)<=time.time()):raise ConnectorError('LOGIN_REQUIRED')
            if retain and stage.authority.policy is None:raise ConnectorError('AUTHORIZATION')
            yield
            connection=self.vault.get('connector_connection',stage.authority.connection_id)
            account=self.vault.get('account',stage.authority.account_id)
            if (not connection or _connection_binding(connection)!=stage.authority.connection_binding or not account
                    or account['platform_id']!=stage.authority.adapter_id):raise ConnectorError('CONFLICT')
            keep=stage.authority.policy is not None and (retain or stage.automatic)
            self.vault.put('secret',PREFIX+stage.authority.connection_id,{
                'binding':stage.authority.binding,'account_binding':_account_binding(account),'generation':stage.generation,
                'storage':stage.authority.policy.storage(stage.storage) if keep else None,
                'expires':int(time.time())+MAX_AGE if keep else 0})


@dataclass(eq=False)
class SessionStage:
    authority: SessionAuthority
    generation: str
    account_binding: str
    storage: dict | None = field(repr=False)
    automatic: bool
    expires: float
    cancel: object = field(repr=False)
