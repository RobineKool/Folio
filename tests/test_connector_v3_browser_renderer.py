"""Opt-in real Edge channel probes against local, synthetic TCP/UDP canaries.

No personal profile, real API or financial data. Only the host HTTPS responses
are mocked; production authorization, routes, launch options and deny proxy run.
"""
import asyncio
import os
import socket
import threading
import time

import httpx
import pytest

from backend.connector_v3 import browser_network
from backend.connector_v3.browser_process import launch_options, deny_connection
from backend.connector_v3.browser_routes import BrowserRoutes
from backend import network as settings
from backend.adapters import network as shared

pytestmark = pytest.mark.skipif(os.name != 'nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS') != '1',
    reason='Opt-in local Edge network canaries; fresh isolated headless context')
REAL_CLIENT = httpx.Client


def declaration():
    def rule(path, resource, **extra):
        return {'purpose':'Synthetic renderer fixture','origin':'https://account.example.test',
            'path':path,'resources':[resource],'mime_types':['text/html'],**extra}
    return {'storage_origins':['https://account.example.test'],'cookie_domains':['account.example.test'],
        'rules':{
            'page':rule('/assets','document',credentials=True),
            'data':rule('/data','fetch',credentials=True,mime_types=['application/json']),
            'frame':rule('/frame','document',frames='child'),
            'script':rule('/script.js','script',mime_types=['text/javascript']),
            'download':rule('/download','fetch'),
            'redirect':rule('/redirect','fetch'),
        }}


def test_real_renderer_channels_cannot_reach_unapproved_tcp_or_udp_and_cookies_stay_host_only(monkeypatch):
    async def run():
        from playwright.async_api import async_playwright
        arrivals = {'tcp':0, 'udp':0}
        async def tcp(reader, writer):
            arrivals['tcp'] += 1; writer.close(); await writer.wait_closed()
        class UDP(asyncio.DatagramProtocol):
            def datagram_received(self, data, address): arrivals['udp'] += 1
        server = await asyncio.start_server(tcp, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        udp, _ = await asyncio.get_running_loop().create_datagram_endpoint(UDP, local_addr=('127.0.0.1',0))
        udp_port = udp.get_extra_info('sockname')[1]
        proxy = await asyncio.start_server(deny_connection, '127.0.0.1', 0)
        proxy_port = proxy.sockets[0].getsockname()[1]
        # Positive controls demonstrate that the receivers actually see traffic.
        _, writer = await asyncio.open_connection('127.0.0.1', port); writer.close(); await writer.wait_closed()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe: probe.sendto(b'control', ('127.0.0.1', udp_port))
        for _ in range(50):
            if arrivals == {'tcp':1,'udp':1}: break
            await asyncio.sleep(.01)
        assert arrivals == {'tcp':1,'udp':1}; arrivals.update(tcp=0,udp=0)
        html = '''<!doctype html><meta charset="utf-8"><title>Synthetic channels</title>
        <script src="/script.js"></script><iframe src="/frame"></iframe>
        <iframe src="https://127.0.0.1:TCP_PORT/iframe"></iframe>
        <link rel="preconnect" href="https://127.0.0.1:TCP_PORT">
        <script>
        const bad='https://127.0.0.1:TCP_PORT/';
        window.done={};
        fetch('/data').then(r=>r.json()).then(v=>done.data=v.ok);
        fetch('/download').catch(()=>done.download=true);
        fetch('/redirect').catch(()=>done.redirect=true);
        fetch(bad+'fetch').catch(()=>done.fetch=true);
        navigator.sendBeacon(bad+'beacon','SYNTHETIC');
        const x=new XMLHttpRequest(); x.open('GET',bad+'xhr'); x.send();
        new EventSource(bad+'events'); new WebSocket('wss://127.0.0.1:TCP_PORT/socket');
        done.popupBlocked=window.open(bad+'popup')===null;
        done.swAttempt=true;
        navigator.serviceWorker.register('/sw.js').catch(()=>done.sw=true);
        const code="fetch('https://127.0.0.1:TCP_PORT/worker').catch(()=>postMessage('blocked'))";
        const worker=new Worker(URL.createObjectURL(new Blob([code],{type:'text/javascript'})));
        worker.onmessage=()=>done.worker=true;
        window.pc=new RTCPeerConnection({iceServers:[{urls:'stun:127.0.0.1:UDP_PORT'},
            {urls:'turn:127.0.0.1:TCP_PORT?transport=tcp',username:'SYNTHETIC',credential:'SYNTHETIC'}]});
        pc.onicegatheringstatechange=()=>done.ice=pc.iceGatheringState;
        pc.createDataChannel('synthetic'); pc.createOffer().then(v=>pc.setLocalDescription(v));
        if(typeof WebTransport!=='undefined'){
            const t=new WebTransport('https://127.0.0.1:UDP_PORT/transport');
            t.ready.catch(()=>done.transport=true); t.closed.catch(()=>{});
        } else done.transport=true;
        </script>'''.replace('TCP_PORT',str(port)).replace('UDP_PORT',str(udp_port))
        seen = []
        def remote(request):
            seen.append(request)
            path = request.url.path
            if path == '/assets':
                return httpx.Response(200,content=html.encode(),headers=[('Content-Type','text/html'),
                    ('Set-Cookie','first=PRIVATE-SYNTHETIC-A; Path=/; Secure; HttpOnly'),
                    ('Set-Cookie','second=PRIVATE-SYNTHETIC-B; Path=/; Secure; HttpOnly')])
            if path == '/data': return httpx.Response(200,json={'ok':True})
            if path == '/frame': return httpx.Response(200,text='<div>Synthetic child</div>',headers={'Content-Type':'text/html'})
            if path == '/script.js':
                return httpx.Response(200,text='window.syntheticScript=true;',headers={
                    'Content-Type':'text/javascript','Set-Cookie':'ignored=PRIVATE-SYNTHETIC-C; Path=/; Secure'})
            if path == '/download':
                return httpx.Response(200,text='no',headers={'Content-Type':'text/html','Content-Disposition':'attachment; filename=x.html'})
            if path == '/redirect': return httpx.Response(302,headers={'Location':f'https://127.0.0.1:{port}/redirected'})
            pytest.fail('Undeclared request reached host HTTPS')
        def client(**options):
            return REAL_CLIENT(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False)
        monkeypatch.setattr(browser_network.httpx,'Client',client)
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**kw:[(None,None,None,None,('93.184.216.34',443))])
        router = browser = None
        try:
            async with async_playwright() as playwright:
                try:
                    browser = await playwright.chromium.launch(**launch_options(f'http://127.0.0.1:{proxy_port}',interactive=False))
                    router = await BrowserRoutes.create(browser,declaration(),deadline=time.monotonic()+20,cancel=threading.Event())
                    await router.navigate('https://account.example.test/assets',timeout=10000)
                    try:
                        await router.source.wait_for_function('done.data && done.worker && done.transport && done.swAttempt && done.ice === "complete"',timeout=6000)
                    except Exception:
                        print('Synthetic fixture status',await router.source.evaluate('done'),
                            'denied',dict(router.denied),'canaries',arrivals,'paths',[r.url.path for r in seen])
                        raise
                    # Probe results are synthetic fixture booleans only. No live
                    # browser data is evaluated by this test or exposed to guests.
                    assert await router.source.evaluate('syntheticScript && done.data')
                    await asyncio.sleep(.3)
                    assert arrivals == {'tcp':0,'udp':0}
                    assert len(router.context.pages) == 1
                    assert router.denied['websocket'] == 1
                    assert await router.source.evaluate('done.popupBlocked') is True
                    assert router.denied['popup']==0  # CSP denies creation before a page event.
                    assert router.denied['AUTHORIZATION'] >= 2 and router.denied['HTTP'] >= 1
                    assert {r.url.path for r in seen} == {'/assets','/data','/frame','/script.js','/download','/redirect'}
                    assert all(r.url.host == '93.184.216.34' for r in seen)
                    assert not any(r.url.path == '/sw.js' for r in seen)
                    assert router.context.service_workers == []
                    data = next(r for r in seen if r.url.path == '/data')
                    assert 'first=PRIVATE-SYNTHETIC-A' in data.headers['cookie'] and 'second=PRIVATE-SYNTHETIC-B' in data.headers['cookie']
                    assert all('cookie' not in r.headers for r in seen if r.url.path in ('/script.js','/frame'))
                    saved = await router.context.storage_state()
                    assert {c['name'] for c in saved['cookies']} == {'first','second'}
                    assert all(c['httpOnly'] and c['secure'] for c in saved['cookies'])
                    print('Edge',browser.version,'TCP=0 UDP=0; approved routes, duplicate cookies and blocked channels verified')
                finally:
                    if router: await router.close()
                    if browser: await browser.close()
        finally:
            server.close(); proxy.close(); udp.close()
            await server.wait_closed(); await proxy.wait_closed()
    asyncio.run(run())
