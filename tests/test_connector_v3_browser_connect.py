"""Pre-request retry boundaries; synthetic HTTPS and a private local proxy only."""
import ssl
import threading
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from backend.connector_v3 import browser_network as browser
from backend.connector_v3.errors import ConnectorError
from tests.test_connector_v3_browser_network import declaration,request,install_http,acquire


def post():
    return replace(request(),url='https://account.example.test/query',method='POST',resource='xhr',
        headers={**request().headers,'Content-Type':'application/x-www-form-urlencoded'},body=b'action=read&cursor=next')


@pytest.mark.parametrize('phase',['connection.connect_tcp.failed','connection.start_tls.failed','proxy.start_tls.failed'])
def test_traced_pre_request_failure_retries_once_with_same_target_sni_and_exact_post(monkeypatch,phase):
    attempts=[];lookups=[]
    def remote(r):
        attempts.append(r)
        if len(attempts)==1:
            r.extensions['trace']('http11.send_request_headers.started',{'request':SimpleNamespace(method=b'CONNECT')})
            r.extensions['trace'](phase,{'exception':RuntimeError('not retained')})
            raise httpx.ConnectError('PRIVATE-SYNTHETIC',request=r)
        return httpx.Response(200,json={'safe':True})
    seen,configs=install_http(monkeypatch,remote)
    def target(url,**kwargs):lookups.append(url);return 'https://93.184.216.34/query','account.example.test'
    monkeypatch.setattr(browser,'public_target',target)
    driver=browser.BrowserNetwork(declaration());result=acquire(driver,post())
    assert result.status==200 and len(seen)==2 and len(configs)==len(lookups)==1
    assert driver.requests==1 and driver.in_flight==driver.reserved==0
    for r in seen:
        assert str(r.url)=='https://93.184.216.34/query' and r.headers['host']=='account.example.test'
        assert r.extensions['sni_hostname']=='account.example.test' and r.content==b'action=read&cursor=next'
        assert r.headers['cookie']==request().headers['Cookie']


@pytest.mark.parametrize('case',['no_trace','sent','unknown_method','certificate','redirect','status','read','read_connect','limit'])
def test_uncertain_sent_verified_or_read_failures_never_replay_the_request(monkeypatch,case):
    def remote(r):
        trace=r.extensions['trace']
        if case!='no_trace':trace('proxy.start_tls.failed',{})
        if case=='sent':trace('http11.send_request_headers.started',{'request':SimpleNamespace(method=b'POST')})
        if case=='unknown_method':trace('http2.send_request_headers.started',{})
        if case=='certificate':raise httpx.ConnectError('PRIVATE-SYNTHETIC',request=r) from ssl.SSLCertVerificationError('private')
        if case in ('no_trace','sent','unknown_method'):raise httpx.ConnectError('PRIVATE-SYNTHETIC',request=r)
        if case=='redirect':return httpx.Response(302,headers={'Location':'https://other.test/private'})
        if case=='status':return httpx.Response(503,json={'safe':False})
        if case=='limit':return httpx.Response(200,content=b'0'*(2*1024*1024+1),headers={'Content-Type':'application/json'})
        class Broken(httpx.SyncByteStream):
            def __iter__(self):
                yield b'partial'
                raise (httpx.ConnectError if case=='read_connect' else httpx.ReadError)('PRIVATE-SYNTHETIC',request=r)
        return httpx.Response(200,stream=Broken(),headers={'Content-Type':'application/json'})
    seen,_=install_http(monkeypatch,remote);driver=browser.BrowserNetwork(declaration())
    if case=='status':assert acquire(driver,post()).status==503
    else:
        with pytest.raises(ConnectorError) as error:acquire(driver,post())
        assert 'PRIVATE' not in str(error.value)
        assert error.value.code==('LIMIT' if case=='limit' else 'HTTP')
    assert len(seen)==1 and driver.in_flight==driver.reserved==0


@pytest.mark.parametrize('end',['twice','cancel','deadline','closed'])
def test_reconnect_cannot_extend_budget_cancel_or_released_custody(monkeypatch,end):
    cancel=threading.Event();driver=browser.BrowserNetwork(declaration())
    def remote(r):
        r.extensions['trace']('connection.start_tls.failed',{})
        if end=='cancel':cancel.set()
        elif end=='closed':driver.close()
        elif end=='deadline':monkeypatch.setattr(browser.time,'monotonic',lambda:10**15)
        raise httpx.ConnectTimeout('PRIVATE-SYNTHETIC',request=r)
    seen,_=install_http(monkeypatch,remote)
    with pytest.raises(ConnectorError) as error:acquire(driver,post(),cancel=cancel)
    assert error.value.code=={'twice':'HTTP','cancel':'CANCELLED','deadline':'TIMEOUT','closed':'CANCELLED'}[end]
    assert len(seen)==(2 if end=='twice' else 1) and driver.in_flight==driver.reserved==0


def test_single_resource_budget_cannot_abort_the_whole_browser_or_open_a_second_connection(monkeypatch):
    clock=SimpleNamespace(now=0,monotonic=lambda:clock.now)
    monkeypatch.setattr(browser,'time',clock)
    def remote(r):
        r.extensions['trace']('connection.start_tls.failed',{})
        clock.now=21
        raise httpx.ConnectTimeout('PRIVATE-SYNTHETIC',request=r)
    seen,_=install_http(monkeypatch,remote);driver=browser.BrowserNetwork(declaration())
    with pytest.raises(ConnectorError) as error:acquire(driver,post(),deadline=180)
    assert error.value.code=='HTTP' and len(seen)==1 and not driver.closed


@pytest.mark.parametrize('case',['recover','twice','certificate'])
def test_real_proxy_tls_recovery_keeps_sni_certificate_validation_and_sends_post_once(monkeypatch,tmp_path,case):
    import socketserver
    from datetime import datetime,timedelta,timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    from backend.adapters.transport import tls_context
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name='wrong.example.test' if case=='certificate' else 'account.example.test'
    subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,name)]);now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
        .not_valid_after(now+timedelta(hours=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]),False)
        .sign(key,hashes.SHA256()))
    certificate=tmp_path/'synthetic.crt';private=tmp_path/'synthetic.key'
    certificate.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    server_tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server_tls.load_cert_chain(certificate,private)
    connects=[];requests=[];sni=[];lookups=[]
    server_tls.set_servername_callback(lambda sock,host,context:sni.append(host))
    def headers(sock):
        data=b''
        while not data.endswith(b'\r\n\r\n') and len(data)<16384:
            part=sock.recv(1)
            if not part:break
            data+=part
        return data
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(3);connects.append(headers(self.request))
            self.request.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
            if case=='twice' or (case=='recover' and len(connects)==1):
                assert self.request.recv(1)==b'\x16'  # TLS ClientHello, never HTTP credentials.
                return
            try:
                with server_tls.wrap_socket(self.request,server_side=True) as stream:
                    head=headers(stream);size=int(head.lower().split(b'content-length: ')[1].split(b'\r\n')[0])
                    body=b''
                    while len(body)<size:body+=stream.recv(size-len(body))
                    requests.append((head,body))
                    stream.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n{}')
            except ssl.SSLError:pass  # Client correctly rejects the wrong hostname before HTTP.
    def resolve(url,**kwargs):lookups.append(url);return 'https://93.184.216.34/query','account.example.test'
    def context(host):
        result=tls_context(host);result.load_verify_locations(str(certificate));return result
    monkeypatch.setattr(browser,'public_target',resolve);monkeypatch.setattr(browser,'tls_context',context)
    with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
        server.daemon_threads=True;thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            driver=browser.BrowserNetwork(declaration(),network={'mode':'manual','proxy_url':f'http://127.0.0.1:{server.server_address[1]}'})
            if case=='recover':assert acquire(driver,post()).body==b'{}'
            else:
                with pytest.raises(ConnectorError,match='HTTP'):acquire(driver,post())
            assert len(lookups)==1 and len(connects)==(1 if case=='certificate' else 2)
            assert len(requests)==(1 if case=='recover' else 0)
            assert all(c.startswith(b'CONNECT 93.184.216.34:443 HTTP/1.1') and b'PRIVATE' not in c for c in connects)
            assert sni==([] if case=='twice' else ['account.example.test'])
            if requests:
                assert requests[0][0].startswith(b'POST /query HTTP/1.1') and b'Host: account.example.test' in requests[0][0]
                assert b'PRIVATE-SYNTHETIC-COOKIE' in requests[0][0] and requests[0][1]==b'action=read&cursor=next'
        finally:server.shutdown();thread.join(timeout=3)
