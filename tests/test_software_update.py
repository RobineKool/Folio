import base64
import hashlib
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from backend import updates
from backend.app import create_app
from tests.test_shared_core_services import local


def release(monkeypatch,body=b'synthetic',*,target=None,tamper=False,sign_version='1.0.0'):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(updates,'PUBLIC_KEY',key.public_key().public_bytes_raw())
    digest = hashlib.sha256(body).hexdigest()
    signature = key.sign(updates.signed_message(sign_version,digest))
    def respond(request):
        assert request.method=='GET' and not request.headers.get('authorization')
        if request.url.path.endswith('/latest'):
            return httpx.Response(302,headers={'Location':target or updates.RELEASES+'/tag/v1.0.0'})
        if request.url.path.endswith('.sig'):
            return httpx.Response(200,content=digest.encode()+b' '+base64.b64encode(signature))
        return httpx.Response(200,content=b'altered' if tamper else body)
    return httpx.Client(transport=httpx.MockTransport(respond))


def test_verify_before_staging_and_check_again_before_execution(monkeypatch,tmp_path):
    with release(monkeypatch) as client:
        version=updates.latest(client)
        assert version=='1.0.0'
        path,digest=updates.stage(client,version,tmp_path,lambda:False)
    assert path.read_bytes()==b'synthetic'
    commands=[]
    monkeypatch.setattr(updates.subprocess,'Popen',lambda args,**kwargs:commands.append(args))
    updates.launch_after_exit(path,digest)
    assert commands[0][0]==str(path)
    assert '/NORESTART' in commands[0] and any(arg.startswith('/DIR=') for arg in commands[0])
    path.write_bytes(b'changed')
    with pytest.raises(updates.UpdateError):
        updates.launch_after_exit(path,digest)
    assert len(commands)==1


@pytest.mark.parametrize('options',[{'sign_version':'0.4.4'},{'tamper':True}])
def test_bad_or_replayed_update_never_staged(options,monkeypatch,tmp_path):
    with release(monkeypatch,**options) as client, pytest.raises(updates.UpdateError):
        updates.stage(client,'1.0.0',tmp_path,lambda:False)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('target',['https://untrusted.invalid/tag/v1.0.0',
    updates.RELEASES+'/tag/v0.8.0-rc.1', updates.RELEASES+'/tag/v1.2.3?download=1'])
def test_reject_other_channels(target,monkeypatch):
    with release(monkeypatch,target=target) as client, pytest.raises(updates.UpdateError):
        updates.latest(client)


def test_disable_persists_and_cancels_pending(local,monkeypatch):
    app=create_app(local,run_scheduler=False)
    manager=app.state.updates
    manager.installed=True
    manager.pending=(Path('unused'),'unused')
    with TestClient(app) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        assert client.get('/api/updates').json()['enabled']
        assert not client.post('/api/updates/settings',json={'enabled':False}).json()['ready']
        assert not updates.Updates(local).start(automatic=True)['busy']
        manager.finish()


def test_source_only_checks_and_uses_numeric_order(local,monkeypatch):
    monkeypatch.setattr(updates,'APP_VERSION','0.5.9')
    assert updates.newer('0.5.10') and not updates.newer('0.5.8')
    manager=updates.Updates(local)
    client=release(monkeypatch)
    monkeypatch.setattr(updates.httpx,'Client',lambda **kw:client)
    monkeypatch.setattr(updates,'resolve_proxy',lambda _:None)
    monkeypatch.setattr(updates,'stage',lambda *args:pytest.fail('never replace working copy'))
    manager._check(0,True)
    assert manager.status()['available'] and not manager.pending
