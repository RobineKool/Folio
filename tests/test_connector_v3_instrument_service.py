"""Real signed guests into independent mixed-instrument evidence and storage."""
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
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import test_package as replay_package
from backend.vault import Vault
from tests.test_connector_v3_browser_service import sequence_wasm
from tests.test_connector_v3_http import mock_http
from tests.test_connector_v3_instruments import CAPABILITY,AT,mixed,GOLDEN


@pytest.mark.parametrize('fault',['policy_update','source_identity','quantity','partial','duplicate'])
def test_signed_guest_normalization_and_metadata_are_independently_proven(tmp_path,monkeypatch,fault):
    manifest,value,bodies=mixed();key=Ed25519PrivateKey.generate()
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    receipts=list(value.receipts.values())
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}}
        for i,r in enumerate(receipts)]+[{'result':value.result}]
    fixture={'context':{'connection_id':'synthetic','account_id':'synthetic','method':'api','scopes':['fund']},
        'transcript':[{'request':{'capability':'http.request','spec':manifest.operations[r['operation']].spec,
            'arguments':r.get('arguments',{})},'response':{'data':{**r['data'],'attempt_hashes':[r['data']['response_hash']]},
                'complete':False,'empty':False}} for r in receipts],'expected':value.result}
    files={'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        'tests/instruments.json':canonical(fixture)}
    archive=build_package(files,key)
    if fault=='policy_update':
        assert replay_package(inspect_package(archive))['tests/instruments.json']['operations']==10
        with pytest.raises(ConnectorError,match='COMPATIBILITY'):
            inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    state={'bad':False}
    def remote(request):
        assert request.url.host=='93.184.216.34' and request.headers['Host']=='broker.example'
        assert request.headers['X-Key']=='SYNTHETIC-KEY'
        name=request.url.path.rsplit('/',1)[-1];query=parse_qs(request.url.query.decode())
        page=int(query['current'][0]) if 'current' in query else None
        body=copy.deepcopy(next(v for p,v in bodies[name] if p==page))
        if state['bad'] and name=='fund':
            for row in body['items']:
                if row['coin']=='SHR:AAPL':
                    if fault=='source_identity':row['coin']='SHR:MSFT'
                    elif fault=='quantity':row['available']='2'
                elif row['coin']=='AAPL' and fault=='duplicate':row['coin']='BTC'
            if fault=='partial' and page==4:body['items']=[]
        return httpx.Response(200,content=canonical(body))
    mock_http(monkeypatch,remote)
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**limits:acquire(**payload))
    vault=Vault(tmp_path,test_key=b'I'*32);vault.put('settings','binance_network',{'mode':'direct'})
    service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive);service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'Synthetic mixed account')['id']
        def configure(p,c=None):
            return service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund'],
                accepted_digest=p['digest'],accepted_permissions=p['permission_hash'],
                expected_revision=service.connection(c)['revision'] if c else None),c)['id']
        connection=configure(package);service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY'}})
        preview=service.preview(connection);assert not vault.all('snapshot')
        raw=preview['snapshots'][0]
        assert [(h['market'],h['symbol'],h['category'],h['currency'],h['quantity']) for h in raw['holdings']]==GOLDEN
        assert raw['summary']['instrument_mapping']['sources']['us_stock:AAPL']['symbol']=='SHR:AAPL'
        # Caller edits to the public preview cannot mutate the committed proof.
        raw['summary']['instrument_mapping']['sources']['us_stock:AAPL']['quantity']='999'
        service.commit(preview['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        assert before[0]['summary']['instrument_mapping']['sources']['us_stock:AAPL']['quantity']=='1.25'
        service.commit(service.preview(connection)['preview_id']);assert vault.all('snapshot')==before
        if fault=='policy_update':
            updated=manifest.model_dump(mode='json');updated['version']='2.1.0'
            updated['methods']['api']['proof']['scopes']['fund']['instrument_prefixes'][0]['max_length']=14
            Manifest.model_validate(updated);files['manifest.json']=canonical(updated)
            newer=service.inspect(build_package(files,key));service.install(newer['preview_id'],newer['digest'],newer['permission_hash'])
            configure(newer,connection)
            stage=service.preview(connection);new=stage['snapshots'][0]
            assert new['holdings']==before[0]['holdings'] and new['source_hash']!=before[0]['source_hash']
            assert new['summary']['instrument_mapping']['policy']!=before[0]['summary']['instrument_mapping']['policy']
            service.commit(stage['preview_id']);assert len(vault.all('snapshot'))==2
            assert before[0] in vault.all('snapshot')
        else:
            state['bad']=True
            with pytest.raises(ConnectorError):service.preview(connection)
            assert vault.all('snapshot')==before
        assert b'SYNTHETIC-KEY' not in canonical([service.catalog(),service.connections(),vault.all('snapshot')])
        assert not vault.all('api_policy')
    finally:service.close();vault.db.close()
