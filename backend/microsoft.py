"""Personal Outlook OAuth device flow and strictly read-only Graph access.

Device codes live only in this process. Tokens live only in the encrypted vault's
secret namespace, which is excluded from portable backups and API responses.
"""
import hashlib
import json
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode, urlsplit

import httpx

from .source_errors import SyncError
from .mail_connection import read as mailbox_profile, save as save_mailbox, HOSTS
from .models import now
from .portfolio import save_snapshot

AUTHORITY = 'https://login.microsoftonline.com/consumers/oauth2/v2.0'
GRAPH = 'https://graph.microsoft.com/v1.0'
SCOPES = 'https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/User.Read offline_access'
VERIFY_URL = 'https://microsoft.com/devicelogin'
REAUTH = '微软授权已失效，请在连接设置中重新登录 Outlook；已有持仓仍保留。'


def client_factory():
    return httpx.Client(timeout=25, follow_redirects=False, trust_env=False)


def read_limited(client, method, url, limit=1024 * 1024, **kwargs):
    """No redirects, no unbounded response buffering, and no raw remote errors."""
    try:
        with client.stream(method, url, **kwargs) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > limit:
                    raise SyncError('微软接口返回内容过大，已停止读取。')
            return response.status_code, bytes(body)
    except httpx.HTTPError:
        raise SyncError('暂时无法连接微软服务，请检查网络后重试。') from None


def oauth_post(client, endpoint, data):
    status, raw = read_limited(client, 'POST', AUTHORITY + endpoint, data=data)
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError()
    except (ValueError, TypeError):
        raise SyncError('微软授权响应格式异常，请稍后重试。') from None
    return status, result


def token_record(data, previous=None):
    scopes = {s.removeprefix('https://graph.microsoft.com/').lower() for s in data.get('scope', '').split()}
    allowed = {'mail.read', 'user.read', 'offline_access', 'openid', 'profile', 'email'}
    if not {'mail.read', 'user.read'} <= scopes or not scopes <= allowed:
        raise SyncError('微软未返回预期的只读权限。请使用仅配置 Mail.Read 和 User.Read 委托权限的独立应用。')
    try:
        lifetime = int(data['expires_in'])
        access = data['access_token']
        refresh = data.get('refresh_token') or (previous or {}).get('refresh_token')
        if data.get('token_type', '').lower() != 'bearer' or not isinstance(access, str) or not access or not isinstance(refresh, str) or not refresh or lifetime <= 0:
            raise ValueError()
    except (KeyError, ValueError, TypeError):
        raise SyncError('微软未返回可续期的授权，请重新登录并允许保持访问权限。') from None
    return {**(previous or {}), 'access_token': access, 'refresh_token': refresh,
            'expires_at': time.time() + lifetime, 'needs_auth': False}


def graph_read(client, token, path, *, binary=False, limit=1024 * 1024):
    if not path.startswith('/') or path.startswith('//') or '..' in path:
        raise SyncError('拒绝异常的微软接口地址。')
    status, raw = read_limited(client, 'GET', GRAPH + path, limit=limit,
                               headers={'Authorization': 'Bearer ' + token, 'Prefer': 'IdType="ImmutableId"'})
    if status == 401:
        raise SyncError(REAUTH)
    if status == 403:
        raise SyncError('微软拒绝读取邮件，请检查 Mail.Read 委托权限并重新授权。')
    if status == 429:
        raise SyncError('微软暂时限制了读取频率，请稍后重试；下次会继续检查。')
    if status != 200:
        raise SyncError(f'微软邮件读取失败（HTTP {status}），保留已有持仓。')
    if binary:
        return raw
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, TypeError):
        raise SyncError('微软邮件响应格式异常。') from None


class MicrosoftAuth:
    def __init__(self, vault):
        self.vault = vault
        self.lock = threading.RLock()
        self.flow = None

    def status(self):
        value = self.vault.get('secret', 'microsoft', {})
        return {'connected': bool(value.get('refresh_token')) and not value.get('needs_auth', False),
                'needs_auth': value.get('needs_auth', False), 'username': value.get('username', ''),
                'client_id': value.get('client_id', '')}

    def start(self, client_id, username):
        try:
            client_id = str(uuid.UUID(client_id.strip()))
        except ValueError:
            raise SyncError('请填写你自己注册的 Application (client) ID，格式为 UUID。') from None
        username = username.strip().casefold()
        if '@' not in username or any(c.isspace() for c in username):
            raise SyncError('请填写投资专用 Outlook 邮箱地址。')
        with self.lock, client_factory() as client:
            status, data = oauth_post(client, '/devicecode', {'client_id': client_id, 'scope': SCOPES})
            if status != 200:
                raise SyncError('无法开始微软授权。请核对应用 ID、个人 Microsoft 账户支持及“允许公共客户端流”设置。')
            if not all(data.get(k) for k in ('device_code', 'user_code', 'expires_in')):
                raise SyncError('微软未返回有效的设备授权码。')
            self.flow = {'id': secrets.token_urlsafe(24), 'client_id': client_id, 'username': username,
                         'device_code': data['device_code'], 'expires_at': time.time() + min(int(data['expires_in']), 1800),
                         'interval': max(int(data.get('interval', 5)), 5), 'next_poll': 0,
                         'cancelled': threading.Event()}
            # Fixed trusted verification URL; never render upstream message HTML or a returned URL.
            return {'flow_id': self.flow['id'], 'user_code': data['user_code'], 'verification_uri': VERIFY_URL,
                    'expires_at': self.flow['expires_at'], 'interval': self.flow['interval']}

    def poll(self, flow_id):
        with self.lock:
            flow = self.flow
            if not flow or not secrets.compare_digest(flow['id'], flow_id):
                raise SyncError('授权会话已结束，请重新开始登录。')
            if time.time() >= flow['expires_at']:
                self.flow = None
                raise SyncError('微软登录码已过期，请重新开始登录。')
            if time.time() < flow['next_poll']:
                return {'status': 'pending', 'interval': flow['interval']}
            flow['next_poll'] = time.time() + flow['interval']
            with client_factory() as client:
                status, data = oauth_post(client, '/token', {'client_id': flow['client_id'],
                    'grant_type': 'urn:ietf:params:oauth:grant-type:device_code', 'device_code': flow['device_code']})
                if data.get('error') in ('authorization_pending', 'slow_down') or status == 429:
                    if data.get('error') == 'slow_down' or status == 429:
                        flow['interval'] += 5
                    flow['next_poll'] = time.time() + flow['interval']
                    return {'status': 'pending', 'interval': flow['interval']}
                if status != 200:
                    self.flow = None
                    raise SyncError('微软授权未完成或已取消，请重新开始登录。')
                record = token_record(data)
                profile = graph_read(client, record['access_token'], '/me?$select=id,mail,userPrincipalName')
                address = (profile.get('mail') or profile.get('userPrincipalName') or '').strip().casefold()
                if address != flow['username'] or not profile.get('id'):
                    raise SyncError('登录的微软主邮箱与填写的投资邮箱不一致，未保存授权。请切换账户，或填写该邮箱的主地址。')
                # Prove mailbox access before reporting the connection as usable.
                graph_read(client, record['access_token'], '/me/mailFolders/inbox/messages?$top=1&$select=id')
            if flow['cancelled'].is_set():
                self.flow = None
                raise SyncError('本次微软登录已取消，未保存授权。')
            record.update(client_id=flow['client_id'], username=address, account_id=profile['id'], connected_at=now())
            self.vault.put('secret', 'microsoft', record)
            config = mailbox_profile(self.vault)
            config.update(mail_provider='microsoft', username=address)
            if config['host'] not in HOSTS:config['host']='imap.163.com'
            save_mailbox(self.vault, config)
            self.flow = None
            return {'status': 'connected', **self.status()}

    def cancel(self, flow_id):
        # Set before taking the lock so cancellation can stop a poll in flight.
        flow = self.flow
        if flow and secrets.compare_digest(flow['id'], flow_id):
            flow['cancelled'].set()
        with self.lock:
            if self.flow and secrets.compare_digest(self.flow['id'], flow_id):
                self.flow = None

    def disconnect(self):
        with self.lock:
            self.flow = None
            self.vault.delete('secret', 'microsoft')

    def access_token(self, config, *, force=False):
        with self.lock:
            record = self.vault.get('secret', 'microsoft', {})
            if not record.get('refresh_token') or record.get('needs_auth') or record.get('username') != config['username'].strip().casefold():
                raise SyncError(REAUTH)
            if not force and record.get('expires_at', 0) > time.time() + 120:
                return record['access_token']
            with client_factory() as client:
                status, data = oauth_post(client, '/token', {'client_id': record['client_id'],
                    'grant_type': 'refresh_token', 'refresh_token': record['refresh_token'], 'scope': SCOPES})
            if status != 200:
                if data.get('error') in ('invalid_grant', 'interaction_required', 'invalid_client', 'unauthorized_client'):
                    record.update(needs_auth=True, access_token='', refresh_token='')
                    self.vault.put('secret', 'microsoft', record)
                    raise SyncError(REAUTH)
                raise SyncError('微软授权续期暂时失败，请稍后重试。')
            record = token_record(data, record)
            self.vault.put('secret', 'microsoft', record)
            return record['access_token']


def checked_next_link(url, resource):
    if not url:
        return None
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != 'graph.microsoft.com' or parsed.path != '/v1.0' + resource or parsed.fragment:
        raise SyncError('微软分页地址异常，已拒绝向其他地址发送授权。')
    return parsed.path.removeprefix('/v1.0') + ('?' + parsed.query if parsed.query else '')
