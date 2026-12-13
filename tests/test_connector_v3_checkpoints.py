"""Encrypted checkpoint hints cannot cross accounts or become holdings evidence."""
import copy
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.adapters.package import read_json,canonical
from backend.connector_v3.checkpoints import CheckpointBroker,session,KIND
from backend.connector_v3.schema import Manifest,Operation
from backend.connector_v3.errors import ConnectorError
from backend.vault import Vault


def operation(action='read',slot='cursor'):
    return Operation(capability='checkpoint.'+action,purpose='保存合成分页游标',spec={'slot':slot},
        parameters={'value':{'label':'游标','type':'string','required':True,'max_length':2000}} if action=='write' else {})


@pytest.fixture
def setup(tmp_path):
    vault=Vault(tmp_path,test_key=b'c'*32)
    m=Manifest.model_validate(read_json((Path(__file__).parents[1]/'backend/connector_v3/examples/statement/manifest.json').read_bytes()))
    c={'id':'connection-one','adapter_id':m.id,'account_id':'account-one','revision':'generation-one','method':'file','scopes':['holdings'],'config':{}}
    p=SimpleNamespace(digest='a'*64,publisher='b'*64)
    vault.put('connector_connection',c['id'],c);vault.put('connector_package',m.id,{'enabled':True,'active':p.digest})
    broker=CheckpointBroker(vault,session(p,m,c,{}))
    yield broker,vault,p,m,c
    broker.close();vault.db.close()


def execute(broker,action='read',value=None,slot='cursor'):
    return broker.execute(operation(action,slot),{'value':value} if value is not None else {},
        cancel=threading.Event(),deadline=time.monotonic()+3)


def test_cursor_encrypted_at_rest_and_never_completeness_evidence(setup):
    broker,vault,_,_,_=setup
    assert execute(broker).data=={'value':None}
    assert execute(broker,'write','SYNTHETIC-CURSOR-PRIVATE').data=={'saved':True}
    observation=execute(broker)
    assert observation.data=={'value':'SYNTHETIC-CURSOR-PRIVATE'} and not observation.complete and not observation.empty
    blob=vault.db.execute('SELECT payload FROM records WHERE kind=?',(KIND,)).fetchone()[0]
    assert b'SYNTHETIC-CURSOR-PRIVATE' not in blob
    execute(broker,'delete');assert not vault.all(KIND)


@pytest.mark.parametrize('change',['connection','account','publisher','package','permissions','revision','method','scopes','config','identity'])
def test_every_execution_binding_invalidates_old_cursor(setup,change):
    broker,vault,p,m,c=setup;execute(broker,'write','PRIVATE-CURSOR');c=copy.deepcopy(c);m=m.model_copy(deep=True)
    if change=='connection':c['id']='connection-two'
    elif change=='account':c['account_id']='account-two'
    elif change=='publisher':p=SimpleNamespace(digest=p.digest,publisher='d'*64)
    elif change=='package':p=SimpleNamespace(digest='e'*64,publisher=p.publisher)
    elif change=='permissions':m.description='改变权限说明'
    elif change=='revision':c['revision']='generation-two'
    elif change=='method':c['method']='mail'
    elif change=='scopes':c['scopes']=['another']
    elif change=='config':c['config']={'changed':True}
    account={'connector_identities':{'account':'new'}} if change=='identity' else {}
    vault.put('connector_connection',c['id'],c);vault.put('connector_package',m.id,{'enabled':True,'active':p.digest})
    other=CheckpointBroker(vault,session(p,m,c,account))
    assert execute(other).data=={'value':None}


def test_stale_running_authorization_cannot_write_after_config_or_package_change(setup):
    broker,vault,p,m,c=setup
    changed={**c,'revision':'new'};vault.put('connector_connection',c['id'],changed)
    with pytest.raises(ConnectorError,match='CONFLICT'):execute(broker,'write','NO')
    assert not vault.all(KIND)


def test_expiry_slot_limit_and_portable_exclusion(setup):
    broker,vault,_,_,_=setup;execute(broker,'write','EXPIRED')
    value=vault.all(KIND)[0];value['expires']=0;vault.put(KIND,value['id'],value)
    assert execute(broker).data=={'value':None} and not vault.all(KIND)
    for i in range(20):execute(broker,'write',str(i),slot='s'+str(i))
    with pytest.raises(ConnectorError,match='LIMIT'):execute(broker,'write','NO',slot='extra')
    from backend.backup import KINDS
    assert KIND not in KINDS


def test_cancellation_deadline_and_no_session_prevent_write(setup):
    broker,vault,_,_,_=setup
    cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):
        broker.execute(operation('write'),{'value':'NO'},cancel=cancel,deadline=time.monotonic()+2)
    cancel.clear()
    with pytest.raises(ConnectorError,match='TIMEOUT'):
        broker.execute(operation('write'),{'value':'NO'},cancel=cancel,deadline=time.monotonic()-1)
    broker.close()
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):execute(broker,'write','NO')
    assert not vault.all(KIND)
