"""Context routing contracts with synthetic cookies and fake async Playwright."""
import asyncio
import threading
import time

import pytest

from backend.connector_v3 import browser_routes as routing
from backend.connector_v3.browser_network import BrowserResponse
from backend.connector_v3.errors import ConnectorError


POLICY = {'rules': {'page': {'purpose': 'Synthetic public account page',
    'origin': 'https://account.example.test', 'path': '/assets',
    'resources': ['document'], 'mime_types': ['text/html']}}}


class Frame:
    def __init__(self, page,parent=None): self.page = page;self.parent_frame=parent
    def is_detached(self):return False


class Page:
    def __init__(self,context=None):
        self.events = {}; self.closed = False
        self.main_frame = Frame(self)
        self.context=context;self.url='about:blank';self.source=Frame(self,self.main_frame)
    def on(self, name, callback): self.events[name] = callback
    async def close(self): self.closed = True
    async def goto(self,url,**kw):
        request=Request(self.main_frame);request.url=url
        route=Route(request);await self.context.http(route)
        assert not route.aborted and route.result
        self.url=url;self.context.calls.append('bootstrap')
    def frame(self,*,name):return self.source


class Context:
    def __init__(self): self.events = {}; self.calls = []; self.closed = False
    async def route(self, pattern, callback): self.calls.append('http'); self.http = callback
    async def route_web_socket(self, pattern, callback): self.calls.append('websocket'); self.socket = callback
    async def new_page(self): self.calls.append('page'); self.page = Page(self); return self.page
    def on(self, name, callback): self.events[name] = callback
    async def close(self): self.closed = True


class Browser:
    def __init__(self): self.context = Context(); self.options = None
    async def new_context(self, **options): self.options = options; return self.context


class Request:
    service_worker = None
    url = 'https://account.example.test/assets'
    method = 'GET'
    resource_type = 'document'
    post_data_buffer = None
    def __init__(self, frame): self.frame = frame; self.headers_read = False
    async def all_headers(self): self.headers_read = True; return {'Cookie': 'SYNTHETIC-PRIVATE'}


class Route:
    def __init__(self, request): self.request = request; self.result = None; self.aborted = False
    async def abort(self, reason): self.aborted = True
    async def fulfill(self, **values): self.result = values
    async def continue_(self, **kw): pytest.fail('Chromium must not connect upstream')
    async def fallback(self, **kw): pytest.fail('Fallback could bypass host authorization')
    async def fetch(self, **kw): pytest.fail('Chromium must not resolve/follow redirects')


async def create(policy=POLICY,**kw):
    browser = Browser()
    router = await routing.BrowserRoutes.create(browser, policy, deadline=time.monotonic()+10,
        cancel=kw.pop('cancel', threading.Event()), **kw)
    return browser, router


def test_context_blocks_service_workers_and_downloads_and_installs_routes_before_page():
    async def run():
        browser, router = await create()
        assert browser.options == {'storage_state': None, 'accept_downloads': False,
            'service_workers': 'block', 'locale': 'zh-CN'}
        assert browser.context.calls == ['http', 'websocket', 'page','bootstrap']
        await router.close()
        assert browser.context.closed and router.transport.closed
    asyncio.run(run())


def test_popup_first_request_and_service_worker_are_rejected_before_headers_or_transport(monkeypatch):
    async def run():
        browser, router = await create()
        monkeypatch.setattr(router.transport, 'acquire', lambda *a, **k: pytest.fail('Forbidden channel reached HTTPS'))
        popup = Page()
        for frame, sw in ((popup.main_frame, None), (None, object())):
            req = Request(frame); req.service_worker = sw
            route = Route(req)
            await browser.context.http(route)
            assert route.aborted and not req.headers_read and route.result is None
        await browser.context.events['page'](popup)
        assert popup.closed and router.denied['AUTHORIZATION'] == 2
        await router.close()
    asyncio.run(run())


def test_only_host_response_is_fulfilled_preserving_duplicate_cookie_boundaries(monkeypatch):
    async def run():
        import copy
        policy=copy.deepcopy(POLICY);policy['rules']['page']['frames']='any'
        browser, router = await create(policy)
        seen = []
        def acquire(req, **limits):
            seen.append(req)
            return BrowserResponse('page', 200, (('content-type', 'text/html'),
                ('set-cookie', 'a=SYNTHETIC; Expires=Wed, 01 Jan 2031 00:00:00 GMT'),
                ('set-cookie', 'b=SYNTHETIC'), ('cache-control', 'private'), ('cache-control', 'no-store')), b'safe')
        monkeypatch.setattr(router.transport, 'acquire', acquire)
        route = Route(Request(router.source)); await browser.context.http(route)
        assert not route.aborted and route.result['body'] == b'safe'
        assert route.result['headers']['set-cookie'].split('\n') == [
            'a=SYNTHETIC; Expires=Wed, 01 Jan 2031 00:00:00 GMT', 'b=SYNTHETIC']
        assert route.result['headers']['cache-control'] == 'private, no-store'
        assert route.result['headers']['content-security-policy']=='sandbox allow-scripts allow-same-origin allow-forms'
        assert seen[0].headers == {'Cookie': 'SYNTHETIC-PRIVATE'} and not seen[0].child_frame
        child = Frame(router.page,router.source)
        await browser.context.http(Route(Request(child)))
        assert seen[1].child_frame
        await router.close()
    asyncio.run(run())


def test_document_sandbox_is_an_additional_policy_and_does_not_replace_source_restrictions():
    from backend.connector_v3.browser_routes import _response_headers,SANDBOX
    source="default-src 'self'; sandbox allow-scripts"
    assert _response_headers([('content-security-policy',source)],document=True)['content-security-policy']==source+', '+SANDBOX
    assert 'content-security-policy' not in _response_headers([('content-type','application/json')])


def test_cancellation_during_https_discards_late_response_without_fulfillment(monkeypatch):
    async def run():
        cancel = threading.Event(); browser, router = await create(cancel=cancel)
        def acquire(*a, **k):
            cancel.set()
            return BrowserResponse('page', 200, (), b'MUST-NOT-RETURN')
        monkeypatch.setattr(router.transport, 'acquire', acquire)
        route = Route(Request(router.source)); await browser.context.http(route)
        assert route.aborted and route.result is None
        assert router.error == 'CANCELLED' and router.transport.closed
        await router.close()
    asyncio.run(run())


def test_queue_is_bounded_and_transport_concurrency_never_exceeds_four(monkeypatch):
    async def run():
        browser, router = await create()
        active = peak = 0; guard = threading.Lock(); started = threading.Event(); release = threading.Event()
        def acquire(*a, **k):
            nonlocal active, peak
            with guard:
                active += 1; peak = max(peak, active)
                if active == 4: started.set()
            assert release.wait(3)
            with guard: active -= 1
            return BrowserResponse('page', 200, (), b'safe')
        monkeypatch.setattr(router.transport, 'acquire', acquire)
        routes = [Route(Request(router.source)) for _ in range(12)]
        tasks = [asyncio.create_task(browser.context.http(route)) for route in routes]
        assert await asyncio.to_thread(started.wait, 3)
        release.set(); await asyncio.gather(*tasks)
        assert peak == 4 and all(route.result for route in routes)
        router.attempts = routing.MAX_REQUESTS
        excess = Route(Request(router.source)); await browser.context.http(excess)
        assert excess.aborted and not excess.request.headers_read and router.error == 'LIMIT'
        await router.close()
    asyncio.run(run())


def test_background_channels_are_closed_without_connecting_upstream():
    async def run():
        browser, router = await create()
        class Socket:
            async def close(self, **kw): self.closed = kw
            def connect_to_server(self): pytest.fail('WebSocket upstream forbidden')
        class Download:
            async def cancel(self): self.cancelled = True
        socket = Socket(); download = Download()
        await browser.context.socket(socket); await router.page.events['download'](download)
        assert socket.closed['code'] == 1008 and download.cancelled
        await browser.context.events['serviceworker'](object())
        assert browser.context.closed and router.error == 'AUTHORIZATION'
    asyncio.run(run())


def test_file_chooser_is_intercepted_without_setting_files_or_returning_a_handle():
    async def run():
        _,router=await create()
        class Chooser:
            def set_files(self,*args):pytest.fail('Never expose or select a local file')
        router.page.events['filechooser'](Chooser())
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):router.check()
        assert router.transport.closed
        await router.close()
    asyncio.run(run())


def test_context_failure_and_failed_close_are_explicit_and_redacted():
    async def run():
        browser = Browser()
        async def bad(*a): raise RuntimeError('SYNTHETIC-SECRET')
        browser.context.route_web_socket = bad
        with pytest.raises(ConnectorError, match='UNAVAILABLE') as error:
            await routing.BrowserRoutes.create(browser, POLICY, deadline=time.monotonic()+10, cancel=threading.Event())
        assert browser.context.closed and 'SECRET' not in str(error.value)
        _, router = await create(); router.context.close = bad
        with pytest.raises(ConnectorError, match='BUSY'): await router.close()
        assert router.context is not None and router.transport.closed
    asyncio.run(run())


def test_undeclared_storage_and_cancelled_run_never_create_a_context():
    async def run():
        browser = Browser()
        with pytest.raises(ConnectorError, match='INPUT'):
            await routing.BrowserRoutes.create(browser, POLICY, storage={'cookies': ['PRIVATE'], 'origins': []},
                deadline=time.monotonic()+10, cancel=threading.Event())
        assert browser.options is None
        cancel = threading.Event(); cancel.set()
        with pytest.raises(ConnectorError, match='CANCELLED'):
            await routing.BrowserRoutes.create(browser, POLICY, deadline=time.monotonic()+10, cancel=cancel)
        assert browser.options is None
    asyncio.run(run())


def test_one_shot_container_document_and_sibling_frames_never_reach_upstream(monkeypatch):
    async def run():
        browser,router=await create()
        monkeypatch.setattr(router.transport,'acquire',lambda *a,**k:pytest.fail('Container/sibling reached upstream'))
        sibling=Frame(router.page,router.page.main_frame)
        req=Request(sibling);route=Route(req);await browser.context.http(route)
        assert route.aborted and not req.headers_read
        req=Request(router.page.main_frame);req.url=router.container.url
        route=Route(req);await browser.context.http(route)
        assert route.aborted and not req.headers_read and router.error=='SOURCE_CHANGED'
        assert router.attempts==0 and not router.container.booting
        await router.close()
    asyncio.run(run())


@pytest.mark.parametrize('change',['top_url','removed','parent'])
def test_container_or_source_frame_replacement_invalidates_reading(change):
    async def run():
        _,router=await create()
        if change=='top_url':router.page.url='https://account.example.test/assets'
        elif change=='removed':router.source.is_detached=lambda:True
        else:router.source.parent_frame=Frame(router.page)
        with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):router.check()
        await router.close()
    asyncio.run(run())
