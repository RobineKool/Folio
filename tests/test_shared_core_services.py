"""Public/shared services use local fixtures and mocked transports only."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import httpx
import pytest

from backend.app import create_app
from backend.backup import export_backup, restore_backup
from backend.mail_connection import identify_mail_client, read, save
from backend.reference_fx import sync_fx
from backend.source_errors import SyncError
from backend.vault import Vault
from backend.connector_v3.mailbox import mailbox_binding
from backend.connector_v3.errors import ConnectorError
from tests.test_connector_v3_service import setup
from tests.test_connector_v3_mail import configure_mail, fake_transport


@pytest.fixture
def local(tmp_path):
    vault = Vault(tmp_path, test_key=b'G' * 32)
    vault.put('meta', 'identity_schema', 2)
    vault.put('meta', 'adapter_schema', 1)
    yield vault
    vault.db.close()


def test_reference_fx_uses_only_public_endpoint_and_preserves_decimal_rates(local, monkeypatch):
    calls = []
    xml = b'<Envelope><Cube time="2026-10-23"><Cube currency="USD" rate="1.123456"/><Cube currency="CNY" rate="7.987654"/><Cube currency="HKD" rate="8.765432"/><Cube currency="SGD" rate="1.456789"/></Cube></Envelope>'

    def response(request):
        calls.append(request)
        return httpx.Response(200, content=xml)

    factory = httpx.Client
    monkeypatch.setattr('backend.reference_fx.httpx.Client', lambda **options:
        factory(transport=httpx.MockTransport(response), **options))
    assert '2026-10-23' in sync_fx(local)
    rates = local.get('settings', 'fx')
    assert rates['rates'] == {'USD': '1.123456', 'CNY': '7.987654', 'HKD': '8.765432', 'SGD': '1.456789'}
    assert rates['source'] == 'ECB' and rates['as_of'] == '2026-10-23'
    assert len(calls) == 1 and str(calls[0].url) == 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml'
    assert not calls[0].headers.get('authorization')
    assert not local.all('snapshot') and not local.all('secret')


def test_unavailable_reference_rates_preserve_previous_record(local, monkeypatch):
    old = {'rates': {'USD': '1.12'}, 'as_of': '2026-10-22', 'source': 'ECB'}
    local.put('settings', 'fx', old)

    def unavailable(request):
        raise httpx.ConnectError('Synthetic unavailable transport', request=request)

    factory = httpx.Client
    monkeypatch.setattr('backend.reference_fx.httpx.Client', lambda **options:
        factory(transport=httpx.MockTransport(unavailable), **options))
    with pytest.raises(SyncError, match='保留上次数据'):
        sync_fx(local)
    assert local.get('settings', 'fx') == old


def test_shared_profile_moves_on_explicit_save_without_rewriting_legacy_plan(local):
    old = {'username': 'synthetic@example.test', 'host': 'imap.qq.com', 'mail_provider': 'imap',
        'sender': 'old-source@example.test', 'subject': 'Old statement', 'expected_account': 'Historical',
        'schedule': {'mode': 'interval', 'minutes': 60}}
    local.put('config', 'usmart_mail', old)
    local.put('secret', 'mail', {'auth_code': 'synthetic-auth'})
    before = mailbox_binding(local)
    assert read(local) == {key: old[key] for key in ('username', 'host', 'mail_provider')}
    assert local.get('config', 'mail_connection') is None
    with TestClient(create_app(local, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        result = client.post('/api/mail/connection', json=read(local))
        assert result.status_code == 200, result.text
        assert client.get('/api/connections').json()['mail_connection'] == read(local)
    assert local.get('config', 'mail_connection') == read(local)
    assert local.get('config', 'usmart_mail') == old
    assert mailbox_binding(local) == before


def test_new_profile_takes_precedence_without_altering_old_rules(local):
    old = {'username': 'old@example.test', 'host': 'imap.qq.com', 'mail_provider': 'imap', 'sender': 'old-rule'}
    local.put('config', 'usmart_mail', old)
    profile = save(local, {'username': ' new@example.test ', 'host': 'imap.163.com', 'mail_provider': 'imap'})
    assert profile['username'] == 'new@example.test'
    binding = mailbox_binding(local)
    local.put('config', 'usmart_mail', {**old, 'username': 'historical-update@example.test'})
    assert read(local) == profile and mailbox_binding(local) == binding
    assert local.get('config', 'usmart_mail')['sender'] == 'old-rule'


def test_shared_profile_backup_restores_settings_without_authority_or_old_plan_execution(local, tmp_path):
    profile = save(local, {'username': 'synthetic@example.test', 'host': 'imap.163.com', 'mail_provider': 'imap'})
    local.put('secret', 'mail', {'auth_code': 'synthetic-auth'})
    legacy = {'username': 'historical@example.test', 'schedule': {'mode': 'interval', 'minutes': 60}}
    local.put('config', 'usmart_mail', legacy)
    archive = export_backup(local, 'synthetic-mailbox-backup')
    restored = Vault(tmp_path / 'restored-mail', test_key=b'R' * 32)
    try:
        restore_backup(restored, archive, 'synthetic-mailbox-backup')
        assert read(restored) == profile and not restored.all('secret')
        assert 'schedule' not in restored.get('config', 'mail_connection')
        assert restored.get('config', 'usmart_mail')['schedule']['mode'] == 'off'
        assert local.get('config', 'usmart_mail') == legacy
        assert not restored.all('connector_connection')
        replacement = {**profile, 'username': 'existing@example.test'}
        save(restored, replacement)
        restore_backup(restored, archive, 'synthetic-mailbox-backup')
        assert read(restored) == replacement
    finally:
        restored.db.close()


@pytest.mark.parametrize('same_profile', [True, False])
def test_pending_mail_preview_uses_canonical_shared_profile_binding(setup, monkeypatch, same_profile):
    service, key, _, _ = setup
    configure_mail(service, key)
    fake_transport(monkeypatch)
    # Begin with the equivalent old storage profile to prove that the fallback
    # can be saved explicitly without changing the binding of an in-flight read.
    legacy_profile = read(service.vault)
    service.vault.delete('config', 'mail_connection')
    service.vault.put('config', 'usmart_mail', legacy_profile)
    old = deepcopy(service.vault.get('config', 'usmart_mail'))
    preview = service.preview(key)
    profile = read(service.vault)
    if not same_profile:
        profile['username'] = 'changed@example.test'
    save(service.vault, profile)
    if same_profile:
        service.commit(preview['preview_id'])
        assert len(service.vault.all('snapshot')) == 1
    else:
        with pytest.raises(ConnectorError, match='CONFLICT'):
            service.commit(preview['preview_id'])
        assert not service.vault.all('snapshot')
    assert service.vault.get('config', 'usmart_mail') == old


def test_generic_imap_identification_uses_unchanged_minimal_client_fields():
    calls = []

    class Mailbox:
        capabilities = (b'IMAP4rev1', b'ID')

        def xatom(self, *args):
            calls.append(args)
            return 'OK', []

    identify_mail_client(Mailbox())
    assert calls == [('ID', '("name" "Folio Local" "version" "0.2.0")')]


@pytest.mark.parametrize('module_name', ['backend.app', 'backend.desktop_feedback', 'backend.connector_v3.desktop_windows'])
def test_current_module_import_does_not_load_retired_platform_runtime(module_name):
    modules = ('backend.connectors', 'backend.usmart', 'backend.licaitong', 'backend.adapters.service',
        'backend.adapters.official', 'backend.usmart_desktop', 'backend.licaitong_web',
        'backend.usmart_desktop_reader', 'backend.licaitong_browser')
    script = 'import importlib,json,sys; importlib.import_module(' + repr(module_name) + '); print(json.dumps([name for name in ' + repr(modules) + ' if name in sys.modules]))'
    result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).parents[1],
        capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(result.stdout) == []
