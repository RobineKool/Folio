"""Opt-in DOM tests on synthetic HTML in a fresh, headless Edge context."""
import asyncio
import copy
import json
import os
import threading
import time
from urllib.parse import quote

import httpx
import pytest

from backend import network as settings
from backend.adapters import network as shared
from backend.connector_v3 import browser_network
from backend.connector_v3.browser_dom import BrowserDom
from backend.connector_v3.browser_process import deny_connection, launch_options
from backend.connector_v3.browser_routes import BrowserRoutes
from backend.connector_v3.errors import ConnectorError
from test_connector_v3_browser_spec import declaration, operation

pytestmark=pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in synthetic DOM test; no personal browser/profile')
REAL_CLIENT=httpx.Client


@pytest.mark.parametrize('headers',[
    {'X-Frame-Options':'DENY'},
    {'Content-Security-Policy':"frame-ancestors 'none'"},
    {'X-Frame-Options':'SAMEORIGIN'},
])
def test_source_refusal_to_embed_stops_without_top_level_fallback(monkeypatch,headers):
    async def run():
        from playwright.async_api import async_playwright
        p=declaration();seen=[]
        def remote(request):
            seen.append(request.url.path)
            return httpx.Response(200,content=b'<div id="assets">unreadable</div>',
                headers={'Content-Type':'text/html',**headers})
        monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:REAL_CLIENT(
            transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        try:
            async with async_playwright() as playwright:
                browser=await playwright.chromium.launch(**launch_options(
                    'http://127.0.0.1:'+str(proxy.sockets[0].getsockname()[1]),interactive=False))
                router=dom=None
                try:
                    router=await BrowserRoutes.create(browser,p['network'],deadline=time.monotonic()+20,cancel=threading.Event())
                    dom=await BrowserDom.create(router,p)
                    with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):
                        await router.navigate('https://account.example.test/assets',timeout=10000)
                    with pytest.raises(ConnectorError):await dom.execute(operation('browser.read',view='assets'),{})
                    assert router.page.url==router.container.url and len(router.context.pages)==1
                    assert seen==['/assets']  # No top-level retry, stripped policy or alternate fetch.
                finally:
                    if dom:await dom.close()
                    if router:await router.close()
                    await browser.close()
        finally:
            proxy.close();await proxy.wait_closed()
    asyncio.run(run())

HTML='''<!doctype html><meta charset="utf-8"><div id="logged-in">已登录</div>
<div id="assets"><div class="row"><span class="name" id="asset-a">AAA</span><span class="amount">12.30</span></div></div>
<button id="next" type="button" onclick="document.getElementById('asset-a').nextElementSibling.textContent='13.00'">下一页</button>
<a id="link" href="javascript:void(0)">返回资产</a>
<div id="scroll" style="height:100px;overflow:auto"><div style="height:2000px">Synthetic list</div></div>
<div id="sensitive"><input id="secret" type="password" value="PRIVATE-SYNTHETIC-PASSWORD">
<div id="editable" contenteditable="true">PRIVATE-SYNTHETIC-EDITABLE</div>
<div id="mixed">Public label<input value="PRIVATE-SYNTHETIC-INPUT"></div>
<span id="hidden" style="display:none">PRIVATE-SYNTHETIC-HIDDEN</span></div>
<div id="unrelated">PRIVATE-SYNTHETIC-UNRELATED</div>
<script>
// A main-world reader would observe these forged values. The host reader must
// use untouched DOM bindings in its private world and never expose this text.
Object.defineProperty(HTMLElement.prototype,'innerText',{get(){return 'PRIVATE-SYNTHETIC-POISON'}});
Element.prototype.querySelectorAll=function(){throw new Error('PRIVATE-SYNTHETIC-PAGE-ERROR')};
</script>'''


def test_real_isolated_dom_reads_only_declared_fields_and_checks_controls_and_documents(monkeypatch):
    async def run():
        from playwright.async_api import async_playwright
        p=declaration()
        for name in ('secret','editable','mixed','hidden'):
            p['views'][name]={'page':'account','root':'#sensitive','fields':{'value':{'selector':'#'+name}}}
        p['views']['attribute']={'page':'account','root':'#assets','rows':'.row',
            'fields':{'id':{'selector':'.name','attribute':'id'}}}
        p['views']['parent']={'page':'account','root':'#assets','rows':'.row',
            'fields':{'id':{'selector':':scope','parent':True,'attribute':'id'}}}
        p['views']['outside']={'page':'account','root':'#assets',
            'fields':{'id':{'selector':':scope','parent':True,'attribute':'id'}}}
        p['controls']['link']={'page':'account','selector':'#link','tag':'a','label':'返回资产','text':'返回资产',
            'actions':['invoke'],'target_page':'account'}
        status={'code':200}
        def remote(request):
            assert request.url.host=='93.184.216.34' and request.url.path=='/assets'
            return httpx.Response(status['code'],content=HTML.encode(),headers={'Content-Type':'text/html; charset=utf-8'})
        monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:REAL_CLIENT(
            transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        router=browser=dom=None
        try:
            async with async_playwright() as playwright:
                try:
                    port=proxy.sockets[0].getsockname()[1]
                    browser=await playwright.chromium.launch(**launch_options(f'http://127.0.0.1:{port}',interactive=False))
                    router=await BrowserRoutes.create(browser,p['network'],deadline=time.monotonic()+30,cancel=threading.Event())
                    dom=await BrowserDom.create(router,p)
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    read=operation('browser.read',view='assets')
                    first=await dom.execute(read,{})
                    assert first['items']==[{'name':'AAA','amount':'12.30','optional':None}]
                    assert 'PRIVATE' not in repr(first)
                    assert await router.source.evaluate("document.getElementById('assets').innerText")== 'PRIVATE-SYNTHETIC-POISON'
                    attributes=await dom.execute(operation('browser.read',view='attribute'),{})
                    assert attributes['items']==[{'id':'asset-a'}]
                    await router.source.evaluate("document.getElementById('assets').insertAdjacentHTML('beforeend','<input type=password value=PRIVATE-SYNTHETIC-SIBLING>')")
                    assert (await dom.execute(operation('browser.read',view='parent'),{}))['items']==[{'id':'assets'}]
                    with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):
                        await dom.execute(operation('browser.read',view='outside'),{})
                    for name in ('secret','editable','mixed','hidden'):
                        with pytest.raises(ConnectorError,match='SOURCE_CHANGED') as exc:
                            await dom.execute(operation('browser.read',view=name),{})
                        assert 'PRIVATE' not in str(exc.value)
                    select=operation('browser.controls',control='next');invoke=operation('browser.invoke',control='next')
                    selected=(await dom.execute(select,{}))['controls'][0]
                    assert selected['label']=='下一页' and 'key' not in selected
                    assert await dom.execute(invoke,{'handle':selected['handle']})=={'performed':True}
                    assert (await dom.execute(read,{}))['items'][0]['amount']=='13.00'
                    with pytest.raises(ConnectorError,match='CONFLICT'):await dom.execute(invoke,{'handle':selected['handle']})
                    selected=(await dom.execute(select,{}))['controls'][0]
                    await router.source.evaluate("const b=document.getElementById('next'); b.outerHTML=b.outerHTML")
                    with pytest.raises(ConnectorError,match='CONFLICT'):await dom.execute(invoke,{'handle':selected['handle']})
                    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
                        await dom.execute(operation('browser.controls',control='link'),{})
                    scrolling=(await dom.execute(operation('browser.controls',control='list'),{}))['controls'][0]
                    await dom.execute(operation('browser.scroll',control='list'),{'handle':scrolling['handle']})
                    assert await router.source.evaluate("document.getElementById('scroll').scrollTop")==600
                    await router.source.evaluate("document.getElementById('asset-a').nextElementSibling.textContent='x'.repeat(1001)")
                    with pytest.raises(ConnectorError,match='LIMIT'):await dom.execute(read,{})
                    await router.source.evaluate("document.getElementById('logged-in').remove()")
                    with pytest.raises(ConnectorError,match='LOGIN_REQUIRED'):await dom.execute(read,{})
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    second=await dom.execute(read,{})
                    assert second['document']!=first['document'] and second['items']==first['items']
                    await router.source.evaluate("history.pushState({},'', '/assets?undeclared=1')")
                    with pytest.raises(ConnectorError,match='AUTHORIZATION'):await dom.execute(read,{})
                    status['code']=403
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    with pytest.raises(ConnectorError,match='EVIDENCE'):await dom.execute(read,{})
                    print('Edge',browser.version,'isolated DOM, sensitive fields, controls, epochs and acquisition verified')
                finally:
                    if dom:await dom.close()
                    if router:await router.close()
                    if browser:await browser.close()
        finally:
            proxy.close();await proxy.wait_closed()
    asyncio.run(run())


@pytest.mark.parametrize('kind',['deleted_cookie','stored_json_token','attribute_encoding'])
def test_real_session_reflection_is_rejected_even_after_source_deletes_its_state(monkeypatch,kind):
    async def run():
        from playwright.async_api import async_playwright
        secret='PRIVATE-SYNTHETIC-SESSION/+=TOKEN'
        p=declaration();p['network']['storage_origins']=['https://account.example.test']
        p['network']['cookie_domains']=['account.example.test'];p['network']['rules']['page']['credentials']=True
        p['network']['rules']['rotate']={'purpose':'Synthetic cookie deletion','origin':'https://account.example.test',
            'path':'/rotate','resources':['fetch'],'credentials':True,'mime_types':['application/json']}
        saved=None
        if kind=='stored_json_token':
            saved={'cookies':[],'origins':[{'origin':'https://account.example.test','localStorage':[
                {'name':'auth','value':json.dumps({'access_token':secret})}]}]}
        if kind=='attribute_encoding':p['views']['assets']['fields']['name']['attribute']='title'
        script=("document.getElementById('asset-a').title="+json.dumps(quote(secret,safe='')) if kind=='attribute_encoding'
            else "document.getElementById('asset-a').textContent="+json.dumps(secret))
        page=HTML.split('<script>')[0]+'''<script>fetch('/rotate').then(()=>{
            localStorage.clear();'''+script+''';window.fixtureReady=true;});</script>'''
        def remote(request):
            assert request.url.host=='93.184.216.34'
            if request.url.path=='/rotate':
                return httpx.Response(200,json={'ok':True},headers={'Set-Cookie':'session=; Max-Age=0; Path=/; Secure; HttpOnly'})
            headers={'Content-Type':'text/html; charset=utf-8'}
            if kind!='stored_json_token':headers['Set-Cookie']='session='+secret+'; Path=/; Secure; HttpOnly'
            return httpx.Response(200,content=page.encode(),headers=headers)
        monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:REAL_CLIENT(
            transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0);router=browser=dom=None
        try:
            async with async_playwright() as playwright:
                try:
                    port=proxy.sockets[0].getsockname()[1]
                    browser=await playwright.chromium.launch(**launch_options(f'http://127.0.0.1:{port}',interactive=False))
                    router=await BrowserRoutes.create(browser,p['network'],storage=saved,
                        deadline=time.monotonic()+25,cancel=threading.Event())
                    dom=await BrowserDom.create(router,p)
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    await router.source.wait_for_function('window.fixtureReady',timeout=5000)
                    current=await router.context.storage_state()
                    assert not current['cookies'] and not any(o['localStorage'] for o in current['origins'])
                    with pytest.raises(ConnectorError,match='SOURCE_CHANGED') as error:
                        await dom.execute(operation('browser.read',view='assets'),{})
                    assert secret not in str(error.value)
                finally:
                    if dom:await dom.close()
                    if router:await router.close()
                    if browser:await browser.close()
        finally:proxy.close();await proxy.wait_closed()
    asyncio.run(run())
