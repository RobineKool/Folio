"""Acceptance preparation must never switch or schedule the source database."""
import hashlib

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.connector_v3 import acceptance
from backend.models import Schedule
from backend.vault import Vault


def test_online_copy_preserves_committed_encrypted_records_and_source(tmp_path):
    source=tmp_path/'source';target=tmp_path/'acceptance'
    original=Vault(source,test_key=b'A'*32)
    (source/'key.dpapi').write_bytes(b'SYNTHETIC-PROTECTED-KEY')
    original.put('secret','test',{'token':'SYNTHETIC-ONLY'})
    original.put('config','test',{'schedule':Schedule(mode='interval',minutes=60).model_dump()})
    before=list(original.db.execute('SELECT * FROM records ORDER BY kind,id'))
    source_hash=hashlib.sha256((source/'portfolio.sqlite3').read_bytes()).hexdigest()
    acceptance.prepare_copy(source,target)
    clone=Vault(target,test_key=b'A'*32)
    assert list(clone.db.execute('SELECT * FROM records ORDER BY kind,id'))==before
    assert (target/'key.dpapi').read_bytes()==(source/'key.dpapi').read_bytes()
    acceptance.pause_copied_tasks(clone)
    assert clone.get('config','test')['schedule']['mode']=='off'
    assert clone.get('config','test')['pending_schedule']['minutes']==60
    assert clone.get('settings','market')['schedule']['mode']=='off'
    from backend.market import MarketEngine
    engine=MarketEngine(clone)
    engine.trigger=lambda:pytest.fail('An implicit default must not run market queries')
    engine.tick()
    assert engine.next_due is None
    assert list(original.db.execute('SELECT * FROM records ORDER BY kind,id'))==before
    assert hashlib.sha256((source/'portfolio.sqlite3').read_bytes()).hexdigest()==source_hash
    assert b'SYNTHETIC-ONLY' not in (target/'portfolio.sqlite3').read_bytes()
    clone.db.close();original.db.close()


def test_pause_keeps_plans_and_credentials_but_removes_execution_authority(tmp_path):
    vault=Vault(tmp_path,test_key=b'A'*32)
    plan=Schedule(mode='daily',times=['09:15','18:20'],timezone='Asia/Singapore',catch_up=False).model_dump()
    for kind in ('config','adapter_connection','connector_connection'):
        vault.put(kind,'example',{'id':'example','schedule':plan,'verified':True,'grant':{'digest':'test'}})
    for kind in ('adapter','connector_package'):
        vault.put(kind,'example',{'id':'example','enabled':True})
    vault.put('settings','market',{'schedule':{'mode':'interval','minutes':30}})
    vault.put('secret','example',{'token':'SYNTHETIC'})
    acceptance.pause_copied_tasks(vault)
    acceptance.pause_copied_tasks(vault)  # Repeating must not erase saved plans.
    for kind in ('config','adapter_connection','connector_connection'):
        row=vault.get(kind,'example')
        assert row['schedule']['mode']=='off' and row['pending_schedule']==plan
        if kind!='config':assert not row['verified']
    assert vault.get('connector_connection','example')['grant'] is None
    assert all(not vault.get(k,'example')['enabled'] for k in ('adapter','connector_package'))
    assert vault.get('settings','market')['schedule']['mode']=='off'
    assert vault.get('secret','example')=={'token':'SYNTHETIC'}
    vault.db.close()


@pytest.mark.parametrize('relative',['.','child','..'])
def test_copy_rejects_overlapping_directories(tmp_path,relative):
    source=tmp_path/'source';source.mkdir()
    with pytest.raises(ValueError,match='分开'):
        acceptance.prepare_copy(source,source/relative)


@pytest.mark.parametrize('marker',[None,'broken','{}','{"kind":"stage3","version":2}','{"kind":"stage3","version":true}'])
def test_invalid_marker_rejected_before_opening_database(tmp_path,monkeypatch,marker):
    if marker is not None:(tmp_path/acceptance.MARKER).write_text(marker,encoding='utf-8')
    def forbidden(*a,**kw):pytest.fail('An unmarked directory must not be opened')
    monkeypatch.setattr(acceptance,'Vault',forbidden)
    with pytest.raises(ValueError):acceptance.main(['--data',str(tmp_path),'--prepare-only'])


def test_acceptance_port_origin_and_cookie_are_isolated(tmp_path):
    a=Vault(tmp_path/'a',test_key=b'A'*32);b=Vault(tmp_path/'b',test_key=b'B'*32)
    with TestClient(create_app(a,run_scheduler=False),base_url='http://127.0.0.1:8765') as formal:
        with TestClient(acceptance.create_acceptance_app(b,scheduler=False,feedback=False),
                        base_url='http://127.0.0.1:8793') as clone:
            original=formal.get('/api/bootstrap')
            copied=clone.get('/api/bootstrap')
            assert original.json()['instance_label'] is None
            assert copied.json()['instance_label']==acceptance.LABEL
            assert 'folio_session_8793=' in copied.headers['set-cookie']
            assert 'httponly' in copied.headers['set-cookie'].lower()
            assert 'samesite=strict' in copied.headers['set-cookie'].lower()
            # Localhost cookies share a host across ports; the names must differ.
            formal.cookies.update(clone.cookies);clone.cookies.update(formal.cookies)
            assert formal.get('/api/dashboard').status_code==200
            assert clone.get('/api/dashboard').status_code==200
            assert clone.get('/api/bootstrap',headers={'host':'127.0.0.1:8765'}).status_code==403
            assert clone.get('/api/bootstrap',headers={'origin':'http://127.0.0.1:8765'}).status_code==403
            assert clone.post('/api/settings/base?base=USD',json={},headers={
                'X-Folio-Token':original.json()['token']}).status_code==403
            assert clone.post('/api/settings/base?base=USD',json={},headers={
                'X-Folio-Token':copied.json()['token']}).status_code==200
    a.db.close();b.db.close()


def test_formal_port_rejected_before_copy(tmp_path,monkeypatch):
    monkeypatch.setattr(acceptance,'prepare_copy',lambda *a:pytest.fail('must not copy'))
    with pytest.raises(ValueError,match='独立'):
        acceptance.main(['--data',str(tmp_path),'--clone','anything','--port','8765'])


def test_stage4_uses_own_marker_and_origin_cookie(tmp_path,monkeypatch):
    (tmp_path/acceptance.MARKER).write_text('{"kind":"stage3","version":1}',encoding='utf-8')
    monkeypatch.setattr(acceptance,'Vault',lambda *a:pytest.fail('Stage 3 directory must not open as stage 4'))
    with pytest.raises(ValueError):acceptance.main(['--stage','4','--data',str(tmp_path),'--port','8794','--prepare-only'])


@pytest.mark.parametrize('stage,title,port',[(3,'阶段三',8793),(4,'阶段四',8794),(5,'阶段五',8795)])
def test_each_stage_has_an_explicit_label_marker_and_default_port(stage,title,port,tmp_path,monkeypatch):
    label,marker,default=acceptance.stage_settings(stage)
    assert default==port and title in label and marker==f'connector-stage{stage}-acceptance.json'
    real_vault=Vault
    monkeypatch.setattr(acceptance,'Vault',lambda path:real_vault(path,test_key=b'P'*32))
    opened=[];original=acceptance.create_acceptance_app
    def create(vault,port,**options):
        opened.append((port,options['stage']))
        return original(vault,port,scheduler=False,feedback=False,**options)
    monkeypatch.setattr(acceptance,'create_acceptance_app',create)
    target=tmp_path/f'stage{stage}'
    acceptance.main(['--stage',str(stage),'--data',str(target),'--empty','--prepare-only'])
    assert opened==[(port,stage)]
    import json
    assert json.loads((target/marker).read_text(encoding='utf-8'))=={'kind':f'stage{stage}','version':1}
    assert not any((target/f'connector-stage{s}-acceptance.json').exists() for s in (3,4,5) if s!=stage)


@pytest.mark.parametrize('other',[3,4])
def test_stage5_rejects_other_stage_markers_before_opening_the_database(tmp_path,monkeypatch,other):
    import json
    (tmp_path/f'connector-stage{other}-acceptance.json').write_text(json.dumps({'kind':f'stage{other}','version':1}),encoding='utf-8')
    monkeypatch.setattr(acceptance,'Vault',lambda *a:pytest.fail('Wrong stage must not open Vault'))
    with pytest.raises(ValueError):acceptance.main(['--stage','5','--data',str(tmp_path),'--prepare-only'])


@pytest.mark.parametrize('stage',[6,-1,True,3.0,'5'])
def test_unsupported_stage_cannot_fall_through_to_another_label(stage):
    with pytest.raises(ValueError):acceptance.create_acceptance_app(None,stage=stage)


def test_stage5_bootstrap_uses_its_own_cookie_origin_and_banner(tmp_path):
    vault=Vault(tmp_path,test_key=b'V'*32)
    try:
        app=acceptance.create_acceptance_app(vault,scheduler=False,feedback=False,stage=5)
        with TestClient(app,base_url='http://127.0.0.1:8795') as client:
            value=client.get('/api/bootstrap')
            assert value.json()['instance_label']=='阶段五验收 · 独立数据副本 · 原程序数据不受影响'
            assert 'folio_session_8795=' in value.headers['set-cookie']
            assert client.get('/api/bootstrap',headers={'host':'127.0.0.1:8794'}).status_code==403
            assert client.get('/api/bootstrap',headers={'origin':'http://127.0.0.1:8794'}).status_code==403
    finally:vault.db.close()
