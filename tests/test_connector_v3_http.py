"""Generic HTTP boundary tests. Synthetic hosts, credentials and responses only."""
import copy
import hashlib
import hmac
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import ValidationError

from backend.adapters import network
from backend.adapters.package import canonical
from backend.connector_v3 import isolate
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import HttpSpec, HttpBroker, acquire, project, request
from backend.connector_v3.schema import Operation


def spec(**changes):
    return HttpSpec.model_validate({'origin':'https://broker.example','path':'/v1/positions',
        'fields':{'code':{'path':'code'},'account':{'path':'result.account','optional':True}},
        'rows':{'positions':{'path':'result.rows','fields':{
            'asset':{'path':'asset'},'quantity':{'path':'quantity'}},'optional':True}}, **changes})


def hmac_auth(**changes):
    return {'kind':'hmac_sha256','key':'api_key','secret':'api_secret',
        'key_header':'X-API-KEY','signature_header':'X-SIGN','timestamp_header':'X-TIME',
        'parts':[{'source':'timestamp'},{'source':'key'}, {'source':'literal','value':'20000'},
                 {'source':'query'}], **changes}


SECRETS={'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}


def operation(value=None, **changes):
    return Operation(capability='http.request',purpose='合成只读接口',
                     spec=(value or spec()).model_dump(mode='json'), **changes)


@pytest.mark.parametrize('origin',[
    'http://broker.example','https://broker.example:444','https://user:pass@broker.example',
    'https://broker.example/path','https://broker.example?query=1','https://broker.example#f',
    'https://127.0.0.1','https://192.168.1.1','https://[::1]','https://localhost',
    'https://broker.example\\evil','https://broker.example%2fevil','https://broker.example.',
])
def test_invalid_origins_rejected_before_network(origin):
    with pytest.raises(ValidationError):spec(origin=origin)


@pytest.mark.parametrize('change',[
    {'path':'//other.example/path'}, {'path':'/v1/../private'}, {'path':'/v1/%2e%2e/private'},
    {'method':'DELETE'}, {'encoding':'json'}, {'fields':{},'rows':{}},
    {'headers':{'hOsT':'other.example'}}, {'headers':{'Cookie':'PRIVATE'}},
    {'headers':{'X-Thing':'value\r\nHost: other.example'}},
    {'headers':{'X-One':'1','x-one':'2'}}, {'constants':{'a&b':'injected'}},
    {'auth':hmac_auth(signature_header='Host')},
    {'auth':hmac_auth(signature_parameter='signature')},
    {'auth':{'kind':'none','key':'api_key'}},
    {'auth':hmac_auth(parts=[{'source':'query','value':'PRIVATE'}])},
])
def test_invalid_signed_request_declarations(change):
    with pytest.raises(ValidationError):spec(**change)


def test_hmac_header_vector_signs_exact_wire_encoding_and_clips_response():
    value=spec(auth=hmac_auth(),constants={'window':20000},parameters={'cursor':'cursor'})
    material=request(value,{'cursor':'a +/&='},SECRETS,timestamp=1700000000000)
    query='cursor=a%20%2B%2F%26%3D&window=20000'
    expected=hmac.new(b'SYNTHETIC-SECRET',('1700000000000SYNTHETIC-KEY20000'+query).encode(),hashlib.sha256).hexdigest()
    assert material['url']=='https://broker.example/v1/positions?'+query
    assert material['headers']=={'X-API-KEY':'SYNTHETIC-KEY','X-SIGN':expected,'X-TIME':'1700000000000'}
    assert material['content']==b''
    clipped=project({'code':0,'result':{'account':'DEMO-001','rows':[{'asset':'BTC','quantity':'0.125','private':'DROP'}]},'apiKey':'DROP'},value)
    assert clipped=={'code':0,'account':'DEMO-001','positions':[{'asset':'BTC','quantity':'0.125'}]}


def test_query_signature_and_json_body_vectors():
    auth={'kind':'hmac_sha256','secret':'api_secret','timestamp_parameter':'timestamp',
          'signature_parameter':'signature','parts':[{'source':'query'}]}
    material=request(spec(auth=auth,constants={'asset':'BTC'}),{},SECRETS,timestamp=1700000000000)
    prefix='asset=BTC&timestamp=1700000000000'
    expected=hmac.new(b'SYNTHETIC-SECRET',prefix.encode(),hashlib.sha256).hexdigest()
    assert urlsplit(material['url']).query==prefix+'&signature='+expected
    value=spec(method='POST',encoding='json',constants={'account':'FUND','limit':100},
               auth=hmac_auth(parts=[{'source':'body'}]))
    material=request(value,{},SECRETS,timestamp=1700000000000)
    assert material['content']==b'{"account":"FUND","limit":100}'
    assert material['headers']['X-SIGN']==hmac.new(b'SYNTHETIC-SECRET',material['content'],hashlib.sha256).hexdigest()
    assert material['headers']['Content-Type']=='application/json'


@pytest.mark.parametrize('kind,header,value',[('header','X-KEY','SYNTHETIC-KEY'),('bearer','Authorization','Bearer SYNTHETIC-KEY')])
def test_header_and_bearer_injection(kind,header,value):
    result=request(spec(auth={'kind':kind,'key':'api_key','key_header':header}),{},SECRETS)
    assert result['headers']=={header:value}
    assert all(s not in result['url'] for s in SECRETS.values())


@pytest.mark.parametrize('credentials',[{}, {'api_key':'SYNTHETIC-KEY'}, {**SECRETS,'api_key':'bad\r\nvalue'}])
def test_missing_or_invalid_credentials_fail_before_network(credentials):
    with pytest.raises(ConnectorError,match='CREDENTIALS'):request(spec(auth=hmac_auth()),{},credentials)


@pytest.mark.parametrize('response',[
    {'code':0,'result':{'account':'DEMO','rows':[{'asset':'BTC'}]}},
    {'result':{'rows':[]}}, {'code':[]}, {'code':0,'result':{'rows':{}}},
    {'code':0,'result':{'rows':[{'asset':'BTC','quantity':0.1}]}},
])
def test_invalid_response_never_reaches_guest(response):
    with pytest.raises((ConnectorError,ValueError)):project(response,spec())


def mock_http(monkeypatch,remote):
    original=httpx.Client
    def client(**kwargs):
        return original(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False)
    monkeypatch.setattr(network.httpx,'Client',client)
    monkeypatch.setattr(network.socket,'getaddrinfo',lambda *a,**kw:[(2,1,6,'',('93.184.216.34',443))])


def test_transport_pins_destination_refreshes_header_signature_and_projects(monkeypatch):
    calls=[]
    def remote(req):
        calls.append(req)
        assert req.url.host=='93.184.216.34' and req.headers['Host']=='broker.example'
        assert req.headers['X-API-KEY']=='SYNTHETIC-KEY'
        assert req.headers['X-SIGN']
        return httpx.Response(200,json={'code':0,'result':{'account':'DEMO-001','rows':[]},'apiKey':'SYNTHETIC-KEY'})
    mock_http(monkeypatch,remote)
    result=acquire(spec(auth=hmac_auth()).model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)
    assert result['data']['response']=={'code':0,'account':'DEMO-001','positions':[]}
    assert len(result['data']['response_hash'])==64 and len(calls)==1


@pytest.mark.parametrize('address',['127.0.0.1','10.0.0.1','169.254.169.254','::1','fc00::1','0.0.0.0'])
def test_private_resolution_rejects_before_sending_credentials(monkeypatch,address):
    mock_http(monkeypatch,lambda req:pytest.fail('Must not contact a private address'))
    monkeypatch.setattr(network.socket,'getaddrinfo',lambda *a,**kw:[(2,1,6,'',(address,443))])
    with pytest.raises(ConnectorError,match='HTTP'):
        acquire(spec(auth=hmac_auth()).model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)


@pytest.mark.parametrize('status',[301,302,307,308,429,500])
def test_redirect_or_http_failure_never_exposes_url_credentials(monkeypatch,status):
    calls=[]
    def remote(req):
        calls.append(req)
        return httpx.Response(status,headers={'Location':'http://127.0.0.1/private'},text='SYNTHETIC-SECRET')
    mock_http(monkeypatch,remote)
    with pytest.raises(ConnectorError,match='HTTP') as error:
        acquire(spec(auth=hmac_auth()).model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)
    assert len(calls)==1 and 'SYNTHETIC' not in str(error.value)


@pytest.mark.parametrize('echo',['SYNTHETIC-KEY','SYNTHETIC-SECRET'])
def test_credential_echo_in_allowed_field_is_rejected(monkeypatch,echo):
    mock_http(monkeypatch,lambda req:httpx.Response(200,json={'code':0,'result':{'account':echo,'rows':[]}}))
    with pytest.raises(ConnectorError,match='EVIDENCE'):
        acquire(spec(auth=hmac_auth()).model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)


def test_cancellation_expiry_closed_and_call_limit_never_start_worker(monkeypatch):
    monkeypatch.setattr(isolate,'execute',lambda *a,**kw:pytest.fail('Worker should not start'))
    driver=HttpBroker();cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):driver.execute(operation(),{},deadline=time.monotonic()+1,cancel=cancel)
    cancel.clear()
    with pytest.raises(ConnectorError,match='TIMEOUT'):driver.execute(operation(),{},deadline=time.monotonic()-1,cancel=cancel)
    driver.calls=200
    with pytest.raises(ConnectorError,match='LIMIT'):driver.execute(operation(),{},deadline=time.monotonic()+1,cancel=cancel)
    driver.credentials.update(SECRETS);driver.close()
    assert not driver.credentials
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):driver.execute(operation(),{},deadline=time.monotonic()+1,cancel=cancel)


def test_plain_http_success_is_not_complete_inventory(monkeypatch):
    monkeypatch.setattr(isolate,'execute',lambda kind,payload,**kw:{'data':{'response':{'code':0,'positions':[]},'response_hash':'a'*64}})
    observation=HttpBroker().execute(operation(),{},deadline=time.monotonic()+5,cancel=threading.Event())
    assert not observation.complete and not observation.empty


def test_undeclared_request_arguments_rejected():
    driver=HttpBroker()
    with pytest.raises(ConnectorError,match='OPERATION'):
        driver.execute(operation(),{'url':'https://other.example'},deadline=time.monotonic()+1,cancel=threading.Event())
    with pytest.raises(ConnectorError,match='OPERATION'):
        driver.validate(operation(spec(parameters={'cursor':'cursor'})))


def test_isolated_http_operation_obeys_cancel_without_dns():
    cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):
        isolate.execute('http',{'spec':spec().model_dump(),'arguments':{},'credentials':{},'network':None,
            'deadline':time.monotonic()+3},deadline=time.monotonic()+3,cancel=cancel)


def test_clock_recovery_resigns_once_and_keeps_reference_out_of_guest(monkeypatch):
    calls=[]
    def remote(req):
        calls.append(req)
        if len(calls)==1:return httpx.Response(200,json={'code':10002,'time':1700000000000})
        assert 1700000000000<=int(req.headers['X-TIME'])<1700000002000
        return httpx.Response(200,json={'code':0,'result':{'account':'DEMO','rows':[]}})
    mock_http(monkeypatch,remote)
    value=spec(auth=hmac_auth(clock_recovery={'error':'code','equals':10002,'server_time':'time'}))
    result=acquire(value.model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)
    assert len(calls)==2 and calls[0].headers['X-SIGN']!=calls[1].headers['X-SIGN']
    assert result['clock']['server_time']==1700000000000
    assert len(result['data']['attempt_hashes'])==2
    assert 'clock' not in result['data'] and 'received' not in result['data']


@pytest.mark.parametrize('recovery_allowed',[True,False])
def test_repeated_time_error_is_bounded_without_relaxing_validation(monkeypatch,recovery_allowed):
    calls=[]
    def remote(req):
        calls.append(req)
        return httpx.Response(200,json={'code':10002,'time':1700000000000})
    mock_http(monkeypatch,remote)
    value=spec(auth=hmac_auth(clock_recovery={'error':'code','equals':10002,'server_time':'time'}))
    # Required inventory fields remain absent. The transport cannot manufacture
    # a complete result just because a server clock was returned.
    result=acquire(value.model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5,recovery_allowed=recovery_allowed)
    assert result['data']['response']=={'code':10002}
    assert len(calls)==(2 if recovery_allowed else 1)


def test_clock_state_is_origin_scoped_and_only_one_recovery_per_run(monkeypatch):
    payloads=[]
    def worker(kind,payload,**limits):
        payloads.append(payload)
        return {'data':{'response':{'code':0},'response_hash':'a'*64},
            'clock':{'server_time':1700000000000,'received':time.monotonic()} if len(payloads)==1 else None}
    monkeypatch.setattr(isolate,'execute',worker)
    driver=HttpBroker(SECRETS);cancel=threading.Event()
    for value in [spec(),spec(),spec(origin='https://another.example')]:
        observation=driver.execute(operation(value),{},deadline=time.monotonic()+3,cancel=cancel)
        assert 'clock' not in observation.data
    assert payloads[0]['clock'] is None and payloads[0]['recovery_allowed']
    assert payloads[1]['clock'] and not payloads[1]['recovery_allowed']
    assert payloads[2]['clock'] is None and not payloads[2]['recovery_allowed']
    driver.close();assert not driver.clocks


def blocked_worker(pipe,kind,payload):
    time.sleep(60)


def synthetic_http_session(pipe,kind,content):
    """Replace only the remote server inside the child. No real network."""
    from backend.connector_v3.isolate import _run_worker
    sessions=[]
    def fetch(url,**kwargs):
        sessions.append(kwargs['session'])
        assert sessions[0] is sessions[-1] and sessions[0] is not None
        if len(sessions)==3:time.sleep(60)
        return canonical({'code':len(sessions)})
    network.fetch=fetch
    _run_worker(pipe,kind,content)


@pytest.mark.parametrize('mode',['deadline','cancel'])
def test_reused_http_worker_enforces_each_deadline_and_does_not_restart(monkeypatch,mode):
    monkeypatch.setattr(isolate,'_run_worker',synthetic_http_session)
    broker=HttpBroker()
    cancel=threading.Event()
    timer=None
    try:
        for n in (1,2):
            obs=broker.execute(operation(),{},deadline=time.monotonic()+10,cancel=cancel)
            assert obs.data['response']['code']==n
        assert broker.calls==2 and broker.worker.process.is_alive()
        if mode=='cancel':
            timer=threading.Timer(.35,cancel.set)
            timer.start()
        started=time.monotonic()
        with pytest.raises(ConnectorError,match='CANCELLED' if timer else 'TIMEOUT'):
            broker.execute(operation(),{},deadline=started+(10 if timer else .35),cancel=cancel)
        assert time.monotonic()-started<4
        assert broker.worker.closed and broker.worker.process is None
        with pytest.raises(ConnectorError,match='OPERATION'):
            broker.execute(operation(),{},deadline=time.monotonic()+10,cancel=threading.Event())
    finally:
        if timer:timer.cancel();timer.join()
        broker.close()


@pytest.mark.parametrize('mode',['deadline','cancel'])
def test_hanging_worker_is_terminated_and_reaped(monkeypatch,mode):
    monkeypatch.setattr(isolate,'_worker',blocked_worker)
    cancel=threading.Event();started=time.monotonic()
    timer=threading.Timer(.3,cancel.set) if mode=='cancel' else None
    if timer:timer.start()
    try:
        with pytest.raises(ConnectorError,match='CANCELLED' if timer else 'TIMEOUT'):
            isolate.execute('http',{},deadline=started+(5 if timer else .3),cancel=cancel)
    finally:
        if timer:timer.cancel();timer.join()
    assert time.monotonic()-started<4


def test_response_errors_map_http200_business_codes_without_leaking_remote_text(monkeypatch):
    rules = [
        {'field': 'retCode', 'values': [10005], 'reason': 'API_PERMISSION'},
        {'field': 'retCode', 'values': [10003, 10004], 'reason': 'API_CREDENTIALS'},
        {'field': 'retCode', 'values': [10002], 'reason': 'API_TIMESTAMP'},
        {'field': 'result.readOnly', 'values': [0], 'reason': 'API_READ_ONLY'},
    ]
    value = spec(auth=hmac_auth(clock_recovery={'error': 'retCode', 'equals': 10002, 'server_time': 'time'}),
                 response_errors=rules)
    handler = [lambda req: httpx.Response(200, json={'retCode': 10005, 'retMsg': 'PRIVATE-REMOTE-DETAIL', 'result': {}})]
    mock_http(monkeypatch, lambda req: handler[0](req))
    # 1. Business permission error on HTTP 200 fails with host-owned API_PERMISSION, never EVIDENCE or raw message
    with pytest.raises(ConnectorError) as err:
        acquire(value.model_dump(), {}, SECRETS, {'mode': 'direct'}, time.monotonic() + 5)
    assert err.value.code == 'HTTP' and err.value.http_reason == 'API_PERMISSION'
    assert 'PRIVATE-REMOTE-DETAIL' not in str(err.value)
    # 2. Strict type equality: False must not match integer 0
    handler[0] = lambda req: httpx.Response(200, json={'code': 0, 'retCode': 0, 'result': {'account': 'DEMO', 'readOnly': False, 'rows': []}})
    ok = acquire(value.model_dump(), {}, SECRETS, {'mode': 'direct'}, time.monotonic() + 5)
    assert ok['data']['response']['code'] == 0
    # 3. Clock recovery still runs before response_errors on attempt 0
    calls = []
    def recover(req):
        calls.append(req)
        if len(calls) == 1:
            return httpx.Response(200, json={'retCode': 10002, 'time': 1700000000000, 'result': {}})
        return httpx.Response(200, json={'code': 0, 'retCode': 0, 'result': {'account': 'DEMO', 'readOnly': 1, 'rows': []}})
    handler[0] = recover
    recovered = acquire(value.model_dump(), {}, SECRETS, {'mode': 'direct'}, time.monotonic() + 5)
    assert len(calls) == 2 and recovered['recovered']
    # 4. If timestamp still fails after recovery, response_errors reports API_TIMESTAMP
    handler[0] = lambda req: httpx.Response(200, json={'retCode': 10002, 'time': 1700000000000, 'result': {}})
    with pytest.raises(ConnectorError) as ts_err:
        acquire(value.model_dump(), {}, SECRETS, {'mode': 'direct'}, time.monotonic() + 5)
    assert ts_err.value.code == 'HTTP' and ts_err.value.http_reason == 'API_TIMESTAMP'
    # 5. If 10002 arrives WITHOUT a valid server_time, clock_recovery falls back to response_errors (API_TIMESTAMP)
    handler[0] = lambda req: httpx.Response(200, json={'retCode': 10002, 'retMsg': 'PRIVATE-CLOCK-DETAIL', 'result': {}})
    with pytest.raises(ConnectorError) as missing_time_err:
        acquire(value.model_dump(), {}, SECRETS, {'mode': 'direct'}, time.monotonic() + 5)
    assert missing_time_err.value.code == 'HTTP' and missing_time_err.value.http_reason == 'API_TIMESTAMP'
    assert 'PRIVATE-CLOCK-DETAIL' not in str(missing_time_err.value)
    # Without response_errors, missing server_time keeps generic HTTP failure
    plain = spec(auth=hmac_auth(clock_recovery={'error': 'retCode', 'equals': 10002, 'server_time': 'time'}))
    with pytest.raises(ConnectorError) as plain_err:
        acquire(plain.model_dump(), {}, SECRETS, {'mode': 'direct'}, time.monotonic() + 5)
    assert plain_err.value.code == 'HTTP' and not plain_err.value.http_reason


def test_response_errors_validation_and_backwards_compatible_serialization():
    assert 'response_errors' not in spec().model_dump(mode='json')
    with pytest.raises(ValidationError):
        spec(response_errors=[{'field': 'retCode', 'values': [10005], 'reason': 'CUSTOM_REASON'}])
    with pytest.raises(ValidationError):
        spec(response_errors=[{'field': 'retCode', 'values': [10005, 10005], 'reason': 'API_PERMISSION'}])
    with pytest.raises(ValidationError):
        spec(response_errors=[{'field': 'retCode', 'values': ['x' * 101], 'reason': 'API_PERMISSION'}])


def test_sdk_validate_and_pack_reject_undeclared_response_errors_like_host_install(tmp_path):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    from backend.adapters.package import build_package
    from backend.connector_v3.cli import main as cli_main
    from tests.fixtures.synthetic_http_portfolio import synthetic_http_manifest_dict
    from tests.test_connector_v3 import scripted

    raw = synthetic_http_manifest_dict()
    raw['id'] = 'dev.independent.undeclared'
    raw['operations']['identity']['spec']['response_errors'] = [
        {'field': 'retCode', 'values': [10005], 'reason': 'API_PERMISSION'},
    ]
    # Deliberately omit 'http.response_errors.v1' from required_host_capabilities
    assert 'http.response_errors.v1' not in raw['required_host_capabilities']
    files = {
        'manifest.json': canonical(raw),
        'connector.wasm': scripted({'error': {'code': 'INCOMPLETE'}}),
        'tests/synthetic.json': b'{}',
    }
    key = Ed25519PrivateKey.generate()
    archive = tmp_path / 'undeclared.folio-adapter'
    archive.write_bytes(build_package(files, key))
    with pytest.raises(ConnectorError, match='COMPATIBILITY'):
        cli_main(['validate', str(archive)])
    proj = tmp_path / 'proj'
    for name, content in files.items():
        p = proj / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    key_path = tmp_path / 'dev.key'
    key_path.write_bytes(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    out = tmp_path / 'packed.folio-adapter'
    with pytest.raises(ConnectorError, match='COMPATIBILITY'):
        cli_main(['pack', str(proj), '--key', str(key_path), '--output', str(out)])
    assert not out.exists()

    # 2. Unknown future host capability is rejected by both SDK validate and pack
    future = synthetic_http_manifest_dict()
    future['id'] = 'dev.independent.future'
    future['required_host_capabilities'].append('future.capability.v1')
    future_files = {**files, 'manifest.json': canonical(future)}
    future_archive = tmp_path / 'future.folio-adapter'
    future_archive.write_bytes(build_package(future_files, key))
    with pytest.raises(ConnectorError, match='COMPATIBILITY'):
        cli_main(['validate', str(future_archive)])

    # 3. Feature min_app mismatch (API_COMPLIANCE requires >= 0.6.2; response_errors requires >= 0.6.1)
    for reason, bad_min_app in [('API_PERMISSION', '0.6.0'), ('API_COMPLIANCE', '0.6.1')]:
        mismatch = synthetic_http_manifest_dict()
        mismatch['id'] = 'dev.independent.minapp'
        mismatch['min_app'] = bad_min_app
        mismatch['required_host_capabilities'].append('http.response_errors.v1')
        mismatch['operations']['identity']['spec']['response_errors'] = [
            {'field': 'retCode', 'values': [10024], 'reason': reason},
        ]
        m_archive = tmp_path / f'minapp-{bad_min_app}.folio-adapter'
        m_archive.write_bytes(build_package({**files, 'manifest.json': canonical(mismatch)}, key))
        with pytest.raises(ConnectorError, match='COMPATIBILITY'):
            cli_main(['validate', str(m_archive)])
        with pytest.raises(ConnectorError, match='COMPATIBILITY'):
            cli_main(['validate', str(m_archive), '--host-version', bad_min_app])
