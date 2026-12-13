"""Regression for actual send spacing after DNS and refreshed JSON signatures."""
import hashlib
import hmac

import httpx
import pytest

from backend.adapters import network
from backend.adapters.package import canonical
from backend.connector_v3.http import acquire
from tests.test_connector_v3_http import SECRETS,hmac_auth,mock_http,spec
from tests.test_connector_v3_http_external_clock import SOURCE,STAMP,SUCCESS,clock,declaration


@pytest.mark.parametrize('mode',['external','legacy'])
def test_slow_first_dns_cannot_collapse_spacing_before_the_next_wire_request(monkeypatch,clock,mode):
    wire=[];lookups=[]
    def remote(request):
        wire.append(clock.now)
        if len(wire)==1:
            return httpx.Response(200,json={'server':{'ms':STAMP}} if mode=='external' else {'code':10002,'time':STAMP})
        return httpx.Response(200,json=SUCCESS)
    mock_http(monkeypatch,remote)
    def dns(*args,**kwargs):
        lookups.append(1)
        if len(lookups)==1:clock.now+=5
        return [(2,1,6,'',('93.184.216.34',443))]
    monkeypatch.setattr(network.socket,'getaddrinfo',dns)
    value=declaration() if mode=='external' else spec(auth=hmac_auth(
        clock_recovery={'error':'code','equals':10002,'server_time':'time'}))
    result=acquire(value.model_dump(),{},SECRETS,{'mode':'direct'},clock.now+20)
    assert len(wire)==2 and result['data']['response']['code']==0
    assert wire[1]-wire[0]>=.0999
    # The broker carries the completion anchor into the next worker, which must
    # not use an earlier DNS-start anchor to waive cross-operation spacing.
    assert result['last_request']>=wire[-1]


def test_refreshed_post_json_body_and_timestamp_are_signed_without_widening_the_clock_request(monkeypatch,clock):
    calls=[]
    def remote(request):
        calls.append(request)
        if request.url.path==SOURCE['path']:
            assert request.method=='GET' and request.content==b'' and 'X-Request' not in request.headers
            assert 'X-API-KEY' not in request.headers and not request.url.query
            return httpx.Response(200,json={'server':{'ms':STAMP}})
        assert request.method=='POST' and request.content==canonical({'asset':'BTC','enabled':False})
        assert request.headers['X-Request']=='SIGNED-ONLY' and not request.url.query
        timestamp=request.headers['X-TIME'];assert STAMP<=int(timestamp)<STAMP+1000
        message=request.content.decode()+timestamp
        assert request.headers['X-SIGN']==hmac.new(SECRETS['api_secret'].encode(),message.encode(),hashlib.sha256).hexdigest()
        return httpx.Response(200,json=SUCCESS)
    mock_http(monkeypatch,remote)
    value=spec(method='POST',encoding='json',constants={'asset':'BTC','enabled':False},headers={'X-Request':'SIGNED-ONLY'},
        auth=hmac_auth(parts=[{'source':'body'},{'source':'timestamp'}],external_clock=SOURCE))
    result=acquire(value.model_dump(),{},SECRETS,{'mode':'direct'},clock.now+20)
    assert result['request_count']==len(calls)==2 and result['data']['response']['code']==0
