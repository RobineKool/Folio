"""Ordinary storage reads in an isolated Edge; no live site or personal state."""
import asyncio
import os
import threading
import time

import pytest

from backend.connector_v3.browser_process import deny_connection,launch_options
from backend.connector_v3.browser_routes import BrowserRoutes
from backend.connector_v3.browser_sessions import StoragePolicy

pytestmark=pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in ordinary storage fixture in a fresh headless Edge')


def test_existing_frame_storage_matches_driver_without_creating_helper_tabs():
    async def run():
        from playwright.async_api import async_playwright
        server=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        try:
            async with async_playwright() as p:
                browser=await p.chromium.launch(**launch_options(
                    'http://127.0.0.1:'+str(server.sockets[0].getsockname()[1]),interactive=False))
                try:
                    context=await browser.new_context()
                    async def respond(route):
                        body=('<iframe src="https://source.example.test/assets"></iframe>'
                            if route.request.url.startswith('https://container.example.test/')
                            else '<script>localStorage.setItem("theme","blue")</script><p>Ordinary fixture</p>')
                        await route.fulfill(status=200,content_type='text/html',body=body)
                    await context.route('**/*',respond)
                    page=await context.new_page();await page.goto('https://container.example.test/')
                    source=page.frame(url='https://source.example.test/assets');assert source
                    await source.wait_for_selector('p')
                    expected=await context.storage_state()
                    assert expected['origins']==[{'origin':'https://source.example.test',
                        'localStorage':[{'name':'theme','value':'blue'}]}]
                    router=BrowserRoutes({'rules':{'page':{'purpose':'Ordinary local fixture',
                        'origin':'https://source.example.test','path':'/assets','resources':['document'],
                        'mime_types':['text/html']}}},interactive=False,network=None,
                        deadline=time.monotonic()+30,cancel=threading.Event())
                    router.context=context;router.page=page
                    dev=await browser.new_browser_cdp_session()
                    await dev.send('Target.setDiscoverTargets',{'discover':True})
                    created=[];dev.on('Target.targetCreated',lambda e:created.append(e['targetInfo']['type']))
                    for _ in range(3):
                        state=await router.storage_state()
                        assert state==expected
                        assert StoragePolicy(('https://source.example.test',),('source.example.test',)).storage(state)==expected
                        await router.capture_secrets()
                        assert router.secrets.check({'items':[{'name':'Ordinary fund','value':'12.00'}]})
                    assert created==[] and context.pages==[page]
                    # Prior origins must remain included after the frame moves.
                    await source.goto('https://next.example.test/assets');await source.wait_for_selector('p')
                    state=await router.storage_state()
                    assert {o['origin'] for o in state['origins']}=={
                        'https://source.example.test','https://next.example.test'}
                    assert all(o['localStorage']==[{'name':'theme','value':'blue'}] for o in state['origins'])
                    assert created==[]
                    # A normal public-resource preference is not part of the
                    # connection's saved login state, and never widens replay.
                    await context.add_cookies([{'name':'theme','value':'blue',
                        'url':'https://static.example.test/'}])
                    state=await router.storage_state()
                    policy=StoragePolicy(('https://source.example.test',),('source.example.test',))
                    from backend.connector_v3.errors import ConnectorError
                    with pytest.raises(ConnectorError,match='INPUT'):policy.storage(state)
                    captured=policy.capture(state)
                    assert captured==expected
                    assert policy.storage(captured)==expected
                    assert state['cookies'] and len(state['origins'])==2
                    await router.close()
                finally:await browser.close()
        finally:server.close();await server.wait_closed()
    asyncio.run(run())
