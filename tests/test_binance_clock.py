import hashlib
import hmac
from urllib.parse import urlencode

import httpx
import pytest

from backend.connectors import Binance, SyncError

SERVER = 1_800_000_000_000


def test_signed_calls_use_server_time_and_ignore_wall_clock_jumps(monkeypatch):
    clock = [50.0]
    monkeypatch.setattr('backend.connectors.time.monotonic', lambda: clock[0])
    monkeypatch.setattr('backend.connectors.time.time', lambda: 123)
    seen = []
    def handle(req):
        seen.append(req)
        if req.url.path == '/api/v3/time':
            clock[0] += .2
            assert 'X-MBX-APIKEY' not in req.headers
            assert not req.url.query
            return httpx.Response(200, json={'serverTime': SERVER})
        payload = dict(req.url.params)
        signature = payload.pop('signature')
        assert signature == hmac.new(b'secret', urlencode(payload).encode(), hashlib.sha256).hexdigest()
        assert req.headers['X-MBX-APIKEY'] == 'key'
        assert payload['recvWindow'] == '5000'
        return httpx.Response(200, json={'enableReading': True})
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        client = Binance('key', 'secret', http)
        client.check_permissions()
        first = int(seen[-1].url.params['timestamp'])
        assert first == SERVER - 150
        clock[0] += 10
        monkeypatch.setattr('backend.connectors.time.time', lambda: 9_999_999_999)
        client.check_permissions()
        assert int(seen[-1].url.params['timestamp']) == first + 10_000
        assert sum(r.url.path == '/api/v3/time' for r in seen) == 1
        clock[0] += 61
        client.check_permissions()
        assert sum(r.url.path == '/api/v3/time' for r in seen) == 2


@pytest.mark.parametrize('method,path', [('GET','/api/v3/account'),('POST','/sapi/v1/asset/get-funding-asset')])
@pytest.mark.parametrize('recover', [True, False])
def test_timestamp_retry_is_once_and_resigns_original_request(method, path, recover):
    counts = {'time': 0, 'signed': 0}
    signatures = []
    def handle(req):
        if req.url.path == '/api/v3/time':
            counts['time'] += 1
            return httpx.Response(200, json={'serverTime': SERVER + counts['time'] * 10_000})
        counts['signed'] += 1
        assert req.method == method and req.url.path == path
        assert req.url.params['asset'] == 'BTC'
        signatures.append(req.url.params['signature'])
        if counts['signed'] == 1 or not recover:
            return httpx.Response(400, json={'code': -1021, 'msg':'PRIVATE'})
        return httpx.Response(200, json={'ok':True})
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        client = Binance('key', 'secret', http)
        params = {'asset':'BTC'}
        if recover:
            assert client.request(path, params, method) == {'ok':True}
        else:
            with pytest.raises(SyncError, match='自动校准') as error:
                client.request(path, params, method)
            assert 'PRIVATE' not in str(error.value)
        assert params == {'asset':'BTC'}
        assert counts == {'time':2, 'signed':2}
        assert signatures[0] != signatures[1]


@pytest.mark.parametrize('body', [{}, [], {'serverTime':True}, {'serverTime':'1800000000000'}, {'serverTime':0}])
def test_bad_clock_stops_before_sending_credentials(body):
    def handle(req):
        assert req.url.path == '/api/v3/time'
        assert 'X-MBX-APIKEY' not in req.headers
        return httpx.Response(200, json=body)
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        with pytest.raises(SyncError, match='校准返回无效'):
            Binance('key','secret',http).check_permissions()


def test_slow_clock_does_not_send_inaccurately_timed_request(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr('backend.connectors.time.monotonic', lambda: clock[0])
    def handle(req):
        assert req.url.path == '/api/v3/time'
        clock[0] += 3
        return httpx.Response(200, json={'serverTime':SERVER})
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        with pytest.raises(SyncError, match='延迟超过'):
            Binance('key','secret',http).check_permissions()


def test_unsigned_quotes_need_no_clock_request():
    def handle(req):
        assert req.url.path == '/api/v3/ticker/price'
        assert 'X-MBX-APIKEY' not in req.headers and not req.url.query
        return httpx.Response(200, json=[])
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        assert Binance('key','secret',http).request('/api/v3/ticker/price',signed=False) == []
