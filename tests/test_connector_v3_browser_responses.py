"""Source-document query freshness; never a response-content export."""
import asyncio
import copy
import json
import os
import threading
import time

import httpx
import pytest
from pydantic import ValidationError

from backend.adapters.package import canonical,digest
from backend.connector_v3.browser_responses import CAPABILITY,DocumentResponses
from backend.connector_v3.browser_spec import BrowserDeclaration
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import permission_digest
from backend.connector_v3.schema import Manifest
from test_connector_v3_browser_spec import declaration,manifest,operation

REAL_CLIENT=httpx.Client


def declared():
    value=declaration()
    value['network']['rules']['query']={'purpose':'Synthetic asset query','origin':'https://account.example.test',
        'path':'/data','resources':['fetch'],'mime_types':['application/json']}
    value['pages']['account']['responses']=['query']
    return value


def test_latest_attempt_is_required_and_old_documents_or_late_queries_cannot_complete_it():
    state=DocumentResponses();state.navigate()
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query'])
    first=state.started('query');state.finished('query',first,successful=True);state.require(['query'])
    second=state.started('query')
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query'])
    state.finished('query',first,successful=True)
    state.finished('query',second,successful=False)
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query'])
    third=state.started('query');state.navigate();state.finished('query',third,successful=True)
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query'])
    fourth=state.started('query');fifth=state.started('query')
    state.finished('query',fourth,successful=True)
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query'])
    state.finished('query',fifth,successful=True);state.require(['query'])
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query','another'])


def test_query_path_attempts_revoke_old_success_before_parameter_authorization():
    from backend.connector_v3.browser_network import BrowserNetworkPolicy,BrowserRequest,authorize
    policy=BrowserNetworkPolicy.model_validate(declared()['network'])
    state=DocumentResponses();first=state.requested(policy,'https://account.example.test/data')['query']
    state.finished('query',first,successful=True);state.require(['query'])
    failed=state.requested(policy,'https://account.example.test/data?extra=PRIVATE')
    assert set(failed)=={'query'} and 'PRIVATE' not in repr(state)
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authorize(policy,BrowserRequest(url='https://account.example.test/data?extra=PRIVATE',method='GET',resource='fetch'),interactive=False)
    state.finished('query',first,successful=True)
    with pytest.raises(ConnectorError,match='INCOMPLETE'):state.require(['query'])
    for url in ('https://other.example.test/data','https://account.example.test/elsewhere','http://account.example.test/data','https://[broken'):
        assert state.requested(policy,url)=={}


@pytest.mark.parametrize('change',[
    {'responses':['missing']},{'responses':['query','query']},
    {'query':{'frames':'child'}},{'query':{'frames':'any'}},{'query':{'resources':['script']}},
    {'query':{'origin':'https://other.example.test'}},{'query':{'methods':['HEAD']}},
])
def test_requirements_are_exact_same_origin_queries_in_the_source_frame(change):
    value=declared()
    if 'responses' in change:value['pages']['account'].update(change)
    else:value['network']['rules']['query'].update(change['query'])
    with pytest.raises((ValidationError,ConnectorError)):BrowserDeclaration.model_validate(value)


def test_new_requirement_needs_versioned_capability_and_old_permission_bytes_remain_compatible():
    old=Manifest.model_validate(manifest());before=permission_digest(old)
    value=old.model_dump(mode='json',exclude={'version','changes','tests','entry','source_url','update_url'})
    for method in value['methods'].values():
        for page in method['browser']['pages'].values():assert 'responses' not in page
        if not method['start_page']:method.pop('start_page')
        if not method['default_scopes']:method.pop('default_scopes')
    value.pop('credentials')
    assert digest(canonical(value))==before
    changed=manifest();changed['methods']['file']['browser']=declared()
    with pytest.raises(ValidationError):Manifest.model_validate(changed)
    changed['required_host_capabilities'].append(CAPABILITY)
    checked=Manifest.model_validate(changed)
    assert permission_digest(checked)!=before
    changed=copy.deepcopy(changed)
    changed['methods']['file']['browser']['pages']['account']['responses']=[]
    assert permission_digest(Manifest.model_validate(changed))!=permission_digest(checked)


@pytest.mark.parametrize('query',['','0123abcd','123456789abcdef0_1','abcdef123456_2','_1','_2'])
def test_public_static_cache_token_grammar_does_not_need_arbitrary_query_parameters(query):
    from backend.connector_v3.browser_network import BrowserNetworkPolicy,BrowserRequest,authorize
    value={'rules':{'static':{'purpose':'Synthetic public static assets','origin':'https://cdn.example.test',
        'path':'/web/','prefix':True,'resources':['script','stylesheet','image','font'],
        'cache_query':True,'mime_types':['text/javascript']}}}
    policy=BrowserNetworkPolicy.model_validate(value)
    request=BrowserRequest(url='https://cdn.example.test/web/example.js'+('?' if query else '')+query,method='GET',resource='script',
        headers={'Cookie':'PRIVATE-SYNTHETIC'})
    assert authorize(policy,request,interactive=False)[2]=={'accept-encoding':'identity'}


@pytest.mark.parametrize('query',['token=PRIVATE','abcdef12&token=PRIVATE','abcd','_3','abcdef12_3','abcdef12=','%61bcdef12','a'*65])
def test_public_cache_token_rejects_named_fields_escapes_extra_parameters_and_unbounded_values(query):
    from backend.connector_v3.browser_network import BrowserNetworkPolicy,BrowserRequest,authorize
    value={'rules':{'static':{'purpose':'Synthetic public static assets','origin':'https://cdn.example.test',
        'path':'/web/','prefix':True,'resources':['script'],'cache_query':True,'mime_types':['text/javascript']}}}
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authorize(BrowserNetworkPolicy.model_validate(value),BrowserRequest(url='https://cdn.example.test/web/example.js?'+query,method='GET',resource='script'),interactive=False)


@pytest.mark.parametrize('patch',[{'credentials':True},{'resources':['xhr']},{'resources':['document']},
    {'methods':['POST'],'encoding':'form'},{'query':{'v':{'label':'Version'}}}])
def test_static_cache_tokens_cannot_expand_authenticated_document_or_query_operations(patch):
    from backend.connector_v3.browser_network import BrowserRule
    value={'purpose':'Synthetic static','origin':'https://cdn.example.test','path':'/web/',
        'resources':['script'],'cache_query':True,'mime_types':['text/javascript'],**patch}
    with pytest.raises((ValueError,ConnectorError)):BrowserRule.model_validate(value)


def test_static_cache_token_requires_its_capability_before_installation():
    value=manifest();value['methods']['file']['browser']['network']['rules']['static']={
        'purpose':'Synthetic public asset','origin':'https://cdn.example.test','path':'/web/',
        'prefix':True,'resources':['script'],'cache_query':True,'mime_types':['text/javascript']}
    with pytest.raises(ValidationError):Manifest.model_validate(value)
    value['required_host_capabilities'].append('browser.cache_query.v1')
    assert Manifest.model_validate(value)


@pytest.mark.parametrize('body,headers,valid',[
    (b'{}',{'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'},True),
    (b'{}',{'Content-Type':'application/json'},False),
    (b'{}',{},False),(b'a=1',{'Content-Type':'application/x-www-form-urlencoded'},False),
    (b'{"extra":"PRIVATE"}',{'Content-Type':'application/x-www-form-urlencoded'},False),
    (b'{"extra":1,"extra":2}',{'Content-Type':'application/x-www-form-urlencoded'},False),
])
def test_legacy_json_mime_still_checks_the_entire_signed_json_body(body,headers,valid):
    from backend.connector_v3.browser_network import BrowserNetworkPolicy,BrowserRequest,authorize
    value=declared()['network'];value['rules']['query'].update(methods=['POST'],encoding='json',
        json_content_type='application/x-www-form-urlencoded')
    policy=BrowserNetworkPolicy.model_validate(value)
    request=BrowserRequest(url='https://account.example.test/data',method='POST',resource='fetch',body=body,headers=headers)
    if valid:assert authorize(policy,request,interactive=False)[0]=='query'
    else:
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):authorize(policy,request,interactive=False)


def test_empty_form_without_content_type_is_empty_but_mandatory_values_still_cannot_be_omitted():
    from backend.connector_v3.browser_network import BrowserNetworkPolicy,BrowserRequest,authorize
    value=declared()['network'];value['rules']['query'].update(methods=['POST'],encoding='form')
    request=BrowserRequest(url='https://account.example.test/data',method='POST',resource='fetch')
    assert authorize(BrowserNetworkPolicy.model_validate(value),request,interactive=False)[0]=='query'
    value['rules']['query']['body_constants']={'action':'read'}
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):authorize(BrowserNetworkPolicy.model_validate(value),request,interactive=False)


def test_alternate_json_content_type_cannot_be_used_for_forms_or_without_its_capability():
    value=manifest();network=value['methods']['file']['browser']['network']
    network['rules']['query']={'purpose':'Synthetic strict JSON query','origin':'https://account.example.test','path':'/data',
        'resources':['fetch'],'mime_types':['application/json'],'methods':['POST'],'encoding':'json',
        'json_content_type':'application/x-www-form-urlencoded'}
    with pytest.raises(ValidationError):Manifest.model_validate(value)
    value['required_host_capabilities'].append('browser.json_form.v1')
    assert Manifest.model_validate(value)
    broken=copy.deepcopy(value);broken['methods']['file']['browser']['network']['rules']['query']['encoding']='form'
    with pytest.raises(ValidationError):Manifest.model_validate(broken)


@pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in actual synthetic Edge query/DOM experiment')
def test_actual_source_query_controls_readiness_without_exporting_any_response_body(monkeypatch):
    from backend.connector_v3 import browser_network
    from backend.connector_v3.browser_process import launch_options,deny_connection
    from backend.connector_v3.browser_routes import BrowserRoutes
    from backend.connector_v3.browser_dom import BrowserDom
    from backend import network as settings
    from backend.adapters import network as shared
    async def run():
        from playwright.async_api import async_playwright
        p=declared();status={'code':200};seen=[]
        p['network']['rules']['json_query']={'purpose':'Synthetic JSON with legacy MIME','origin':'https://account.example.test',
            'path':'/json','methods':['POST'],'encoding':'json','json_content_type':'application/x-www-form-urlencoded',
            'resources':['fetch'],'mime_types':['application/json']}
        html='<div id="logged-in">已登录</div><div id="assets"><div class="row"><span class="name">AAA</span><span class="amount">12.30</span></div></div>'
        def remote(request):
            seen.append(request.url.path)
            if request.url.path=='/json':
                assert request.content==b'{}' and request.headers['content-type']=='application/x-www-form-urlencoded'
            is_query=request.url.path in ('/data','/json')
            return httpx.Response(status['code'] if request.url.path=='/data' else 200,
                content=b'{"PRIVATE-SYNTHETIC-RESPONSE":"NEVER-EXPORTED"}' if is_query else html.encode(),
                headers={'Content-Type':'application/json' if is_query else 'text/html; charset=utf-8'})
        monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:REAL_CLIENT(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        try:
            async with async_playwright() as playwright:
                browser=await playwright.chromium.launch(**launch_options('http://127.0.0.1:'+str(proxy.sockets[0].getsockname()[1]),interactive=False))
                router=dom=None
                try:
                    router=await BrowserRoutes.create(browser,p['network'],deadline=time.monotonic()+35,cancel=threading.Event())
                    dom=await BrowserDom.create(router,p)
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    read=operation('browser.read',view='assets');wait=operation('browser.wait',page='account',milliseconds=100)
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):await dom.execute(read,{})
                    assert (await dom.execute(wait,{}))['ready'] is False
                    async def query(success=True):
                        await router.source.evaluate("fetch('/data').then(r=>r.text()).then(()=>true)")
                        # route.fulfill completion runs in the same event loop,
                        # independently of the page's fetch Promise resolution.
                        for _ in range(40):
                            try:
                                router.responses.require(['query'])
                                if success:return
                            except ConnectorError:
                                if not success:return
                            await asyncio.sleep(.025)
                        pytest.fail('Synthetic query completion did not reach the expected state')
                    await query()
                    result=await dom.execute(read,{})
                    assert result['items'][0]['amount']=='12.30' and 'PRIVATE' not in json.dumps(result)
                    await router.source.evaluate('''fetch('/json',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'{}'}).then(r=>r.text()).then(()=>true)''')
                    assert (await dom.execute(wait,{}))['ready'] is True
                    denied=router.denied['AUTHORIZATION']
                    await router.source.evaluate("fetch('/data?unexpected=PRIVATE').catch(()=>true)")
                    assert router.denied['AUTHORIZATION']==denied+1
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):await dom.execute(read,{})
                    await query()
                    status['code']=403;await query(False)
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):await dom.execute(read,{})
                    status['code']=200;await query();await dom.execute(read,{})
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):await dom.execute(read,{})
                    denied=router.denied['AUTHORIZATION']
                    await router.source.evaluate('''() => {const frame=document.createElement('iframe');
                        frame.srcdoc='<script>fetch("/data").catch(()=>{})</script>';document.body.appendChild(frame)}''')
                    for _ in range(40):
                        if router.denied['AUTHORIZATION']>denied:break
                        await asyncio.sleep(.025)
                    assert router.denied['AUTHORIZATION']==denied+1
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):await dom.execute(read,{})
                    await router.source.evaluate("document.getElementById('logged-in').remove()")
                    with pytest.raises(ConnectorError,match='LOGIN_REQUIRED'):await dom.execute(wait,{})
                    assert seen.count('/assets')==2 and seen.count('/data')==4 and seen.count('/json')==1
                finally:
                    if dom:await dom.close()
                    if router:await router.close()
                    await browser.close()
        finally:proxy.close();await proxy.wait_closed()
    asyncio.run(run())


@pytest.mark.parametrize('url,method,accepted',[
    ('https://account.example.test/data','GET',True),
    ('https://account.example.test/data?unexpected=PRIVATE','GET',False),
    ('https://account.example.test/data','POST',False),
])
def test_queued_query_revokes_old_success_before_headers_or_transport_and_bad_attempt_cannot_restore_it(monkeypatch,url,method,accepted):
    from test_connector_v3_browser_routes import create,Route,Request
    from backend.connector_v3.browser_network import BrowserResponse
    async def run():
        browser,router=await create(declared()['network']);count=0
        def acquire(*args,**kwargs):
            nonlocal count
            count+=1
            return BrowserResponse('query',200,(('content-type','application/json'),),b'{}')
        monkeypatch.setattr(router.transport,'acquire',acquire)
        first=Request(router.source);first.resource_type='fetch';first.url='https://account.example.test/data'
        await browser.context.http(Route(first));router.responses.require(['query'])
        previous=router.responses.latest['query'][:2]
        request=Request(router.source);request.resource_type='fetch';request.url=url;request.method=method
        route=Route(request);router._slots=asyncio.Semaphore(0)
        task=asyncio.create_task(browser.context.http(route))
        try:
            await asyncio.sleep(0)  # The route is now waiting for a transport slot.
            assert not request.headers_read and count==1
            with pytest.raises(ConnectorError,match='INCOMPLETE'):router.responses.require(['query'])
            router.responses.finished('query',previous,successful=True)
            with pytest.raises(ConnectorError,match='INCOMPLETE'):router.responses.require(['query'])
            router._slots.release();await task
            if accepted:
                router.responses.require(['query'])
                assert count==2 and not route.aborted
            else:
                assert count==1 and route.aborted and router.denied['AUTHORIZATION']==1
                with pytest.raises(ConnectorError,match='INCOMPLETE'):router.responses.require(['query'])
            assert 'PRIVATE' not in repr(router.responses.latest)
        finally:
            router._slots.release();await task;await router.close()
    asyncio.run(run())


def test_route_completion_after_source_navigation_never_satisfies_a_new_document(monkeypatch):
    from test_connector_v3_browser_routes import create,Route,Request
    from backend.connector_v3.browser_network import BrowserResponse
    async def run():
        browser,router=await create(declared()['network'])
        ready=threading.Event();release=threading.Event()
        def acquire(*args,**kwargs):
            ready.set();assert release.wait(3)
            return BrowserResponse('query',200,(('content-type','application/json'),),b'PRIVATE-SYNTHETIC-RESPONSE')
        monkeypatch.setattr(router.transport,'acquire',acquire)
        router._navigated(router.source)
        request=Request(router.source);request.resource_type='fetch';request.url='https://account.example.test/data'
        route=Route(request);task=asyncio.create_task(browser.context.http(route))
        try:
            for _ in range(40):
                if ready.is_set():break
                await asyncio.sleep(.025)
            assert ready.is_set()
            router._navigated(router.source);release.set();await task
            assert route.result['status']==200
            with pytest.raises(ConnectorError,match='INCOMPLETE'):router.responses.require(['query'])
            assert 'PRIVATE' not in repr(router.responses.latest)
        finally:
            release.set();await task;await router.close()
    asyncio.run(run())
