"""Removal uses only synthetic portfolios; never connects to a broker or market."""
import copy
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.backup import export_backup, restore_backup
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, latest_snapshots, save_snapshot, record_observation
from backend.vault import Vault


@pytest.fixture
def setup(tmp_path):
    vault = Vault(tmp_path, test_key=b'R' * 32)
    app = create_app(vault, run_scheduler=False)
    engine = app.state.engine
    with TestClient(app) as client:
        token = client.get('/api/bootstrap').json()['token']
        client.headers['X-Folio-Token'] = token
        yield vault, engine, client
    vault.db.close()


def preview(client, **target):
    response = client.post('/api/imports/removal-preview', json=target)
    assert response.status_code == 200, response.text
    return response.json()


def remove(client, **target):
    plan = preview(client, **target)
    response = client.post('/api/imports/remove', json={**target, 'revision': plan['revision']})
    assert response.status_code == 200, response.text
    return response.json()

def baseline(vault):
    return save_snapshot(vault,Snapshot(source='manual',account='synthetic',method='manual',
         as_of='2026-09-01T00:00:00Z',holdings=[Holding(symbol='A',name='Synthetic',currency='USD',quantity=1)]))


def test_correction_chain_survives_middle_revision_removal(setup):
    vault, _, client = setup
    a = baseline(vault)
    original = vault.get('snapshot', a['id'])
    b = save_snapshot(vault, Snapshot.model_validate({**original, 'source_hash': 'correction-b', 'supersedes': a['id']}))
    c = save_snapshot(vault, Snapshot.model_validate({**original, 'source_hash': 'correction-c', 'supersedes': b['id']}))
    remove(client, snapshot_id=b['id'])
    assert vault.get('snapshot', c['id'])['supersedes'] == a['id']
    assert [s['id'] for s in latest_snapshots(vault)] == [c['id']]
    remove(client, snapshot_id=c['id'])
    assert [s['id'] for s in latest_snapshots(vault)] == [a['id']]


@pytest.mark.parametrize('busy', ['fx', 'api', 'mail', 'desktop', 'browser'])
def test_in_flight_current_readers_block_historical_removal(setup, busy):
    vault, engine, client = setup
    ident = baseline(vault)['id']
    plan = preview(client, snapshot_id=ident)
    if busy == 'fx':engine.active.add('fx')
    else:
        vault.put('connector_connection','synthetic-read',{'kind':busy})
        engine.connectors.active['synthetic-read']={'cancel':threading.Event()}
    try:
        result = client.post('/api/imports/remove', json={'snapshot_id': ident, 'revision': plan['revision']})
        assert result.status_code == 409
        assert vault.get('snapshot',ident)
    finally:
        engine.active.clear()
        engine.connectors.active.clear()


def test_removal_rolls_back_every_write_if_cleanup_fails(setup, monkeypatch):
    vault, engine, client = setup
    ident = baseline(vault)['id']
    plan = preview(client, snapshot_id=ident)
    before = vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    def fail(*args): raise RuntimeError('synthetic cleanup failure')
    monkeypatch.setattr('backend.import_management.record_observation', fail)
    with pytest.raises(RuntimeError, match='synthetic cleanup failure'):
        client.post('/api/imports/remove', json={'snapshot_id': ident, 'revision': plan['revision']})
    assert vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall() == before


def test_management_auth_validation_and_preview_are_non_destructive(setup):
    vault, engine, client = setup
    ident = baseline(vault)['id']
    response = client.get('/api/imports')
    assert response.status_code == 200
    assert response.json()['items'][0]['current']
    assert 'holdings' not in response.json()['items'][0]
    before = copy.deepcopy(vault.all('snapshot'))
    preview(client, snapshot_id=ident)
    assert vault.all('snapshot') == before
    assert client.post('/api/imports/removal-preview', json={}).status_code == 422
    assert client.post('/api/imports/removal-preview', json={'desktop': True, 'snapshot_id': ident}).status_code == 422
    assert client.post('/api/imports/removal-preview', json={'snapshot_id': 'missing'}).status_code == 404
    client.headers.pop('X-Folio-Token')
    assert client.post('/api/imports/remove', json={}).status_code == 403
    client.cookies.clear()
    assert client.get('/api/imports').status_code == 401
