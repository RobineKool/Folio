import httpx
import threading
import time
import pytest
from fastapi.testclient import TestClient

from backend import network
from backend.app import create_app
from backend.connector_v3.host import HostBroker
from backend.connector_v3.schema import Operation
from backend.connectors import Binance, SyncError
from backend.models import Snapshot, Holding
from backend.portfolio import save_snapshot, dashboard
from backend.vault import Vault


@pytest.mark.parametrize('value,expected', [
    ('127.0.0.1:10808', 'http://127.0.0.1:10808'),
    ('http://localhost:7897/', 'http://127.0.0.1:7897'),
    ('http://[::1]:7897', 'http://[::1]:7897'),
])
def test_local_proxy_normalization(value, expected):
    assert network.local_proxy_url(value) == expected


@pytest.mark.parametrize('value', [
    'http://example.com:7897', 'http://192.168.1.1:7897',
    'http://127.0.0.1.example.com:7897', 'socks5://127.0.0.1:10808',
    'http://user:SECRET@127.0.0.1:10808', 'http://127.0.0.1:10808/path',
    'http://127.0.0.1:10808?token=SECRET', 'http://127.0.0.1:10808#SECRET',
    'http://127.0.0.1:70000', 'http://127.0.0.1', '',
])
def test_untrusted_proxy_rejected_without_echo(value):
    with pytest.raises(network.NetworkConfigError) as error:
        network.local_proxy_url(value)
    assert 'SECRET' not in str(error.value)


def test_system_settings_follow_port_changes_and_disabled_proxy(monkeypatch):
    monkeypatch.setattr(network, 'read_system_proxy', lambda: '127.0.0.1:10808')
    assert network.resolve_proxy() == 'http://127.0.0.1:10808'
    monkeypatch.setattr(network, 'read_system_proxy', lambda: 'http=127.0.0.1:7897;https=127.0.0.1:7897')
    assert network.resolve_proxy() == 'http://127.0.0.1:7897'
    assert network.resolve_proxy({'mode': 'direct'}) is None
    assert network.resolve_proxy({'mode': 'manual', 'proxy_url': '127.0.0.1:10808'}) == 'http://127.0.0.1:10808'
    monkeypatch.setattr(network, 'read_system_proxy', lambda: None)
    assert network.resolve_proxy() is None
    monkeypatch.setattr(network, 'read_system_proxy', lambda: 'https=remote.example:8080')
    with pytest.raises(network.NetworkConfigError):
        network.resolve_proxy()


def test_client_uses_local_proxy_without_environment_or_redirects(monkeypatch):
    import backend.connectors as connectors
    captured = {}
    monkeypatch.setattr(network, 'read_system_proxy', lambda: '127.0.0.1:10808')
    monkeypatch.setattr(connectors.httpx, 'Client', lambda **kwargs: captured.update(kwargs) or object())
    Binance('key', 'secret')
    assert captured['proxy'] == 'http://127.0.0.1:10808'
    assert captured['trust_env'] is False
    assert captured['follow_redirects'] is False
    assert captured.get('verify', True) is True


@pytest.mark.parametrize('kind,match', [
    (httpx.ConnectTimeout, '连接币安服务器超时'),
    (httpx.ProxyError, '本地代理连接失败'),
    (httpx.ConnectError, '无法建立币安安全连接'),
    (httpx.ReadTimeout, '等待币安响应超时'),
])
def test_network_errors_are_actionable_and_redacted(kind, match):
    def handle(request):
        raise kind('PRIVATE_SECRET_AND_SIGNED_URL', request=request)
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        client = Binance('key', 'secret', http)
        with pytest.raises(SyncError, match=match) as error:
            client.check_permissions()
        assert 'PRIVATE' not in str(error.value)


@pytest.mark.parametrize('status,body,match', [
    (400, {'code': -1021, 'msg': 'PRIVATE'}, '电脑时间'),
    (400, {'code': -1022, 'msg': 'PRIVATE'}, '签名校验'),
    (401, {'code': -2015, 'msg': 'PRIVATE'}, 'IP 白名单'),
    (200, {'code': -2014, 'msg': 'PRIVATE'}, '格式无效'),
    (451, {'msg': 'PRIVATE'}, '服务地区限制'),
    (429, {'msg': 'PRIVATE'}, '请求过于频繁'),
])
def test_binance_error_code_preserved_without_remote_message(status, body, match):
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'serverTime':1_800_000_000_000}) if r.url.path=='/api/v3/time' else httpx.Response(status, json=body))) as http:
        with pytest.raises(SyncError, match=match) as error:
            Binance('key', 'secret', http).check_permissions()
        assert 'PRIVATE' not in str(error.value)


def test_network_settings_api_and_auth(tmp_path, monkeypatch):
    vault = Vault(tmp_path, test_key=b'n' * 32)
    monkeypatch.setattr(network, 'read_system_proxy', lambda: '127.0.0.1:10808')
    app = create_app(vault, run_scheduler=False)
    with TestClient(app) as client:
        endpoint = '/api/settings/binance-network'
        assert client.post(endpoint, json={'mode': 'direct'}).status_code == 401
        token = client.get('/api/bootstrap').json()['token']
        headers = {'X-Folio-Token': token}
        assert client.get('/api/connections').json()['api_network']['route'] == 'http://127.0.0.1:10808'
        result = client.post(endpoint, headers=headers, json={'mode': 'manual', 'proxy_url': '127.0.0.1:7897'})
        assert result.status_code == 200
        assert vault.get('settings', 'api_network')['proxy_url'] == 'http://127.0.0.1:7897'
        result = client.post(endpoint, headers=headers, json={'mode': 'manual', 'proxy_url': 'http://user:PRIVATE@127.0.0.1:10808'})
        assert result.status_code == 422
        assert 'PRIVATE' not in result.text
        app.state.engine.market.running=True
        try:
            assert client.post(endpoint, headers=headers, json={'mode': 'direct'}).status_code == 409
        finally:app.state.engine.market.running=False
        for kind in ('api','mail','browser','desktop'):
            app.state.engine.connectors.active['synthetic-read']={'cancel':threading.Event()}
            vault.put('connector_connection','synthetic-read',{'kind':kind})
            try:
                assert client.post(endpoint, headers=headers, json={'mode': 'direct'}).status_code == 409
                assert vault.get('settings','api_network')['mode']=='manual'
            finally:app.state.engine.connectors.active.clear()
        assert client.post(endpoint, headers=headers, json={'mode': 'direct'}).status_code == 200


def test_current_http_host_passes_saved_network_to_transport(tmp_path, monkeypatch):
    vault = Vault(tmp_path, test_key=b'n' * 32)
    config = {'mode': 'manual', 'proxy_url': 'http://127.0.0.1:7897'}
    vault.put('settings', 'binance_network', config)
    save_snapshot(vault, Snapshot(source='binance_spot', account='test', as_of='2026-09-01T00:00:00Z',
        holdings=[Holding(symbol='USDT', name='USDT', quantity=3, price=1, currency='USD')]))
    before=vault.all('snapshot');calls=[]
    def transport(kind,payload,**limits):
        calls.append((kind,payload['network']))
        return {'data':{'fields':{'code':'OK'},'rows':{}}}
    monkeypatch.setattr('backend.connector_v3.isolate.execute',transport)
    broker=HostBroker(vault)
    operation=Operation(capability='http.request',purpose='Synthetic ordinary query',spec={
        'origin':'https://broker.example','path':'/v1/portfolio','fields':{'code':{'path':'code'}}})
    try:
        observation=broker.execute(operation,{},deadline=time.monotonic()+5,cancel=threading.Event())
        assert observation.data['fields']['code']=='OK'
        assert calls==[('http',config)]
        assert vault.all('snapshot')==before and dashboard(vault)['gross']=='3'
    finally:
        broker.close();vault.db.close()


def test_network_key_upgrade_and_restore_do_not_replace_local_route(tmp_path):
    from backend.backup import export_backup, preview_backup, restore_backup
    from backend.vault import Vault
    old=Vault(tmp_path/'old',test_key=b'O'*32)
    target=Vault(tmp_path/'local',test_key=b'P'*32)
    try:
        old.put('settings','binance_network',{'mode':'direct'})
        assert network.api_settings(old)['mode']=='direct'
        password='synthetic-password'
        data=export_backup(old,password)
        target.put('settings','binance_network',{'mode':'tun'})
        assert preview_backup(target,data,password)['kinds']['settings']['keep']==1
        restore_backup(target,data,password)
        assert network.api_settings(target)['mode']=='tun'
        network.save_api_settings(target,network.ApiNetwork(mode='system'))
        assert target.get('settings','binance_network') is None
        restore_backup(target,data,password)
        assert network.api_settings(target)['mode']=='system'
    finally:
        old.db.close()
        target.db.close()
