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
from backend.app import create_app, Engine
from backend.backup import export_backup, restore_backup
from backend.source_errors import SyncError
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
    vault.put('config', 'mail_connection', CONFIG)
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
    assert [job['id'] for job in Engine(vault).list()] == ['fx']
    assert auth.status()['needs_auth']
    assert vault.get('secret', 'microsoft')['refresh_token'] == ''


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
            assert client.post('/api/connections/usmart_mail', json=CONFIG, headers=headers).status_code in (404,422)
        finally:
            app.state.engine.connectors.active.clear()
            vault.delete('connector_connection', 'current-mail')
        assert client.delete('/api/credentials/mail', headers=headers).status_code == 200
        assert not app.state.engine.microsoft.status()['connected']
        assert [job['id'] for job in app.state.engine.list()] == ['fx']
        assert vault.get('config', 'mail_connection') == CONFIG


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
