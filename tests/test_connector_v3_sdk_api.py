"""Independent SDK API guest; fake transport, real auth/projection/proof/transactions."""
from copy import deepcopy
from pathlib import Path
import threading
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package, canonical, read_json
from backend.connector_v3.broker import Simulator
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import acquire
from backend.connector_v3.package import inspect_package
from backend.connector_v3.service import ConnectorService, ConnectionBody
from backend.connector_v3.tooling import load_files, test_package as replay_package
from backend.models import Schedule
from backend.portfolio import latest_snapshots
from backend.vault import Vault

ROOT = Path(__file__).parents[1] / 'backend/connector_v3/examples/api'
SUBJECT = 'SYNTHETIC-API-ACCOUNT-001'


@pytest.fixture(scope='module')
def archive():
    files = load_files(ROOT)
    m = read_json(files['manifest.json']); m['id'] = 'dev.independent.sdk.api'
    files['manifest.json'] = canonical(m)
    return build_package(files, Ed25519PrivateKey.generate())


def test_actual_rust_guest_replays_complete_empty_precise_and_rejected_sources(archive):
    results = replay_package(inspect_package(archive))
    assert len(results) == 8
    assert results['tests/pages.json'] == dict(outcome='passed', operations=6)
    assert results['tests/empty.json'] == dict(outcome='passed', operations=4)
    assert results['tests/precision.json']['outcome'] == 'passed'
    for name in ('read-only', 'account-changed', 'missing-page', 'source-changed', 'duplicate-row'):
        assert results['tests/' + name + '.json']['outcome'] == 'expected_error'


@pytest.fixture
def source(tmp_path, monkeypatch, archive):
    state = dict(mode='normal', calls=[], rows=[dict(asset='SYNTHA', quantity='1.2300'),
        dict(asset='SYNTHB', quantity='2'), dict(asset='SYNTHC', quantity='0.50')])
    def fetch(url, **kwargs):
        parsed = urlsplit(url); query = parse_qs(parsed.query)
        assert parsed.scheme == 'https' and parsed.hostname == 'broker.example'
        assert kwargs['headers'] == {'X-Readonly-Key':'SYNTHETIC-API-KEY'}
        state['calls'].append((parsed.path, query))
        mode = state['mode']
        if parsed.path == '/v1/identity':
            final = sum(p == parsed.path for p, _ in state['calls']) == 2
            return canonical(dict(success=True, accountId='SYNTHETIC-OTHER' if final and mode == 'identity' else SUBJECT,
                readOnly=not (mode == 'read_only' or final and mode == 'final_read_only')))
        assert parsed.path == '/v1/holdings' and query['limit'] == ['2']
        page = int(query['page'][0]); rows = deepcopy(state['rows'])
        count = sum(p == parsed.path for p, _ in state['calls'])
        if mode == 'changed' and count >= 3: rows[0]['quantity'] = '9'
        if mode == 'duplicate' and len(rows) > 1: rows[1]['asset'] = rows[0]['asset']
        if mode == 'decimal' and rows: rows[0]['quantity'] = 1.23
        if mode == 'negative' and rows: rows[0]['quantity'] = '-1'
        items = rows[(page-1)*2:page*2]
        if mode == 'short_page' and page == 1: items.pop()
        return canonical(dict(success=True, accountId='SYNTHETIC-OTHER' if mode == 'cross_account' else SUBJECT,
            page=2 if mode == 'wrong_page' else page,
            total=9 if mode == 'over_limit' else len(rows), items=items))
    monkeypatch.setattr('backend.adapters.network.fetch', fetch)
    # Keep the source in this process only to supply the synthetic transport.
    # The actual Rust guest runs through production isolated Wasmtime unchanged.
    def isolated(kind, payload, **limits):
        assert kind == 'http'
        return acquire(**payload)
    monkeypatch.setattr('backend.connector_v3.isolate.execute', isolated)
    vault = Vault(tmp_path, test_key=b'P'*32); service = ConnectorService(vault, enabled=True)
    p = service.inspect(archive); service.install(p['preview_id'], p['digest'], p['permission_hash'])
    account = service.create_account('dev.independent.sdk.api', '合成 SDK API')['id']
    key = service.configure(ConnectionBody(adapter_id='dev.independent.sdk.api', account_id=account,
        method='api', scopes=['holdings'], accepted_digest=p['digest'], accepted_permissions=p['permission_hash']))['id']
    service.credentials(key, {'api':{'api_key':'SYNTHETIC-API-KEY'}})
    try: yield service, key, state
    finally: service.close(); vault.db.close()


def test_install_preview_commit_repeated_confirmation_and_automatic_run_use_same_proof(source):
    service, key, state = source; v = service.vault
    preview = service.preview(key)
    assert not v.all('snapshot') and len(state['calls']) == 6
    assert [h['quantity'] for h in preview['snapshots'][0]['holdings']] == ['1.23', '2', '0.5']
    assert all(h['price'] is None and h['cost'] is None for h in preview['snapshots'][0]['holdings'])
    service.commit(preview['preview_id'])
    with pytest.raises(ConnectorError, match='EXPIRED'): service.commit(preview['preview_id'])
    assert len(v.all('snapshot')) == 1
    assert service.connection(key)['verified'] and service.connection(key)['identity_kind'] == 'stable'
    service.schedule(key, Schedule(mode='interval', minutes=30), service.connection(key)['revision'])
    state['calls'].clear(); service.scheduled_run(key)
    assert service.connections()[0]['state']['status'] == 'success' and len(state['calls']) == 6
    assert len(latest_snapshots(v)) == 1 and not v.all('api_policy')
    assert b'SYNTHETIC-API-KEY' not in canonical([service.catalog(), service.connections(), v.all('snapshot')])


def test_all_failed_reads_and_cancel_preserve_the_committed_portfolio(source):
    service, key, state = source; v = service.vault
    service.commit(service.preview(key)['preview_id'])
    before = {kind:deepcopy(v.all(kind)) for kind in ('snapshot', 'current')}
    for mode in ('identity', 'read_only', 'final_read_only', 'changed', 'duplicate', 'decimal', 'negative',
                 'short_page', 'cross_account', 'wrong_page', 'over_limit'):
        state.update(mode=mode, calls=[])
        with pytest.raises(ConnectorError): service.preview(key)
        assert {kind:v.all(kind) for kind in before} == before, mode
        assert 1 <= len(state['calls']) <= 6
    state.update(mode='normal', calls=[])
    cancel = threading.Event(); cancel.set()
    with pytest.raises(ConnectorError, match='CANCELLED'): service.preview(key, cancel=cancel)
    assert not state['calls'] and {kind:v.all(kind) for kind in before} == before


def test_decimal_precision_and_complete_empty_stay_exact_until_confirmation(source):
    service, key, state = source; v = service.vault
    state['rows'] = [dict(asset='SYNTHP', quantity='9007199254740993.123456789')]
    p = service.preview(key)
    assert p['snapshots'][0]['holdings'][0]['quantity'] == '9007199254740993.123456789'
    service.commit(p['preview_id']); before = deepcopy(v.all('snapshot'))
    state.update(rows=[], calls=[])
    p = service.preview(key)
    assert len(state['calls']) == 4 and not p['snapshots'][0]['holdings'] and v.all('snapshot') == before
    service.commit(p['preview_id'])
    assert all(not row['holdings'] for row in latest_snapshots(v, include_empty=True)) and len(v.all('snapshot')) == 2


def test_offline_transcript_cannot_be_used_as_a_real_acquisition(source):
    service, key, state = source
    fixture = read_json((ROOT / 'tests/pages.json').read_bytes())
    manifest, _ = service.load('dev.independent.sdk.api').contents()
    broker = Simulator(fixture['transcript'], frozenset(manifest.required_host_capabilities))
    with pytest.raises(ConnectorError, match='EVIDENCE'): service.preview(key, broker=broker)
    assert not state['calls'] and not service.vault.all('snapshot')
