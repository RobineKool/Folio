"""Retired native entries remain stopped in every retained package state."""
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.legacy_connectors import LegacyConnectorRetired
from backend.vault import Vault
from tests.fixtures.legacy_archives import legacy_package,retain_legacy_archive


@pytest.fixture
def local(tmp_path):
    vault = Vault(tmp_path, test_key=b'G' * 32)
    app = create_app(vault, run_scheduler=False)
    with TestClient(app) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        yield vault, app.state.engine, client
    vault.db.close()


def install(engine, ident):
    """Prepare retained signed metadata without running a parser or source."""
    retain_legacy_archive(engine.vault, legacy_package(ident))
    return engine.vault.get('adapter', ident)


SOURCES = [('usmart_desktop', 'usmart-desktop', 'usmart'),
    ('usmart_desktop_cash', 'usmart-desktop-cash', 'usmart'),
    ('licaitong_web', 'licaitong-web', 'licaitong')]


@pytest.mark.parametrize('source,path,platform', SOURCES)
@pytest.mark.parametrize('state', ['absent', 'enabled', 'disabled', 'uninstalled', 'missing'])
def test_legacy_package_state_never_restores_native_execution(local, source, path, platform, state):
    vault, engine, client = local
    ident = 'org.folio.' + platform
    if state != 'absent':
        record = install(engine, ident)
        if state == 'missing':vault.delete('adapter_blob', record['active'])
        elif state != 'enabled':engine.adapters.registry.change(ident,
            'disable' if state == 'disabled' else 'uninstall', record['revision'])
    vault.put('config', source, {'schedule': {'mode': 'interval', 'minutes': 30}})
    vault.put('job', source, {'status': 'success', 'last_success': '2026-10-01T00:00:00Z'})
    before = {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'current', 'job', 'config', 'secret')}
    assert not hasattr(engine, source)
    assert source not in [job['id'] for job in engine.list()]
    assert not engine.configured(source)
    for route, payload in [('/api/' + path + '/start', {}), ('/api/' + path + '/confirm', {'flow_id': 'old'}),
            ('/api/connections/' + source, {'schedule': {'mode': 'interval'}}), ('/api/sync/' + source, {})]:
        result = client.post(route, json=payload)
        assert result.status_code == 410, result.text
    for run, options in [(engine.trigger, {}), (engine.trigger, {'scheduled': True}), (engine.run, {})]:
        with pytest.raises(LegacyConnectorRetired):run(source, **options)
    assert all(vault.all(kind) == value for kind, value in before.items())


def history_reader(vault, source, platform):
    if platform == 'usmart':
        from backend.usmart_desktop import UsmartDesktop
        from tests.test_usmart_desktop import capture, cash_capture, ready
        service = UsmartDesktop(vault, reader=lambda **_: cash_capture() if source.endswith('_cash') else capture(),
            scope='cash' if source.endswith('_cash') else 'stocks')
    else:
        from backend.licaitong_web import LicaitongWeb
        from tests.test_licaitong_web import reader, ready
        service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    return service


@pytest.mark.parametrize('source,path,platform', SOURCES)
def test_legacy_uninstall_preserves_accounts_and_imports_without_restoring_reader(local, source, path, platform):
    vault, engine, client = local
    ident = 'org.folio.' + platform
    record = install(engine, ident)
    reader = history_reader(vault, source, platform)
    try:
        account = client.get('/api/accounts').json()[0]
        assert account['has_imports'] and account['last_synced_at']
        history = vault.all('snapshot')
        assert vault.get('secret', source)
        result = client.post('/api/adapters/' + ident + '/action', json={'action': 'disable', 'revision': record['revision']})
        assert result.status_code == 200, result.text
        assert not engine.source_available(source)
        assert client.post('/api/' + path + '/start', json={}).status_code == 410
        current = vault.get('adapter', ident)
        result = client.post('/api/adapters/' + ident + '/action', json={'action': 'uninstall', 'revision': current['revision']})
        assert result.status_code == 200, result.text
        assert not vault.get('secret', source)
        assert vault.all('snapshot') == history
        assert client.get('/api/accounts').json()[0]['id'] == account['id']
        assert not hasattr(engine, source)
    finally:reader.close()


@pytest.mark.parametrize('source,path,platform', SOURCES)
def test_retained_plan_after_restart_stays_history_without_reconstructing_a_native_reader(local, source, path, platform):
    vault, engine, _ = local
    install(engine, 'org.folio.' + platform)
    vault.put('config', source, {'schedule': {'mode': 'interval', 'minutes': 30}})
    state = {'status': 'success', 'next_run': '2026-10-01T00:00:00Z'}
    vault.put('job', source, state)
    with TestClient(create_app(vault, run_scheduler=False)) as restarted:
        restarted.get('/api/bootstrap')
        assert [job['id'] for job in restarted.get('/api/connections').json()['jobs']] == ['fx']
        assert not hasattr(restarted.app.state.engine, source)
        assert vault.get('job', source) == state
