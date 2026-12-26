"""Synthetic transport fixtures; TLS uses an ephemeral local test certificate."""
import socketserver
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from backend.adapters import network, transport
from backend.adapters.package import AdapterError


def dns_answer(address='93.184.216.34'):
    return {'Status':0,'TC':False,'Question':[{'name':'broker.example.','type':1}],
            'Answer':[{'type':1,'data':address}]}


def mock_http(monkeypatch, remote):
    original=httpx.Client
    configs=[]
    def client(**kwargs):
        configs.append(kwargs)
        return original(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False)
    monkeypatch.setattr(network.httpx,'Client',client)
    return configs


@pytest.mark.parametrize('mode',['system','tun'])
def test_named_resolver_keeps_route_and_never_receives_service_secrets(monkeypatch,mode):
    from backend import network as settings
    proxy='http://127.0.0.1:10808'
    monkeypatch.setattr(settings,'read_system_proxy',lambda:proxy)
    requests=[]
    def remote(req):
        requests.append(req)
        if req.url.host=='cloudflare-dns.com':
            return httpx.Response(200,json=dns_answer(),headers={'Set-Cookie':'resolver=PRIVATE'})
        return httpx.Response(200,content=b'ok')
    configs=mock_http(monkeypatch,remote)
    session=network.RequestSession()
    try:
        for page in (1,2):
            result=network.fetch(f'https://broker.example/private?page={page}&signature=SYNTHETIC',
                network={'mode':mode},headers={'Authorization':'Bearer SYNTHETIC'},session=session)
            assert result==b'ok'
    finally:
        session.close()
    dns,first,second=requests
    assert str(dns.url)=='https://cloudflare-dns.com/dns-query?name=broker.example&type=1'
    assert dns.headers['accept']=='application/dns-json'
    assert 'authorization' not in dns.headers and 'cookie' not in dns.headers
    assert configs[0].get('verify',True) is not False
    assert all(c['proxy']==(proxy if mode=='system' else None) and not c['trust_env']
               and not c['follow_redirects'] for c in configs)
    for req in (first,second):
        assert req.url.host=='93.184.216.34' and req.headers['host']=='broker.example'
        assert req.extensions['sni_hostname']=='broker.example'
        assert 'cookie' not in req.headers and req.headers['authorization']=='Bearer SYNTHETIC'


def test_proxy_resolves_separately_and_keeps_credentials_on_pinned_service(monkeypatch):
    requests=[]
    def remote(request):
        requests.append(request)
        if request.url.host=='cloudflare-dns.com':return httpx.Response(200,json=dns_answer())
        return httpx.Response(200,json={'ok':True})
    configs=mock_http(monkeypatch,remote)
    monkeypatch.setattr(network.socket,'getaddrinfo',lambda *a,**kw:pytest.fail('Proxy mode must not resolve the service with local DNS'))
    assert network.fetch('https://broker.example/positions?window=100',
        network={'mode':'manual','proxy_url':'127.0.0.1:10808'},headers={'Authorization':'Bearer SYNTHETIC'})==b'{"ok":true}'
    dns,api=requests
    assert dict(dns.url.params)=={'name':'broker.example','type':'1'}
    assert 'Authorization' not in dns.headers and 'SYNTHETIC' not in str(dns.url)
    assert api.url.host=='93.184.216.34' and api.url.path=='/positions'
    assert api.headers['Host']=='broker.example' and api.headers['Authorization']=='Bearer SYNTHETIC'
    assert all(c['proxy']=='http://127.0.0.1:10808' and not c['follow_redirects'] and not c['trust_env'] for c in configs)
    assert configs[1]['verify'].check_hostname and configs[1]['verify'].verify_mode==ssl.CERT_REQUIRED
    assert configs[1]['verify'].target_hostname=='broker.example'


def test_run_session_pins_only_the_same_service_and_route_and_never_replays_cookies(monkeypatch):
    requests=[];lookups=[]
    def resolve(host,proxy,deadline):
        lookups.append((host,proxy))
        return {'93.184.216.34'}
    monkeypatch.setattr(network,'https_dns_addresses',resolve)
    def remote(request):
        requests.append(request)
        return httpx.Response(200,json={'ok':True},headers={'set-cookie':'reflected=PRIVATE; Path=/'})
    configs=mock_http(monkeypatch,remote)
    session=network.RequestSession()
    settings={'mode':'manual','proxy_url':'127.0.0.1:10808'}
    def read(url,**kw):
        return network.fetch(url,network=settings,session=session,**kw)
    try:
        read('https://broker.example/first?cursor=1',headers={'Authorization':'Bearer SYNTHETIC'})
        client=session.client
        read('https://broker.example/second?cursor=2')
        assert len(lookups)==len(configs)==1 and client is session.client
        assert requests[-1].url.raw_path==b'/second?cursor=2'
        assert 'authorization' not in requests[-1].headers
        for url in ('http://broker.example/a','https://user@broker.example/a','https://broker.example:8443/a'):
            with pytest.raises(AdapterError):read(url)
        assert len(requests)==2
        read('https://other.example/third')
        assert client.is_closed and requests[-1].headers['host']=='other.example'
        settings['proxy_url']='127.0.0.1:10809'
        read('https://other.example/fourth')
        session.expires=time.monotonic()-1
        read('https://other.example/fifth')
        assert len(lookups)==len(configs)==4
        assert all('cookie' not in req.headers for req in requests)
        assert [c['verify'].target_hostname for c in configs]==['broker.example']+['other.example']*3
        assert all(not c['follow_redirects'] and not c['trust_env'] for c in configs)
        monkeypatch.setattr(network,'https_dns_addresses',lambda *args:{'127.0.0.1'})
        session.expires=0
        with pytest.raises(AdapterError):read('https://other.example/sixth')
        assert len(requests)==5 and session.client is None
    finally:
        session.close()


@pytest.mark.parametrize('hostname',['api.binance.com','api.bybit.com'])
def test_tun_avoids_fake_dns_and_pins_public_address(monkeypatch,hostname):
    requests=[]
    def remote(request):
        requests.append(request)
        if request.url.host=='cloudflare-dns.com':
            answer=dns_answer()
            answer['Question'][0]['name']=hostname+'.'
            return httpx.Response(200,json=answer)
        return httpx.Response(200,content=b'ok')
    configs=mock_http(monkeypatch,remote)
    monkeypatch.setattr(network.socket,'getaddrinfo',lambda *a,**kw:[(None,None,None,None,('198.18.0.3',443))])
    url='https://'+hostname+'/positions'
    with pytest.raises(AdapterError,match='API_FAKE_IP'):
        network.fetch(url,network={'mode':'direct'})
    assert not requests
    assert network.fetch(url,network={'mode':'tun'},headers={'Authorization':'SYNTHETIC'})==b'ok'
    dns,service=requests
    assert dns.url.host=='cloudflare-dns.com' and 'Authorization' not in dns.headers
    assert service.url.host=='93.184.216.34' and service.headers['Host']==hostname
    assert service.extensions['sni_hostname']==hostname
    assert all(c['proxy'] is None and not c['trust_env'] and not c['follow_redirects'] for c in configs)


@pytest.mark.parametrize('failure,reason', [(httpx.ConnectTimeout,'API_DNS_TIMEOUT'), (httpx.ConnectError,'API_DNS_CONNECT')])
def test_tun_resolver_failure_stops_before_query(monkeypatch,failure,reason):
    requests=[]
    def remote(request):
        requests.append(request)
        raise failure('PRIVATE', request=request)
    mock_http(monkeypatch,remote)
    with pytest.raises(AdapterError,match=reason) as caught:
        network.fetch('https://broker.example/positions',network={'mode':'tun'},headers={'Authorization':'PRIVATE'})
    assert 'PRIVATE' not in str(caught.value)
    assert len(requests)==1 and requests[0].url.host=='cloudflare-dns.com' and 'Authorization' not in requests[0].headers


@pytest.mark.parametrize('address',['127.0.0.1','10.0.0.1','192.168.1.1','169.254.169.254','::1','fc00::1'])
def test_proxy_dns_cannot_route_credentials_to_private_ip(monkeypatch,address):
    requests=[]
    def remote(request):
        requests.append(request)
        assert request.url.host=='cloudflare-dns.com'
        return httpx.Response(200,json=dns_answer(address))
    mock_http(monkeypatch,remote)
    with pytest.raises(AdapterError,match='公共网络'):
        network.fetch('https://broker.example/positions',network={'mode':'manual','proxy_url':'127.0.0.1:10808'},headers={'Authorization':'SYNTHETIC'})
    assert len(requests)==1


@pytest.mark.parametrize('response',[
    httpx.Response(302,headers={'Location':'http://127.0.0.1/private'}),
    httpx.Response(200,json={**dns_answer(),'Question':[{'name':'another.example','type':1}]}),
    httpx.Response(200,json={**dns_answer(),'TC':True}),
    httpx.Response(200,json={**dns_answer(),'Status':3}),
    httpx.Response(200,content=b'x'*65537),
])
def test_proxy_resolution_failure_stops_before_service_request(monkeypatch,response):
    requests=[]
    def remote(request):requests.append(request);return response
    mock_http(monkeypatch,remote)
    with pytest.raises(AdapterError,match='API_DNS'):
        network.fetch('https://broker.example/positions',network={'mode':'manual','proxy_url':'127.0.0.1:10808'})
    assert len(requests)==1 and requests[0].url.host=='cloudflare-dns.com'


def test_proxy_service_redirect_is_never_followed(monkeypatch):
    requests=[]
    def remote(request):
        requests.append(request)
        return httpx.Response(200,json=dns_answer()) if request.url.host=='cloudflare-dns.com' else httpx.Response(302,headers={'Location':'https://other.example/'})
    mock_http(monkeypatch,remote)
    with pytest.raises(AdapterError,match='重定向'):
        network.fetch('https://broker.example/positions',network={'mode':'manual','proxy_url':'127.0.0.1:10808'})
    assert len(requests)==2


@pytest.mark.parametrize('kind,code',[(httpx.ProxyError,'API_PROXY'),(httpx.ConnectError,'API_TLS'),(httpx.ReadTimeout,'API_TIMEOUT')])
def test_transport_errors_never_echo_credentials_or_request_urls(monkeypatch,kind,code):
    def remote(request):raise kind('PRIVATE_CREDENTIAL_AND_SIGNED_URL',request=request)
    mock_http(monkeypatch,remote)
    with pytest.raises(AdapterError,match=code) as error:
        network.fetch('https://93.184.216.34/positions?signature=PRIVATE',network={'mode':'direct'})
    assert 'PRIVATE' not in str(error.value)


def test_resolution_deadline_prevents_network(monkeypatch):
    monkeypatch.setattr(transport.httpx,'Client',lambda **kw:pytest.fail('Expired lookup must not open a socket'))
    with pytest.raises(AdapterError,match='API_TIMEOUT'):
        transport.https_dns_addresses('broker.example','http://127.0.0.1:10808',time.monotonic()-1)


def test_expired_fetch_never_resolves_or_sends_credentials(monkeypatch):
    monkeypatch.setattr(network,'public_target',lambda *a,**kw:pytest.fail('Expired request must not resolve'))
    with pytest.raises(AdapterError,match='API_TIMEOUT'):
        network.fetch('https://broker.example/positions',deadline=time.monotonic()-1,
                      headers={'Authorization':'SYNTHETIC'},network={'mode':'direct'})


def test_expired_dns_does_not_sign_or_send_request(monkeypatch):
    class Clock:
        now=1
        def monotonic(self):return self.now
    clock=Clock()
    monkeypatch.setattr(network,'time',clock)
    def resolve(*args,**kwargs):
        clock.now=20
        return 'https://93.184.216.34/positions','broker.example'
    monkeypatch.setattr(network,'public_target',resolve)
    with pytest.raises(AdapterError,match='时限'):
        network.fetch('https://broker.example/positions',deadline=10,network={'mode':'direct'},
            refresh_headers=lambda:pytest.fail('Expired DNS must not sign credentials'))


@pytest.mark.parametrize('certificate_name',['broker.example','wrong.example'])
@pytest.mark.parametrize('response_mode',[False,True])
def test_real_connect_tunnel_sends_domain_sni_and_checks_certificate(monkeypatch,tmp_path,certificate_name,response_mode):
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,certificate_name)])
    stamp=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(stamp-timedelta(minutes=1))
        .not_valid_after(stamp+timedelta(hours=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName(certificate_name)]),False)
        .sign(key,hashes.SHA256()))
    cert_path=tmp_path/'synthetic.crt';key_path=tmp_path/'synthetic.key'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    server_tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);server_tls.load_cert_chain(cert_path,key_path)
    seen={}
    server_tls.set_servername_callback(lambda sock,name,ctx:seen.update(sni=name))
    def headers(sock):
        data=b''
        while not data.endswith(b'\r\n\r\n') and len(data)<16384:
            part=sock.recv(1)
            if not part:break
            data+=part
        return data
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(3)
            seen['connect']=headers(self.request)
            self.request.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
            try:
                with server_tls.wrap_socket(self.request,server_side=True) as stream:
                    seen['request']=headers(stream)
                    stream.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}')
            except ssl.SSLError:pass
    with socketserver.ThreadingTCPServer(('127.0.0.1',0),Handler) as server:
        server.daemon_threads=True
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        monkeypatch.setattr(network,'public_target',lambda url,**kw:('https://93.184.216.34/positions','broker.example'))
        def context(host):
            result=transport.tls_context(host);result.load_verify_locations(str(cert_path));return result
        monkeypatch.setattr(network,'tls_context',context)
        try:
            proxy={'mode':'manual','proxy_url':f'http://127.0.0.1:{server.server_address[1]}'}
            def query():
                if response_mode:
                    return network.fetch_response('https://broker.example/positions',network=proxy,error_status=400,
                        refresh_request=lambda:{'url':'https://broker.example/positions?timestamp=synthetic',
                            'headers':{'Authorization':'SYNTHETIC'},'content':b''})
                return network.fetch('https://broker.example/positions',network=proxy,headers={'Authorization':'SYNTHETIC'})
            if certificate_name=='broker.example':
                assert query()==((200,b'{}') if response_mode else b'{}')
                assert b'Host: broker.example' in seen['request']
                if response_mode:assert b'GET /positions?timestamp=synthetic HTTP/1.1' in seen['request']
            else:
                with pytest.raises(AdapterError,match='API_TLS'):
                    query()
                assert 'request' not in seen  # no authenticated HTTP payload before TLS succeeds
            assert seen['connect'].startswith(b'CONNECT 93.184.216.34:443 HTTP/1.1')
            assert b'SYNTHETIC' not in seen['connect'] and seen['sni']=='broker.example'
        finally:
            server.shutdown();thread.join(timeout=3)
