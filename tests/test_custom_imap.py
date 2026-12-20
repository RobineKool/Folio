import ssl
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.mail_connection import MailConnectionBody, destination, inbox
from backend.source_errors import SyncError
from tests.test_shared_core_services import local


PROFILE = dict(username='mail@example.test', host='imap.example.test', mail_provider='imap',
               login='folio', port=1143, security='starttls')


@pytest.mark.parametrize('override', [
    {'host':'https://example.org'}, {'host':'user:pass@server'}, {'host':'server:143'},
    {'port':0}, {'port':65536}, {'security':'none'}, {'login':'first\r\nsecond'},
    {'route':'manual','proxy_url':'http://external.example:7890'},
])
def test_reject_mail_route(override):
    with pytest.raises(ValueError):
        MailConnectionBody(**{**PROFILE,**override})


def test_starttls_probe_and_destination_binding(local,monkeypatch):
    calls = []
    class Client:
        def __init__(self, host, port, timeout):
            calls.append((host,port))
        def starttls(self,ssl_context):
            assert ssl_context.check_hostname and ssl_context.verify_mode == ssl.CERT_REQUIRED
            calls.append('tls')
            return 'OK', []
        def login(self,name,password):
            assert name == 'folio' and password == 'synthetic'
            calls.append('login')
        def select(self,folder,readonly):
            assert folder == 'INBOX' and readonly
            calls.append('select')
            return 'OK', []
        def logout(self):
            calls.append('logout')

    monkeypatch.setattr('backend.mail_connection.imaplib.IMAP4',Client)
    with TestClient(create_app(local,run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        assert client.post('/api/mail/connection',json=PROFILE).json()['profile'] == PROFILE
        auth = {'mailbox':PROFILE,'auth_code':'synthetic'}
        assert client.post('/api/credentials/mail',json=auth).is_success
        assert client.post('/api/mail/test',json=PROFILE).is_success
        assert calls == [('imap.example.test',1143),'tls','login','select','logout']
        other = {**PROFILE,'host':'another.example.test'}
        assert client.post('/api/mail/connection',json=other).is_success
        assert 'auth_code' not in local.get('secret','mail')
        assert client.post('/api/credentials/mail',json=auth).status_code == 409
        assert client.post('/api/mail/test',json=other).status_code == 400
        assert len(calls)==5


def test_refuse_downgrade_without_sending_password(monkeypatch):
    class Client:
        def __init__(self,*args,**kwargs): pass
        def starttls(self,ssl_context): return 'NO', []
        def login(self,*args): pytest.fail('password exposed')
    monkeypatch.setattr('backend.mail_connection.imaplib.IMAP4',Client)
    with pytest.raises(SyncError,match='STARTTLS'):
        with inbox(PROFILE,{'auth_code':'test','mail_target':destination(PROFILE)},lambda _:None):
            pytest.fail()


@pytest.mark.parametrize('advertised', [
    ('IMAP4REV1', 'AUTH=PLAIN', 'LOGINDISABLED'),
    (b'IMAP4REV1', b'AUTH=PLAIN', b'LOGINDISABLED'),
])
def test_sasl_only_after_encryption(monkeypatch, advertised):
    class Client:
        def __init__(self, *args, **kwargs):
            self.capabilities = ('STARTTLS',)
        def starttls(self, ssl_context):
            self.capabilities = advertised
            return 'OK', []
        def authenticate(self, mechanism, challenge):
            assert mechanism == 'PLAIN'
            assert challenge(b'') == b'\0folio\0test'
            self.authenticated = True
        def select(self, folder, readonly):
            assert self.authenticated and readonly
            return 'OK', []
    monkeypatch.setattr('backend.mail_connection.imaplib.IMAP4', Client)
    with inbox(PROFILE, {'auth_code':'test', 'mail_target':destination(PROFILE)}, lambda _:None) as client:
        assert client.authenticated
