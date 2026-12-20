"""Synthetic mailbox fixtures only; no personal messages or documents."""
import hashlib
from copy import deepcopy
from email.message import EmailMessage

import pytest
import httpx
from fastapi.testclient import TestClient

from backend.adapters import legacy_mail as legacy_mail
from backend.app import Engine, create_app
from backend.connectors import sync_mail, SyncError, identify_mail_client
from backend.cost_review import carry_candidates
from backend.licaitong import CertificateError
from backend.legacy_connectors import LegacyConnectorRetired
from backend.mail_connection import read as mailbox_profile
from backend.models import Snapshot, Holding
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault

CONFIG = {'username': 'investment@example.com', 'host': 'imap.163.com', 'mail_provider': 'imap',
          'sender': 'proof@example.com', 'subject': 'Certificate', 'expected_account': 'Verified funds', 'document_kind': 'licaitong'}


def proof(digest='baseline', day=1, identity='synthetic-owner', quantity='10'):
    return Snapshot(source='licaitong', method='certificate', account='Verified funds',
                    as_of=f'2026-09-{day:02d}T10:00:00+08:00', source_hash=digest,
                    summary={'account_fingerprint': identity},
                    holdings=[Holding(symbol='000001', name='Test fund', currency='CNY', quantity=quantity, value='120')])


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path, test_key=b'C' * 32)
    save_snapshot(v, proof())
    v.put('config', 'usmart_mail', {**CONFIG, 'sender': 'broker@example.com', 'subject': 'Daily'})
    v.put('config', 'licaitong_mail', {'sender': CONFIG['sender'], 'subject': CONFIG['subject'], 'expected_account': CONFIG['expected_account']})
    v.put('secret', 'mail', {'auth_code': 'synthetic-auth', 'pdf_password': 'broker-only-password'})
    yield v
    v.db.close()


def message(sender='proof@example.com', subject='Certificate', attachments=(b'%PDF-new',)):
    msg = EmailMessage(); msg['From'] = sender; msg['Subject'] = subject
    msg.set_content('Synthetic fixture')
    for data in attachments:
        msg.add_attachment(data, maintype='application', subtype='pdf', filename='proof.pdf')
    return msg.as_bytes()


def mailbox(monkeypatch, messages):
    calls = []
    class Mail:
        capabilities = ('IMAP4rev1', 'ID')
        def __init__(self, host, port, **kwargs):
            assert host == 'imap.163.com' and port == 993
            self.identified = False
        def login(self, username, password):
            assert username == CONFIG['username'] and password == 'synthetic-auth'
        def select(self, folder, readonly):
            assert self.identified
            assert folder == 'INBOX' and readonly is True
            return 'OK', []
        def xatom(self, command, value):
            assert command == 'ID'
            assert value == '("name" "Folio Local" "version" "0.2.0")'
            self.identified = True
            return 'OK', []
        def response(self, name):
            return 'UIDVALIDITY', [b'10']
        def uid(self, command, *args):
            calls.append((command, args))
            if command == 'search':
                return 'OK', [b' '.join(str(i).encode() for i in range(1, len(messages) + 1))]
            assert command == 'fetch' and 'BODY.PEEK' in args[1]
            raw = messages[int(args[0]) - 1]
            return 'OK', [(f'1 (RFC822.SIZE {len(raw)} BODY[])'.encode(), raw)]
        def logout(self):
            pass
    monkeypatch.setattr('backend.connectors.imaplib.IMAP4_SSL', Mail)
    return calls


def parser(monkeypatch, *, quantity='10'):
    passwords = []
    def parse(data, password, account):
        passwords.append(password)
        assert account == CONFIG['expected_account']
        if data == b'%PDF-broken':
            raise CertificateError('明细与合计不一致。')
        return proof(hashlib.sha256(data).hexdigest(), day=2,
                     identity='other-owner' if data == b'%PDF-other' else 'synthetic-owner', quantity=quantity)
    monkeypatch.setattr('backend.adapters.legacy_mail.parse_certificate_isolated', parse)
    monkeypatch.setattr('backend.adapters.official.document', lambda registry, platform, data, password, account: parse(data, password, account))
    return passwords


def test_readonly_independent_password_dedup_and_cost_review(vault, monkeypatch):
    row = dashboard(vault)['holdings'][0]
    vault.put('override', row['id'], {'snapshot_id': row['snapshot_id'], 'cost': '100'})
    messages = [message(sender='irrelevant@example.com'), message(subject='Other'), message()]
    calls = mailbox(monkeypatch, messages)
    passwords = parser(monkeypatch)
    result = sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    assert '匹配 1 封，新增 1 份资产证明' in result
    assert passwords == ['']  # Never reuse the broker PDF password.
    assert '检查 0 封' in sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    messages.append(message())
    assert '新增 0 份' in sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    assert len(vault.all('snapshot')) == 2
    rows = dashboard(vault)['holdings']
    assert rows[0]['cost'] is None
    assert carry_candidates(vault, rows)[0]['cost'] == '100'
    assert vault.get('override', row['id'])['cost'] == '100'
    assert all(command in ('search', 'fetch') for command, _ in calls)


@pytest.mark.parametrize('bad', [b'%PDF-other', b'%PDF-broken'])
def test_all_attachments_validate_before_any_save_and_retry_failed_uid(vault, monkeypatch, bad):
    messages = [message(attachments=(b'%PDF-new', bad))]
    mailbox(monkeypatch, messages); parser(monkeypatch)
    with pytest.raises(CertificateError):
        sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    assert len(vault.all('snapshot')) == 1
    assert vault.all('mail_state') == []
    messages[0] = message()
    assert '新增 1 份' in sync_mail(vault, CONFIG, vault.get('secret', 'mail'))


def test_no_pdf_unknown_account_and_changed_shares(vault, monkeypatch):
    messages = [message(attachments=())]
    mailbox(monkeypatch, messages); parser(monkeypatch, quantity='11')
    with pytest.raises(SyncError, match='未发现'):
        sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    with pytest.raises(SyncError, match='验证账户'):
        sync_mail(vault, {**CONFIG, 'expected_account': 'Unknown'}, vault.get('secret', 'mail'))
    row = dashboard(vault)['holdings'][0]
    vault.put('override', row['id'], {'snapshot_id': row['snapshot_id'], 'cost': '100'})
    messages[0] = message()
    sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    assert carry_candidates(vault, dashboard(vault)['holdings']) == []


def test_distinct_document_cursors_do_not_skip_same_mail(vault, monkeypatch):
    mailbox(monkeypatch, [message()]); parser(monkeypatch)
    broker = Snapshot(source='usmart', account=CONFIG['expected_account'], as_of='2026-09-01T00:00:00+08:00', holdings=[], source_hash='broker')
    monkeypatch.setattr('backend.connectors.parse_statement_isolated', lambda *args: broker)
    assert '新增 1 份结单' in sync_mail(vault, {**CONFIG, 'document_kind': 'usmart'}, vault.get('secret', 'mail'))
    assert '新增 1 份资产证明' in sync_mail(vault, CONFIG, vault.get('secret', 'mail'))
    assert len(vault.all('mail_state')) == 2


def test_shared_mail_settings_preserve_retired_rules_passwords_and_current_read_lock(vault):
    rules = {source: deepcopy(vault.get('config', source)) for source in ('licaitong_mail', 'usmart_mail')}
    secret = vault.get('secret', 'mail')
    app = create_app(vault, run_scheduler=False)
    with TestClient(app) as client:
        headers = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        engine = app.state.engine
        assert not engine.configured('licaitong_mail')
        info = client.get('/api/connections').json()
        assert info['licaitong_accounts'] == ['Verified funds']
        assert 'synthetic-auth' not in str(info)
        assert client.post('/api/mail/connection', json={'username': 'next@example.com', 'host': 'imap.163.com'}, headers=headers).status_code == 200
        assert mailbox_profile(vault)['username'] == 'next@example.com'
        assert all(vault.get('config', source)['sender'] == sender for source, sender in
            [('licaitong_mail', 'proof@example.com'), ('usmart_mail', 'broker@example.com')])
        assert client.post('/api/connections/licaitong_mail', json=CONFIG, headers=headers).status_code == 410
        for password in ('fund-only', ''):
            assert client.post('/api/credentials/mail', json={'licaitong_pdf_password': password}, headers=headers).status_code == 410
        # Changing the login invalidates IMAP auth only. Keep all retired PDF secrets.
        assert vault.get('secret', 'mail') == {k:v for k,v in secret.items() if k != 'auth_code'}
        with pytest.raises(LegacyConnectorRetired):engine.config('licaitong_mail')
        with pytest.raises(LegacyConnectorRetired):engine.trigger('usmart_mail')
        vault.put('connector_connection', 'current-mail', {'kind': 'mail'})
        engine.connectors.active['current-mail'] = object()
        try:
            for url, body in [('/api/mail/connection', {'username': 'next@example.com'}),
                    ('/api/credentials/mail', {'auth_code': 'changed'})]:
                assert client.post(url, json=body, headers=headers).status_code == 409
            assert client.delete('/api/credentials/mail', headers=headers).status_code == 409
        finally:
            engine.connectors.active.clear()
            vault.delete('connector_connection', 'current-mail')
        assert all(vault.get('config', source) == rule for source, rule in rules.items())


def test_retired_engine_does_not_read_certificate_mail_or_change_history(vault, monkeypatch):
    calls = mailbox(monkeypatch, [message()])
    engine = Engine(vault)
    before = {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'secret', 'config', 'job', 'mail_state')}
    try:
        with pytest.raises(LegacyConnectorRetired):engine.run('licaitong_mail')
        assert calls == [] and all(vault.all(kind) == value for kind, value in before.items())
    finally:
        engine.close()


def test_rejected_client_id_stops_without_retrying_another_identity():
    class Rejected:
        capabilities = (b'ID',)
        def xatom(self, *args):
            return 'NO', []
    with pytest.raises(SyncError, match='客户端标识'):
        identify_mail_client(Rejected())


def test_graph_certificate_dispatch_password_and_readonly(vault, monkeypatch):
    from backend import microsoft as ms
    passwords = parser(monkeypatch)
    requests = []
    vault.put('secret', 'microsoft', {'account_id': 'synthetic-graph-account'})
    class Auth:
        def access_token(self, *args, **kwargs):
            return 'synthetic-token'
    def handle(req):
        requests.append(req)
        if req.url.path.endswith('/$value'):
            return httpx.Response(200, content=b'%PDF-new')
        if req.url.path.endswith('/attachments'):
            return httpx.Response(200, json={'value': [{'@odata.type': '#microsoft.graph.fileAttachment', 'id': 'pdf', 'name': 'proof.pdf', 'contentType': 'application/pdf', 'size': 20}]})
        from datetime import datetime, timezone
        return httpx.Response(200, json={'value': [{'id': 'message', 'receivedDateTime': datetime.now(timezone.utc).isoformat(), 'from': {'emailAddress': {'address': CONFIG['sender']}}, 'subject': 'Certificate'}]})
    monkeypatch.setattr(ms, 'client_factory', lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    secret = {**vault.get('secret', 'mail'), 'licaitong_pdf_password': 'certificate-only'}
    assert '新增 1 份资产证明' in legacy_mail.sync_microsoft(vault, CONFIG, secret, Auth())
    assert passwords == ['certificate-only']
    assert all(req.method == 'GET' for req in requests)
    assert '检查 0 封' in legacy_mail.sync_microsoft(vault, CONFIG, secret, Auth())
