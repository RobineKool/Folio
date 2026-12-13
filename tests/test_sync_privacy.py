"""Synthetic privacy sentinels; never use real sessions, identities or clients."""
import json
import time

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.legacy_connectors import LegacyConnectorRetired
from backend.licaitong_web import LicaitongWeb
from backend.usmart_desktop import UsmartDesktop
from backend.backup import MAGIC, derive, export_backup
from backend.vault import Vault
from backend.licaitong_web import parse_page
from tests.test_licaitong_web import page, ready as web_ready
from tests.test_usmart_desktop import capture, ready as desktop_ready


COOKIE = 'SYNTHETIC-COOKIE-DO-NOT-ECHO'
LOCAL = 'SYNTHETIC-LOCAL-STORAGE-DO-NOT-ECHO'
DISPLAY = '合成隐私核对显示名'


@pytest.fixture
def vault(tmp_path):
    value = Vault(tmp_path, test_key=b'P' * 32)
    yield value
    value.db.close()


def web_reader(**kwargs):
    data = page()
    data['identity'] = DISPLAY
    storage = {'cookies': [{'name': 'synthetic-session', 'value': COOKIE,
                           'domain': 'www.tencentwm.com', 'path': '/'}],
               'origins': [{'origin': 'https://www.tencentwm.com',
                            'localStorage': [{'name': 'synthetic-session', 'value': LOCAL}]}]}
    return data, storage, parse_page(data)


def portable_records(vault):
    password = 'synthetic-privacy-backup'
    encrypted = export_backup(vault, password)
    offset = len(MAGIC)
    salt, nonce = encrypted[offset:offset + 16], encrypted[offset + 16:offset + 28]
    return json.loads(AESGCM(derive(password, salt)).decrypt(nonce, encrypted[offset + 28:], MAGIC))


def test_legacy_sessions_stay_private_in_history_and_portable_backup(vault, capsys, caplog):
    app = create_app(vault, run_scheduler=False)
    # Standalone library fixtures create historical records; no app reader runs.
    web=LicaitongWeb(vault,web_reader)
    desktop=UsmartDesktop(vault,reader=lambda **_:capture())
    with TestClient(app) as client:
        # Without the app session, neither preview/status endpoint is readable.
        for endpoint in ('/api/licaitong-web', '/api/usmart-desktop'):
            assert client.get(endpoint).status_code == 401
        token = client.get('/api/bootstrap').json()['token']
        flow_id = web_ready(web)
        assert client.get('/api/licaitong-web').status_code==410
        preview = json.dumps(web.status(),ensure_ascii=False)
        assert DISPLAY in preview  # Deliberate account check shown only locally.
        assert COOKIE not in preview and LOCAL not in preview
        web.confirm(flow_id)
        flow_id = desktop_ready(desktop)
        full_id = capture()['identity']
        assert client.get('/api/usmart-desktop').status_code==410
        preview = json.dumps(desktop.status(),ensure_ascii=False)
        assert full_id not in preview and '0001' in preview
        desktop.confirm(flow_id)
        responses = ''.join(client.get(endpoint).text for endpoint in (
            '/api/licaitong-web', '/api/usmart-desktop', '/api/connections', '/api/dashboard'))
        for marker in (COOKIE, LOCAL, DISPLAY, full_id):
            assert marker not in responses
        assert web.vault.get('secret', 'licaitong_web')['storage']['cookies'][0]['value'] == COOKIE
        for kind, ident, payload in vault.db.execute('SELECT kind,id,payload FROM records').fetchall():
            for marker in (COOKIE, LOCAL, DISPLAY, full_id):
                assert marker.encode() not in payload
                if kind != 'secret':
                    assert marker not in json.dumps(vault._decode(kind, ident, payload), ensure_ascii=False)
        # Inspect the decrypted backup payload, not just its encrypted bytes.
        backup = portable_records(vault)
        assert all(r['kind'] != 'secret' for r in backup['records'])
        assert any(r['kind'] == 'snapshot' for r in backup['records'])
        for marker in (COOKIE, LOCAL, DISPLAY, full_id):
            assert marker not in json.dumps(backup, ensure_ascii=False)
        count = len(vault.all('snapshot'))
        for endpoint, source in (('/api/licaitong-web', 'licaitong_web'), ('/api/usmart-desktop', 'usmart_desktop')):
            response = client.delete(endpoint, headers={'X-Folio-Token': token})
            assert response.status_code == 200
            assert vault.get('secret', source) is None
            assert vault.get('config', source)['schedule']['mode'] == 'off'
        assert len(vault.all('snapshot')) == count
    web.close();desktop.close()
    output = capsys.readouterr()
    for marker in (COOKIE, LOCAL, DISPLAY, full_id):
        assert marker not in output.out + output.err + caplog.text


@pytest.mark.parametrize('source', ['licaitong_web', 'usmart_desktop'])
def test_unexpected_reader_errors_do_not_echo_sensitive_details(vault, source, capsys, caplog):
    engine = create_app(vault, run_scheduler=False).state.engine
    service = LicaitongWeb(vault,web_reader) if source=='licaitong_web' else UsmartDesktop(vault,reader=lambda **_:capture())
    ready = web_ready if source == 'licaitong_web' else desktop_ready
    service.confirm(ready(service))
    before = vault.all('snapshot')
    marker = 'SYNTHETIC-PRIVATE-ERROR-DETAIL'
    def failed_reader(**kwargs):
        raise RuntimeError(marker)
    service.reader = failed_reader
    # Preview worker sanitises an unexpected exception.
    service.start(service.accounts()[0]['id'])
    deadline = time.monotonic() + 3
    while service.status()['flow']['state'] not in ('error', 'ready') and time.monotonic() < deadline:
        time.sleep(.01)
    status = service.status()
    assert status['flow']['state'] == 'error'
    assert marker not in json.dumps(status)
    service.cancel(status['flow']['id'])
    while getattr(service, 'reading', False) and time.monotonic() < deadline:
        time.sleep(.01)
    # The host refuses this retired source before its error text can reach jobs.
    with pytest.raises(LegacyConnectorRetired):engine.run(source)
    for kind in ('job', 'event'):
        assert marker not in json.dumps(vault.all(kind))
    assert vault.all('snapshot') == before
    service.close();engine.close()
    output = capsys.readouterr()
    assert marker not in output.out + output.err + caplog.text
