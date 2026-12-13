"""SDK source guests with trusted synthetic sources; no user app or site access.

The browser worker/native UIA driver are synthetic. Production brokers, leases,
desktop selectors, isolated Rust Wasm and independent financial proof still run.
This suite does not claim frozen-host or real browser/native-program acceptance.
"""
from copy import deepcopy
import os
from pathlib import Path
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package, canonical, read_json
from backend.connector_v3 import browser, desktop
from backend.connector_v3.desktop import DesktopSession
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.host import HostBroker
from backend.connector_v3.package import inspect_package
from backend.connector_v3.service import ConnectorService, ConnectionBody
from backend.connector_v3.tooling import load_files, test_package as replay_package
from backend.models import Schedule
from backend.portfolio import latest_snapshots
from backend.vault import Vault

ROOT = Path(__file__).parents[1] / 'backend/connector_v3/examples'


@pytest.fixture(params=['browser', 'desktop'])
def example(request):
    kind = request.param; files = load_files(ROOT / kind)
    m = read_json(files['manifest.json']); m['id'] = 'dev.independent.sdk.' + kind
    files['manifest.json'] = canonical(m)
    return kind, m, files, build_package(files, Ed25519PrivateKey.generate())


def test_compiled_guest_replays_normal_zero_precision_and_source_failures(example):
    kind, _, _, archive = example
    results = replay_package(inspect_package(archive))
    assert len(results) == (9 if kind == 'browser' else 8)
    assert sum(r['outcome'] == 'passed' for r in results.values()) == 3
    assert results['tests/precision.json']['outcome'] == 'passed'


@pytest.fixture
def source(example, tmp_path, monkeypatch):
    kind, m, files, archive = example
    normal = read_json(files['tests/assets.json' if kind == 'browser' else 'tests/cash.json'])
    state = dict(mode='normal', instances=[], calls=[])
    if kind == 'browser':
        class Worker:
            def __init__(self, *args, **kwargs):
                self.index = 0; self.closed = False; state['instances'].append(self)
            def start(self): pass
            def execute(self, command, **args):
                assert command == 'dom'  # This public source has no session storage.
                op = args['operation']; step = normal['transcript'][self.index]
                assert op['capability'] == step['request']['capability'] and op['spec'] == step['request']['spec']
                self.index += 1; state['calls'].append(op['capability'])
                data = deepcopy(step['response']['data'])
                if op['capability'] == 'browser.wait': time.sleep(op['spec'].get('settle_ms', 0)/1000 + .005)
                if state['mode'] == 'identity' and self.index == 11: data['items'][0]['subject'] = 'SYNTHETIC-OTHER'
                if state['mode'] == 'changed' and self.index == 10: data['items'][0]['value'] = '100.11'
                if state['mode'] == 'total' and op['spec'].get('view') == 'summary': data['items'][0]['total'] = '125.31'
                return data
            def close(self): self.closed = True
        monkeypatch.setattr(browser, 'BrowserWorker', Worker)
        if os.name != 'nt': monkeypatch.setattr(HostBroker, 'capabilities', HostBroker.capabilities | browser.BrowserBroker.capabilities)
    else:
        base = normal['transcript'][0]['response']['data']['nodes']
        class Driver:
            def __init__(self):
                self.scans = 0; self.closed = False; state['instances'].append(self)
            def bind(self, target, **kwargs):
                assert target.executable == 'SyntheticPortfolio.exe' and target.title == 'Synthetic Portfolio SDK'
                if state['mode'] == 'target': raise ConnectorError('DESKTOP_TARGET')
                assert kwargs['interactive'] in (True, False)
            def check(self):
                if state['mode'] == 'locked': raise ConnectorError('DESKTOP_WAITING')
            def scan(self, **kwargs):
                self.scans += 1; state['calls'].append('scan'); nodes = deepcopy(base)
                for n in nodes: n['key'] = n.pop('handle')
                mode = state['mode']
                if mode == 'identity' and self.scans == 4: nodes[1]['name'] = 'Account: 99990000'
                if mode == 'crosscheck':
                    i = next(i for i, n in enumerate(nodes) if n['name'] == 'Net assets'); nodes[i+1]['name'] = '129.00'
                if mode == 'hidden': next(n for n in nodes if n['name'] == 'Frozen')['offscreen'] = True
                return nodes
            def close(self): self.closed = True
        class Broker:
            capabilities = desktop.DesktopBroker.capabilities; simulation = False
            def __init__(self, *, interactive, navigation):
                assert not navigation  # The template declares no control actions.
                self.session = DesktopSession(Driver(), interactive=interactive, navigation=navigation)
            def validate(self, operation): desktop.validate(operation)
            def execute(self, operation, arguments, **limits): return self.session.execute(operation, arguments, **limits)
            def close(self): self.session.close()
        monkeypatch.setattr('backend.connector_v3.host.DesktopBroker', Broker)
    vault = Vault(tmp_path, test_key=b'Q'*32); service = ConnectorService(vault, enabled=True)
    p = service.inspect(archive); service.install(p['preview_id'], p['digest'], p['permission_hash'])
    account = service.create_account(m['id'], '合成 SDK ' + kind)['id']; method = 'web' if kind == 'browser' else 'desktop'
    connection = service.configure(ConnectionBody(adapter_id=m['id'], account_id=account, method=method, scopes=['holdings'],
        accepted_digest=p['digest'], accepted_permissions=p['permission_hash']))['id']
    try: yield kind, service, connection, state
    finally: service.close(); vault.db.close()


def test_self_signed_source_proof_preview_commit_and_plan_without_policy_or_actions(source):
    kind, service, key, state = source; v = service.vault
    p = service.preview(key)
    assert not v.all('snapshot') and all(i.closed for i in state['instances'])
    expected = '125.30' if kind == 'browser' else '28.00'
    assert p['snapshots'][0]['summary']['totals'] == {'USD':expected}
    assert p['automatic_allowed'] is (kind == 'browser')
    service.commit(p['preview_id'])
    assert service.connection(key)['verified'] and len(v.all('snapshot')) == 1 and not v.all('api_policy')
    assert all(h['cost'] is None for h in v.all('snapshot')[0]['holdings'])
    if kind == 'desktop':
        before = {k:deepcopy(v.all(k)) for k in ('snapshot','current','import_run')}
        with pytest.raises(ConnectorError,match='MANUAL_ONLY'):
            service.schedule(key, Schedule(mode='interval', minutes=30), service.connection(key)['revision'])
        state['calls'].clear(); service.scheduled_run(key)
        assert not state['calls'] and {k:v.all(k) for k in before} == before
        service.commit(service.preview(key)['preview_id'])
        assert service.connection(key)['schedule']['mode'] == 'off'
        assert len(state['calls']) == 4
    else:
        service.schedule(key, Schedule(mode='interval', minutes=30), service.connection(key)['revision'])
        state['calls'].clear(); service.scheduled_run(key)
        assert len(state['calls']) == 11
    assert service.connections()[0]['state']['status'] == 'success'
    assert len(latest_snapshots(v)) == 1 and all(i.closed for i in state['instances'])


def test_changed_source_or_inaccessible_native_window_preserves_old_holdings(source):
    kind, service, key, state = source; v = service.vault
    service.commit(service.preview(key)['preview_id'])
    before = {k:deepcopy(v.all(k)) for k in ('snapshot', 'current')}
    modes = ('identity', 'changed', 'total') if kind == 'browser' else ('identity', 'crosscheck', 'hidden', 'target', 'locked')
    for mode in modes:
        state.update(mode=mode, calls=[])
        with pytest.raises(ConnectorError): service.preview(key)
        assert {k:v.all(k) for k in before} == before
        assert all(i.closed for i in state['instances'])
