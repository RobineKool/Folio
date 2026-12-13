"""Historical protocol 2 timing regressions with synthetic transport under 0.4."""
import copy
import hashlib
import hmac
import httpx
import pytest

from backend.adapters import gateway, network, transport
from backend.adapters.bybit_accounts import policy, example, synthetic_responses
from backend.adapters.package import AdapterError, read_json
from backend.adapters.schema import Manifest


@pytest.fixture(autouse=True)
def historical_protocol_context(monkeypatch):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')


class Clock:
    def __init__(self, skew=0):
        self.elapsed = 0
        self.skew = skew

    def monotonic(self):
        return self.elapsed / 1000

    def time(self):
        return (self.server_time + self.skew) / 1000

    @property
    def server_time(self):
        return 1792000000000 + self.elapsed


def environment(monkeypatch, *, skew=0, dns_ms=0, respond=None):
    clock = Clock(skew)
    monkeypatch.setattr(gateway, 'time', clock)
    monkeypatch.setattr(network, 'time', clock)
    monkeypatch.setattr(transport, 'time', clock)
    calls, dns_calls = [], []
    values = synthetic_responses()
    raw = policy()
    original_client = httpx.Client

    def remote(request):
        if request.url.host == '1.1.1.1':
            dns_calls.append(request)
            assert not any(key.lower().startswith('x-bapi') for key in request.headers)
            assert dict(request.url.params) == {'name': 'api.bybit.com', 'type': '1'}
            clock.elapsed += dns_ms
            return httpx.Response(200, json={'Status': 0, 'TC': False,
                'Question': [{'name': 'api.bybit.com.', 'type': 1}],
                'Answer': [{'type': 1, 'data': '93.184.216.34'}]})
        assert request.url.host == '93.184.216.34'
        assert request.headers['Host'] == 'api.bybit.com'
        name = next(name for name, op in raw['operations'].items()
            if request.url.path == op['path'] and dict(request.url.params) == {
                k: str(v) for k, v in op.get('constants', {}).items()})
        calls.append((name, request))
        if not raw['operations'][name].get('public'):
            stamp = request.headers['X-BAPI-TIMESTAMP']
            window = request.headers['X-BAPI-RECV-WINDOW']
            assert window == '5000'  # No silent expansion of the signed policy window.
            payload = (stamp + 'synthetic-key' + window).encode() + request.url.query
            assert request.headers['X-BAPI-SIGN'] == hmac.new(
                b'synthetic-secret', payload, hashlib.sha256).hexdigest()
            if respond:
                custom = respond(name, request, clock, calls)
                if custom is not None:
                    return httpx.Response(200, json=custom)
            if not clock.server_time - int(window) <= int(stamp) < clock.server_time + 1000:
                return httpx.Response(200, json={'retCode': 10002,
                    'retMsg': 'PRIVATE_REMOTE_KEY_UID', 'time': clock.server_time})
        else:
            assert not any(key.lower().startswith('x-bapi') for key in request.headers)
        clock.elapsed += 150
        return httpx.Response(200, json=copy.deepcopy(values[name]))

    def client(**kwargs):
        assert kwargs['proxy'] == 'http://127.0.0.1:10808'
        assert not kwargs['trust_env'] and not kwargs['follow_redirects']
        return original_client(transport=httpx.MockTransport(remote), trust_env=False)

    monkeypatch.setattr(network.httpx, 'Client', client)
    monkeypatch.setattr(network, 'tls_context', lambda host: None)
    return clock, calls, dns_calls


def query(scopes=None):
    return gateway.acquire(policy(), Manifest.model_validate(read_json(example()['manifest.json'])).model_dump(),
        {'api_key': 'synthetic-key', 'api_secret': 'synthetic-secret'}, {},
        scopes=scopes or ['earn_flexible', 'earn_onchain'],
        network={'mode': 'manual', 'proxy_url': '127.0.0.1:10808'})


def test_slow_proxy_dns_does_not_expire_signatures(monkeypatch):
    _, calls, dns_calls = environment(monkeypatch, dns_ms=7000)
    result = query()
    assert set(result.scopes) == {'earn_flexible', 'earn_onchain'}
    names = [name for name, _ in calls]
    assert names.count('identity') == 1
    assert names.count('earn_flexible') == names.count('earn_onchain') == 2
    assert len(dns_calls) == len(calls)


@pytest.mark.parametrize('skew', [-120000, 120000])
def test_clock_drift_recovers_once_with_fresh_signature_and_same_parameters(monkeypatch, skew):
    _, calls, _ = environment(monkeypatch, skew=skew, dns_ms=7000)
    result = query()
    assert set(result.scopes) == {'earn_flexible', 'earn_onchain'}
    assert [name for name, _ in calls].count('identity') == 2
    first, retry = calls[0][1], calls[1][1]
    assert first.url == retry.url and first.content == retry.content
    assert first.headers['X-BAPI-SIGN'] != retry.headers['X-BAPI-SIGN']


def test_later_earn_failure_recovers_without_restarting_or_skipping_inventory(monkeypatch):
    def jump(name, request, clock, calls):
        if name == 'earn_flexible' and sum(n == name for n, _ in calls) == 1:
            clock.skew = -120000
            return {'retCode': 10002, 'time': clock.server_time, 'retMsg': 'PRIVATE_KEY'}
    _, calls, _ = environment(monkeypatch, respond=jump)
    result = query()
    assert set(result.scopes) == {'earn_flexible', 'earn_onchain'}
    assert [name for name, _ in calls].count('identity') == 1
    assert [name for name, _ in calls].count('earn_flexible') == 3
    assert [name for name, _ in calls].count('earn_onchain') == 2


def test_persistent_time_error_stops_after_one_retry_without_echoing_remote_data(monkeypatch):
    def failure(name, request, clock, calls):
        return {'retCode': 10002, 'time': clock.server_time, 'retMsg': 'PRIVATE_KEY_UID'}
    _, calls, _ = environment(monkeypatch, respond=failure)
    with pytest.raises(AdapterError, match='retCode=10002') as error:
        query()
    assert [name for name, _ in calls] == ['identity', 'identity']
    assert 'PRIVATE' not in str(error.value)


@pytest.mark.parametrize('stamp', [None, True, '1792000000000', 1792000000000.0, -1, 10**30])
def test_invalid_server_time_does_not_trigger_retry(monkeypatch, stamp):
    def failure(name, request, clock, calls):
        return {'retCode': 10002, 'time': stamp, 'retMsg': 'PRIVATE_KEY_UID'}
    _, calls, _ = environment(monkeypatch, respond=failure)
    with pytest.raises(AdapterError, match='retCode=10002'):
        query()
    assert [name for name, _ in calls] == ['identity']


@pytest.mark.parametrize('code', [10004, 10005, 10010])
def test_non_time_errors_are_not_retried(monkeypatch, code):
    def failure(name, request, clock, calls):
        return {'retCode': code, 'time': clock.server_time, 'retMsg': 'PRIVATE_KEY_UID'}
    _, calls, _ = environment(monkeypatch, respond=failure)
    with pytest.raises(AdapterError, match=f'retCode={code}'):
        query()
    assert [name for name, _ in calls] == ['identity']


def test_only_one_time_recovery_is_allowed_across_the_whole_query(monkeypatch):
    def failure(name, request, clock, calls):
        if len(calls) == 1 or name == 'earn_flexible':
            return {'retCode': 10002, 'time': clock.server_time}
    _, calls, _ = environment(monkeypatch, respond=failure)
    with pytest.raises(AdapterError, match='retCode=10002'):
        query(['earn_flexible'])
    assert [name for name, _ in calls] == ['identity', 'identity', 'earn_flexible']


def test_time_recovery_still_checks_read_only_identity(monkeypatch):
    def failure(name, request, clock, calls):
        if len(calls) == 1:
            return {'retCode': 10002, 'time': clock.server_time}
        return {'retCode': 0, 'result': {'readOnly': 0, 'userID': 123456}}
    _, calls, _ = environment(monkeypatch, respond=failure)
    with pytest.raises(AdapterError, match='API_READ_ONLY'):
        query()
    assert [name for name, _ in calls] == ['identity', 'identity']


def test_expired_time_error_never_retries(monkeypatch):
    def failure(name, request, clock, calls):
        clock.elapsed += policy().get('max_seconds', 180) * 1000
        return {'retCode': 10002, 'time': clock.server_time}
    _, calls, _ = environment(monkeypatch, respond=failure)
    with pytest.raises(AdapterError, match='时限'):
        query()
    assert [name for name, _ in calls] == ['identity']
