"""Opt-in real browser RPC through the production bounded worker and OS job."""
import os
import threading
import time

import pytest

from backend.connector_v3 import browser_process as bounded
from backend.connector_v3.errors import ConnectorError
from test_connector_v3_browser_spec import declaration, operation

PRODUCTION_WORKER=bounded._worker
pytestmark=pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in bounded Edge worker test; synthetic HTTP and DOM only')


def _synthetic_worker(pipe, *arguments):
    # Spawn imports this function in the child. Patch only the source transport;
    # routing, DOM, RPC, isolated world, job and cleanup stay production code.
    import httpx
    from backend.connector_v3 import browser_network
    from backend import network as settings
    from backend.adapters import network as shared
    from test_connector_v3_browser_dom_renderer import HTML
    real_client=httpx.Client
    def remote(request):
        assert request.url.host=='93.184.216.34' and request.url.path=='/assets'
        return httpx.Response(200,content=HTML.encode(),headers={'Content-Type':'text/html; charset=utf-8'})
    browser_network.httpx.Client=lambda **kw:real_client(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False)
    settings.read_system_proxy=lambda:None
    shared.socket.getaddrinfo=lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))]
    PRODUCTION_WORKER(pipe,*arguments)


def test_dom_roundtrip_uses_fixed_declaration_and_worker_job_then_clears_all_descendants(monkeypatch):
    monkeypatch.setattr(bounded,'_worker',_synthetic_worker)
    declared=declaration()
    worker=bounded.BrowserWorker(declared['network'],declaration=declared,deadline=time.monotonic()+40,cancel=threading.Event())
    def execute(op,args=None): return worker.execute('dom',operation=op.model_dump(mode='json'),arguments=args or {})
    try:
        worker.start();job=worker.job
        assert job.active()>=3
        assert execute(operation('browser.navigate',page='account'))=={'navigated':True}
        result=execute(operation('browser.read',view='assets'))
        assert result['items']==[{'name':'AAA','amount':'12.30','optional':None}]
        assert 'PRIVATE' not in repr(result)
        control=execute(operation('browser.controls',control='next'))['controls'][0]
        assert execute(operation('browser.invoke',control='next'),{'handle':control['handle']})=={'performed':True}
        assert execute(operation('browser.read',view='assets'))['items'][0]['amount']=='13.00'
        assert worker.execute('status')['requests']==1
        with pytest.raises(ConnectorError,match='OPERATION'):
            worker.execute('dom',operation=operation('browser.read',view='assets',script='NO-GUEST-SCRIPT').model_dump(),arguments={})
        assert worker.closed and job.handle is None and worker.process is None
    finally:worker.close()


def test_mismatched_dom_and_network_declarations_are_rejected_before_process_creation():
    declared=declaration();other=declaration();other['network']['rules']['page']['path']='/changed'
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        bounded.BrowserWorker(other['network'],declaration=declared,deadline=time.monotonic()+10,cancel=threading.Event())


def _waiting_worker(pipe,*arguments):
    import httpx
    from backend.connector_v3 import browser_network
    from backend import network as settings
    from backend.adapters import network as shared
    from test_connector_v3_browser_dom_renderer import HTML
    real_client=httpx.Client
    page=HTML.replace('<div id="logged-in">已登录</div>','<button id="synthetic-login" type="button">合成登录</button>')+'''<script>
    document.getElementById('synthetic-login').onclick=()=>{const n=document.createElement('div');n.id='logged-in';n.textContent='已登录';document.body.append(n)};
    </script>'''
    browser_network.httpx.Client=lambda **kw:real_client(transport=httpx.MockTransport(lambda r:httpx.Response(
        200,content=page.encode(),headers={'Content-Type':'text/html; charset=utf-8'})),trust_env=False,follow_redirects=False)
    settings.read_system_proxy=lambda:None
    shared.socket.getaddrinfo=lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))]
    original=bounded.launch_options
    # Keep all production isolation flags; suppress only this synthetic test
    # window. No actual login dialog, password or QR authentication is automated.
    bounded.launch_options=lambda *a,**kw:{**original(*a,**kw),'headless':True}
    PRODUCTION_WORKER(pipe,*arguments)


def test_interactive_readiness_wait_survives_then_detects_synthetic_login(monkeypatch):
    monkeypatch.setattr(bounded,'_worker',_waiting_worker)
    declared=declaration();declared['pages']['login']={'rule':'page'}
    declared['controls']['login']={'page':'login','selector':'#synthetic-login','tag':'button',
        'label':'合成登录','text':'合成登录','actions':['invoke']}
    worker=bounded.BrowserWorker(declared['network'],declaration=declared,interactive=True,
        deadline=time.monotonic()+40,cancel=threading.Event())
    def execute(op,args=None):return worker.execute('dom',operation=op.model_dump(mode='json'),arguments=args or {})
    try:
        worker.start();execute(operation('browser.navigate',page='account'))
        waiting=operation('browser.wait',page='account',milliseconds=100)
        assert execute(waiting)=={'page':'account','ready':False,'reason':'LOGIN_REQUIRED'}
        chosen=execute(operation('browser.controls',control='login'))['controls'][0]
        execute(operation('browser.invoke',control='login'),{'handle':chosen['handle']})
        result=execute(waiting)
        assert result['ready'] is True and len(result['document'])==32
        assert execute(operation('browser.read',view='assets'))['items'][0]['name']=='AAA'
    finally:worker.close()


def _financial_worker(pipe,*arguments):
    import httpx
    from backend.connector_v3 import browser_network
    from backend import network as settings
    from backend.adapters import network as shared
    from test_connector_v3_browser_evidence import rows
    real_client=httpx.Client
    sections=[]
    for row in rows():
        fields=''.join('<span class="'+name+'">'+value+'</span>' for name,value in row.items() if name!='section')
        sections.append('<section id="'+row['section']+'"><div class="row">'+fields+'</div></section>')
    page='''<!doctype html><meta charset="utf-8"><div id="loaded">loaded</div>
    <div id="identity"><span class="subject">合成昵称</span></div>
    <div id="summary"><span class="total">125.00</span><span class="count">2</span>
    <span class="daily">0.10</span><span class="cumulative">-1.50</span></div>
    <div id="assets">'''+''.join(sections)+'</div>'
    browser_network.httpx.Client=lambda **kw:real_client(transport=httpx.MockTransport(lambda r:httpx.Response(
        200,content=page.encode(),headers={'Content-Type':'text/html; charset=utf-8'})),trust_env=False,follow_redirects=False)
    settings.read_system_proxy=lambda:None
    shared.socket.getaddrinfo=lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))]
    PRODUCTION_WORKER(pipe,*arguments)


def test_real_dom_parent_groups_and_two_rounds_feed_independent_bounded_financial_proof(monkeypatch):
    from datetime import datetime,timezone
    from backend.connector_v3.evidence import verify
    from backend.connector_v3.runtime import RunOutput
    from test_connector_v3_browser_evidence import manifest,expected
    monkeypatch.setattr(bounded,'_worker',_financial_worker)
    m=manifest();declared=m.methods['web'].browser
    worker=bounded.BrowserWorker(declared['network'],declaration=declared,deadline=time.monotonic()+40,cancel=threading.Event())
    at=datetime.now(timezone.utc);ledger={}
    def read(name):
        data=worker.execute('dom',operation=m.operations[name].model_dump(mode='json'),arguments={})
        ledger['r'+str(len(ledger)+1)]={'operation':name,'data':data,'complete':False,'empty':False,'at':datetime.now(timezone.utc).isoformat()}
        if name in ('identity','summary','inventory'):ledger['r'+str(len(ledger))]['monotonic_ms']=int(time.monotonic()*1000)
    try:
        worker.start();read('navigate');read('waiting')
        for turn in range(2):
            if turn:read('settling')
            for name in ('identity','summary','inventory','identity'):read(name)
        job=worker.job;worker.close();assert job.handle is None
        gold=expected();refs=[ref for ref,r in ledger.items() if r['operation'] in ('identity','summary','inventory')]
        gold.identity.evidence=refs;gold.batches[0].evidence=refs;gold.batches[0].as_of=at
        output=RunOutput('real-synthetic-dom','a'*64,'b'*64,gold.model_dump(mode='json'),ledger,False,'web',at.isoformat(),time.monotonic()+15)
        result=verify(m,output)
        assert result==gold and result.batches[0].totals=={'CNY':'125.00'}
        assert result.batches[0].reported_totals.cumulative=='-1.50'
        assert all(h.quantity is None and h.cost is None for h in result.batches[0].holdings)
    finally:worker.close()
