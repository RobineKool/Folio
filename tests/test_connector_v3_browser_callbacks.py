"""Synthetic same-origin login callback inside the protected source container."""
import asyncio
import os
import threading
import time

import httpx
import pytest

from backend.connector_v3 import browser_network
from backend.connector_v3.browser_routes import BrowserRoutes
from backend.connector_v3.browser_process import launch_options,deny_connection
from backend.connector_v3.errors import ConnectorError
from backend import network as settings
from backend.adapters import network as shared

REAL_CLIENT=httpx.Client
POLICY={'rules':{
    'page':{'purpose':'Synthetic parent callback','origin':'https://account.example.test','path':'/assets','resources':['document'],'mime_types':['text/html']},
    'query':{'purpose':'Synthetic source query','origin':'https://account.example.test','path':'/data','resources':['fetch'],'mime_types':['application/json']},
    'child':{'purpose':'Synthetic child callback','origin':'https://account.example.test','path':'/child','resources':['document'],'frames':'child','mime_types':['text/html']}}}


@pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in synthetic callback test; no actual QR/login or personal state')
def test_same_origin_child_reloads_its_source_parent_without_navigating_container_or_reusing_query_state(monkeypatch):
    async def run():
        from playwright.async_api import async_playwright
        count={'parent':0,'child':0,'query':0}
        def remote(request):
            if request.url.path=='/assets':
                count['parent']+=1
                query="<script>fetch('/data')</script>" if count['parent']==1 else ''
                text='<body><div id="generation">'+str(count['parent'])+'</div><iframe src="/child"></iframe>'+query+'</body>'
            elif request.url.path=='/data':
                count['query']+=1
                return httpx.Response(200,content=b'{}',headers={'Content-Type':'application/json'})
            else:
                count['child']+=1
                text='''<script>
                    try{void top.document.body;window.syntheticOuterDenied=false;}catch{window.syntheticOuterDenied=true;}
                    const timer=setInterval(()=>{if(parent.syntheticAllowReload){clearInterval(timer);parent.location.reload();}},30);
                    </script>'''
            return httpx.Response(200,content=text.encode(),headers={'Content-Type':'text/html; charset=utf-8'})
        monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:REAL_CLIENT(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        try:
            async with async_playwright() as p:
                browser=await p.chromium.launch(**launch_options('http://127.0.0.1:'+str(proxy.sockets[0].getsockname()[1]),interactive=False))
                router=None
                try:
                    router=await BrowserRoutes.create(browser,POLICY,deadline=time.monotonic()+25,cancel=threading.Event())
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    await router.source.locator('iframe').wait_for()
                    for _ in range(100):
                        try:router.responses.require(['query']);break
                        except ConnectorError:await asyncio.sleep(.025)
                    router.responses.require(['query'])
                    await router.source.child_frames[0].wait_for_function('window.syntheticOuterDenied===true',timeout=10000)
                    assert await router.source.child_frames[0].evaluate('window.syntheticOuterDenied') is True
                    generation=router.responses.generation
                    await router.source.evaluate('window.syntheticAllowReload=true')
                    await router.source.locator('#generation').filter(has_text='2').wait_for(timeout=10000)
                    assert router.responses.generation>generation
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):router.responses.require(['query'])
                    assert router.page.url==router.container.url and len(router.context.pages)==1
                    assert count['parent']==2 and count['query']==1
                    router.check()
                finally:
                    if router:await router.close()
                    await browser.close()
        finally:proxy.close();await proxy.wait_closed()
    asyncio.run(run())
