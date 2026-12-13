"""Host-only Playwright routing. Requires a bounded, isolated browser worker.

No request uses continue_, fallback or route.fetch: HTTPS is resolved, pinned
and fetched once by BrowserNetwork. Source content stays in a sandboxed frame.
"""
import asyncio
import time
from collections import Counter
from urllib.parse import urlsplit

from .browser_network import BrowserNetwork, BrowserNetworkPolicy, BrowserRequest, authorize, MAX_IN_FLIGHT, MAX_REQUESTS
from .errors import ConnectorError
from .browser_secrets import SessionSecrets
from .browser_container import BrowserContainer
from .browser_responses import DocumentResponses


SANDBOX='sandbox allow-scripts allow-same-origin allow-forms'


def _response_headers(pairs,*,document=False):
    result = {}
    for name, value in pairs:
        # Chromium's Playwright driver splits newline-separated Set-Cookie into
        # distinct headers. Commas would corrupt Expires and cookie boundaries.
        separator = '\n' if name == 'set-cookie' else ', '
        result[name] = result[name] + separator + value if name in result else value
    if document:
        # A second policy is enforced in addition to every source policy. Do
        # not append a duplicate sandbox directive to one policy (first wins).
        # This blocks popups/downloads in addition to the container's iframe
        # sandbox. Untrusted content never becomes the top-level document.
        prior=result.get('content-security-policy')
        result['content-security-policy']=(prior+', ' if prior else '')+SANDBOX
    return result


class BrowserRoutes:
    """One isolated context, one root page; no raw request in guest diagnostics.

    The caller must kill the worker/browser tree on an unresponsive close or
    blocked DNS/HTTP call before releasing its encrypted-session lease.
    """
    def __init__(self, policy, *, interactive, network, deadline, cancel):
        self.transport = BrowserNetwork(policy, interactive=interactive, network=network)
        self.deadline, self.cancel = deadline, cancel
        self.context = self.page = None
        self.source=None
        self.container=None
        self.closed = False
        self.error = None
        self.attempts = 0
        self.denied = Counter()
        self._slots = asyncio.Semaphore(MAX_IN_FLIGHT)
        self.secrets = SessionSecrets()
        self.responses=DocumentResponses()
        self._local_storage={}

    @classmethod
    async def create(cls, browser, policy, *, interactive=False, network=None,
                     storage=None, deadline, cancel):
        # Only the fixed signed policy is accepted here, never a guest URL or
        # a guest-supplied storage state. Validation precedes browser creation.
        checked = BrowserNetworkPolicy.model_validate(policy)
        saved = None
        if storage is not None:
            custody = checked.storage_policy()
            if custody is None:
                if storage != {'cookies': [], 'origins': []}:
                    raise ConnectorError('INPUT')
            else:
                saved = custody.storage(storage)
        self = cls(checked, interactive=interactive, network=network, deadline=deadline, cancel=cancel)
        self.container=BrowserContainer(checked)
        try:
            if saved is not None:
                self.secrets.storage(saved)
                self._local_storage.update((o['origin'],o['localStorage']) for o in saved['origins'])
            self.check()
            self.context = await browser.new_context(storage_state=saved, accept_downloads=False,
                service_workers='block', locale='zh-CN')
            # Both handlers exist before any source page/script can execute.
            await self.context.route('**/*', self._route)
            await self.context.route_web_socket('**/*', self._socket)
            self.page = await self.context.new_page()
            self.page.on('download', self._download)
            self.page.on('framenavigated',self._navigated)
            # Register before source navigation: Playwright intercepts the
            # chooser instead of allowing a native file-selection window.
            self.page.on('filechooser',lambda chooser:self._stop('AUTHORIZATION'))
            self.context.on('page', self._popup)
            self.context.on('serviceworker', self._service_worker)
            self.context.on('close', lambda *args: self._stop('CANCELLED'))
            await self.page.goto(self.container.url,wait_until='domcontentloaded',
                timeout=max(1,min(20000,int((deadline-time.monotonic())*1000))))
            self.source=self.page.frame(name=self.container.name)
            if self.source is None:raise ConnectorError('COMPATIBILITY')
            self.check()
            return self
        except BaseException as exc:
            await self.close()
            if isinstance(exc, (ConnectorError, asyncio.CancelledError)):
                raise
            raise ConnectorError('UNAVAILABLE') from None

    def _stop(self, code):
        self.error = self.error or code
        self.transport.close()

    def check(self):
        if self.closed or self.cancel.is_set():
            raise ConnectorError('CANCELLED')
        if time.monotonic() >= self.deadline:
            raise ConnectorError('TIMEOUT')
        if self.error:
            raise ConnectorError(self.error)
        if self.source is not None and (self.page.url!=self.container.url or self.source.is_detached()
                or self.source.parent_frame!=self.page.main_frame):raise ConnectorError('SOURCE_CHANGED')

    async def navigate(self,url,*,timeout):
        self.check()
        self.responses.navigate()
        try:
            result=await self.source.goto(url,wait_until='domcontentloaded',timeout=timeout)
        except Exception:
            self.check()
            raise ConnectorError('SOURCE_CHANGED') from None
        self.check()
        return result

    def _navigated(self,frame):
        if frame==self.source:self.responses.navigate()

    async def _abort(self, route):
        try:
            await route.abort('blockedbyclient')
        except Exception:
            pass  # A closed page/context is already unable to reach upstream.

    async def _route(self, route):
        try:
            self.check()
            request = route.request
            # request.frame throws for service-worker requests. Reject before
            # touching it, and before reading headers or resolving a target.
            if request.service_worker is not None:
                raise ConnectorError('AUTHORIZATION')
            frame = request.frame
            if frame.page != self.page:
                raise ConnectorError('AUTHORIZATION')
            if frame==self.page.main_frame:
                if (self.container.booting and request.url==self.container.url and request.method=='GET'
                        and request.resource_type=='document'):
                    self.container.booting=False
                    await route.fulfill(status=200,headers=self.container.headers(),body=self.container.body)
                    return
                self._stop('SOURCE_CHANGED')
                raise ConnectorError('AUTHORIZATION')
            ancestor=frame
            for _ in range(32):
                if ancestor==self.source:break
                ancestor=ancestor.parent_frame
                if ancestor is None:raise ConnectorError('AUTHORIZATION')
            else:raise ConnectorError('AUTHORIZATION')
            self.attempts += 1
            if self.attempts > MAX_REQUESTS:raise ConnectorError('LIMIT')
            policy=BrowserNetworkPolicy.model_validate_json(self.transport._policy)
            tickets=(self.responses.requested(policy,request.url)
                if frame==self.source and request.resource_type in ('xhr','fetch') else {})
            async with self._slots:
                self.check()
                message = BrowserRequest(url=request.url, method=request.method,
                    resource=request.resource_type, headers=await request.all_headers(),
                    body=request.post_data_buffer or b'', child_frame=frame != self.source)
                # Header declarations are fixed at construction. Values never
                # leave this guard, including earlier values after rotation.
                name,rule,_=authorize(policy,message,interactive=self.transport.interactive)
                ticket=tickets.get(name)
                names={name for rule in policy.rules.values() for name in rule.credential_headers}
                self.secrets.headers(message.headers.items(),credential_headers=names)
                result = await asyncio.to_thread(self.transport.acquire, message,
                    deadline=self.deadline, cancel=self.cancel)
                self.check()
                self.secrets.headers(result.headers,response=True)
                await route.fulfill(status=result.status, headers=_response_headers(result.headers,document=request.resource_type=='document'), body=result.body)
                if ticket is not None:self.responses.finished(name,ticket,successful=result.status==200)
        except BaseException as exc:
            code = exc.code if isinstance(exc, ConnectorError) else 'CANCELLED' if isinstance(exc, asyncio.CancelledError) else 'HTTP'
            self.denied[code] += 1
            if code in ('LIMIT', 'TIMEOUT', 'CANCELLED'):
                self._stop(code)
            await self._abort(route)
            if isinstance(exc, asyncio.CancelledError):
                raise

    async def _socket(self, socket):
        # Never connect_to_server, including during interactive login.
        self.denied['websocket'] += 1
        await socket.close(code=1008, reason='Connector policy')

    async def _download(self, download):
        self.denied['download'] += 1
        await download.cancel()

    async def _popup(self, page):
        if page != self.page:
            self.denied['popup'] += 1
            await page.close()

    async def _service_worker(self, worker):
        # Defense in depth; this event must not occur with SW disabled. Failure
        # invalidates the run instead of allowing an unobserved channel.
        self._stop('AUTHORIZATION')
        await self.close()

    async def storage_state(self):
        """Read cookies/local storage without Playwright's temporary tabs.

        storage_state() visits iframe origins in a hidden helper page. In a
        headed browser those pages can flash in the tab strip on every DOM
        acquisition. CDP reads the same host-only state in this existing page;
        restored/previously observed origins remain included across navigation.
        Custody and export validation still run on the resulting state.
        """
        self.check()
        cdp=None
        try:
            cookies=await self.context.cookies()
            cdp=await self.context.new_cdp_session(self.page)
            tree=(await cdp.send('Page.getFrameTree'))['frameTree']
            pending=[tree];count=0;active=set()
            while pending:
                node=pending.pop();count+=1
                if count>1000:raise ConnectorError('LIMIT')
                origin=node['frame'].get('securityOrigin','')
                if urlsplit(origin).scheme in ('http','https'):
                    active.add(origin)
                pending.extend(node.get('childFrames',[]))
            if len(active | self._local_storage.keys())>30:raise ConnectorError('LIMIT')
            for origin in sorted(active):
                self.check()
                reply=await cdp.send('DOMStorage.getDOMStorageItems',{
                    'storageId':{'securityOrigin':origin,'isLocalStorage':True}})
                entries=reply['entries']
                if len(entries)>2000:raise ConnectorError('LIMIT')
                self._local_storage[origin]=[{'name':key,'value':value} for key,value in entries]
            # An origin without a frame cannot mutate local storage in this
            # one-page context (popups and service workers remain blocked).
            origins=[{'origin':origin,'localStorage':entries}
                for origin,entries in sorted(self._local_storage.items()) if entries]
            self.check()
            return {'cookies':cookies,'origins':origins}
        except ConnectorError:raise
        except Exception:raise ConnectorError('SOURCE_CHANGED') from None
        finally:
            if cdp is not None:
                try:await cdp.detach()
                except Exception:pass  # The owning worker still closes its page/context.

    async def capture_secrets(self):
        self.check()
        try:self.secrets.storage(await self.storage_state())
        except ConnectorError:raise
        except Exception:raise ConnectorError('SOURCE_CHANGED') from None
        self.check()

    async def export(self, data):
        await self.capture_secrets()
        return self.secrets.check(data)

    async def close(self):
        self.closed = True
        self.transport.close()
        self.secrets.close()
        self._local_storage.clear()
        if self.context is not None:
            try:
                await self.context.close()
            except Exception:
                # The caller must confirm process-tree termination. Do not hide
                # a failed close and let a second task reuse this session.
                raise ConnectorError('BUSY') from None
            self.context = None
