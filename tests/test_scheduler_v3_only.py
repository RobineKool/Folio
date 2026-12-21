"""Ordinary scheduling regression; synthetic records, no source execution."""
import asyncio
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import threading
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from backend.app import Engine,create_app
from backend.models import Schedule
from backend.vault import Vault, VaultStartupError


@pytest.fixture
def stored(tmp_path):
    vault=Vault(tmp_path,test_key=b's'*32)
    vault.put('meta','identity_schema',2);vault.put('meta','adapter_schema',1)
    due=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    schedule=Schedule(mode='interval',minutes=30).model_dump()
    vault.put('adapter','legacy_package',{'id':'legacy_package','enabled':True})
    vault.put('adapter_connection','legacy_connection',{'id':'legacy_connection','adapter_id':'legacy_package','verified':True,'schedule':schedule})
    vault.put('adapter_job','legacy_connection',{'next_run':due,'status':'success'})
    vault.put('config','usmart_mail',{'schedule':schedule,'expected_account':'SYNTHETIC-ONLY'})
    vault.put('job','usmart_mail',{'next_run':due,'status':'success'})
    yield vault,due
    vault.db.close()


def records(vault):
    return {kind:deepcopy(vault.all(kind)) for kind in ('adapter','adapter_connection','adapter_job','job','config')}


def one_iteration(vault,monkeypatch):
    engine=Engine.__new__(Engine);engine.vault=vault;engine.stop=threading.Event()
    calls=[]
    engine.connectors=SimpleNamespace(tick=lambda:calls.append('protocol3'))
    engine.market=SimpleNamespace(tick=lambda:calls.append('market'))
    engine.adapters=SimpleNamespace(active=set(),run=lambda *a,**k:calls.append('legacy-package'))
    engine.list=lambda:pytest.fail('The core scheduler must not inspect native/platform tasks')
    engine.trigger=lambda source,**options:calls.append((source,options))
    async def finish(_):engine.stop.set()
    monkeypatch.setattr(asyncio,'sleep',finish)
    asyncio.run(engine.loop())
    return calls


def test_legacy_schedules_are_retained_without_rearming_or_dispatch(stored,monkeypatch):
    vault,_=stored;before=records(vault)
    assert one_iteration(vault,monkeypatch)==['protocol3','market']
    assert records(vault)==before


@pytest.mark.parametrize('catch_up',[True,False])
def test_reference_fx_keeps_restart_catch_up_policy(stored,monkeypatch,catch_up):
    vault,due=stored
    vault.put('config','fx',{'schedule':Schedule(mode='interval',minutes=30,catch_up=catch_up).model_dump()})
    vault.put('job','fx',{'next_run':due})
    calls=one_iteration(vault,monkeypatch)
    expected=['protocol3','market']
    if catch_up:expected.append(('fx',{'scheduled':True}))
    assert calls==expected
    if catch_up:assert vault.get('job','fx')['next_run']==due
    else:assert datetime.fromisoformat(vault.get('job','fx')['next_run'])>datetime.now(timezone.utc)


def test_reference_fx_missing_deadline_is_rearmed_without_immediate_run(stored,monkeypatch):
    vault,_=stored;vault.put('config','fx',{'schedule':Schedule(mode='interval').model_dump()})
    assert one_iteration(vault,monkeypatch)==['protocol3','market']
    assert datetime.fromisoformat(vault.get('job','fx')['next_run'])>datetime.now(timezone.utc)


@pytest.mark.parametrize('previous_flag',[None,'0','1'])
def test_normal_app_enables_protocol3_without_development_flag(tmp_path,monkeypatch,previous_flag):
    vault=Vault(tmp_path,test_key=b's'*32)
    if previous_flag is None:monkeypatch.delenv('FOLIO_CONNECTORS_V3',raising=False)
    else:monkeypatch.setenv('FOLIO_CONNECTORS_V3',previous_flag)
    with TestClient(create_app(vault,run_scheduler=False)) as client:
        boot=client.get('/api/bootstrap');assert boot.status_code==200
        result=client.get('/api/connectors/status')
        assert result.status_code==200 and result.json()=={'enabled':True,'protocol_version':3}
    vault.db.close()


def test_incompatible_ledger_is_rejected_before_tasks_start(stored):
    vault,_=stored
    original=records(vault)
    with pytest.raises(VaultStartupError, match='旧版'):
        create_app(vault,run_scheduler=False)
    assert records(vault)==original
    assert vault.get('meta','platform_protocol') is None
