"""Generic lifecycle and independent source verification against a synthetic vault."""
import copy
import threading
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import load_files
from backend.connector_v3.files import FileBroker,extract
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.evidence import verify
from backend.portfolio import dashboard
from backend.vault import Vault

EXAMPLE=Path(__file__).parents[1]/'backend/connector_v3/examples/statement'


def statement():
    value=read_json((EXAMPLE/'tests/statement.json').read_bytes())
    return read_json(value['transcript'][0]['response']['data']['text'])


def test_progress_reads_only_current_job_and_does_not_load_packages_or_credentials(setup,monkeypatch):
    service,key,_,_=setup
    service.vault.put('connector_job',key,{'message':'读取并核对所选范围','error_code':'OLD','private_details':'SYNTHETIC_NOT_PUBLIC'})
    service.vault.put('secret','connector:'+key,{'pdf_password':'SYNTHETIC_NOT_PUBLIC'})
    def unexpected(*args,**kwargs):
        raise AssertionError('Progress polling must not load package or credential state')
    monkeypatch.setattr(service,'load',unexpected)
    assert service.progress_status(key)=={'running':False,'message':'读取并核对所选范围'}
    service.active[key]={}
    assert service.progress_status(key)=={'running':True,'message':'读取并核对所选范围'}
    service.active.clear()
    with pytest.raises(ConnectorError,match='NOT_FOUND'):
        service.progress_status('missing-synthetic-connection')


def test_progress_endpoint_uses_local_session_and_returns_no_connection_or_secret_payload(setup):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    service,key,_,_=setup
    service.vault.put('connector_job',key,{'message':'合成读取进度','private_details':'NOT_PUBLIC'})
    with TestClient(create_app(service.vault,run_scheduler=False)) as client:
        path='/api/connectors/connections/'+key+'/progress'
        assert client.get(path).status_code==401
        client.get('/api/bootstrap')
        result=client.get(path)
        assert result.status_code==200
        assert result.json()=={'running':False,'message':'合成读取进度'}
        assert client.get(path,headers={'Origin':'https://other.example'}).status_code==403


@pytest.fixture
def setup(tmp_path):
    vault=Vault(tmp_path,test_key=b'v'*32)
    service=ConnectorService(vault,enabled=True)
    key=Ed25519PrivateKey.generate()
    files=load_files(EXAMPLE)
    preview=service.inspect(build_package(files,key))
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    account=service.create_account('dev.example.statement','合成测试账户')['id']
    body=ConnectionBody(adapter_id='dev.example.statement',account_id=account,method='file',scopes=['holdings'],
        accepted_digest=preview['digest'],accepted_permissions=preview['permission_hash'])
    connection=service.configure(body)['id']
    yield service,connection,key,files
    service.close();vault.db.close()


def test_no_platform_special_case_install_configure_preview_commit_and_display(setup):
    service,connection,_,_=setup
    value=service.preview(connection,data=canonical(statement()))
    assert service.vault.all('snapshot')==[]
    assert value['snapshots'][0]['holdings'][0]['quantity'] is None
    service.commit(value['preview_id'])
    assert len(service.vault.all('snapshot'))==1
    result=dashboard(service.vault,'CNY')
    assert str(result['gross'])=='123.45'
    assert service.connection(connection)['verified']
    assert service.connections()[0]['state']['last_success']
    assert service.local_data('dev.example.statement')['imports']==1
    entry=service.vault.all('import_run')[0]
    assert entry['account_id']==service.connection(connection)['account_id']
    assert entry['method']=='file' and entry['scopes']==['holdings']
    assert '合成测试账户' in entry['display_name']
    account=service.vault.get('account',entry['account_id']);account['name']='后来修改的名称'
    service.vault.put('account',entry['account_id'],account)
    from backend.sync_history import recent_events
    assert '合成测试账户' in recent_events(service.vault)[0]['name']


def connection_body(service,key,**changes):
    c=service.connection(key);p=service.vault.get('connector_package',c['adapter_id'])
    return ConnectionBody(**{'adapter_id':c['adapter_id'],'account_id':c['account_id'],'method':c['method'],
        'scopes':c['scopes'],'accepted_digest':p['active'],'accepted_permissions':p['permissions'],**changes})


def test_create_deduplicates_but_keeps_different_method_and_account(setup):
    service,key,_,_=setup;before=copy.deepcopy(service.connection(key))
    with pytest.raises(ConnectorError,match='DUPLICATE_CONNECTION'):service.configure(connection_body(service,key))
    assert service.connection(key)==before
    other=service.create_account(before['adapter_id'],'另一个合成账户')['id']
    service.configure(connection_body(service,key,account_id=other))
    service.configure(connection_body(service,key,method='mail'))
    assert len(service.connections())==3


def test_existing_duplicates_can_be_reauthorized_without_creating_more(setup):
    service,key,_,_=setup;c=copy.deepcopy(service.connection(key));c['id']='synthetic-duplicate'
    service.vault.put('connector_connection',c['id'],c)
    service.configure(connection_body(service,key,expected_revision=c['revision']),key)
    assert len(service.connections())==2


def test_disconnect_retains_portfolio_and_rejects_stale_or_running_requests(setup):
    service,key,_,_=setup
    service.commit(service.preview(key,data=canonical(statement()))['preview_id'])
    token=service.preview(key,data=canonical(statement()))['preview_id']
    records={k:copy.deepcopy(service.vault.all(k)) for k in ('snapshot','current','account','import_run')}
    service.vault.put('secret','connector:'+key,{'pdf_password':'SYNTHETIC'})
    service.vault.put('secret','mail',{'auth_code':'SHARED-SYNTHETIC'})
    c=service.connection(key)
    with pytest.raises(ConnectorError,match='CONFLICT'):service.disconnect(key,'stale')
    service.active[key]={}
    with pytest.raises(ConnectorError,match='BUSY'):service.disconnect(key,c['revision'])
    service.active.clear();service.disconnect(key,c['revision'])
    assert service.connections()==[] and not service.vault.get('secret','connector:'+key)
    assert service.vault.get('secret','mail')['auth_code']=='SHARED-SYNTHETIC'
    assert all(service.vault.all(k)==v for k,v in records.items())
    with pytest.raises(ConnectorError,match='EXPIRED'):service.commit(token)


def test_duplicate_document_and_historical_document_do_not_replace_latest(setup):
    service,connection,_,_=setup
    first=service.preview(connection,data=canonical(statement()));service.commit(first['preview_id'])
    again=service.preview(connection,data=canonical(statement()))
    assert service.commit(again['preview_id'])['saved'][0]['duplicate']
    old=statement();old['as_of']='2025-01-01T00:00:00Z';old['holdings'][0]['value']='100';old['totals']['CNY']='100'
    service.commit(service.preview(connection,data=canonical(old))['preview_id'])
    assert len(service.vault.all('snapshot'))==2
    assert service.vault.all('current')[0]['holdings'][0]['value']=='123.45'


def test_account_change_cannot_replace_existing_holdings(setup):
    service,connection,_,_=setup
    service.commit(service.preview(connection,data=canonical(statement()))['preview_id'])
    changed=statement();changed['account']='SYNTHETIC002'
    with pytest.raises(ConnectorError,match='CONNECTOR_IDENTITY'):
        service.preview(connection,data=canonical(changed))
    assert len(service.vault.all('snapshot'))==1


@pytest.mark.parametrize('change',['account','connection','package','current'])
def test_stale_preview_cannot_overwrite_concurrent_changes(setup,change):
    service,connection,key,files=setup
    token=service.preview(connection,data=canonical(statement()))['preview_id']
    c=service.connection(connection)
    if change=='account':
        record=service.vault.get('account',c['account_id']);record['name']='renamed';service.vault.put('account',record['id'],record)
    elif change=='connection':
        c['revision']='changed';service.vault.put('connector_connection',c['id'],c)
    elif change=='package':
        m=read_json(files['manifest.json']);m['version']='0.2.0';files['manifest.json']=canonical(m)
        preview=service.inspect(build_package(files,key));service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    else:
        another=service.preview(connection,data=canonical(statement()));service.commit(another['preview_id'])
    with pytest.raises(ConnectorError,match='CONNECTOR_CONFLICT'):
        service.commit(token)


def test_uninstall_keeps_history_and_reinstall_requires_new_authorization(setup):
    service,connection,key,files=setup
    service.commit(service.preview(connection,data=canonical(statement()))['preview_id'])
    record=service.catalog()['installed'][0]
    service.action(record['id'],'uninstall',record['revision'])
    assert not service.catalog()['installed'] and service.catalog()['retained']
    assert len(service.vault.all('snapshot'))==1 and not service.vault.all('connector_blob')
    preview=service.inspect(build_package(files,key));service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):
        service.preview(connection,data=canonical(statement()))


def test_new_publisher_needs_confirmation_and_clears_connection_secret(setup):
    service,connection,_,files=setup
    service.vault.put('secret','connector:'+connection,{'pdf_password':'SYNTHETIC'})
    manifest=read_json(files['manifest.json']);manifest['version']='0.2.0';files['manifest.json']=canonical(manifest)
    preview=service.inspect(build_package(files,Ed25519PrivateKey.generate()))
    assert preview['trust_changed']
    with pytest.raises(ConnectorError,match='CONNECTOR_AUTHORIZATION'):
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],True)
    assert not service.vault.get('secret','connector:'+connection)


def test_reconfigure_requires_current_revision(setup):
    service,key,_,_=setup
    c=service.connection(key);p=service.vault.get('connector_package',c['adapter_id'])
    body=ConnectionBody(adapter_id=c['adapter_id'],account_id=c['account_id'],method='file',scopes=c['scopes'],
        accepted_digest=p['active'],accepted_permissions=p['permissions'])
    with pytest.raises(ConnectorError,match='CONNECTOR_CONFLICT'):service.configure(body,key)
    body.expected_revision=c['revision'];service.configure(body,key)
    with pytest.raises(ConnectorError,match='CONNECTOR_CONFLICT'):service.configure(body,key)


def test_public_authorization_state_tracks_updates_without_exposing_the_grant(setup):
    service,ident,key,files=setup
    public=service.connections()[0]
    assert public['authorized'] and not public['verified'] and 'grant' not in public
    manifest=read_json(files['manifest.json']);manifest['version']='0.2.0';files['manifest.json']=canonical(manifest)
    preview=service.inspect(build_package(files,key))
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    assert not service.connections()[0]['authorized']
    c=service.connection(ident)
    c['migration_source']='synthetic-legacy-task'
    service.vault.put('connector_connection',ident,c)
    service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=c['account_id'],method=c['method'],
        scopes=c['scopes'],accepted_digest=preview['digest'],accepted_permissions=preview['permission_hash'],
        expected_revision=c['revision']),ident)
    assert service.connections()[0]['authorized'] and 'grant' not in service.connections()[0]
    assert service.connections()[0]['migration_source']=='synthetic-legacy-task'


def test_pending_schedule_survives_update_disable_and_credential_review(setup):
    service,ident,key,files=setup
    c=service.connection(ident)
    original={**c['schedule'],'mode':'daily','times':['09:15','18:20']}
    c['pending_schedule']=original
    service.vault.put('connector_connection',ident,c)
    manifest=read_json(files['manifest.json']);manifest['version']='0.2.0';files['manifest.json']=canonical(manifest)
    preview=service.inspect(build_package(files,key));service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    service.credentials(ident,{'pdf_password':'SYNTHETIC'})
    package=service.catalog()['installed'][0];service.action(package['id'],'disable',package['revision'])
    c=service.connection(ident)
    assert c['pending_schedule']==original and c['schedule']['mode']=='off'


def test_commit_failure_rolls_back_every_scope_and_can_retry(setup,monkeypatch):
    service,key,_,_=setup
    account=service.vault.get('account',service.connection(key)['account_id'])
    account['partitions'].append('second');service.vault.put('account',account['id'],account)
    value=service.preview(key,data=canonical(statement()))
    parsed=service.previews[value['preview_id']]['value']
    # Inject a second already-validated host candidate to exercise the transaction
    # independently of the single-scope teaching guest.
    second=parsed['snapshots'][0].model_copy(deep=True);second.partition_id='second'
    parsed['snapshots'].append(second);parsed['expected_current']['second']=None
    original=service.vault.put
    def fail_second(kind,ident,value):
        if kind=='snapshot' and value['partition_id']=='second':raise RuntimeError('synthetic commit interruption')
        return original(kind,ident,value)
    with monkeypatch.context() as patch:
        patch.setattr(service.vault,'put',fail_second)
        with pytest.raises(RuntimeError):service.commit(value['preview_id'])
    assert service.vault.all('snapshot')==[] and service.vault.all('current')==[]
    assert not service.connection(key)['verified']
    assert value['preview_id'] in service.previews
    service.commit(value['preview_id'])
    assert len(service.vault.all('snapshot'))==2


def test_file_broker_reads_only_supplied_bytes_and_never_accepts_paths(setup):
    service,connection,_,_=setup
    package=service.load('dev.example.statement');manifest,_=package.contents()
    op=manifest.operations['statement']
    broker=FileBroker(canonical(statement()))
    with pytest.raises(ValueError):
        broker.execute(op,{'path':'C:/Windows/win.ini'},deadline=time.monotonic()+10,cancel=threading.Event())
    broker.close()
    assert broker.data is None and broker.password==''


def test_fabricated_normalized_values_fail_independent_verification(setup):
    service,connection,_,_=setup
    package=service.load('dev.example.statement');manifest,_=package.contents()
    broker=FileBroker(canonical(statement()))
    observation=broker.execute(manifest.operations['statement'],{},deadline=time.monotonic()+10,cancel=threading.Event())
    from backend.connector_v3.evidence import statement as prove
    identity,batch=prove(manifest.operations['statement'].spec['proof'],observation.data,'r1')
    result={'identity':identity.model_dump(),'batches':[batch.model_dump(mode='json')]}
    receipts={'r1':{'operation':'statement','data':observation.data,'complete':True,'empty':False}}
    output=RunOutput('run',package.digest,'permissions',result,receipts,False)
    assert verify(manifest,output).batches[0].totals=={'CNY':'123.45'}
    result['batches'][0]['holdings'][0]['value']='999';result['batches'][0]['totals']['CNY']='999'
    with pytest.raises(ConnectorError,match='CONNECTOR_EVIDENCE'):verify(manifest,output)
    broker.close()


def test_incomplete_and_failed_files_preserve_previous_data_and_do_not_log_contents(setup):
    service,connection,_,_=setup
    service.commit(service.preview(connection,data=canonical(statement()))['preview_id'])
    raw=statement();raw['complete']=False;raw['account']='SYNTHETIC-PRIVATE-CONTENT'
    with pytest.raises(ConnectorError):service.preview(connection,data=canonical(raw))
    assert len(service.vault.all('snapshot'))==1
    assert 'SYNTHETIC-PRIVATE-CONTENT' not in canonical(service.vault.all('import_run')).decode()
    assert 'text' not in canonical(service.vault.all('connector_job')).decode()


def test_retry_clears_previous_error_without_changing_failed_history_or_last_success(setup):
    service,connection,_,_=setup
    service.commit(service.preview(connection,data=canonical(statement()))['preview_id'])
    last_success=service.connections()[0]['state']['last_success']
    before=copy.deepcopy(service.vault.all('current'))
    incomplete=statement();incomplete['complete']=False
    with pytest.raises(ConnectorError,match='CONNECTOR_INCOMPLETE'):
        service.preview(connection,data=canonical(incomplete))
    failed=next(r for r in service.vault.all('import_run') if r['status']=='error')
    assert failed['code']=='INCOMPLETE'
    assert service.vault.all('current')==before

    observed=[]
    class ObservingFileBroker(FileBroker):
        def execute(self,*args,**kwargs):
            observed.append(copy.deepcopy(service.connections()[0]['state']))
            return super().execute(*args,**kwargs)

    preview=service.preview(connection,broker=ObservingFileBroker(canonical(statement())))
    assert observed and all(s['status']=='running' for s in observed)
    assert all(not s.get('code') and 'finished_at' not in s for s in observed)
    assert all(s['last_success']==last_success for s in observed)
    state=service.connections()[0]['state']
    assert state['status']=='preview' and not state.get('code')
    assert state['last_success']==last_success and state['finished_at']
    assert service.vault.all('current')==before
    service.commit(preview['preview_id'])
    assert service.connections()[0]['state']['status']=='success'
    assert not service.connections()[0]['state'].get('code')
    assert service.vault.get('import_run',failed['id'])==failed
    assert all(not r.get('code') for r in service.vault.all('import_run') if r['status']=='success')
    assert len(service.vault.all('snapshot'))==1


def test_commit_clears_stale_error_from_existing_pending_preview(setup):
    service,connection,_,_=setup
    preview=service.preview(connection,data=canonical(statement()))
    job=service.vault.get('connector_job',connection)
    job['code']='INCOMPLETE'
    service.vault.put('connector_job',connection,job)
    service.commit(preview['preview_id'])
    assert service.connections()[0]['state']['status']=='success'
    assert not service.connections()[0]['state'].get('code')
    assert service.vault.all('import_run')[0]['code'] is None


def test_explicit_empty_document_is_verified_before_replacing_nonempty(setup):
    service,connection,_,_=setup
    service.commit(service.preview(connection,data=canonical(statement()))['preview_id'])
    empty=statement();empty['holdings']=[];empty['totals']={'CNY':'0'};empty['as_of']='2026-01-02T00:00:00Z'
    preview=service.preview(connection,data=canonical(empty))
    assert service.vault.all('current')[0]['holdings']
    service.commit(preview['preview_id'])
    assert service.vault.all('current')[0]['holdings']==[]


def test_same_version_different_content_and_unknown_capabilities_are_rejected(setup):
    service,_,key,files=setup
    manifest=read_json(files['manifest.json']);manifest['description']='Changed';files['manifest.json']=canonical(manifest)
    with pytest.raises(ConnectorError,match='CONNECTOR_PACKAGE'):service.inspect(build_package(files,key))
    manifest['version']='0.2.0';manifest['required_host_capabilities'].append('unsupported.future');files['manifest.json']=canonical(manifest)
    with pytest.raises(ConnectorError,match='CONNECTOR_COMPATIBILITY'):service.inspect(build_package(files,key))


def test_csv_extraction_keeps_decimal_text_and_rejects_truncation():
    assert extract(b'name,amount\nsynthetic,1.2300\n','csv')['rows']==[{'name':'synthetic','amount':'1.2300'}]
    with pytest.raises(ConnectorError):extract(b'name,amount\nsynthetic\n','csv')
