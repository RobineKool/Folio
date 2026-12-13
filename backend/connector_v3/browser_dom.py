"""Bounded DOM observations and one-use controls in the private source frame."""
import asyncio
import secrets
import time

from ..adapters.package import canonical
from .browser_dom_script import SCRIPT
from .browser_network import BrowserRequest, authorize
from .browser_spec import BrowserDeclaration, BrowserWait, validate_operation
from .errors import ConnectorError
from .schema import configured, json_size


class BrowserDom:
    def __init__(self, router, declaration, cdp):
        self.router, self.cdp = router, cdp
        checked = BrowserDeclaration.model_validate(declaration)
        self._declaration = canonical(checked.model_dump(mode='json'))
        self.handles = {}
        self.document = self.world = None
        self.source = self.root = self.top = None
        self._methods = {}
        self._worlds = {}
        self._world_name = 'folio-connector-host-' + secrets.token_hex(16)
        self.epoch = None
        self.calls = 0
        self.loading = False

    @classmethod
    async def create(cls, router, declaration):
        self = cls(router, declaration, await router.context.new_cdp_session(router.page))
        self.cdp.on('Network.requestWillBeSent', self._request)
        self.cdp.on('Network.responseReceived', self._response)
        self.cdp.on('Network.loadingFinished', self._finished)
        self.cdp.on('Network.loadingFailed', self._finished)
        self.cdp.on('Page.frameStartedNavigating', self._navigating)
        self.cdp.on('Page.frameStoppedLoading', self._stopped_loading)
        self.cdp.on('Runtime.executionContextCreated', self._context_created)
        self.cdp.on('Runtime.executionContextDestroyed', self._context_destroyed)
        self.cdp.on('Runtime.executionContextsCleared', lambda event: self._worlds.clear())
        await self.cdp.send('Page.enable')
        await self.cdp.send('Network.enable')
        await self.cdp.send('Runtime.enable')
        tree=(await self.cdp.send('Page.getFrameTree'))['frameTree']
        self.top=tree['frame']['id']
        if getattr(router,'container',None) is not None:
            found=[child['frame'] for child in tree.get('childFrames',[]) if child['frame'].get('name')==router.container.name]
            if len(found)!=1:raise ConnectorError('COMPATIBILITY')
            self.root=found[0]['id']
        else:self.root=self.top
        return self

    def _context_created(self, event):
        context = event['context']
        if context.get('name') == self._world_name:
            self._worlds[context['id']] = context.get('uniqueId')

    def _context_destroyed(self, event):
        self._worlds.pop(event['executionContextId'], None)

    def _request(self, event):
        if len(self._methods) >= 400:
            self.router._stop('LIMIT'); return
        self._methods[event['requestId']] = event['request']['method']

    def _finished(self, event):
        self._methods.pop(event['requestId'], None)

    def _navigating(self, event):
        if event.get('frameId') == self.root:self.source = None;self.loading=True

    def _stopped_loading(self, event):
        if event.get('frameId') == self.root:self.loading=False

    def _response(self, event):
        if event.get('type') != 'Document' or event.get('frameId') != self.root: return
        self.source = None
        response = event['response']
        if (self._methods.get(event['requestId']) != 'GET' or not 200 <= response['status'] < 300
                or response.get('fromServiceWorker') or response.get('fromDiskCache')): return
        try:
            declaration = BrowserDeclaration.model_validate_json(self._declaration)
            authorize(declaration.network, BrowserRequest(url=response['url'], method='GET', resource='document'),
                interactive=self.router.transport.interactive)
            self.source = (self.root, event['loaderId'], response['url'])
        except Exception:
            pass  # An unproved navigation never becomes a DOM acquisition source.

    async def _frame(self, declaration, page_name):
        self.router.check()
        tree = await self.cdp.send('Page.getFrameTree')
        frame=self._selected_frame(tree)
        name, _, _ = authorize(declaration.network, BrowserRequest(url=frame['url'], method='GET', resource='document'),
            interactive=self.router.transport.interactive)
        if name != declaration.pages[page_name].rule: raise ConnectorError('START_PAGE')
        if self.source != (frame['id'], frame['loaderId'], frame['url']): raise ConnectorError('EVIDENCE')
        document = (frame['id'], frame['loaderId'])
        if document != self.document:
            self.handles.clear()
            self.document = self.world = None
            context = (await self.cdp.send('Page.createIsolatedWorld', {
                'frameId': frame['id'], 'worldName': self._world_name, 'grantUniveralAccess': False}))['executionContextId']
            world = self._worlds.get(context)
            if not world: raise ConnectorError('COMPATIBILITY')
            current=self._selected_frame(await self.cdp.send('Page.getFrameTree'))
            if (current['id'],current['loaderId'],current['url']) != (frame['id'],frame['loaderId'],frame['url']):
                raise ConnectorError('CONFLICT')
            self.document, self.epoch, self.world = document, secrets.token_hex(16), world
        return document

    def _selected_frame(self,tree):
        self.router.check()
        root=tree['frameTree']
        if root['frame']['id']!=self.top:raise ConnectorError('SOURCE_CHANGED')
        if self.root==self.top:return root['frame']
        found=[child['frame'] for child in root.get('childFrames',[]) if child['frame']['id']==self.root]
        if len(found)!=1:raise ConnectorError('SOURCE_CHANGED')
        return found[0]

    async def _call(self, command, spec, guards, bound):
        result = await self.cdp.send('Runtime.callFunctionOn', {
            'functionDeclaration': SCRIPT, 'uniqueContextId': self.world,
            'arguments': [{'value': value} for value in (command, spec, guards, bound)],
            'returnByValue': True, 'awaitPromise': False, 'userGesture': False})
        self.router.check()
        if 'exceptionDetails' in result: raise ConnectorError('SOURCE_CHANGED')
        value = result['result'].get('value')
        if not isinstance(value, dict) or set(value) not in ({'data'}, {'error'}): raise ConnectorError('SOURCE_CHANGED')
        if 'error' in value: raise ConnectorError(value['error'])
        json_size(value['data'], 4 * 1024 * 1024)
        return value['data']

    async def _wait(self, declaration, wait):
        until=time.monotonic()+wait.milliseconds/1000
        guards=[g.model_dump(mode='json') for g in declaration.pages[wait.page].guards]
        ready_since=None;ready_document=None
        while True:
            self.router.check()
            reason='INCOMPLETE'
            try:
                document=await self._frame(declaration,wait.page)
                await self._call('ready',{},guards,None)
                if declaration.pages[wait.page].responses:self.router.responses.require(declaration.pages[wait.page].responses)
                if await self._frame(declaration,wait.page)!=document:raise ConnectorError('CONFLICT')
                if ready_document!=document:ready_since=time.monotonic();ready_document=document
                if (time.monotonic()-ready_since)*1000>=wait.settle_ms:
                    return {'page':wait.page,'ready':True,'document':self.epoch}
            except ConnectorError as exc:
                ready_since=ready_document=None
                if exc.code=='LOGIN_REQUIRED':
                    if not self.router.transport.interactive:raise
                    reason=exc.code
                elif exc.code=='INCOMPLETE':pass
                elif exc.code in ('EVIDENCE','CONFLICT') and self.loading:pass
                else:raise
            remaining=until-time.monotonic()
            if remaining<=0:return {'page':wait.page,'ready':False,'reason':reason}
            await asyncio.sleep(min(.2,remaining))

    async def execute(self, operation, arguments):
        try:
            self.router.check()
            declaration = BrowserDeclaration.model_validate_json(self._declaration)
            try:
                validate_operation(declaration, operation)
                values = configured(operation.parameters, arguments)
            except Exception:
                raise ConnectorError('OPERATION') from None
            self.calls += 1
            if self.calls > 200: raise ConnectorError('LIMIT')
            capability = operation.capability
            if capability == 'browser.navigate': raise ConnectorError('OPERATION')
            if capability == 'browser.wait':return await self._wait(declaration,BrowserWait.model_validate(operation.spec))
            reading = capability == 'browser.read'
            name = operation.spec['view' if reading else 'control']
            spec = (declaration.views if reading else declaration.controls)[name]
            document = await self._frame(declaration, spec.page)
            guards = [g.model_dump(mode='json') for g in declaration.pages[spec.page].guards]
            bound = None
            command = 'read' if reading else 'bind' if capability == 'browser.controls' else capability.split('.')[1]
            if command in ('invoke', 'scroll'):
                handle = values['handle']
                bound = self.handles.pop(handle, None)
                if not bound or bound['control'] != name or bound['document'] != document:
                    raise ConnectorError('CONFLICT')
            if command in ('read','bind'):await self.router.capture_secrets()
            required=declaration.pages[spec.page].responses
            if required:
                # Evaluate login guards first: automatic expiry must remain
                # LOGIN_REQUIRED, rather than waiting for a query that cannot run.
                await self._call('ready',{},guards,None)
                self.router.responses.require(required)
            data = await self._call(command, spec.model_dump(mode='json'), guards, bound)
            if required:self.router.responses.require(required)
            # Synchronous DOM extraction is atomic. A document change while the
            # protocol reply is in flight invalidates it instead of mixing pages.
            if command in ('read', 'bind') and await self._frame(declaration, spec.page) != document:
                raise ConnectorError('CONFLICT')
            if reading:
                return await self.router.export({'page': spec.page, 'view': name, 'document': self.epoch, **data})
            if command == 'bind':
                if len(self.handles) >= 200: raise ConnectorError('LIMIT')
                if spec.target_page:
                    rule, _, _ = authorize(declaration.network, BrowserRequest(url=data['target'],method='GET',resource='document'),
                        interactive=self.router.transport.interactive)
                    if rule != declaration.pages[spec.target_page].rule: raise ConnectorError('AUTHORIZATION')
                handle = secrets.token_urlsafe(24)
                self.handles[handle] = {'control': name, 'document': document, **data}
                return await self.router.export({'controls': [{'handle': handle, 'label': spec.label}]})
            self.handles.clear()  # Actions invalidate all previously selected controls.
            return data
        except (ConnectorError, asyncio.CancelledError):
            raise
        except Exception:
            # CDP errors can contain URL, DOM snippets and page exceptions.
            raise ConnectorError('SOURCE_CHANGED') from None

    async def close(self):
        self.handles.clear()
        self._methods.clear()
        self._worlds.clear()
        self.source = None
        self._declaration = b''
        await self.cdp.detach()
