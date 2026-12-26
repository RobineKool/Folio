"""Independent public clock and exact authentication-status recovery.

All endpoints, accounts, times and credentials are synthetic. The actual shared
egress transport is exercised with HTTP fixtures, never a live trading API.
"""
import copy
import hashlib
import hmac
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

import httpx
import pytest
from pydantic import ValidationError

from backend.adapters import network,transport
from backend.adapters.package import AdapterError,canonical,digest,read_json
from backend.connector_v3 import http as http_driver,isolate
from backend.connector_v3.credentials import uses,validate_manifest
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.host import HostBroker
from backend.connector_v3.http import HttpAuth,HttpBroker,acquire
from backend.connector_v3.package import permission_digest
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_http import SECRETS,hmac_auth,mock_http,operation,spec

CAPABILITY='auth.external_clock.v1'
SOURCE={'path':'/v1/time','server_time':'server.ms','error':'code','equals':-1021,'status':400}
SUCCESS={'code':0,'result':{'account':'SYNTHETIC-ACCOUNT','rows':[]}}
STAMP=1700000000000


class Clock:
    now=1000.0
    def monotonic(self):return self.now
    def time(self):return 1800000000+self.now
    def sleep(self,seconds):self.now+=seconds


@pytest.fixture
def clock(monkeypatch):
    value=Clock();monkeypatch.setattr(http_driver,'time',value);monkeypatch.setattr(network,'time',value)
    monkeypatch.setattr(transport,'time',value)
    return value


def declaration(**changes):
    auth={'kind':'hmac_sha256','key':'api_key','secret':'api_secret','key_header':'X-Key',
        'signature_parameter':'signature','timestamp_parameter':'timestamp','parts':[{'source':'query'}],
        'external_clock':copy.deepcopy(SOURCE)}
    return spec(auth=auth,constants={'window':20000},**changes)


def collect(monkeypatch,clock,remote,*,value=None,**changes):
    mock_http(monkeypatch,remote)
    return acquire((value or declaration()).model_dump(),{},SECRETS,{'mode':'direct'},clock.now+20,**changes)


def signed_query(request):
    assert request.url.host=='93.184.216.34' and request.headers['Host']=='broker.example'
    assert request.headers['X-Key']==SECRETS['api_key']
    prefix,signature=request.url.query.decode().rsplit('&signature=',1)
    assert signature==hmac.new(SECRETS['api_secret'].encode(),prefix.encode(),hashlib.sha256).hexdigest()
    return parse_qs(prefix)


@pytest.mark.parametrize('signature',['query','header'])
@pytest.mark.parametrize('status',[400,401])
@pytest.mark.parametrize('retry',[False,True])
def test_independent_preflight_and_once_only_recovery_sign_exact_wire_bytes(monkeypatch,clock,signature,status,retry):
    calls=[];times=[];business=[]
    def remote(request):
        calls.append(request)
        if request.url.path=='/v1/time':
            assert request.method=='GET' and not request.url.query and request.content==b''
            assert all(secret not in str(request.headers) for secret in SECRETS.values())
            times.append(STAMP+len(times)*10000)
            return httpx.Response(200,json={'server':{'ms':times[-1]},'unused':'PRIVATE-UNSELECTED'})
        if signature=='query':query=signed_query(request);stamp=int(query['timestamp'][0])
        else:
            stamp=int(request.headers['X-TIME'])
            prefix=str(stamp)+SECRETS['api_key']+'20000'+'window=20000'
            assert request.headers['X-SIGN']==hmac.new(SECRETS['api_secret'].encode(),prefix.encode(),hashlib.sha256).hexdigest()
        assert times[-1]<=stamp<times[-1]+1000
        business.append(stamp)
        return httpx.Response(status,json={'code':-1021,'message':'PRIVATE-ERROR'}) if retry and len(business)==1 else httpx.Response(200,json=SUCCESS)
    value=declaration();value.auth.external_clock.status=status
    if signature=='header':value.auth=HttpAuth.model_validate(hmac_auth(external_clock={**SOURCE,'status':status}))
    result=collect(monkeypatch,clock,remote,value=value)
    assert result['data']['response']=={'code':0,'account':'SYNTHETIC-ACCOUNT','positions':[]}
    assert result['recovered'] is retry and result['request_count']==(4 if retry else 2)
    assert len(result['data']['clock_hashes'])==len(times)==(2 if retry else 1)
    assert result['data']['attempt_statuses']==([status,200] if retry else [200])
    assert len(result['data']['attempt_hashes'])==len(business)==(2 if retry else 1)
    assert 'clock' not in result['data'] and 'received' not in result['data']
    assert 'PRIVATE' not in str(result['data']) and all(s not in str(result['data']) for s in SECRETS.values())


@pytest.mark.parametrize('body',[
    {},{'server':{}},{'server':{'ms':None}},{'server':{'ms':True}},
    {'server':{'ms':str(STAMP)}},{'server':{'ms':float(STAMP)}},
    {'server':{'ms':946684799999}},{'server':{'ms':4102444800001}},
])
def test_missing_malformed_or_out_of_epoch_clock_never_sends_credentials(monkeypatch,clock,body):
    calls=[]
    def remote(request):calls.append(request);return httpx.Response(200,json=body)
    with pytest.raises(ConnectorError,match='HTTP'):collect(monkeypatch,clock,remote)
    assert len(calls)==1 and calls[0].url.path=='/v1/time'
    assert 'X-Key' not in calls[0].headers


@pytest.mark.parametrize('status',[301,302,307,308,400,401,429,500])
def test_clock_status_failures_and_redirects_never_start_business_query(monkeypatch,clock,status):
    calls=[]
    def remote(request):
        calls.append(request)
        return httpx.Response(status,json={'server':{'ms':STAMP}},headers={'Location':'https://other.example/private'})
    with pytest.raises(ConnectorError,match='HTTP'):collect(monkeypatch,clock,remote)
    assert len(calls)==1 and 'X-Key' not in calls[0].headers


@pytest.mark.parametrize('status,code',[(400,-2015),(400,'-1021'),(400,-1021.0),(401,-1021),(429,-1021),(500,-1021),(302,-1021)])
def test_only_exact_status_and_integer_error_code_can_trigger_recovery(monkeypatch,clock,status,code):
    calls=[]
    def remote(request):
        calls.append(request)
        return httpx.Response(200,json={'server':{'ms':STAMP}}) if request.url.path=='/v1/time' else httpx.Response(status,json={'code':code})
    with pytest.raises(ConnectorError,match='HTTP'):collect(monkeypatch,clock,remote)
    assert [r.url.path for r in calls]==['/v1/time','/v1/positions']


def test_boolean_error_cannot_match_integer_zero_and_http_200_never_triggers_retry(monkeypatch,clock):
    value=declaration();value.auth.external_clock.equals=0;calls=[];state={'status':400,'code':False}
    def remote(request):
        calls.append(request)
        return httpx.Response(200,json={'server':{'ms':STAMP}}) if request.url.path=='/v1/time' else httpx.Response(state['status'],json={'code':state['code']})
    with pytest.raises(ConnectorError,match='HTTP'):collect(monkeypatch,clock,remote,value=value)
    assert len(calls)==2
    calls.clear();state.update(status=200,code=-1021)
    result=acquire(declaration().model_dump(),{},SECRETS,{'mode':'direct'},clock.now+20)
    assert len(calls)==2 and not result['recovered'] and result['data']['response']=={'code':-1021}


@pytest.mark.parametrize('allowed',[False,True])
def test_repeated_authentication_error_never_manufactures_success(monkeypatch,clock,allowed):
    calls=[]
    def remote(request):
        calls.append(request)
        return httpx.Response(200,json={'server':{'ms':STAMP}}) if request.url.path=='/v1/time' else httpx.Response(400,json={'code':-1021})
    with pytest.raises(ConnectorError,match='HTTP'):collect(monkeypatch,clock,remote,recovery_allowed=allowed)
    assert len(calls)==(4 if allowed else 2)


@pytest.mark.parametrize('target',['clock','error'])
def test_clock_and_error_bodies_stay_bounded(monkeypatch,clock,target):
    calls=[]
    def remote(request):
        calls.append(request)
        if request.url.path=='/v1/time':return httpx.Response(200,content=b'X'*65537) if target=='clock' else httpx.Response(200,json={'server':{'ms':STAMP}})
        return httpx.Response(400,content=b'X'*101)
    with pytest.raises(ConnectorError,match='HTTP'):collect(monkeypatch,clock,remote,value=declaration(max_bytes=100))
    assert len(calls)==(1 if target=='clock' else 2)


@pytest.mark.parametrize('kind',[httpx.ConnectError,httpx.ReadTimeout,httpx.ProxyError])
def test_transport_failure_is_not_an_authentication_retry(monkeypatch,clock,kind):
    calls=[]
    def remote(request):
        calls.append(request)
        if request.url.path=='/v1/time':return httpx.Response(200,json={'server':{'ms':STAMP}})
        raise kind('PRIVATE SIGNED URL AND SECRET',request=request)
    with pytest.raises(ConnectorError,match='HTTP') as error:collect(monkeypatch,clock,remote)
    assert len(calls)==2 and 'PRIVATE' not in str(error.value)


def test_query_is_signed_after_slow_dns_and_resolution_never_gets_the_signature(monkeypatch,clock):
    seen=[];lookups=[]
    def remote(request):
        seen.append(request)
        if request.url.path=='/v1/time':return httpx.Response(200,json={'server':{'ms':STAMP}})
        assert STAMP+5000<=int(signed_query(request)['timestamp'][0])<STAMP+6000
        return httpx.Response(200,json=SUCCESS)
    mock_http(monkeypatch,remote)
    def resolve(host,*args,**kwargs):
        lookups.append(host);clock.now+=5
        return [(2,1,6,'',('93.184.216.34',443))]
    monkeypatch.setattr(network.socket,'getaddrinfo',resolve)
    result=acquire(declaration().model_dump(),{},SECRETS,{'mode':'direct'},clock.now+20)
    assert result['request_count']==2 and lookups==['broker.example','broker.example']


@pytest.mark.parametrize('budget',[1,2,3,4])
def test_all_preflight_and_recovery_network_requests_consume_the_shared_budget(monkeypatch,clock,budget):
    calls=[]
    def remote(request):
        calls.append(request)
        return httpx.Response(200,json={'server':{'ms':STAMP}}) if request.url.path=='/v1/time' else httpx.Response(400,json={'code':-1021}) if len(calls)==2 else httpx.Response(200,json=SUCCESS)
    if budget<4:
        with pytest.raises(ConnectorError,match='LIMIT'):collect(monkeypatch,clock,remote,request_budget=budget)
    else:assert collect(monkeypatch,clock,remote,request_budget=budget)['request_count']==4
    assert len(calls)==budget


def test_credentials_and_expiry_are_checked_before_even_public_preflight(monkeypatch,clock):
    mock_http(monkeypatch,lambda request:pytest.fail('No network request may start'))
    with pytest.raises(ConnectorError,match='CREDENTIALS'):
        acquire(declaration().model_dump(),{}, {},{'mode':'direct'},clock.now+5)
    with pytest.raises(ConnectorError,match='TIMEOUT'):
        acquire(declaration().model_dump(),{},SECRETS,{'mode':'direct'},clock.now-1)


@pytest.mark.parametrize('change',[
    {'path':'//other/path'},{'path':'/../private'},{'path':'/time?other=1'},{'path':'https://other.example/time'},
    {'server_time':'$.time'},{'server_time':'*'},{'error':'../code'},
    {'status':200},{'status':302},{'status':429},{'status':True},{'status':400.0},
    {'equals':False},{'equals':'-1021'},{'max_bytes':65537},
])
def test_invalid_clock_source_declarations_fail_before_use(change):
    value=declaration().model_dump();value['auth']['external_clock'].update(change)
    with pytest.raises(ValidationError):http_driver.HttpSpec.model_validate(value)


@pytest.mark.parametrize('change',['public','header','legacy_clock','unsigned_timestamp','missing_timestamp'])
def test_clock_requires_unambiguous_signed_timestamp_authentication(change):
    value=declaration().model_dump();auth=value['auth']
    if change=='public':value['auth']={'kind':'none','external_clock':SOURCE}
    elif change=='header':value['auth']={'kind':'header','key':'api_key','key_header':'X-Key','external_clock':SOURCE}
    elif change=='legacy_clock':value['auth']=hmac_auth(external_clock=SOURCE,clock_recovery={'error':'code','equals':-1021,'server_time':'time'})
    elif change=='unsigned_timestamp':auth['parts']=[{'source':'body'}]
    else:auth['timestamp_parameter']=''
    with pytest.raises(ValidationError):http_driver.HttpSpec.model_validate(value)


def test_old_auth_serialization_credential_purpose_and_permission_hash_are_unchanged():
    from tests.fixtures.legacy_archives import bybit_203_manifest
    raw=bybit_203_manifest()
    manifest=Manifest.model_validate(raw)
    assert digest(canonical(uses(manifest,'api')))=='914dab7b7589fdb288669729884ae7dd7f68c8798f14c6ac4f8c09b610d80535'
    assert permission_digest(manifest)=='49c471c7e0a3d8ee68e436ed25fb805d4016fa3ce717cbc2d3061c2f76fc07a1'
    assert 'external_clock' not in HttpAuth().model_dump(mode='json')
    raw['operations']['fund']['spec']=declaration().model_dump()
    changed=Manifest.model_validate(raw)
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):validate_manifest(changed)
    changed.required_host_capabilities.append(CAPABILITY);validate_manifest(changed)
    assert CAPABILITY in HostBroker.capabilities and digest(canonical(uses(changed,'api'))) != digest(canonical(uses(manifest,'api')))
    first=digest(canonical(uses(changed,'api')))
    changed.operations['fund'].spec['auth']['external_clock']['path']='/v2/time'
    assert digest(canonical(uses(changed,'api')))!=first


def test_clock_cache_binds_recipe_and_origin_and_preflight_does_not_use_up_recovery(monkeypatch,clock):
    calls=[];business=[];fail={'enabled':False}
    def remote(request):
        calls.append(request)
        if request.url.path.endswith('/time'):return httpx.Response(200,json={'server':{'ms':STAMP}})
        business.append(request)
        if fail['enabled'] and len(business) in (2,4):return httpx.Response(400,json={'code':-1021})
        return httpx.Response(200,json=SUCCESS)
    mock_http(monkeypatch,remote)
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**limits:acquire(**payload))
    driver=HttpBroker(SECRETS,{'mode':'direct'});cancel=threading.Event()
    first=driver.execute(operation(declaration()),{},deadline=clock.now+20,cancel=cancel)
    assert driver.calls==2 and not driver.recovered and not first.complete and not first.empty
    fail['enabled']=True
    driver.execute(operation(declaration()),{},deadline=clock.now+20,cancel=cancel)
    assert driver.calls==5 and driver.recovered
    with pytest.raises(ConnectorError,match='HTTP'):
        driver.execute(operation(declaration()),{},deadline=clock.now+20,cancel=cancel)
    assert len(calls)==6 and len(driver.clocks)==1
    fail['enabled']=False;changed=declaration();changed.auth.external_clock.path='/v2/time'
    driver.execute(operation(changed),{},deadline=clock.now+20,cancel=cancel)
    changed=declaration(origin='https://other.example')
    driver.execute(operation(changed),{},deadline=clock.now+20,cancel=cancel)
    assert len(driver.clocks)==3 and len(calls)==10
    assert 'clock' not in first.data and 'received' not in first.data
    driver.close();assert not driver.clocks and not driver.credentials


def test_public_clock_requests_count_towards_the_run_limit_and_closed_broker_stops_work(monkeypatch,clock):
    calls=[]
    def remote(request):
        calls.append(request)
        return httpx.Response(200,json={'server':{'ms':STAMP}} if request.url.path=='/v1/time' else SUCCESS)
    mock_http(monkeypatch,remote)
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**limits:acquire(**payload))
    driver=HttpBroker(SECRETS,{'mode':'direct'});driver.calls=198;cancel=threading.Event()
    driver.execute(operation(declaration()),{},deadline=clock.now+20,cancel=cancel)
    assert driver.calls==200 and len(calls)==2
    with pytest.raises(ConnectorError,match='LIMIT'):
        driver.execute(operation(declaration()),{},deadline=clock.now+20,cancel=cancel)
    driver.close()
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        driver.execute(operation(declaration()),{},deadline=clock.now+20,cancel=cancel)
    assert len(calls)==2


@pytest.mark.parametrize('target',[
    'https://other.example/v1/positions','https://broker.example/other',
    'https://broker.example/v1/positions#fragment','http://broker.example/v1/positions',
    'https://127.0.0.1/v1/positions',
])
def test_refresh_factory_cannot_change_pinned_destination_or_path(monkeypatch,clock,target):
    mock_http(monkeypatch,lambda request:pytest.fail('No altered target may receive credentials'))
    with pytest.raises(AdapterError,match='不能修改请求目标'):
        network.fetch_response('https://broker.example/v1/positions',network={'mode':'direct'},deadline=clock.now+5,
            refresh_request=lambda:{'url':target,'headers':{'X-Key':'SYNTHETIC'},'content':b''})


def test_deadline_after_refresh_still_prevents_sending_credentials(monkeypatch,clock):
    mock_http(monkeypatch,lambda request:pytest.fail('Expired signing must not send credentials'))
    def late():
        clock.now+=10
        return {'url':'https://broker.example/v1/positions?signature=PRIVATE','headers':{'X-Key':'SYNTHETIC'},'content':b''}
    with pytest.raises(AdapterError,match='API_TIMEOUT'):
        network.fetch_response('https://broker.example/v1/positions',network={'mode':'direct'},deadline=clock.now+5,refresh_request=late)


@pytest.mark.parametrize('addresses',[['127.0.0.1'],['10.0.0.1'],['93.184.216.34','169.254.169.254']])
def test_public_clock_cannot_bypass_private_or_mixed_dns_rejection(monkeypatch,clock,addresses):
    mock_http(monkeypatch,lambda request:pytest.fail('No private target may receive a request'))
    monkeypatch.setattr(network.socket,'getaddrinfo',lambda *a,**kw:[(2,1,6,'',(v,443)) for v in addresses])
    with pytest.raises(ConnectorError,match='HTTP'):
        acquire(declaration().model_dump(),{},SECRETS,{'mode':'direct'},clock.now+5)


def test_proxy_dns_clock_and_signed_request_keep_credentials_on_the_original_service(monkeypatch,clock):
    from tests.test_adapter_transport import dns_answer,mock_http as proxy_mock
    calls=[]
    def remote(request):
        calls.append(request)
        if request.url.host=='cloudflare-dns.com':return httpx.Response(200,json=dns_answer())
        if request.url.path=='/v1/time':return httpx.Response(200,json={'server':{'ms':STAMP}})
        signed_query(request)
        return httpx.Response(200,json=SUCCESS)
    configs=proxy_mock(monkeypatch,remote)
    monkeypatch.setattr(network.socket,'getaddrinfo',lambda *a,**kw:pytest.fail('Proxy must use separate DNS'))
    result=acquire(declaration(headers={'X-Account':'FIXED'}).model_dump(),{},SECRETS,
        {'mode':'manual','proxy_url':'127.0.0.1:10808'},clock.now+20)
    assert len(calls)==4 and result['request_count']==2
    for request in calls[:-1]:
        assert 'X-Key' not in request.headers and 'X-Account' not in request.headers
        assert all(s not in str(request.url) for s in SECRETS.values())
    assert calls[-1].headers['X-Account']=='FIXED'
    assert all(not v['follow_redirects'] and not v['trust_env'] for v in configs)
    assert configs[-1]['verify'].target_hostname=='broker.example'


@pytest.mark.parametrize('echo',['key','secret','signature'])
def test_clock_enabled_projection_still_rejects_credential_and_signature_reflection(monkeypatch,clock,echo):
    def remote(request):
        if request.url.path=='/v1/time':return httpx.Response(200,json={'server':{'ms':STAMP}})
        response=copy.deepcopy(SUCCESS)
        response['result']['account']={'key':SECRETS['api_key'],'secret':SECRETS['api_secret'],
            'signature':parse_qs(request.url.query.decode())['signature'][0]}[echo]
        return httpx.Response(200,json=response)
    with pytest.raises(ConnectorError,match='EVIDENCE') as error:collect(monkeypatch,clock,remote)
    assert 'SYNTHETIC' not in str(error.value)


def test_every_clock_recovery_request_is_paced_and_an_expired_refresh_sends_nothing(monkeypatch,clock):
    calls=[]
    def remote(request):
        calls.append((clock.now,request.url.path))
        if request.url.path=='/v1/time':return httpx.Response(200,json={'server':{'ms':STAMP}})
        return httpx.Response(400,json={'code':-1021}) if len(calls)==2 else httpx.Response(200,json=SUCCESS)
    assert collect(monkeypatch,clock,remote)['request_count']==4
    assert all(b[0]-a[0]>=.0999 for a,b in zip(calls,calls[1:]))
    calls.clear()
    # The clock GET succeeds; DNS for the business request consumes the remaining
    # deadline. Its signing callback and authenticated request must never run.
    lookups=[]
    def dns(*a,**kw):
        lookups.append(1)
        if len(lookups)==2:clock.now+=20
        return [(2,1,6,'',('93.184.216.34',443))]
    monkeypatch.setattr(network.socket,'getaddrinfo',dns)
    with pytest.raises(ConnectorError,match='HTTP'):
        acquire(declaration().model_dump(),{},SECRETS,{'mode':'direct'},clock.now+5)
    assert len(calls)==1 and calls[0][1]=='/v1/time'


def slow_clock_worker(pipe,kind,payload):
    """Child-only synthetic transport; execute the actual fixed HTTP worker."""
    from backend.adapters import network as child_network
    from backend.connector_v3.isolate import _worker
    marker=Path(payload.pop('started_marker'))
    def clock_request(url,**kwargs):
        assert url=='https://broker.example/v1/time' and kwargs['headers']=={}
        marker.write_text('public clock entered',encoding='utf-8')
        time.sleep(60)
        raise AssertionError('The bounded parent must stop this request')
    child_network.fetch_response=clock_request
    _worker(pipe,kind,payload)


@pytest.mark.parametrize('mode',['deadline','cancel'])
def test_clock_preflight_inside_actual_worker_obeys_cancellation_and_original_deadline(tmp_path,monkeypatch,mode):
    monkeypatch.setattr(isolate,'_worker',slow_clock_worker)
    marker=tmp_path/'clock-entered';cancel=threading.Event();finished=threading.Event();started=time.monotonic()
    def stop():
        while not finished.wait(.02):
            if marker.exists():
                if mode=='cancel':cancel.set()
                return
    watcher=threading.Thread(target=stop);watcher.start()
    deadline=started+(4 if mode=='deadline' else 8)
    try:
        with pytest.raises(ConnectorError,match='TIMEOUT' if mode=='deadline' else 'CANCELLED'):
            isolate.execute('http',{'spec':declaration().model_dump(),'arguments':{},'credentials':SECRETS,
                'network':{'mode':'direct'},'deadline':deadline,'started_marker':str(marker)},deadline=deadline,cancel=cancel)
    finally:finished.set();watcher.join(timeout=2)
    assert marker.exists() and not watcher.is_alive() and time.monotonic()-started<10
