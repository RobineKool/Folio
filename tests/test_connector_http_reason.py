"""Ordinary transport failures report only fixed, host-owned diagnostic labels."""
import threading
import time
import pytest
from backend.adapters.package import AdapterError
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import acquire
from tests.test_connector_v3_http import spec
from tests.test_connector_v3_service import setup

@pytest.mark.parametrize('prefix,reason', [('API_HTTP_403','HTTP_403'),('API_HTTP_451','HTTP_451'),
 ('API_HTTP_429','HTTP_429'),('API_DNS','DNS'),('API_PROXY','PROXY'),('API_FAKE_IP','FAKE_IP'),('API_DNS_TIMEOUT','DNS_TIMEOUT'),('API_DNS_CONNECT','DNS_CONNECT'),('API_TIMEOUT','TIMEOUT'),('API_TLS','TLS')])
def test_fixed_transport_reason_keeps_generic_code_and_drops_private_details(monkeypatch,prefix,reason):
    def failed(*args,**kwargs):raise AdapterError(prefix+'：SYNTHETIC-LOCAL-DETAIL')
    monkeypatch.setattr('backend.adapters.network.fetch',failed)
    with pytest.raises(ConnectorError) as caught:
        acquire(spec().model_dump(),{}, {},{},time.monotonic()+5)
    assert caught.value.code=='HTTP' and caught.value.http_reason==reason
    assert 'SYNTHETIC-LOCAL-DETAIL' not in str(caught.value)

def test_worker_transfers_fixed_reason_only(monkeypatch):
    from backend.connector_v3.isolate import _worker
    from backend.adapters.package import read_json
    monkeypatch.setattr('backend.adapters.limits.process_memory_limit',lambda:None)
    def failed(**kwargs):raise ConnectorError('HTTP',http_reason='HTTP_403')
    monkeypatch.setattr('backend.connector_v3.http.acquire',failed)
    class Pipe:
        def send_bytes(self,raw):self.value=read_json(raw)
        def close(self):pass
    pipe=Pipe();_worker(pipe,'http',{})
    assert pipe.value=={'error':'HTTP','http_reason':'HTTP_403'}
    assert ConnectorError(**{'code':pipe.value['error'],'http_reason':pipe.value['http_reason']}).http_reason=='HTTP_403'

def test_unknown_reason_is_not_public():
    e=ConnectorError('HTTP',http_reason='SYNTHETIC-LOCAL-DETAIL')
    assert not e.http_reason and 'SYNTHETIC-LOCAL-DETAIL' not in str(e)


def test_service_retains_fixed_reason_in_public_failure_and_history(setup,monkeypatch):
    service,key,_,_=setup
    def unavailable(*args,**kwargs):raise ConnectorError('HTTP',http_reason='HTTP_403')
    monkeypatch.setattr('backend.connector_v3.service.run',unavailable)
    with pytest.raises(ConnectorError) as caught:service.preview(key,data=b'{}')
    assert caught.value.http_reason=='HTTP_403'
    state=service.connections()[0]['state']
    assert state['code']=='HTTP' and 'HTTP 403' in state['message']
    assert 'HTTP 403' in service.vault.all('import_run')[0]['message']
    assert not service.vault.all('snapshot')
