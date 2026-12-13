import hashlib
import json
import time
import threading
from copy import deepcopy
from datetime import datetime, timezone
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import microsoft as ms
from backend.adapters import legacy_mail as legacy_mail
from backend.app import create_app, Engine
from backend.legacy_connectors import LegacyConnectorRetired
from backend.backup import export_backup, restore_backup
from backend.connectors import SyncError
from backend.models import Snapshot, Holding
from backend.vault import Vault

CLIENT_ID = '00000000-0000-4000-8000-000000000001'
MAIL = 'investment@example.com'
CONFIG = {'mail_provider': 'microsoft', 'username': MAIL, 'sender': 'statement@mailservice3.usmart.sg',
          'subject': '日结单', 'expected_account': 'verified'}
TOKEN = {'access_token': 'ACCESS_PRIVATE', 'refresh_token': 'REFRESH_PRIVATE', 'token_type': 'Bearer',
         'expires_in': 3600, 'scope': 'Mail.Read User.Read'}


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path / 'db', test_key=b'k' * 32)


def transport(monkeypatch, handler):
    calls = []
    def handle(request):
        calls.append(request)
        return handler(request)
    monkeypatch.setattr(ms, 'client_factory', lambda: httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=False))
    return calls


def oauth_response(request, address=MAIL):
    if request.url.path.endswith('/devicecode'):
        return httpx.Response(200, json={'device_code': 'DEVICE_PRIVATE', 'user_code': 'TEST-CODE',
            'expires_in': 900, 'interval': 5, 'verification_uri': 'https://evil.example/'})
    if request.url.path.endswith('/token'):
        return httpx.Response(200, json=TOKEN)
    if request.url.path == '/v1.0/me':
        return httpx.Response(200, json={'id': 'user-1', 'mail': address})
    return httpx.Response(200, json={'value': []})


def seed(vault, expired=False):
    vault.put('secret', 'microsoft', {**ms.token_record(TOKEN), 'client_id': CLIENT_ID, 'username': MAIL,
              'account_id': 'user-1', 'expires_at': 0 if expired else time.time() + 3600})
    vault.put('secret', 'mail', {'pdf_password': 'PDF_PRIVATE'})
    vault.put('config', 'usmart_mail', CONFIG)
    return ms.MicrosoftAuth(vault)


def test_oauth_binding_no_secret_echo_and_backup_exclusion(vault, monkeypatch, tmp_path):
    calls = transport(monkeypatch, oauth_response)
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        headers = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        payload = {'client_id': CLIENT_ID, 'username': MAIL}
        assert client.post('/api/microsoft/start', json=payload).status_code == 403
        start = client.post('/api/microsoft/start', json=payload, headers=headers).json()
        assert start['verification_uri'] == ms.VERIFY_URL
        assert 'DEVICE_PRIVATE' not in json.dumps(start)
        result = client.post('/api/microsoft/poll', json={'flow_id': start['flow_id']}, headers=headers)
        assert result.status_code == 200, result.text
        assert result.json()['status'] == 'connected'
        for route in ('/api/connections', '/api/dashboard'):
            content = client.get(route).text
            assert 'PRIVATE' not in content and 'access_token' not in content and 'refresh_token' not in content
        shared=client.get('/api/connections').json()['mail_connection']
        assert shared['username']==MAIL and shared['mail_provider']=='microsoft'
        assert 'sender' not in shared and 'schedule' not in shared
        assert not vault.get('config','usmart_mail')
        guide = client.get('/api/microsoft/guide')
        assert guide.status_code == 200 and 'Mail.Read' in guide.text and 'User.Read' in guide.text
    assert all(req.method == 'GET' for req in calls if req.url.host == 'graph.microsoft.com')
    request = next(req for req in calls if req.url.path.endswith('/devicecode'))
    assert parse_qs(request.content.decode())['scope'] == [ms.SCOPES]
    assert b'REFRESH_PRIVATE' not in (tmp_path / 'db' / 'portfolio.sqlite3').read_bytes()
    other = Vault(tmp_path / 'restore', test_key=b'r' * 32)
    restore_backup(other, export_backup(vault, 'long-test-password'), 'long-test-password')
    assert other.get('secret', 'microsoft') is None


def test_wrong_account_or_excess_permissions_not_saved(vault, monkeypatch):
    transport(monkeypatch, lambda req: oauth_response(req, 'wrong@example.com'))
    auth = ms.MicrosoftAuth(vault)
    flow = auth.start(CLIENT_ID, MAIL)
    with pytest.raises(SyncError, match='不一致'):
        auth.poll(flow['flow_id'])
    assert vault.get('secret', 'microsoft') is None
    with pytest.raises(SyncError, match='只读权限'):
        ms.token_record({**TOKEN, 'scope': 'Mail.Read User.Read Mail.Send'})


def test_poll_pending_backoff_cancel_expiry(vault, monkeypatch):
    def handler(req):
        if req.url.path.endswith('/token'):
            return httpx.Response(400, json={'error': 'slow_down', 'error_description': 'PRIVATE'})
        return oauth_response(req)
    calls = transport(monkeypatch, handler)
    auth = ms.MicrosoftAuth(vault)
    flow = auth.start(CLIENT_ID, MAIL)
    assert auth.poll(flow['flow_id']) == {'status': 'pending', 'interval': 10}
    count = len(calls)
    assert auth.poll(flow['flow_id'])['status'] == 'pending'
    assert len(calls) == count
    auth.cancel('unrelated-flow')
    assert auth.flow
    auth.cancel(flow['flow_id'])
    with pytest.raises(SyncError, match='结束'):
        auth.poll(flow['flow_id'])
    flow = auth.start(CLIENT_ID, MAIL)
    auth.flow['expires_at'] = 0
    with pytest.raises(SyncError, match='过期'):
        auth.poll(flow['flow_id'])


def test_refresh_rotates_and_revoked_grant_stops_scheduling(vault, monkeypatch):
    auth = seed(vault, expired=True)
    calls = transport(monkeypatch, lambda req: httpx.Response(200, json={**TOKEN, 'refresh_token': 'ROTATED_PRIVATE'}))
    assert auth.access_token(CONFIG) == TOKEN['access_token']
    assert vault.get('secret', 'microsoft')['refresh_token'] == 'ROTATED_PRIVATE'
    assert len(calls) == 1
    assert auth.access_token(CONFIG) == TOKEN['access_token']
    assert len(calls) == 1
    transport(monkeypatch, lambda req: httpx.Response(400, json={'error': 'invalid_grant', 'error_description': 'PRIVATE'}))
    with pytest.raises(SyncError, match='授权已失效'):
        auth.access_token(CONFIG, force=True)
    assert not Engine(vault).configured('usmart_mail')
    assert auth.status()['needs_auth']
    assert vault.get('secret', 'microsoft')['refresh_token'] == ''


def message(ident, sender=None, subject='日结单'):
    return {'id': ident, 'receivedDateTime': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'from': {'emailAddress': {'address': sender or CONFIG['sender']}}, 'subject': subject, 'hasAttachments': True}


def pdf(ident='pdf-1'):
    return {'@odata.type': '#microsoft.graph.fileAttachment', 'id': ident, 'name': 'statement.pdf',
            'contentType': 'application/pdf', 'size': 40, 'isInline': False}


def snapshot(data=b'pdf', account='verified', when='2026-09-08T00:00:00+08:00'):
    return Snapshot(source='usmart', account=account, as_of=when,
                    holdings=[Holding(symbol='TEST', name='Test', currency='USD', quantity=1, price=100)],
                    source_hash=hashlib.sha256(data).hexdigest())


def test_graph_readonly_filtering_pdf_dedup_and_rescan(vault, monkeypatch):
    auth = seed(vault)
    messages = [message('ignore', sender='other@example.com'), message('monthly', subject='月结单'), message('daily')]
    def handler(req):
        if req.url.path.endswith('/$value'):
            return httpx.Response(200, content=b'pdf')
        if req.url.path.endswith('/attachments'):
            return httpx.Response(200, json={'value': [pdf()]})
        return httpx.Response(200, json={'value': messages})
    calls = transport(monkeypatch, handler)
    monkeypatch.setattr(legacy_mail, 'parse_statement_isolated', lambda data, password: snapshot(data))
    result = legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert '匹配 1 封，新增 1 份' in result
    assert '检查 0 封' in legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    messages.append(message('resent'))
    assert '新增 0 份' in legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert len(vault.all('snapshot')) == 1
    assert all(req.method == 'GET' for req in calls)
    assert all('ignore' not in str(req.url) and 'monthly' not in str(req.url) for req in calls)
    assert all(req.headers['prefer'] == 'IdType="ImmutableId"' for req in calls)


def test_graph_resume_across_pages_and_fifty_mail_limit(vault, monkeypatch):
    auth = seed(vault)
    pages = {'0': [message(str(i), subject='Unrelated') for i in range(50)], '50': [message('50', subject='Unrelated')]}
    def handler(req):
        offset = req.url.params.get('$skip', '0')
        body = {'value': pages[offset]}
        if offset == '0':
            body['@odata.nextLink'] = ms.GRAPH + '/me/mailFolders/inbox/messages?$skip=50'
        return httpx.Response(200, json=body)
    transport(monkeypatch, handler)
    assert '检查 50 封' in legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert '检查 1 封' in legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert len(vault.all('graph_mail_state')[0]['seen']) == 51
    assert vault.all('graph_mail_state')[0]['next_url'] is None


@pytest.mark.parametrize('url', ['https://evil.example/v1.0/me/mailFolders/inbox/messages',
    'https://graph.microsoft.com.evil.example/v1.0/me/mailFolders/inbox/messages',
    'https://graph.microsoft.com/v1.0/me/sendMail', 'http://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages'])
def test_reject_untrusted_pagination_without_sending_tokens(vault, monkeypatch, url):
    auth = seed(vault)
    calls = transport(monkeypatch, lambda req: httpx.Response(200, json={'value': [], '@odata.nextLink': url}))
    with pytest.raises(SyncError, match='分页地址异常'):
        legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert len(calls) == 1 and calls[0].url.host == 'graph.microsoft.com'


def test_invalid_second_pdf_does_not_commit_first_or_advance(vault, monkeypatch):
    auth = seed(vault)
    def handler(req):
        if req.url.path.endswith('/$value'):
            return httpx.Response(200, content=b'bad' if '/bad/' in req.url.path else b'good')
        if req.url.path.endswith('/attachments'):
            return httpx.Response(200, json={'value': [pdf(), pdf('bad')]})
        return httpx.Response(200, json={'value': [message('multi')]})
    transport(monkeypatch, handler)
    monkeypatch.setattr(legacy_mail, 'parse_statement_isolated', lambda data, pw: snapshot(data, 'wrong' if data == b'bad' else 'verified'))
    with pytest.raises(SyncError, match='账户不一致'):
        legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert not vault.all('snapshot') and not vault.all('graph_mail_state')


def test_missing_pdf_oversized_pdf_and_remote_error_are_safe(vault, monkeypatch):
    auth = seed(vault)
    attachments = []
    def handler(req):
        return httpx.Response(200, json={'value': attachments if req.url.path.endswith('/attachments') else [message('one')]})
    transport(monkeypatch, handler)
    with pytest.raises(SyncError, match='未发现'):
        legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    attachments.append({**pdf(), 'size': 13 * 1024 * 1024})
    with pytest.raises(SyncError, match='大小不受支持'):
        legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    transport(monkeypatch, lambda req: httpx.Response(403, json={'error': 'ACCESS_PRIVATE'}))
    with pytest.raises(SyncError) as error:
        legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert 'PRIVATE' not in str(error.value)
    assert not vault.all('snapshot') and not vault.all('graph_mail_state')
    assert 'PRIVATE' not in str(vault.all('event'))


def test_expired_access_token_retries_once_with_refresh(vault, monkeypatch):
    auth = seed(vault)
    def handler(req):
        if req.url.host == 'login.microsoftonline.com':
            return httpx.Response(200, json={**TOKEN, 'access_token': 'NEW_ACCESS'})
        if req.headers['Authorization'] == 'Bearer NEW_ACCESS':
            return httpx.Response(200, json={'value': []})
        return httpx.Response(401, json={})
    calls = transport(monkeypatch, handler)
    assert '检查 0 封' in legacy_mail.sync_microsoft(vault, CONFIG, {'pdf_password': 'test'}, auth)
    assert len(calls) == 3


def test_settings_cancel_pending_login_disconnect_and_sync_lock(vault, monkeypatch):
    transport(monkeypatch, oauth_response)
    app = create_app(vault, run_scheduler=False)
    with TestClient(app) as client:
        headers = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        start = client.post('/api/microsoft/start', json={'client_id': CLIENT_ID, 'username': MAIL}, headers=headers).json()
        assert client.post('/api/mail/connection', json={'username': MAIL, 'mail_provider': 'microsoft'}, headers=headers).status_code == 200
        assert client.post('/api/microsoft/poll', json={'flow_id': start['flow_id']}, headers=headers).status_code == 400
        seed(vault)
        vault.put('connector_connection', 'current-mail', {'kind': 'mail'})
        app.state.engine.connectors.active['current-mail'] = object()
        try:
            assert client.delete('/api/microsoft/connection', headers=headers).status_code == 409
            assert client.post('/api/mail/connection', json={'username': MAIL}, headers=headers).status_code == 409
            assert client.post('/api/connections/usmart_mail', json=CONFIG, headers=headers).status_code == 410
        finally:
            app.state.engine.connectors.active.clear()
            vault.delete('connector_connection', 'current-mail')
        assert client.delete('/api/credentials/mail', headers=headers).status_code == 200
        assert not app.state.engine.microsoft.status()['connected']
        assert not app.state.engine.configured('usmart_mail')
        assert vault.get('config', 'usmart_mail') == CONFIG


def test_cancel_while_microsoft_response_in_flight_does_not_store(vault, monkeypatch):
    auth = ms.MicrosoftAuth(vault)
    cancellation = []
    def handler(req):
        if req.url.path == '/v1.0/me':
            thread = threading.Thread(target=auth.cancel, args=(auth.flow['id'],))
            cancellation.append(thread)
            thread.start()
            assert auth.flow['cancelled'].wait(2)
        return oauth_response(req)
    transport(monkeypatch, handler)
    flow = auth.start(CLIENT_ID, MAIL)
    with pytest.raises(SyncError, match='已取消'):
        auth.poll(flow['flow_id'])
    cancellation[0].join(2)
    assert not cancellation[0].is_alive()
    assert vault.get('secret', 'microsoft') is None


def test_temporary_refresh_failure_preserves_grant_for_retry(vault, monkeypatch):
    auth = seed(vault, expired=True)
    transport(monkeypatch, lambda req: httpx.Response(503, json={'error': 'temporarily_unavailable'}))
    with pytest.raises(SyncError, match='暂时失败'):
        auth.access_token(CONFIG)
    assert auth.status()['connected']
    assert vault.get('secret', 'microsoft')['refresh_token'] == TOKEN['refresh_token']


def test_retired_engine_preserves_microsoft_grant_and_legacy_schedule(vault, monkeypatch):
    seed(vault, expired=True)
    from backend.models import Schedule
    schedule = Schedule(mode='daily', times=['09:00', '21:00']).model_dump(mode='json')
    vault.put('config', 'usmart_mail', {**CONFIG, 'schedule': schedule})
    def handler(req):
        if req.url.host == 'login.microsoftonline.com':
            return httpx.Response(200, json=TOKEN)
        return httpx.Response(200, json={'value': []})
    calls = transport(monkeypatch, handler)
    engine = Engine(vault)
    before = {kind: deepcopy(vault.all(kind)) for kind in ('secret', 'config', 'job', 'snapshot')}
    try:
        assert not engine.configured('usmart_mail')
        with pytest.raises(LegacyConnectorRetired):engine.run('usmart_mail')
        assert calls == [] and all(vault.all(kind) == value for kind, value in before.items())
        assert vault.get('config', 'usmart_mail')['schedule'] == schedule
    finally:
        engine.close()
