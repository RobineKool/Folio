"""Pure signed guest + actual HTTP cropping + independent composed proof.

Only synthetic accounts, keys, responses and quantities; no live exchange API.
"""
import copy
from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical,digest
from backend.connector_v3 import isolate,runtime
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.host import HostBroker
from backend.connector_v3.http import acquire
from backend.connector_v3.package import inspect_package
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import test_package as replay_package
from backend.vault import Vault
from tests.test_connector_v3_browser_service import sequence_wasm
from tests.test_connector_v3_http import mock_http
from tests.test_connector_v3_http_quantity_sources import CAPABILITY,COMBINED,composed
from tests.test_connector_v3_http_numbered_pages import AT


@pytest.mark.parametrize('root,bad',[(True,'missing_component'),(True,'wrong_total'),
    (False,'unknown_product'),(False,'missing_page'),(False,'ineligible_product')])
def test_static_signed_guest_cannot_commit_a_partial_or_ineligible_composed_source(tmp_path,monkeypatch,root,bad):
    manifest,value,bodies=composed(root=root,catalog=True)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    receipts=list(value.receipts.values())
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}}
        for i,r in enumerate(receipts)]
    steps.append({'result':value.result})
    fixture={'context':{'connection_id':'synthetic','account_id':'synthetic','method':'api','scopes':['fund']},
        'transcript':[{'request':{'capability':'http.request','spec':manifest.operations[r['operation']].spec,
            'arguments':r.get('arguments',{})},'response':{'data':{**r['data'],
                'attempt_hashes':[r['data']['response_hash']]},'complete':False,'empty':False}} for r in receipts],
        'expected':value.result}
    files={'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        'tests/sources.json':canonical(fixture)}
    archive=build_package(files,Ed25519PrivateKey.generate())
    if bad=='missing_component':
        assert replay_package(inspect_package(archive))['tests/sources.json']['operations']==8
        with pytest.raises(ConnectorError,match='COMPATIBILITY'):
            inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    calls=[];state={'bad':False}
    def remote(request):
        query=parse_qs(request.url.query.decode());name=request.url.path.rsplit('/',1)[-1]
        calls.append((name,query))
        assert request.url.host=='93.184.216.34' and request.headers['Host']=='broker.example'
        assert request.headers['X-Key']=='SYNTHETIC-KEY'
        page=int(query['current'][0]) if 'current' in query else None
        body=copy.deepcopy(next(v for p,v in bodies[name] if p==page))
        if state['bad']:
            rows=body if isinstance(body,list) else body.get('items',[])
            if name=='locked':
                if bad=='missing_component':rows[0].pop('pending')
                elif bad=='wrong_total':rows[0]['principal']='9'
                elif bad=='unknown_product':rows[0]['product']='UNKNOWN'
                elif bad=='missing_page' and page==2:return httpx.Response(503,content=b'SYNTHETIC SERVICE UNAVAILABLE')
            elif name=='catalog' and bad=='ineligible_product':rows[0]['enabled']=False
        return httpx.Response(200,content=canonical(body))
    mock_http(monkeypatch,remote)
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**limits:acquire(**payload))
    vault=Vault(tmp_path,test_key=b'Q'*32);vault.put('settings','binance_network',{'mode':'direct'})
    service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive);service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'合成多来源验收')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY'}})
        preview=service.preview(connection);assert vault.all('snapshot')==[]
        assert {h['symbol']:h['quantity'] for h in preview['snapshots'][0]['holdings']}==COMBINED
        assert len(calls)==(8 if root else 10)
        service.commit(preview['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        # Confirming the same complete sources twice does not stack balances.
        if bad=='missing_component':
            service.commit(service.preview(connection)['preview_id'])
            assert len(vault.all('snapshot'))==1 and vault.all('snapshot')[0]['holdings']==before[0]['holdings']
            before=copy.deepcopy(vault.all('snapshot'))
        state['bad']=True
        with pytest.raises(ConnectorError):service.preview(connection)
        assert vault.all('snapshot')==before and not vault.all('api_policy')
        assert b'SYNTHETIC-KEY' not in canonical([service.catalog(),service.connections(),before])
    finally:service.close();vault.db.close()
