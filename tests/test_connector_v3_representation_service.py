"""Actual signed Wasm and HTTP projection into confirmed receipt metadata."""
import copy
from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical
from backend.connector_v3 import isolate,runtime
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.host import HostBroker
from backend.connector_v3.http import acquire
from backend.connector_v3.package import inspect_package
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import test_package as replay_package
from backend.connector_v3.tooling import load_files
from backend.portfolio import dashboard
from backend.vault import Vault
from tests.test_connector_v3_browser_service import sequence_wasm
from tests.test_connector_v3_http import mock_http
from tests.test_connector_v3_representations import related,CAPABILITY,AT
from tests.test_connector_v3_service import EXAMPLE,statement


@pytest.mark.parametrize('scenario',['groups_change','credential_rotation','partial_source','altered_receipt','cancel'])
def test_signed_guest_receipt_metadata_is_host_derived_and_failure_preserves_history(tmp_path,monkeypatch,scenario):
    manifest,value,bodies=related()
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    receipts=list(value.receipts.values())
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}}
        for i,r in enumerate(receipts)]+[{'result':value.result}]
    fixture={'context':{'connection_id':'synthetic','account_id':'synthetic','method':'api','scopes':['fund','wallet']},
        'transcript':[{'request':{'capability':'http.request','spec':manifest.operations[r['operation']].spec,
            'arguments':r.get('arguments',{})},'response':{'data':{**r['data'],
                'attempt_hashes':[r['data']['response_hash']]},'complete':False,'empty':False}} for r in receipts],
        'expected':value.result}
    archive=build_package({'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        'tests/sources.json':canonical(fixture)},Ed25519PrivateKey.generate())
    if scenario=='groups_change':
        assert replay_package(inspect_package(archive))['tests/sources.json']['operations']==8
        with pytest.raises(ConnectorError,match='COMPATIBILITY'):
            inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    state={'changed':False,'key':'SYNTHETIC-KEY'};calls=[]
    def remote(request):
        name=request.url.path.rsplit('/',1)[-1];query=parse_qs(request.url.query.decode());calls.append(name)
        assert request.url.host=='93.184.216.34' and request.headers['Host']=='broker.example'
        assert request.headers['X-Key']==state['key']
        page=int(query['current'][0]) if 'current' in query else None
        body=copy.deepcopy(next(v for p,v in bodies[name] if p==page))
        if state['changed']:
            if scenario=='groups_change' and name=='fund':body['items'][0]['available']='0.20'
            elif scenario=='groups_change' and name=='locked':body[0]['principal']='0.30'
            elif scenario=='partial_source' and name=='fund':body['items'][0].pop('available')
            elif scenario=='altered_receipt' and name=='wallet':body[0]['quantity']='3'
        return httpx.Response(200,content=canonical(body))
    mock_http(monkeypatch,remote)
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**limits:acquire(**payload))
    vault=Vault(tmp_path,test_key=b'G'*32);vault.put('settings','binance_network',{'mode':'direct'})
    service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive);service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'合成凭证账户')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund','wallet'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        fields={'api_key':state['key']};service.credentials(connection,{'api':fields})
        epoch=vault.get('secret','connector:'+connection)['api']['generation']
        preview=service.preview(connection);assert not vault.all('snapshot') and len(calls)==8
        assert preview['snapshots'][0]['summary']['representations']['groups']['flexible']['crypto:BTC']=='0.3'
        authority=preview['snapshots'][0]['summary']['representations']['authority']
        service.commit(preview['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        row=next(h for h in dashboard(vault)['holdings'] if h['symbol']=='R-BTC')
        assert row['excluded'] and row['receipt_match']['flexible_quantity']=='0.3' and row['quantity']=='2'
        service.credentials(connection,{'api':fields})
        assert vault.get('secret','connector:'+connection)['api']['generation']==epoch
        service.commit(service.preview(connection)['preview_id']);assert vault.all('snapshot')==before
        state['changed']=True
        if scenario in ('partial_source','altered_receipt'):
            with pytest.raises(ConnectorError):service.preview(connection)
            assert vault.all('snapshot')==before
        elif scenario=='cancel':
            stage=service.preview(connection);service.cancel(connection)
            with pytest.raises(ConnectorError):service.commit(stage['preview_id'])
            assert vault.all('snapshot')==before
        else:
            if scenario=='credential_rotation':
                state['key']='SYNTHETIC-ROTATED';service.credentials(connection,{'api':{'api_key':state['key']}})
                assert vault.get('secret','connector:'+connection)['api']['generation']!=epoch
            stage=service.preview(connection)
            after=stage['snapshots'][0]['summary']['representations']['authority']
            assert (after!=authority)==(scenario=='credential_rotation')
            # A caller cannot alter host-owned preview data to forge a match.
            stage['snapshots'][0]['summary']['representations']['groups']={}
            service.commit(stage['preview_id'])
            assert len(vault.all('snapshot'))==(3 if scenario=='groups_change' else 4)
            row=next(h for h in dashboard(vault)['holdings'] if h['symbol']=='R-BTC')
            assert row['receipt_match']['flexible_quantity']==('0.4' if scenario=='groups_change' else '0.3')
            assert all(s in vault.all('snapshot') for s in before)
        public=canonical([service.catalog(),service.connections(),vault.all('snapshot')])
        assert epoch.encode() not in public and b'SYNTHETIC-KEY' not in public and b'SYNTHETIC-ROTATED' not in public
        assert not vault.all('api_policy')
    finally:service.close();vault.db.close()


def test_unrelated_file_method_in_a_mixed_package_does_not_create_api_credentials(tmp_path):
    manifest,_,_=related();raw=manifest.model_dump(mode='json')
    files=load_files(EXAMPLE)
    import json
    example=json.loads(files['manifest.json'])
    raw['scopes'].update(example['scopes']);raw['methods']['file']=example['methods']['file']
    raw['operations']['statement']=example['operations']['statement']
    raw['tests']=['tests/statement.json']
    raw['required_host_capabilities']=sorted(set(raw['required_host_capabilities'])|set(example['required_host_capabilities']))
    files['manifest.json']=canonical(raw)
    archive=build_package(files,Ed25519PrivateKey.generate())
    vault=Vault(tmp_path,test_key=b'J'*32);service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive);service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'Synthetic file account')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='file',scopes=['holdings'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        preview=service.preview(connection,data=canonical(statement()))
        assert not vault.all('secret') and not vault.all('snapshot')
        assert 'representations' not in preview['snapshots'][0]['summary']
        service.commit(preview['preview_id']);assert len(vault.all('snapshot'))==1
    finally:service.close();vault.db.close()
