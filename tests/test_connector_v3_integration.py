"""Generic HTTP lifecycle, cleanup and portable restore using isolated vaults."""
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app
from backend.adapters.package import canonical
from backend.backup import export_backup,restore_backup
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectorService
from backend.vault import Vault
from tests.test_connector_v3_service import setup,statement


def test_http_preview_commit_uninstall_and_cleanup(setup):
    service,connection,_,_=setup
    app=create_app(service.vault,run_scheduler=False,connectors_v3=True)
    with TestClient(app) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        catalog=client.get('/api/adapters').json();assert catalog['installed'][0]['manifest']['protocol_version']==3
        p=client.post('/api/connectors/connections/'+connection+'/preview-file',files={'file':('synthetic.json',canonical(statement()),'application/json')})
        assert p.status_code==200,p.text
        r=client.post('/api/connectors/commit',json={'preview_id':p.json()['preview_id']});assert r.status_code==200,r.text
        assert client.get('/api/connections/adapters').json()[0]['verified']
        assert client.get('/api/accounts').json()[0]['last_synced_at']
        p=client.post('/api/imports/removal-preview',json={'adapter_id':'dev.example.statement'});assert p.status_code==200,p.text
        assert p.json()['local_data']['connections']==1
        c=client.get('/api/adapters').json()['installed'][0]
        r=client.post('/api/adapters/'+c['id']+'/action',json={'action':'uninstall','revision':c['revision']});assert r.status_code==200,r.text
        assert not client.get('/api/adapters').json()['installed']
        assert service.vault.all('snapshot')
        p=client.post('/api/imports/removal-preview',json={'adapter_id':c['id']}).json()
        r=client.post('/api/imports/remove',json={'adapter_id':c['id'],'revision':p['revision']});assert r.status_code==200,r.text
        assert not service.vault.all('snapshot') and not service.vault.all('connector_connection')
        assert not service.vault.all('account') and not service.vault.all('connector_job')


def test_backup_restores_history_without_grants_binaries_secrets_or_auto_run(setup,tmp_path):
    service,connection,_,_=setup
    service.commit(service.preview(connection,data=canonical(statement()))['preview_id'])
    service.vault.put('secret','connector:'+connection,{'pdf_password':'synthetic-secret'})
    blob=export_backup(service.vault,'synthetic-backup-password')
    restored=Vault(tmp_path/'restore',test_key=b'R'*32)
    try:
        restore_backup(restored,blob,'synthetic-backup-password')
        assert len(restored.all('snapshot'))==1
        assert not restored.all('secret') and not restored.all('connector_blob')
        c=restored.get('connector_connection',connection)
        assert not c['verified'] and not c['grant'] and c['schedule']['mode']=='off'
        assert not restored.all('connector_package')[0]['installed']
        other=ConnectorService(restored,enabled=True)
        with pytest.raises(ConnectorError):other.preview(connection,data=canonical(statement()))
    finally:restored.db.close()


def test_cancel_discards_pending_preview(setup):
    service,connection,_,_=setup
    p=service.preview(connection,data=canonical(statement()))
    service.cancel(connection)
    with pytest.raises(ConnectorError,match='CONNECTOR_EXPIRED'):service.commit(p['preview_id'])
    assert not service.vault.all('snapshot')


@pytest.mark.parametrize('protocol',[2,3])
def test_disconnect_endpoint_preserves_imported_history(setup,protocol):
    service,key,_,_=setup
    service.commit(service.preview(key,data=canonical(statement()))['preview_id'])
    kind='connector_connection' if protocol==3 else 'adapter_connection'
    if protocol==2:
        service.vault.put(kind,key,{**service.connection(key),'revision':'legacy-revision'})
        service.vault.delete('connector_connection',key)
    record=service.vault.get(kind,key);snapshots=service.vault.all('snapshot')
    app=create_app(service.vault,run_scheduler=False,connectors_v3=True)
    with TestClient(app) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        path=('/api/connectors/connections/' if protocol==3 else '/api/connections/adapters/')+key+'/disconnect'
        assert client.post(path,json={'revision':'stale'}).status_code!=200
        assert service.vault.get(kind,key)
        result=client.post(path,json={'revision':record['revision']})
        assert result.status_code==200,result.text
        assert not service.vault.get(kind,key)
        assert service.vault.all('snapshot')==snapshots
