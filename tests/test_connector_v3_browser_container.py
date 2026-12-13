"""Cross-origin container and a real, temporary external-protocol canary.

No personal browser profile or protocol association is reused. The opt-in test
creates one random HKCU URL scheme whose handler writes a synthetic arrival;
it proves both Windows and browser launch controls, then deletes that exact key.
"""
import asyncio
import json
import os
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest

from backend.connector_v3.browser_container import BrowserContainer,SANDBOX
from backend.connector_v3.browser_network import BrowserNetworkPolicy
from backend.connector_v3.browser_process import launch_options,deny_connection
from backend.connector_v3.browser_routes import BrowserRoutes
from backend.connector_v3.errors import ConnectorError

POLICY={'storage_origins':['https://account.example.test'],'cookie_domains':['account.example.test'],
    'rules':{'page':{'purpose':'Synthetic protocol probe','origin':'https://account.example.test','path':'/assets',
        'resources':['document'],'credentials':True,'mime_types':['text/html']}}}
REAL_CLIENT=httpx.Client


def test_container_is_distinct_origin_same_site_static_and_never_allows_escape():
    policy=BrowserNetworkPolicy.model_validate(POLICY)
    first=BrowserContainer(policy);second=BrowserContainer(policy)
    parsed=urlsplit(first.url)
    assert parsed.scheme=='https' and parsed.hostname.endswith('.account.example.test')
    assert parsed.hostname!='account.example.test' and first.url!=second.url
    assert b'<script' not in first.body and SANDBOX=='allow-scripts allow-same-origin allow-forms'
    assert 'allow-top-navigation' not in SANDBOX and 'allow-popups' not in SANDBOX and 'allow-downloads' not in SANDBOX
    assert first.headers()['referrer-policy']=='no-referrer' and first.headers()['cache-control']=='no-store'
    assert first.headers()['content-security-policy'].endswith('sandbox '+SANDBOX)
    assert first.url not in repr(first) and first.name not in repr(first)


def test_container_rejects_missing_main_document_or_unrepresentable_host():
    p=BrowserNetworkPolicy.model_validate(POLICY)
    p.rules['page'].frames='child'
    with pytest.raises(ConnectorError,match='OPERATION'):BrowserContainer(p)
    p.rules['page'].frames='main';p.rules['page'].origin='https://'+'.'.join(['a'*60]*4)+'.test'
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):BrowserContainer(p)


@contextmanager
def registered_probe(directory):
    import winreg
    scheme='folio-connector-test-'+secrets.token_hex(16)
    key='Software\\Classes\\'+scheme
    try:winreg.OpenKey(winreg.HKEY_CURRENT_USER,key)
    except FileNotFoundError:pass
    else:pytest.fail('Synthetic protocol key must not already exist')
    marker=directory/'arrivals.txt';helper=directory/'handler.py'
    helper.write_text('from pathlib import Path\nimport sys\n'+
        'assert sys.argv[1].startswith('+repr(scheme+'://')+')\n'+
        'with Path('+repr(str(marker))+').open("a") as f:f.write("synthetic-arrival\\n")\n',encoding='utf-8')
    def count():return len(marker.read_text().splitlines()) if marker.exists() else 0
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,key) as reg:
            winreg.SetValueEx(reg,'',0,winreg.REG_SZ,'URL:Folio temporary synthetic protocol probe')
            winreg.SetValueEx(reg,'URL Protocol',0,winreg.REG_SZ,'')
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,key+'\\shell\\open\\command') as reg:
            winreg.SetValueEx(reg,'',0,winreg.REG_SZ,
                '"'+str(Path(sys.executable).with_name('pythonw.exe'))+'" "'+str(helper)+'" "%1"')
        yield scheme,count
    finally:
        # Only this test's random, previously absent scheme and known children.
        for suffix in ('\\shell\\open\\command','\\shell\\open','\\shell',''):
            try:winreg.DeleteKey(winreg.HKEY_CURRENT_USER,key+suffix)
            except FileNotFoundError:pass
        with pytest.raises(FileNotFoundError):winreg.OpenKey(winreg.HKEY_CURRENT_USER,key)


@pytest.mark.parametrize('headless',[True,False],ids=['headless','visible'])
@pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in synthetic Edge/Windows protocol registration; no personal profile or data')
def test_registered_protocol_launches_in_positive_controls_but_not_production_container(tmp_path,monkeypatch,headless):
    from backend.connector_v3 import browser_network
    from backend import network as settings
    from backend.adapters import network as shared
    async def wait_for_count(count,expected):
        for _ in range(100):
            if count()==expected:return
            await asyncio.sleep(.05)
        assert count()==expected,'Synthetic registered handler did not arrive'
    async def run(scheme,count):
        from playwright.async_api import async_playwright
        os.startfile(scheme+'://windows-positive')
        await wait_for_count(count,1)
        # A throwaway profile pre-authorizes only our fake source + fake scheme,
        # so the browser positive control launches without an OS-app prompt.
        # This is never a production profile or a bypass in the driver.
        profile=tmp_path/'synthetic-profile';(profile/'Default').mkdir(parents=True)
        (profile/'Default'/'Preferences').write_text(json.dumps({'protocol_handler':{
            'allowed_origin_protocol_pairs':{'https://account.example.test':{scheme:True}}}}),encoding='utf-8')
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        context=router=None;phase='positive';failure=None
        try:
            async with async_playwright() as p:
                options=launch_options('http://127.0.0.1:'+str(proxy.sockets[0].getsockname()[1]),interactive=not headless)
                context=await p.chromium.launch_persistent_context(str(profile),**options)
                raw=await context.browser.new_context(service_workers='block')
                await raw.route('**/*',lambda r:r.fulfill(status=200,content_type='text/html',body=
                    '<title>Synthetic protocol positive control</title><a id="positive" href="'+scheme+'://browser-positive">Synthetic control</a>'))
                page=await raw.new_page();await page.goto('https://account.example.test/assets')
                await page.locator('#positive').click();await wait_for_count(count,2)
                await raw.close()
                seen=[]
                html='''<!doctype html><meta charset="utf-8"><title>Synthetic protected protocol probe</title>
                <a id="direct" href="SCHEME://direct">direct</a>
                <a id="top" target="_top" href="SCHEME://top">top</a>
                <a id="popup" target="_blank" href="SCHEME://popup">popup</a>
                <button id="assign" onclick="location.assign('SCHEME://assign')">assign</button>
                <button id="parent" onclick="try{parent.location='SCHEME://parent'}catch{window.parentBlocked=true}">parent</button>
                <button id="nested" onclick="document.getElementById('child').src='SCHEME://nested'">nested</button>
                <input id="upload" type="file"><iframe id="child"></iframe><script>
                try{parent.document.body.textContent='ESCAPED'}catch{window.crossOriginParent=true}
                </script>'''.replace('SCHEME',scheme)
                def remote(request):
                    assert request.url.host=='93.184.216.34' and request.url.path=='/assets'
                    seen.append(request)
                    return httpx.Response(200,content=html.encode(),headers=[('Content-Type','text/html'),
                        ('Set-Cookie','same_site=SYNTHETIC-LAX; Path=/; Secure; HttpOnly; SameSite=Lax')])
                monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:REAL_CLIENT(
                    transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
                monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
                monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
                blocked=[]
                for control in ('direct','top','popup','assign','parent','nested','upload'):
                    # Never recover/retry after the hostile navigation. It can
                    # leave Chromium with a provisional frame navigation; the
                    # production task correctly stops on SOURCE_CHANGED there.
                    # Each independent attack gets a fresh production context.
                    phase='container:'+control
                    router=await BrowserRoutes.create(context.browser,POLICY,interactive=not headless,
                        deadline=time.monotonic()+25,cancel=threading.Event())
                    router.page.on('console',lambda msg:blocked.append('blocked by sandbox' in msg.text))
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    assert seen[-1].headers['cookie']=='same_site=SYNTHETIC-LAX'
                    assert await router.source.evaluate('window.crossOriginParent') is True
                    phase='click:'+control
                    await router.source.locator('#'+control).click(no_wait_after=True,timeout=3000)
                    await asyncio.sleep(.1)
                    assert count()==2 and router.page.url==router.container.url
                    assert len(router.context.pages)==1
                    if control=='upload':
                        for _ in range(30):
                            if router.error:break
                            await asyncio.sleep(.05)
                        assert router.error=='AUTHORIZATION'
                        assert await router.source.locator('#upload').evaluate('(input)=>input.files.length')==0
                    else:assert not router.transport.closed
                    # The one-shot wrapper never reaches upstream or consumes
                    # the signed source request budget.
                    assert router.transport.requests==2 and not router.container.booting
                    assert {c['name'] for c in (await router.context.storage_state())['cookies']}=={'same_site'}
                    await router.close();router=None
                await asyncio.sleep(.8)
                assert count()==2 and any(blocked) and len(seen)==14
                await context.close();context=None
        except BaseException as exc:
            failure=exc
            print({'phase':phase,'failure_type':type(exc).__name__,'arrivals':count()})
            raise
        finally:
            try:
                if router:
                    try:await router.close()
                    except ConnectorError:
                        if failure is None:raise
            finally:
                if context:
                    try:await context.close()
                    except Exception:
                        if failure is None:raise
                proxy.close();await proxy.wait_closed()
    with registered_probe(tmp_path) as (scheme,count):asyncio.run(run(scheme,count))
