"""Shared mailbox settings and encrypted IMAP connections owned by the host."""
import http.client
import imaplib
from imaplib import IMAP4
import ipaddress
import re
import ssl
from contextlib import contextmanager, suppress
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator

from .network import local_proxy_url, resolve_proxy, NetworkConfigError
from .source_errors import SyncError

PROFILE_FIELDS = ('username', 'host', 'mail_provider')
HOSTS = ('imap.qq.com', 'imap.163.com', 'imap.126.com', 'imap.gmail.com')


class MailConnectionBody(BaseModel):
    username: str = Field(max_length=180)
    host: str = Field(default='imap.163.com', max_length=253)
    mail_provider: Literal['imap', 'microsoft'] = 'imap'
    port: int = Field(default=993, strict=True, ge=1, le=65535)
    security: Literal['tls', 'starttls'] = 'tls'
    login: str = Field(default='', max_length=180)
    route: Literal['direct', 'system', 'manual'] = 'direct'
    proxy_url: str = Field(default='', max_length=200)

    @model_validator(mode='after')
    def validate_connection(self):
        self.username, self.login = self.username.strip(), self.login.strip()
        if not self.username or any(ord(c)<32 for c in self.username + self.login):
            raise ValueError('Invalid mailbox login')
        if self.mail_provider == 'microsoft':
            if self.host not in HOSTS:
                self.host = HOSTS[1]
            return self
        host = self.host.strip().lower()
        if '%' in host or not host:
            raise ValueError('Invalid IMAP host')
        try:
            host = str(ipaddress.ip_address(host))
        except ValueError:
            host = host.encode('idna').decode('ascii')
            if len(host)>253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                                       for label in host.split('.')):
                raise ValueError('Invalid IMAP host')
        self.host = host
        self.proxy_url = local_proxy_url(self.proxy_url) if self.route == 'manual' else ''
        return self

    def profile(self):
        # Omit default extensions to preserve old grants and backup round trips.
        data = {key:getattr(self,key) for key in PROFILE_FIELDS}
        if self.mail_provider == 'imap':
            data.update(self.model_dump(exclude_defaults=True))
        return data


def read(vault):
    current = vault.get('config', 'mail_connection')
    if current is None:
        old = vault.get('config', 'usmart_mail', {})
        return {key: old.get(key, '') for key in PROFILE_FIELDS}
    return {k:v for k,v in current.items() if k in MailConnectionBody.model_fields}


def destination(profile):
    return [profile.get('mail_provider'), profile.get('username'), profile.get('host'),
            profile.get('port',993), profile.get('security','tls'), profile.get('login','')]


def save(vault, values):
    profile = MailConnectionBody.model_validate(values).profile()
    with vault.transaction():
        if destination(read(vault)) != destination(profile):
            # A saved password must never follow an edit to a different server.
            existing = vault.get('secret', 'mail', {})
            if existing:
                existing.pop('auth_code', None)
                existing.pop('mail_target', None)
                vault.put('secret', 'mail', existing)
        vault.put('config', 'mail_connection', profile)
    return profile


class _Tunnel(IMAP4):
    """CONNECT carries IMAP bytes only. End-to-end TLS still verifies the mail host."""
    def __init__(self, settings, proxy, context):
        self.proxy = urlsplit(proxy)
        self.tls = context if settings.security == 'tls' else None
        super().__init__(settings.host, settings.port, timeout=20)

    def _create_socket(self, timeout):
        connection = http.client.HTTPConnection(self.proxy.hostname, self.proxy.port, timeout=timeout)
        host = f'[{self.host}]' if ':' in self.host else self.host
        connection.set_tunnel(host, self.port)
        try:
            connection.connect()
            sock, connection.sock = connection.sock, None
            return self.tls.wrap_socket(sock, server_hostname=self.host) if self.tls else sock
        finally:
            connection.close()


@contextmanager
def inbox(config, credentials, identify):
    options = MailConnectionBody.model_validate(config)
    code = credentials.get('auth_code', '')
    target = credentials.get('mail_target')
    legacy = options.host in HOSTS and options.port == 993 and options.security == 'tls' and not options.login
    if (options.mail_provider != 'imap' or not code or any(c in code for c in '\r\n\0')
            or (not (legacy and target is None) and target != destination(options.profile()))):
        raise SyncError('请为当前邮箱服务器重新保存授权码或应用密码。')
    client = None
    stage = '无法连接 IMAP 服务器，请检查地址、端口以及代理设置。'
    try:
        context = ssl.create_default_context()
        proxy = resolve_proxy({'mode':options.route,'proxy_url':options.proxy_url})
        if proxy:
            client = _Tunnel(options, proxy, context)
        elif options.security == 'tls':
            client = imaplib.IMAP4_SSL(options.host, options.port, ssl_context=context, timeout=20)
        else:
            client = imaplib.IMAP4(options.host, options.port, timeout=20)
        if options.security == 'starttls':
            stage = '服务器未能启用 STARTTLS，已停止登录。'
            if client.starttls(ssl_context=context)[0] != 'OK':
                raise SyncError(stage)
        stage = '邮箱登录失败，请检查 IMAP 服务、登录名和应用密码。仅支持 OAuth 的邮箱需专用授权。'
        login = options.login or options.username
        capabilities = _capabilities(client)
        if 'AUTH=PLAIN' in capabilities and (
                'LOGINDISABLED' in capabilities or not (login+code).isascii()):
            client.authenticate('PLAIN', lambda _: b'\0'+login.encode()+b'\0'+code.encode())
        else:
            if not re.fullmatch(r'[\w.+@%-]+',login):
                login = '"' + login.replace('\\','\\\\').replace('"','\\"') + '"'
            client.login(login, code)
        identify(client)
        stage = '无法只读打开收件箱，请检查邮箱访问权限。'
        if client.select('INBOX', readonly=True)[0] != 'OK':
            raise SyncError(stage)
        stage = '收件箱读取中断，请检查网络并重试。'
        yield client
    except SyncError:
        raise
    except ssl.SSLError:
        raise SyncError('TLS 握手或证书校验失败，请检查服务器域名及加密方式。') from None
    except (IMAP4.error, OSError, http.client.HTTPException, UnicodeError, NetworkConfigError):
        raise SyncError(stage) from None
    finally:
        if client is not None:
            with suppress(Exception):
                client.logout()


def _capabilities(mailbox):
    return {c.decode().upper() if isinstance(c, bytes) else c.upper()
            for c in getattr(mailbox, 'capabilities', ())}


def identify_mail_client(mailbox):
    """RFC 2971 client identification, without device or personal identifiers."""
    if 'ID' in _capabilities(mailbox):
        typ, _ = mailbox.xatom('ID', '("name" "Folio Local" "version" "0.2.0")')
        if typ != 'OK':
            raise SyncError('邮箱未接受客户端标识，请检查邮箱的第三方客户端设置。')
