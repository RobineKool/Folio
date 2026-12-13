"""Synthetic CDP replies test host boundaries without a browser or user state."""
import asyncio
import copy
from types import SimpleNamespace

import pytest

from backend.connector_v3.browser_dom import BrowserDom
from backend.connector_v3.errors import ConnectorError
from test_connector_v3_browser_spec import declaration, operation


class CDP:
    def __init__(self):
        self.events = {}; self.calls = []; self.loader = 'doc1'
        self.url = 'https://account.example.test/assets'
        self.reply = {'result': {'value': {'data': {'items': [{'name':'AAA','amount':'12.30'}]}}}}
        self.embedded=False;self.missing=False
    def on(self, name, callback): self.events[name] = callback
    async def send(self, name, args=None):
        self.calls.append((name,args))
        if name=='Page.getFrameTree':
            content={'frame':{'id':'root','loaderId':self.loader,'url':self.url,'name':'host-source'}}
            return {'frameTree':{'frame':{'id':'outer','loaderId':'shell','url':'https://host.example.test'},
                'childFrames':[] if self.missing else [content]}} if self.embedded else {'frameTree':content}
        if name=='Page.createIsolatedWorld':
            self.events['Runtime.executionContextCreated']({'context':{'id':42,'uniqueId':'unique-'+self.loader,'name':args['worldName']}})
            return {'executionContextId':42}
        if name=='Runtime.callFunctionOn': return copy.deepcopy(self.reply)
        return {}
    async def detach(self): self.detached = True
    def acquired(self, *, method='GET', status=200, worker=False):
        self.events['Network.requestWillBeSent']({'requestId':'r1','request':{'method':method}})
        self.events['Network.responseReceived']({'requestId':'r1','type':'Document','frameId':'root','loaderId':self.loader,
            'response':{'url':self.url,'status':status,'fromServiceWorker':worker}})


async def driver(embedded=False):
    cdp=CDP();cdp.embedded=embedded
    class Router:
        context=SimpleNamespace(new_cdp_session=lambda page:None)
        page=None
        transport=SimpleNamespace(interactive=False)
        def check(self):
            if getattr(self,'stopped',False): raise ConnectorError('CANCELLED')
        def _stop(self, code): self.stopped=True
        async def capture_secrets(self):pass
        async def export(self,data):return data
    router=Router()
    if embedded:router.container=SimpleNamespace(name='host-source')
    async def session(page): return cdp
    router.context=SimpleNamespace(new_cdp_session=session)
    dom=await BrowserDom.create(router,declaration());cdp.acquired()
    return dom,cdp


def test_embedded_source_frame_is_selected_without_reading_or_falling_back_to_host_shell():
    async def run():
        dom,cdp=await driver(embedded=True)
        result=await dom.execute(operation('browser.read',view='assets'),{})
        assert result['items'][0]['amount']=='12.30' and dom.root=='root' and dom.top=='outer'
        assert next(args for name,args in cdp.calls if name=='Page.createIsolatedWorld')['frameId']=='root'
        cdp.missing=True
        with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):await dom.execute(operation('browser.read',view='assets'),{})
        await dom.close()
    asyncio.run(run())


def test_only_fixed_host_program_and_data_arguments_reach_private_world():
    async def run():
        dom,cdp=await driver()
        data=await dom.execute(operation('browser.read',view='assets'),{})
        assert data['items']==[{'name':'AAA','amount':'12.30'}] and data['page']=='account'
        call=next(args for name,args in cdp.calls if name=='Runtime.callFunctionOn')
        assert call['uniqueContextId']=='unique-doc1' and 'executionContextId' not in call
        assert call['returnByValue'] and not call['userGesture']
        assert call['arguments'][1]['value']['root']=='#assets'
        assert call['arguments'][0]['value']=='read' and call['arguments'][3]['value'] is None
        assert '#assets' not in call['functionDeclaration']
        await dom.close();assert cdp.detached and not dom.handles
    asyncio.run(run())


@pytest.mark.parametrize('method,status,worker',[('POST',200,False),('GET',403,False),('GET',200,True)])
def test_dom_needs_fresh_successful_main_document_acquisition(method,status,worker):
    async def run():
        dom,cdp=await driver();cdp.acquired(method=method,status=status,worker=worker)
        with pytest.raises(ConnectorError,match='EVIDENCE'):
            await dom.execute(operation('browser.read',view='assets'),{})
        assert not any(name=='Runtime.callFunctionOn' for name,args in cdp.calls)
    asyncio.run(run())


def test_cancel_source_error_and_cdp_exceptions_do_not_leak_page_data():
    async def run():
        dom,cdp=await driver();cdp.reply={'exceptionDetails':{'text':'PRIVATE-SYNTHETIC-TOKEN'}}
        with pytest.raises(ConnectorError,match='SOURCE_CHANGED') as exc:
            await dom.execute(operation('browser.read',view='assets'),{})
        assert 'PRIVATE' not in str(exc.value)
        cdp.reply={'result':{'value':{'error':'LOGIN_REQUIRED'}}}
        with pytest.raises(ConnectorError,match='LOGIN_REQUIRED'):
            await dom.execute(operation('browser.read',view='assets'),{})
        dom.router.stopped=True
        with pytest.raises(ConnectorError,match='CANCELLED'):
            await dom.execute(operation('browser.read',view='assets'),{})
    asyncio.run(run())


def test_replaced_document_and_wrong_control_invalidate_one_use_handles():
    async def run():
        dom,cdp=await driver();cdp.reply={'result':{'value':{'data':{'key':'node1','target':None}}}}
        selected=await dom.execute(operation('browser.controls',control='next'),{})
        handle=selected['controls'][0]['handle']
        assert 'node1' not in repr(selected)
        cdp.loader='doc2';cdp.acquired()
        with pytest.raises(ConnectorError,match='CONFLICT'):
            await dom.execute(operation('browser.invoke',control='next'),{'handle':handle})
        selected=await dom.execute(operation('browser.controls',control='next'),{})
        handle=selected['controls'][0]['handle'];cdp.reply={'result':{'value':{'data':{'performed':True}}}}
        assert await dom.execute(operation('browser.invoke',control='next'),{'handle':handle})=={'performed':True}
        with pytest.raises(ConnectorError,match='CONFLICT'):
            await dom.execute(operation('browser.invoke',control='next'),{'handle':handle})
    asyncio.run(run())


def test_document_change_while_receiving_a_read_discards_the_observation():
    async def run():
        dom,cdp=await driver();send=cdp.send
        async def changed(name,args=None):
            result=await send(name,args)
            if name=='Runtime.callFunctionOn': cdp.loader='doc2';cdp.acquired()
            return result
        cdp.send=changed
        with pytest.raises(ConnectorError,match='CONFLICT'):
            await dom.execute(operation('browser.read',view='assets'),{})
    asyncio.run(run())


def test_dynamic_selector_script_or_arbitrary_operation_is_rejected_before_cdp():
    async def run():
        dom,cdp=await driver();before=len(cdp.calls)
        for op,args in ((operation('browser.read',view='assets',script='PRIVATE-SYNTHETIC'),{}),
            (operation('browser.read',view='assets'),{'selector':'input'}),
            (operation('browser.read',view='missing'),{})):
            with pytest.raises(ConnectorError,match='OPERATION'):await dom.execute(op,args)
        assert len(cdp.calls)==before
    asyncio.run(run())


def test_navigation_during_world_creation_never_invokes_a_control_in_the_new_document():
    async def run():
        dom,cdp=await driver();send=cdp.send
        async def changed(name,args=None):
            result=await send(name,args)
            if name=='Page.createIsolatedWorld':cdp.loader='replaced';cdp.acquired()
            return result
        cdp.send=changed
        with pytest.raises(ConnectorError,match='CONFLICT'):
            await dom.execute(operation('browser.controls',control='next'),{})
        assert not any(name=='Runtime.callFunctionOn' for name,args in cdp.calls)
        assert not dom.handles and dom.world is None
    asyncio.run(run())


def test_browser_without_unique_context_identity_fails_instead_of_reusing_numeric_ids():
    async def run():
        dom,cdp=await driver();send=cdp.send
        async def unsupported(name,args=None):
            if name=='Page.createIsolatedWorld':return {'executionContextId':42}
            return await send(name,args)
        cdp.send=unsupported
        with pytest.raises(ConnectorError,match='COMPATIBILITY'):
            await dom.execute(operation('browser.read',view='assets'),{})
        assert not any(name=='Runtime.callFunctionOn' for name,args in cdp.calls)
    asyncio.run(run())


def test_readiness_wait_returns_only_fixed_status_and_requires_interactive_login_authority():
    async def run():
        dom,cdp=await driver();waiting=operation('browser.wait',page='account',milliseconds=100)
        cdp.reply={'result':{'value':{'error':'LOGIN_REQUIRED'}}}
        with pytest.raises(ConnectorError,match='LOGIN_REQUIRED'):await dom.execute(waiting,{})
        dom.router.transport.interactive=True
        assert await dom.execute(waiting,{})=={'page':'account','ready':False,'reason':'LOGIN_REQUIRED'}
        cdp.reply={'result':{'value':{'data':{'ready':True}}}}
        result=await dom.execute(waiting,{})
        assert result['ready'] is True and result['document']==dom.epoch
        assert set(result)=={'page','ready','document'}
    asyncio.run(run())


def test_loading_document_can_wait_but_completed_unproved_document_cannot():
    async def run():
        dom,cdp=await driver();waiting=operation('browser.wait',page='account',milliseconds=100)
        dom._navigating({'frameId':'root'})
        assert await dom.execute(waiting,{})=={'page':'account','ready':False,'reason':'INCOMPLETE'}
        dom._stopped_loading({'frameId':'root'})
        with pytest.raises(ConnectorError,match='EVIDENCE'):await dom.execute(waiting,{})
        cdp.acquired();cdp.reply={'result':{'value':{'error':'SOURCE_CHANGED'}}}
        with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):await dom.execute(waiting,{})
    asyncio.run(run())
