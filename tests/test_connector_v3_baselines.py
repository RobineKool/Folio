"""User-confirmed financial baselines are scoped resources, never remote proof."""
import copy
from datetime import datetime,timezone,timedelta
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs,urlsplit

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3 import runtime
from backend.connector_v3.baselines import (BaselineBody,BaselineData,BaselineClear,BaselineBroker,CURRENT,HISTORY,
    session,current,view,history_key,parse_csv)
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import HttpBroker,acquire
from backend.connector_v3.schema import Manifest,Operation,Step
from backend.connector_v3.service import ConnectionBody,ConnectorService
from backend.connector_v3.tooling import load_files
from backend.connector_v3.authorization import method_operations
from backend.connector_v3.host import HostBroker
from backend.backup import export_backup,restore_backup
from backend.models import Schedule
from backend.vault import Vault

API_EXAMPLE=Path(__file__).parents[1]/'backend/connector_v3/examples/api'
IDENT='dev.synthetic.baseline'
DECLARATION={'scope':'holdings','label':'Opening positions','market':'crypto','currency':'USD',
    'categories':['crypto','stablecoin'],'max_age_days':366,'max_holdings':1000}
OPERATION={'capability':'portfolio.baseline.read','purpose':'Read confirmed opening positions','spec':{'scope':'holdings'}}


@pytest.fixture
def fast_wasm(monkeypatch):
    config=wasmtime.Config();config.consume_fuel=True;config.wasm_threads=False
    engine=wasmtime.Engine(config);modules={}
    def step(content,payload,*,fuel,deadline,cancel,worker=None):
        if content not in modules:modules[content]=wasmtime.Module(engine,content)
        store=wasmtime.Store(engine);store.set_fuel(fuel);store.set_limits(memory_size=128*1024*1024)
        exports=wasmtime.Instance(store,modules[content],[]).exports(store);memory=exports['memory']
        raw=canonical(payload);pointer=exports['alloc'](store,len(raw));memory.write(store,raw,pointer)
        packed=exports['step'](store,pointer,len(raw))&((1<<64)-1);start,length=packed>>32,packed&0xffffffff
        return Step.model_validate(read_json(bytes(memory.read(store,start,start+length)))),store.get_fuel()
    monkeypatch.setattr(runtime,'execute_step',step)


@pytest.fixture
def api(monkeypatch):
    values={
        'identity':{'success':True,'accountId':'DEMO-001','readOnly':True},
        'inventory':{'success':True,'accountId':'DEMO-001','page':1,'total':1,'items':[{'asset':'USDT','quantity':'100'}]},
    }
    calls=[]
    def fetch(url,**kwargs):
        parsed=urlsplit(url);assert parsed.netloc=='broker.example'
        name='identity' if parsed.path=='/v1/identity' else 'inventory'
        calls.append(name)
        resp=values[name](parse_qs(parsed.query)) if callable(values[name]) else values[name]
        return canonical(resp)
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    monkeypatch.setattr('backend.connector_v3.isolate.execute',lambda kind,payload,**limits:acquire(**payload))
    original=HttpBroker.execute
    def execute(self,*a,**kw):self.last_call=None;return original(self,*a,**kw)
    monkeypatch.setattr(HttpBroker,'execute',execute)
    return values,calls


@pytest.fixture
def installed(tmp_path,fast_wasm):
    key=Ed25519PrivateKey.generate()
    vault=Vault(tmp_path/'vault',test_key=b'B'*32);service=ConnectorService(vault,enabled=True)
    files=load_files(API_EXAMPLE);raw=read_json(files['manifest.json'])
    raw['id']=IDENT;raw['version']='1.0.0'
    raw['scopes']['other']={'label':'合成其他范围','description':'仅用于多范围授权测试。','kind':'quantity'}
    method=raw['methods']['api']
    method['scopes']=['holdings','other'];method['default_scopes']=['holdings']
    method['proof']['scopes']['other']=copy.deepcopy(method['proof']['scopes']['holdings'])
    files['manifest.json']=canonical(raw)
    yield service,key,files,build_package(files,key)
    service.close();vault.db.close()


def install(service,raw):
    p=service.inspect(raw);service.install(p['preview_id'],p['digest'],p['permission_hash'])


def configure(service,selected,account=None,existing=None):
    account=account or service.create_account(IDENT,'合成基线账户')['id'];p=service.vault.get('connector_package',IDENT)
    old=service.connection(existing) if existing else None
    body_obj=ConnectionBody(adapter_id=IDENT,account_id=account,method='api',scopes=selected,
        accepted_digest=p['active'],accepted_permissions=p['permissions'],expected_revision=old['revision'] if old else None)
    c=service.configure(body_obj,existing)['id']
    if not old:service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY'}})
    return c


def package_files(files):
    files=copy.deepcopy(files);raw=read_json(files['manifest.json'])
    raw['version']='1.0.0'
    raw['required_host_capabilities']+=['portfolio.baseline.v1','portfolio.baseline.read']
    raw['methods']['api']['baseline']=copy.deepcopy(DECLARATION)
    raw['methods']['api']['operations'].append('opening');raw['operations']['opening']=copy.deepcopy(OPERATION)
    files['manifest.json']=canonical(raw)
    return files


def prepare(installed,scopes=None):
    service,key,files,_=installed;files=package_files(files);install(service,build_package(files,key))
    return service,configure(service,scopes or ['holdings'])


def body(service,c,*,quantity='2',cost='70',**changes):
    raw={'connection_revision':service.connection(c)['revision'],'expected_revision':service.vault.get(CURRENT,c,{}).get('revision'),
        'as_of':(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),'complete':True,
        'holdings':[{'market':'crypto','symbol':'BTC','name':'SYNTHETIC BASELINE ONLY','category':'crypto','currency':'USD',
                     'quantity':quantity,'cost':cost}]}
    raw.update(changes)
    return BaselineBody.model_validate(raw)


def context(service,c):
    connection=service.connection(c);p=service.load(connection['adapter_id']);m,_=p.contents()
    return session(service.vault,p,m,connection,service.vault.get('account',connection['account_id']))


@pytest.mark.parametrize('value',[False,1,'true',None])
def test_baseline_needs_an_explicit_boolean_complete_confirmation(value):
    with pytest.raises(ValidationError):BaselineData(as_of='2026-01-01T00:00:00Z',holdings=[],complete=value)


@pytest.mark.parametrize('bad',['timezone','duplicate','negative','exponent','zero_with_cost','too_many_digits','unknown_field'])
def test_malformed_financial_input_is_rejected_before_any_storage(installed,bad):
    service,c=prepare(installed);value=body(service,c).model_dump(mode='json')
    if bad=='timezone':value['as_of']='2026-01-01T00:00:00'
    elif bad=='duplicate':value['holdings']*=2
    elif bad=='negative':value['holdings'][0]['quantity']='-1'
    elif bad=='exponent':value['holdings'][0]['cost']='7e1'
    elif bad=='zero_with_cost':value['holdings'][0]['quantity']='0'
    elif bad=='too_many_digits':value['holdings'][0]['quantity']='1'*36
    else:value['identity']='guest-chosen-identity'
    with pytest.raises(ValidationError):BaselineBody.model_validate(value)
    assert not service.vault.all(CURRENT) and not service.vault.all(HISTORY)


@pytest.mark.parametrize('bad',['future','old','market','category','currency','row_limit'])
def test_publisher_constraints_and_time_are_checked_without_network(installed,api,bad):
    service,c=prepare(installed);value=body(service,c).model_dump(mode='json')
    if bad=='future':value['as_of']=(datetime.now(timezone.utc)+timedelta(seconds=30)).isoformat()
    elif bad=='old':value['as_of']=(datetime.now(timezone.utc)-timedelta(days=367)).isoformat()
    elif bad in ('market','category','currency'):value['holdings'][0][bad]={'market':'us_stock','category':'stock','currency':'CNY'}[bad]
    else:
        record=service.vault.get('connector_package',IDENT)
        # A fresh package declaration with a lower row limit has to be signed.
        key=installed[1];files=package_files(installed[2]);raw=read_json(files['manifest.json'])
        raw['version']='1.0.1';raw['methods']['api']['baseline']['max_holdings']=1;files['manifest.json']=canonical(raw)
        install(service,build_package(files,key));configure(service,['holdings'],service.connection(c)['account_id'],c)
        value=body(service,c).model_dump(mode='json');value['holdings'].append({**value['holdings'][0],'symbol':'ETH'})
    with pytest.raises(ConnectorError):service.save_baseline(c,BaselineBody.model_validate(value))
    assert not api[1] and not service.vault.all(CURRENT) and not service.vault.all('snapshot')


def test_current_baseline_is_an_encrypted_scoped_resource_and_not_an_import(installed,api):
    service,c=prepare(installed);assert not service.baseline(c)['valid']
    with pytest.raises(ConnectorError,match='BASELINE'):service.preview(c)
    assert not api[1]
    saved=service.save_baseline(c,body(service,c));state=service.baseline(c)
    assert state['valid'] and state['revision']==saved['revision'] and state['data']['holdings'][0]['cost']=='70'
    assert not service.vault.all('snapshot') and not state['identity_bound']
    broker=BaselineBroker(service.vault,context(service,c))
    try:
        observed=broker.execute(Operation.model_validate(OPERATION),{},deadline=time.monotonic()+3,cancel=threading.Event())
        assert observed.data['revision']==saved['revision'] and not observed.complete and not observed.empty
        assert 'publisher' not in observed.data and 'credential_epoch' not in observed.data
    finally:broker.close()
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):broker.execute(Operation.model_validate(OPERATION),{},deadline=time.monotonic()+3,cancel=threading.Event())
    stored=service.vault.db.execute('SELECT payload FROM records WHERE kind=? AND id=?',(CURRENT,c)).fetchone()[0]
    assert b'SYNTHETIC BASELINE ONLY' not in stored


def test_confirmed_empty_baseline_and_unknown_cost_are_explicit(installed):
    service,c=prepare(installed);service.save_baseline(c,body(service,c,cost=None))
    assert service.baseline(c)['data']['holdings'][0]['cost'] is None
    service.save_baseline(c,body(service,c,holdings=[]))
    assert service.baseline(c)['valid'] and service.baseline(c)['data']['holdings']==[]


def test_a_guest_cannot_choose_a_different_scope_or_unconfirmed_resource(installed):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));broker=HostBroker(service.vault,baseline_session=context(service,c))
    try:
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):
            broker.execute(Operation.model_validate({**OPERATION,'spec':{'scope':'other'}}),{},deadline=time.monotonic()+3,cancel=threading.Event())
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):
            broker.execute(Operation.model_validate(OPERATION),{'account_id':'other'},deadline=time.monotonic()+3,cancel=threading.Event())
    finally:broker.close()


def test_reconfirmation_retires_old_values_and_invalidates_old_previews_and_plan(installed,api):
    service,c=prepare(installed);first=service.save_baseline(c,body(service,c));preview=service.preview(c)
    service.commit(preview['preview_id']);service.schedule(c,Schedule(mode='interval',minutes=60),service.connection(c)['revision'])
    old=copy.deepcopy(service.vault.all('snapshot'));preview=service.preview(c)
    service.save_baseline(c,body(service,c,quantity='3',cost=None))
    with pytest.raises(ConnectorError):service.commit(preview['preview_id'])
    assert service.vault.all('snapshot')==old and not service.connection(c)['verified']
    assert service.connection(c)['schedule']['mode']=='off' and service.connection(c)['pending_schedule']['mode']=='interval'
    history=service.vault.get(HISTORY,history_key(c,first['revision']))
    assert history['data']['holdings'][0]['quantity']=='2' and history['retired_reason']=='replaced'


def test_baseline_gets_source_identity_only_after_verified_import_confirmation(installed,api):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));preview=service.preview(c)
    assert not service.baseline(c)['identity_bound']
    service.commit(preview['preview_id']);assert service.baseline(c)['identity_bound']
    before=copy.deepcopy(service.vault.all('snapshot'));api[0]['identity']['accountId']='DEMO-002'
    api[0]['inventory']['accountId']='DEMO-002'
    with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(c)
    assert service.vault.all('snapshot')==before


def test_changed_credentials_cannot_read_old_baseline_until_user_reconfirms(installed,api):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));old=service.baseline(c)['data']
    service.credentials(c,{'api':{'api_key':'OTHER-SYNTHETIC-KEY'}})
    assert service.baseline(c)['data']==old and not service.baseline(c)['valid']
    with pytest.raises(ConnectorError,match='BASELINE'):service.preview(c)
    assert not api[1]
    service.save_baseline(c,body(service,c));assert service.baseline(c)['valid']


def test_manual_clear_has_no_fallback_and_disconnect_preserves_financial_history(installed,api):
    service,c=prepare(installed);saved=service.save_baseline(c,body(service,c))
    service.clear_baseline(c,BaselineClear(connection_revision=service.connection(c)['revision'],expected_revision=saved['revision']))
    assert service.baseline(c)['data'] is None
    with pytest.raises(ConnectorError,match='BASELINE'):service.preview(c)
    assert service.vault.get(HISTORY,history_key(c,saved['revision']))['retired_reason']=='cleared'
    service.save_baseline(c,body(service,c));service.disconnect(c,service.connection(c)['revision'])
    assert not service.vault.all(CURRENT) and len(service.vault.all(HISTORY))==2
    assert any(r['retired_reason']=='disconnected' for r in service.vault.all(HISTORY))


def test_optimistic_revisions_and_active_run_protect_baseline_writes(installed):
    service,c=prepare(installed);value=body(service,c);service.save_baseline(c,value)
    with pytest.raises(ConnectorError,match='CONFLICT'):service.save_baseline(c,value)
    service.active[c]={'cancel':threading.Event()}
    try:
        with pytest.raises(ConnectorError,match='BUSY'):service.save_baseline(c,body(service,c))
    finally:service.active.pop(c)


def test_grants_for_unselected_scope_do_not_include_baseline_resource(installed):
    service,c=prepare(installed,['other']);connection=service.connection(c);manifest,_=service.load(connection['adapter_id']).contents()
    assert 'opening' not in method_operations(manifest,'api',['other']) and service.connections()[0]['baseline'] is None
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.baseline(c)


def test_portable_backup_keeps_financial_data_but_never_execution_authority(installed,tmp_path):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));before=service.vault.all(CURRENT)[0]
    archive=export_backup(service.vault,'synthetic-baseline-backup-password');restored=Vault(tmp_path/'restored',test_key=b'R'*32)
    try:
        restore_backup(restored,archive,'synthetic-baseline-backup-password')
        record=restored.all(CURRENT)[0]
        assert record['data']==before['data'] and record['binding'] is None and not restored.all('secret')
        assert all(r['binding'] is None for r in restored.all(HISTORY))
        with pytest.raises(ConnectorError,match='BASELINE'):current(restored,context(service,c))
    finally:restored.db.close()


@pytest.mark.parametrize('bad',['capability','scope','method','missing_declaration','other_scope','parameters','duplicate_operation','age_boolean'])
def test_baseline_access_needs_explicit_versioned_scope_consent(installed,bad):
    raw=read_json(package_files(installed[2])['manifest.json']);method=raw['methods']['api']
    if bad=='capability':raw['required_host_capabilities'].remove('portfolio.baseline.v1')
    elif bad=='scope':method['baseline']['scope']='not_present'
    elif bad=='method':method['kind']='file'
    elif bad=='missing_declaration':method.pop('baseline')
    elif bad=='other_scope':raw['operations']['opening']['spec']['scope']='other'
    elif bad=='parameters':raw['operations']['opening']['parameters']={'account':{'label':'Account'}}
    elif bad=='duplicate_operation':method['operations'].append('second');raw['operations']['second']=copy.deepcopy(OPERATION)
    else:method['baseline']['max_age_days']=True
    with pytest.raises(ValidationError):Manifest.model_validate(raw)


def test_expired_baseline_stops_an_existing_plan_without_network_or_loss(installed,api):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));service.commit(service.preview(c)['preview_id'])
    service.schedule(c,Schedule(mode='interval',minutes=60),service.connection(c)['revision'])
    record=service.vault.get(CURRENT,c);record['data']['as_of']=(datetime.now(timezone.utc)-timedelta(days=367)).isoformat()
    service.vault.put(CURRENT,c,record);before=copy.deepcopy(service.vault.all('snapshot'));calls=len(api[1])
    service.scheduled_run(c)
    assert service.vault.all('snapshot')==before and len(api[1])==calls
    assert service.connection(c)['schedule']['mode']=='off' and service.connection(c)['pending_schedule']['mode']=='interval'
    assert not service.connection(c)['verified'] and service.vault.get('connector_job',c)['code']=='BASELINE'


def test_foreign_connection_or_publisher_cannot_read_baseline_data(installed):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));original=context(service,c)
    for change in ('connection','publisher','account'):
        modified=copy.deepcopy(original)
        if change=='publisher':modified['publisher']='f'*64
        elif change=='connection':modified['connection']['id']='other-connection'
        else:modified['connection']['account_id']='other-account'
        with pytest.raises(ConnectorError,match='BASELINE'):current(service.vault,modified)
        assert view(service.vault,modified)['data'] is None


def test_destructive_connection_cleanup_clears_resources_but_disconnect_retains_history(installed):
    from backend.connection_removal import delete_connection
    service,c=prepare(installed);service.save_baseline(c,body(service,c))
    assert service.local_data(IDENT)['history']>=2
    with service.vault.transaction():delete_connection(service.vault,{'key':c,'secret_key':'connector:'+c,'jobs':[c],'adapter_connection':None},set())
    assert not service.vault.all(CURRENT) and not service.vault.all(HISTORY)


def test_csv_is_only_a_reviewable_draft_and_preserves_decimal_precision(installed,api):
    service,c=prepare(installed)
    csv=b'symbol,name,category,currency,quantity,cost,price,risk,note\nBTC,"Synthetic, name",crypto,USD,0.12345678901234567890123456789012345,,100,high,ignored\n'
    draft=service.parse_baseline_csv(c,csv)
    assert draft['holdings'][0]['quantity']=='0.12345678901234567890123456789012345'
    assert draft['holdings'][0]['cost'] is None and draft['holdings'][0]['name']=='Synthetic, name'
    assert draft['ignored_valuation_columns'] and not service.vault.all(CURRENT) and not api[1]


@pytest.mark.parametrize('csv',[
    b'',b'symbol,quantity,quantity\nBTC,1,1\n',b'symbol,quantity,commission\nBTC,1,0\n',
    b'symbol,quantity\nBTC\n',b'symbol,quantity\nBTC,1,extra\n',b'symbol,quantity\nBTC,1\nBTC,2\n',
    b'symbol,quantity\nBTC,1e2\n',b'symbol,quantity\nBTC,-1\n',b'symbol,quantity\n"unclosed,1\n',
    b'symbol,quantity\n\xff,1\n',b'symbol,quantity,currency\nBTC,1,CNY\n',
])
def test_bad_csv_never_partially_confirms_a_baseline(csv):
    with pytest.raises(ConnectorError):parse_csv(csv,{**DECLARATION,'max_holdings':1000})


def test_baseline_http_endpoints_keep_confirmation_separate_from_csv_parsing(installed,api):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    service,c=prepare(installed)
    with TestClient(create_app(service.vault,run_scheduler=False,connectors_v3=True)) as client:
        token=client.get('/api/bootstrap').json()['token'];headers={'X-Folio-Token':token};url='/api/connectors/connections/'+c+'/baseline'
        invalid=body(service,c).model_dump(mode='json');invalid['complete']=False
        assert client.post(url,json=invalid,headers=headers).status_code==422
        draft=client.post(url+'/parse-csv',files={'file':('baseline.csv',b'symbol,quantity\nBTC,2\n','text/csv')},headers=headers)
        assert draft.status_code==200 and service.vault.all(CURRENT)==[]
        saved=client.post(url,json=body(service,c).model_dump(mode='json'),headers=headers)
        assert saved.status_code==200 and client.get(url).json()['valid'] and not service.vault.all('snapshot')


def test_unrelated_scope_changes_do_not_discard_the_confirmed_baseline(installed):
    service,c=prepare(installed);service.save_baseline(c,body(service,c));before=service.baseline(c)['data']
    account=service.connection(c)['account_id']
    configure(service,['holdings','other'],account,c)
    assert service.baseline(c)['valid'] and service.baseline(c)['data']==before
    configure(service,['other'],account,c)
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.baseline(c)
    configure(service,['holdings'],account,c)
    assert service.baseline(c)['valid'] and service.baseline(c)['data']==before


def test_missing_credentials_do_not_block_human_review_or_clear_of_local_data(installed):
    service,c=prepare(installed);saved=service.save_baseline(c,body(service,c));service.vault.delete('secret','connector:'+c)
    assert service.baseline(c)['data']['holdings'][0]['cost']=='70' and not service.baseline(c)['valid']
    service.clear_baseline(c,BaselineClear(connection_revision=service.connection(c)['revision'],expected_revision=saved['revision']))
    assert service.baseline(c)['data'] is None and len(service.vault.all(HISTORY))==1


@pytest.mark.parametrize('value',[1790000000000,1790000000.123,True,'1790000000'])
def test_baseline_timestamp_does_not_guess_numeric_timestamp_units(value):
    with pytest.raises(ValidationError):BaselineData(as_of=value,holdings=[],complete=True)


def test_history_cleanup_isolated_even_when_restored_connection_ids_contain_separators(installed):
    from backend.connector_v3.baselines import clear
    service,c=prepare(installed);service.save_baseline(c,body(service,c));record=service.vault.all(HISTORY)[0]
    other={**record,'connection_id':c+':child'};other_key=history_key(other['connection_id'],other['revision'])
    service.vault.put(HISTORY,other_key,other)
    with service.vault.transaction():clear(service.vault,c)
    assert service.vault.all(CURRENT)==[] and service.vault.get(HISTORY,other_key)==other


@pytest.mark.parametrize('complete_flag',[False,True])
def test_user_baseline_receipt_cannot_replace_remote_acquisition_proof(installed,complete_flag):
    from backend.connector_v3.evidence import verify
    from backend.connector_v3.runtime import RunOutput
    from backend.connector_v3.package import permission_digest
    from backend.models import now
    service,c=prepare(installed);service.save_baseline(c,body(service,c));package=service.load(IDENT)
    manifest,_=package.contents();raw=manifest.model_dump(mode='json');raw['methods']['api']['proof']=None
    manifest=Manifest.model_validate(raw);stamp=now()
    result={'identity':{'kind':'stable','value':'synthetic-account','evidence':['r1']},'batches':[
        {'scope':'holdings','kind':'quantity','as_of':stamp,'timestamp_kind':'retrieved','evidence':['r1'],
         'holdings':[{'market':'crypto','symbol':'BTC','name':'BTC','currency':'USD','category':'crypto','quantity':'2'}]}]}
    receipts={'r1':{'operation':'opening','data':{'baseline':service.baseline(c)['data']},'complete':complete_flag,'empty':False,'at':stamp}}
    output=RunOutput('synthetic',package.digest,permission_digest(manifest),result,receipts,False,'api',stamp)
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,output)


def test_independent_publisher_can_read_its_own_confirmed_resource_without_a_policy(installed,api):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from backend.connector_v3.service import ConnectionBody
    service,_,files,_=installed;files=package_files(files);raw=read_json(files['manifest.json']);raw['id']='dev.independent.opening'
    files['manifest.json']=canonical(raw);p=service.inspect(build_package(files,Ed25519PrivateKey.generate()))
    service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account(raw['id'],'Synthetic independent account')['id']
    c=service.configure(ConnectionBody(adapter_id=raw['id'],account_id=account,method='api',scopes=['holdings'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
    service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY'}})
    service.save_baseline(c,body(service,c));broker=HostBroker(service.vault,baseline_session=context(service,c))
    try:
        read=broker.execute(Operation.model_validate(OPERATION),{},deadline=time.monotonic()+3,cancel=threading.Event())
        assert read.data['baseline']['holdings'][0]['quantity']=='2'
    finally:broker.close()
    service.commit(service.preview(c)['preview_id'])
    assert service.baseline(c)['identity_bound'] and not service.vault.all('api_policy')
