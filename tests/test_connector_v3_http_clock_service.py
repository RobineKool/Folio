"""Signed pure Wasm, generic clock/signing/HTTP proof and atomic portfolio commit.

All times, network responses, accounts, API credentials and signing keys are
synthetic. This is not live exchange or frozen-host third-party acceptance.
"""
import copy
from datetime import datetime

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical,digest
from backend.connector_v3 import isolate,runtime
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import acquire
from backend.connector_v3.host import HostBroker
from backend.connector_v3.package import inspect_package
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import test_package as replay_package
from backend.vault import Vault
from tests.test_connector_v3_browser_service import sequence_wasm
from tests.test_connector_v3_http import SECRETS,mock_http
from tests.test_connector_v3_http_external_clock import CAPABILITY,SOURCE,STAMP,declaration,signed_query
from tests.test_connector_v3_http_numbered_pages import AT,sample


@pytest.mark.parametrize('outcome',['recover','repeated_error','wrong_error','account_switch','invalid_clock'])
def test_signed_wasm_clock_flow_commits_only_the_independently_verified_inventory(tmp_path,monkeypatch,outcome):
    original,value=sample();raw=original.model_dump(mode='json')
    raw['required_host_capabilities'].remove('auth.header.v1')
    raw['required_host_capabilities']+=['auth.hmac_sha256.v1',CAPABILITY]
    raw['credentials']['api_secret']={'label':'合成 API Secret'}
    for operation in raw['operations'].values():operation['spec']['auth']=declaration().auth.model_dump(mode='json')
    manifest=Manifest.model_validate(raw)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    receipts=list(value.receipts.values())
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}}
        for i,r in enumerate(receipts)]
    steps.append({'result':value.result})
    transcript=[]
    for index,r in enumerate(receipts):
        response=r['data']['response'];response_hash=digest(canonical(response))
        transcript.append({'request':{'capability':'http.request','spec':manifest.operations[r['operation']].spec,
            'arguments':r.get('arguments',{})},'response':{'data':{'response':response,'response_hash':response_hash,
                'attempt_hashes':[response_hash],'attempt_statuses':[200],
                'clock_hashes':[digest(canonical({'server':{'ms':STAMP}}))] if index==0 else []},'complete':False,'empty':False}})
    fixture={'context':{'connection_id':'synthetic','account_id':'synthetic','method':'api','scopes':['fund']},
        'transcript':transcript,'expected':value.result}
    # A deliberately static guest tries the old valid result for every response.
    # The transport and host proof, not guest error handling, enforce rejection.
    files={'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        **{p:canonical(fixture) for p in manifest.tests}}
    archive=build_package(files,Ed25519PrivateKey.generate())
    if outcome=='recover':
        assert replay_package(inspect_package(archive))['tests/pages.json']['operations']==8
        with pytest.raises(ConnectorError,match='COMPATIBILITY'):
            inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    state={'altered':False,'errored':False};calls=[]
    def remote(request):
        calls.append(request)
        if request.url.path==SOURCE['path']:
            assert 'X-Key' not in request.headers and not request.url.query
            return httpx.Response(200,json={'server':{'ms':True if state['altered'] and outcome=='invalid_clock' else STAMP}})
        query=signed_query(request)
        if request.url.path=='/v1/identity':
            response=copy.deepcopy(receipts[0]['data']['response'])
            if state['altered'] and outcome=='account_switch':response['uid']='OTHER-ACCOUNT'
        else:
            page=int(query['current'][0]);response=copy.deepcopy(receipts[page]['data']['response'])
            if state['altered'] and outcome in ('recover','repeated_error','wrong_error') and page==1:
                if not state['errored'] or outcome=='repeated_error':
                    state['errored']=True
                    return httpx.Response(400,content=canonical({'code':-2015 if outcome=='wrong_error' else -1021}))
        return httpx.Response(200,content=canonical(response))
    mock_http(monkeypatch,remote)
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**limits:acquire(**payload))
    vault=Vault(tmp_path,test_key=b'C'*32)
    vault.put('settings','binance_network',{'mode':'direct'})
    service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive)
        service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'合成时钟验收')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        service.credentials(connection,{'api':SECRETS})
        preview=service.preview(connection);assert vault.all('snapshot')==[]
        service.commit(preview['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        assert len(before)==1 and len(before[0]['holdings'])==5 and len(calls)==9
        state['altered']=True;calls.clear()
        if outcome=='recover':
            preview=service.preview(connection)
            assert vault.all('snapshot')==before and len(calls)==11
            service.commit(preview['preview_id'])
            after=vault.all('snapshot');assert len(after)==1 and after[0]['holdings']==before[0]['holdings']
        else:
            with pytest.raises(ConnectorError):service.preview(connection)
            assert vault.all('snapshot')==before
            assert len(calls)=={'repeated_error':5,'wrong_error':3,'account_switch':9,'invalid_clock':1}[outcome]
        assert all(secret not in str([service.catalog(),service.connections(),vault.all('snapshot')]) for secret in SECRETS.values())
        assert not vault.all('api_policy')
    finally:service.close();vault.db.close()
