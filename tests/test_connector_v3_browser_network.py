"""Synthetic browser HTTPS requests only; never open a user browser or vault."""
import copy
import gzip
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from backend.adapters import network as shared
from backend import network as settings
from backend.connector_v3 import browser_network as browser
from backend.connector_v3.browser_network import BrowserNetwork, BrowserNetworkPolicy, BrowserRequest, authorize
from backend.connector_v3.errors import ConnectorError

REAL_CLIENT=httpx.Client


def declaration():
    return {'storage_origins':['https://account.example.test'],'cookie_domains':['account.example.test'],
        'rules':{
            'page':{'purpose':'合成账户资产页','origin':'https://account.example.test','path':'/assets',
                'resources':['document'],'credentials':True,'mime_types':['text/html']},
            'inventory':{'purpose':'合成只读资产查询','origin':'https://account.example.test','path':'/query',
                'methods':['POST'],'resources':['xhr','fetch'],'credentials':True,'credential_headers':['X-CSRF-Token'],
                'encoding':'form','body':{'cursor':{'label':'游标','max_length':40}},'body_constants':{'action':'read'},
                'mime_types':['application/json']},
            'login':{'purpose':'合成登录状态轮询','origin':'https://account.example.test','path':'/login/status',
                'resources':['xhr'],'credentials':True,'interactive_only':True,'mime_types':['application/json'],
                'query':{'nonce':{'label':'登录随机数','required':True,'max_length':60}}},
            'scripts':{'purpose':'合成公开脚本资源','origin':'https://static.example.test','path':'/js/',
                'prefix':True,'frames':'any','resources':['script'],'mime_types':['text/javascript'],
                'query_constants':{'v':'1'}},
            'frame':{'purpose':'合成扫码子框架','origin':'https://account.example.test','path':'/login/frame',
                'resources':['document'],'frames':'child','interactive_only':True,'credentials':True,'mime_types':['text/html']}}}


def policy():return BrowserNetworkPolicy.model_validate(declaration())
def request(**values):
    return BrowserRequest(url='https://account.example.test/assets',method='GET',resource='document',
        headers={'Cookie':'session=PRIVATE-SYNTHETIC-COOKIE','User-Agent':'Synthetic browser',
                 'Authorization':'Bearer PRIVATE-SYNTHETIC-AUTH','Origin':'https://account.example.test',
                 'Referer':'https://account.example.test/assets?secret=PRIVATE-SYNTHETIC'},**values)


def install_http(monkeypatch, remote):
    configs=[];requests=[]
    def track(r):requests.append(r);return remote(r)
    def client(**kwargs):
        configs.append(kwargs)
        return REAL_CLIENT(transport=httpx.MockTransport(track),trust_env=False,follow_redirects=False)
    monkeypatch.setattr(browser.httpx,'Client',client)
    monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
    monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
    return requests,configs


def acquire(driver, r=None, **limits):
    return driver.acquire(r or request(),deadline=limits.get('deadline',time.monotonic()+10),
                          cancel=limits.get('cancel',threading.Event()))


@pytest.mark.parametrize('url',[
    'http://account.example.test/assets','https://127.0.0.1/assets','https://localhost/assets',
    'https://[::1]/assets','https://user@account.example.test/assets','https://@account.example.test/assets',
    'https://account.example.test:444/assets','https://account.example.test/assets#x',
    'https://account.example.test/assets/../query','https://account.example.test/%61ssets',
    'https://account.example.test//assets','https://account.example.test\\@other.test/assets',
    'https://account.example.test.evil.test/assets','https://account.example.test/assets?extra=secret',
    'https://account.example.test/assets?%65xtra=secret','https://account.example.test/assets?bad=%GG',
])
def test_unapproved_destinations_never_reach_dns_or_transport(monkeypatch,url):
    monkeypatch.setattr(browser,'public_target',lambda *a,**k:pytest.fail('Forbidden destination reached DNS'))
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):acquire(BrowserNetwork(declaration()),replace(request(),url=url))


@pytest.mark.parametrize('change',[
    {'method':'DELETE'},{'method':'POST'},{'resource':'websocket'},{'resource':'eventsource'},
    {'resource':'other'},{'resource':'media'},{'resource':'image'}, {'popup':True},{'download':True},
    {'service_worker':True},{'child_frame':True},{'body':b'undeclared'},
])
def test_channels_methods_frames_and_bodies_are_separately_authorized(monkeypatch,change):
    monkeypatch.setattr(browser,'public_target',lambda *a,**k:pytest.fail('Forbidden channel reached DNS'))
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):acquire(BrowserNetwork(declaration()),replace(request(),**change))


def test_login_only_routes_and_child_frames_require_interactive_host_authority():
    r=replace(request(),url='https://account.example.test/login/status?nonce=SYNTHETIC',resource='xhr')
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):authorize(policy(),r,interactive=False)
    assert authorize(policy(),r,interactive=True)[0]=='login'
    frame=replace(r,url='https://account.example.test/login/frame',resource='document',child_frame=True)
    assert authorize(policy(),frame,interactive=True)[0]=='frame'
    with pytest.raises(ConnectorError):authorize(policy(),replace(frame,child_frame=False),interactive=True)


def test_credentials_original_wire_body_and_tls_hostname_only_reach_pinned_destination(monkeypatch):
    seen,configs=install_http(monkeypatch,lambda r:httpx.Response(200,content=b'{"safe":true}',headers={
        'Content-Type':'application/json','Set-Cookie':'next=PRIVATE-SYNTHETIC-COOKIE; Secure; HttpOnly'}))
    r=replace(request(),url='https://account.example.test/query',method='POST',resource='xhr',
        headers={**request().headers,'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8',
                 'X-CSRF-Token':'PRIVATE-SYNTHETIC-CSRF','Proxy-Authorization':'MUST-NOT-FORWARD',
                 'Host':'UNTRUSTED-HOST','X-Unrelated':'MUST-NOT-FORWARD'},body=b'cursor=&action=read')
    response=acquire(BrowserNetwork(declaration(),network={'mode':'direct'}),r)
    assert seen[0].url.host=='93.184.216.34' and seen[0].headers['host']=='account.example.test'
    assert seen[0].headers['cookie']=='session=PRIVATE-SYNTHETIC-COOKIE'
    assert seen[0].headers['x-csrf-token']=='PRIVATE-SYNTHETIC-CSRF' and seen[0].content==r.body
    assert seen[0].headers['referer']=='https://account.example.test/'
    assert 'proxy-authorization' not in seen[0].headers and 'x-unrelated' not in seen[0].headers
    assert seen[0].extensions['sni_hostname']=='account.example.test'
    assert not configs[0]['trust_env'] and not configs[0]['follow_redirects']
    assert response.body==b'{"safe":true}' and any(k=='set-cookie' for k,v in response.headers)
    assert 'PRIVATE' not in repr(r) and 'PRIVATE' not in repr(response)


def test_public_assets_never_forward_authentication_or_accept_session_cookies(monkeypatch):
    seen,_=install_http(monkeypatch,lambda r:httpx.Response(200,content=b'/* synthetic */',headers={
        'Content-Type':'text/javascript','Set-Cookie':'ignored=PRIVATE-SYNTHETIC'}))
    r=replace(request(),url='https://static.example.test/js/app.js?v=1',resource='script',child_frame=True)
    response=acquire(BrowserNetwork(declaration()),r)
    assert 'cookie' not in seen[0].headers and 'authorization' not in seen[0].headers
    assert not any(k=='set-cookie' for k,v in response.headers)
    with pytest.raises(ConnectorError):acquire(BrowserNetwork(declaration()),replace(r,url='https://static.example.test/js-evil/app.js?v=1'))


def test_pool_reuses_only_same_origin_and_run_without_retaining_cookies(monkeypatch):
    rules = declaration()
    account = rules['rules']['page']['origin']
    cdn = rules['rules']['scripts']['origin']
    rules['rules']['account_script'] = {**rules['rules']['scripts'], 'origin': account}
    def remote(r):
        if r.url.path == '/assets':
            return httpx.Response(200, text='page', headers={'Content-Type': 'text/html',
                'Set-Cookie': 'session=from_response; Secure; Path=/'})
        return httpx.Response(200, text='script', headers={'Content-Type': 'text/javascript'})
    seen, configs = install_http(monkeypatch, remote)
    lookups = []
    def resolve(host, *args, **kwargs):
        lookups.append(host)
        return [(None, None, None, None, ('93.184.216.34', 443))]
    monkeypatch.setattr(shared.socket, 'getaddrinfo', resolve)
    for run in range(2):
        driver = BrowserNetwork(rules)
        try:
            assert acquire(driver).status == 200
            for origin in (account, cdn):
                script = replace(request(), url=origin + '/js/app.js?v=1', resource='script')
                assert acquire(driver, script).status == 200
                assert seen[-1].url.path == '/js/app.js' and seen[-1].url.query == b'v=1'
                assert seen[-1].extensions['sni_hostname'] == seen[-1].headers['host'] == origin.removeprefix('https://')
                assert 'cookie' not in seen[-1].headers and 'authorization' not in seen[-1].headers
            assert len(configs) == len(lookups) == (run + 1) * 2
        finally:
            driver.close()


def test_expired_address_must_pass_public_address_validation_again(monkeypatch):
    seen, _ = install_http(monkeypatch, lambda r: httpx.Response(200, text='page',
        headers={'Content-Type': 'text/html'}))
    clock = SimpleNamespace(now=time.monotonic())
    monkeypatch.setattr(browser, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    driver = BrowserNetwork(declaration())
    try:
        assert acquire(driver).status == 200
        monkeypatch.setattr(shared.socket, 'getaddrinfo', lambda *a, **k: [
            (None, None, None, None, ('127.0.0.1', 443))])
        clock.now += 31
        with pytest.raises(ConnectorError, match='HTTP'):
            acquire(driver, deadline=clock.now + 10)
        assert len(seen) == 1
    finally:
        driver.close()


@pytest.mark.parametrize('body',[
    b'action=write',b'action=read&action=write',b'action=read&cursor=1&cursor=2',
    b'action=read&extra=PRIVATE',b'action=read&cursor=%GG',b'action=read&cursor=%FF',b'not-a-form',
])
def test_ambiguous_or_unapproved_request_parameters_rejected_before_network(monkeypatch,body):
    monkeypatch.setattr(browser,'public_target',lambda *a,**k:pytest.fail('Invalid parameters reached DNS'))
    r=replace(request(),url='https://account.example.test/query',method='POST',resource='fetch',
        body=body,headers={'Content-Type':'application/x-www-form-urlencoded'})
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):acquire(BrowserNetwork(declaration()),r)


def test_strict_json_types_and_query_scalars_preserve_wire_bytes(monkeypatch):
    p=declaration();rule=p['rules']['inventory'];rule.update(encoding='json',body_constants={'action':'read'},
        body={'page':{'label':'页码','type':'integer','required':True,'minimum':1,'maximum':3}})
    r=replace(request(),url='https://account.example.test/query',method='POST',resource='fetch',
        body=b'{"page":2,"action":"read"}',headers={'Content-Type':'application/json'})
    seen,_=install_http(monkeypatch,lambda r:httpx.Response(200,json={}))
    acquire(BrowserNetwork(p),r);assert seen[0].content==r.body
    for body in (b'{"page":"2","action":"read"}',b'{"page":true,"action":"read"}',
                 b'{"page":2,"page":3,"action":"read"}',b'{"page":2.0,"action":"read"}'):
        with pytest.raises(ConnectorError):acquire(BrowserNetwork(p),replace(r,body=body))
    assert len(seen)==1


@pytest.mark.parametrize('address',['127.0.0.1','10.0.0.1','169.254.169.254','::1','fc00::1'])
def test_rebinding_or_mixed_private_dns_never_receives_cookies(monkeypatch,address):
    seen,_=install_http(monkeypatch,lambda r:pytest.fail('Private target reached transport'))
    monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[
        (None,None,None,None,('93.184.216.34',443)),(None,None,None,None,(address,443))])
    with pytest.raises(ConnectorError,match='HTTP'):acquire(BrowserNetwork(declaration(),network={'mode':'direct'}))
    assert seen==[]


def test_proxy_dns_has_no_credentials_and_tunnel_keeps_certificate_hostname(monkeypatch):
    def remote(r):
        if r.url.host=='cloudflare-dns.com':
            return httpx.Response(200,json={'Status':0,'TC':False,'Question':[{'name':'account.example.test','type':1}],
                'Answer':[{'type':1,'data':'93.184.216.34'}]})
        return httpx.Response(200,text='<div>synthetic</div>',headers={'Content-Type':'text/html'})
    seen,configs=install_http(monkeypatch,remote)
    monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:pytest.fail('Proxy service uses separate HTTPS DNS'))
    acquire(BrowserNetwork(declaration(),network={'mode':'manual','proxy_url':'http://127.0.0.1:10808'}))
    assert len(seen)==2 and seen[0].url.host=='cloudflare-dns.com'
    assert 'cookie' not in seen[0].headers and 'authorization' not in seen[0].headers
    assert seen[1].url.host=='93.184.216.34' and 'cookie' in seen[1].headers
    assert configs[1]['verify'].target_hostname=='account.example.test' and configs[1]['verify'].check_hostname


@pytest.mark.parametrize('response,code',[
    (httpx.Response(302,headers={'Location':'https://unapproved.test/PRIVATE'}),'HTTP'),
    (httpx.Response(307,headers={'Location':'https://account.example.test/assets'}),'HTTP'),
    (httpx.Response(200,content=b'fake',headers={'Content-Type':'text/html','Content-Disposition':'attachment; filename=private.html'}),'AUTHORIZATION'),
    (httpx.Response(200,content=b'fake',headers={'Content-Type':'application/pdf'}),'SOURCE_CHANGED'),
])
def test_redirects_downloads_and_wrong_mime_stop_before_browser_fulfillment(monkeypatch,response,code):
    seen,_=install_http(monkeypatch,lambda r:response)
    with pytest.raises(ConnectorError,match=code):acquire(BrowserNetwork(declaration()))
    assert len(seen)==1


def test_response_decompression_size_and_duplicate_cookies_are_bounded(monkeypatch):
    response=httpx.Response(200,content=gzip.compress(b'x'*100),headers=[
        ('Content-Type','text/html'),('Content-Encoding','gzip'),('Set-Cookie','a=PRIVATE-A'),('Set-Cookie','b=PRIVATE-B')])
    install_http(monkeypatch,lambda r:response)
    driver=BrowserNetwork(declaration());result=acquire(driver)
    assert result.body==b'x'*100 and sum(k=='set-cookie' for k,v in result.headers)==2
    assert not any(k in ('content-length','content-encoding') for k,v in result.headers)
    assert driver.bytes==100 and driver.reserved==driver.in_flight==0
    p=declaration();p['rules']['page']['max_bytes']=50
    with pytest.raises(ConnectorError,match='LIMIT'):acquire(BrowserNetwork(p))


def test_close_cancel_deadline_and_limit_prevent_late_results(monkeypatch):
    seen,_=install_http(monkeypatch,lambda r:httpx.Response(200,text='safe',headers={'Content-Type':'text/html'}))
    cancel=threading.Event();cancel.set();driver=BrowserNetwork(declaration())
    with pytest.raises(ConnectorError,match='CANCELLED'):acquire(driver,cancel=cancel)
    with pytest.raises(ConnectorError,match='TIMEOUT'):acquire(driver,deadline=time.monotonic()-1)
    driver.requests=browser.MAX_REQUESTS
    with pytest.raises(ConnectorError,match='LIMIT'):acquire(driver)
    assert seen==[]
    driver=BrowserNetwork(declaration())
    def close(r):driver.close();return httpx.Response(200,text='safe',headers={'Content-Type':'text/html'})
    install_http(monkeypatch,close)
    with pytest.raises(ConnectorError,match='CANCELLED'):acquire(driver)
    assert driver.bytes==0 and driver.reserved==driver.in_flight==0


def test_policy_and_network_settings_are_fixed_at_construction(monkeypatch):
    seen,_=install_http(monkeypatch,lambda r:httpx.Response(200,text='safe',headers={'Content-Type':'text/html'}))
    p=declaration();network={'mode':'direct'};driver=BrowserNetwork(p,network=network)
    p['rules']['page']['origin']='https://changed.example.test';network['mode']='invalid'
    assert acquire(driver).body==b'safe' and len(seen)==1


@pytest.mark.parametrize('change',[
    {'origin':'http://account.example.test'},{'path':'//private'},{'path':'/a/../b'},
    {'prefix':True,'path':'/'},{'prefix':True,'path':'/scripts/','credentials':True,'resources':['script']},
    {'methods':['POST'],'encoding':'none'},{'methods':['GET'],'encoding':'json'},
    {'credential_headers':['Host']},{'credential_headers':['Proxy-Authorization']},
    {'credential_headers':['X-Token'],'credentials':False},{'mime_types':['*/*']},
    {'query_constants':{'action':'read'},'query':{'action':{'label':'conflict'}}},
])
def test_invalid_signed_rules_rejected_before_any_driver_activity(change):
    p=declaration();p['rules']['page'].update(change)
    with pytest.raises((ValidationError,ConnectorError)):BrowserNetwork(p)


def test_public_readonly_browser_needs_no_cookie_storage_or_authentication():
    p={'rules':{'page':{**declaration()['rules']['page'],'credentials':False}}}
    assert BrowserNetworkPolicy.model_validate(p).storage_policy() is None
    checked=BrowserNetworkPolicy.model_validate(p)
    name,rule,headers=authorize(checked,request(),interactive=False)
    assert name=='page' and 'cookie' not in headers and 'authorization' not in headers
    assert headers['referer']=='https://account.example.test/'
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authorize(checked,replace(request(),headers={'Referer':'https://undeclared.example.test/'}),interactive=False)


def test_browser_capability_requires_supported_process_boundary():
    import os
    from backend.connector_v3.browser import BrowserBroker
    from backend.connector_v3.host import HostBroker
    assert (BrowserBroker.capabilities<=HostBroker.capabilities)==(os.name=='nt')


def test_connection_nominated_headers_are_not_fulfilled(monkeypatch):
    install_http(monkeypatch,lambda r:httpx.Response(200,text='safe',headers={
        'Content-Type':'text/html','Connection':'Keep-Alive, X-Internal','X-Internal':'hop-private'}))
    response=acquire(BrowserNetwork(declaration()))
    assert not any(k in ('connection','x-internal') for k,v in response.headers)


def test_ambiguous_rules_and_typed_query_values_fail_closed():
    p=declaration();p['rules']['duplicate']=copy.deepcopy(p['rules']['page'])
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authorize(BrowserNetworkPolicy.model_validate(p),request(),interactive=False)
    p=declaration();p['rules']['page']['query']={
        'page':{'label':'Page','type':'integer','required':True,'minimum':1,'maximum':3},
        'ready':{'label':'Ready','type':'boolean','required':True}}
    checked=BrowserNetworkPolicy.model_validate(p)
    r=replace(request(),url=request().url+'?page=2&ready=true')
    assert authorize(checked,r,interactive=False)[0]=='page'
    for query in ('page=02&ready=true','page=4&ready=true','page=2&ready=1','page=2','page=2&page=2&ready=true'):
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):
            authorize(checked,replace(r,url=request().url+'?'+query),interactive=False)


def test_byte_reservations_exclude_other_in_flight_requests_and_release_on_failure(monkeypatch):
    driver=BrowserNetwork(declaration());monkeypatch.setattr(browser,'MAX_BYTES',4*1024*1024)
    entered=threading.Event();release=threading.Event();errors=[]
    def fetch(*a,**k):
        entered.set();assert release.wait(3);raise ConnectorError('HTTP')
    monkeypatch.setattr(browser,'fetch',fetch)
    def run():
        try:acquire(driver)
        except ConnectorError as exc:errors.append(exc.code)
    thread=threading.Thread(target=run);thread.start();assert entered.wait(3)
    driver.bytes=1
    try:
        with pytest.raises(ConnectorError,match='LIMIT'):acquire(driver)
        assert driver.in_flight==1 and driver.reserved==2*1024*1024
    finally:
        release.set();thread.join(3)
    assert errors==['HTTP'] and driver.in_flight==driver.reserved==0
