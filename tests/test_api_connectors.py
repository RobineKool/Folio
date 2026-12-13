from datetime import datetime
from email.message import EmailMessage
import pytest
import httpx
from fastapi.testclient import TestClient
from backend.app import create_app, Engine
from backend.legacy_connectors import LegacyConnectorRetired
from backend.vault import Vault
from backend.models import Snapshot, Holding
from backend.connectors import Binance, SyncError, sync_mail
from backend.portfolio import save_snapshot, dashboard
from tests.fixtures.legacy_archives import historical_parser_package


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'k' * 32)


@pytest.fixture
def client(vault):
    with TestClient(create_app(vault, run_scheduler=False)) as c:
        yield c


def login(client):
    return {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}


def test_local_auth_csrf_and_origin(client):
    assert client.get('/api/dashboard').status_code == 401
    token = login(client)
    assert client.get('/api/dashboard').status_code == 200
    assert client.post('/api/settings/base?base=USD', json={}).status_code == 403
    assert client.post('/api/settings/base?base=USD', json={}, headers=token).status_code == 200
    assert client.get('/api/bootstrap', headers={'origin':'https://evil.example'}).status_code == 403
    assert client.get('/api/bootstrap', headers={'host':'evil.example'}).status_code == 403
    assert client.get('/api/bootstrap', headers={'sec-fetch-site':'cross-site'}).status_code == 403


def test_credentials_never_echoed(client):
    headers = login(client)
    secret = 'TEST_SUPER_PRIVATE_SECRET'
    r = client.post('/api/credentials/binance', json={'api_key': 'key', 'api_secret': secret}, headers=headers)
    assert r.status_code == 410
    assert secret not in r.text
    assert secret not in client.get('/api/connections').text
    assert secret not in client.get('/api/dashboard').text
    r = client.post('/api/credentials/binance', json={'api_secret': secret * 100}, headers=headers)
    assert r.status_code == 422
    assert secret not in r.text


def test_manual_preview_commit_and_pnl(client):
    headers = login(client)
    payload = {'source':'manual','account':'合成手工账户','as_of':'2026-09-01T00:00:00+08:00','holdings':[{'symbol':'TEST','name':'测试基金','category':'money_fund','risk':'low','currency':'USD','quantity':'100','price':'1.01','cost':'100'}]}
    r = client.post('/api/import/manual', json=payload, headers=headers)
    assert r.status_code == 200, r.text
    assert not client.get('/api/dashboard').json()['holdings']
    key = r.json()['preview_id']
    assert client.post('/api/import/commit/'+key,json={},headers=headers).status_code == 200
    state = client.get('/api/dashboard').json()
    assert state['net'] == '101.00'
    assert state['pnl']['unrealized'] == '1.00'
    assert client.post('/api/import/commit/'+key,json={},headers=headers).status_code == 400


def test_csv_import_uses_same_validation(client):
    headers=login(client)
    content='symbol,name,category,risk,currency,quantity,price,cost\nA,Test,stock,high,USD,1,2,1\n'
    r=client.post('/api/import/csv',files={'file':('data.csv',content.encode(),'text/csv')},data={'source':'manual','account':'test','as_of':'2026-09-01T00:00:00+08:00'},headers=headers)
    assert r.status_code == 200
    assert r.json()['snapshot']['holdings'][0]['value'] == '2'


def test_saving_and_deleting_shared_mail_authorization_preserves_legacy_document_password(client, vault):
    headers=login(client)
    vault.put('secret','mail',{'pdf_password':'example-password'})
    result=client.post('/api/credentials/mail',json={'auth_code':'abcdefghijklmnop'},headers=headers)
    assert result.status_code==200
    assert client.get('/api/connections').json()['credentials']['mail']['auth_code'] is True
    assert client.delete('/api/credentials/mail',headers=headers).status_code==200
    assert client.get('/api/connections').json()['credentials']['mail']=={'pdf_password':True}


def test_binance_query_allowlist_and_permissions():
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'serverTime':1_800_000_000_000} if request.url.path=='/api/v3/time' else {'enableReading':True,'enableWithdrawals':True}))
    client=Binance('key','secret',httpx.Client(transport=transport))
    with pytest.raises(SyncError):
        client.request('/api/v3/order',method='POST')
    with pytest.raises(SyncError, match='读取以外'):
        client.check_permissions()


def test_pagination_complete_and_signature():
    requests=[]
    def handle(request):
        if request.url.path=='/api/v3/time':return httpx.Response(200,json={'serverTime':1_800_000_000_000})
        requests.append(request)
        page=int(request.url.params['current'])
        return httpx.Response(200,json={'total':101,'rows':[{'asset':'A'}] * (100 if page==1 else 1)})
    client=Binance('test-key','secret',httpx.Client(transport=httpx.MockTransport(handle)))
    assert len(client.pages('/sapi/v1/simple-earn/locked/position'))==101
    assert all('signature' in r.url.params for r in requests)
    assert all(r.headers['x-mbx-apikey']=='test-key' for r in requests)


def test_funding_is_post_query_and_stablecoin_is_priced():
    seen=[]
    def handle(request):
        seen.append((request.method,request.url.path))
        path=request.url.path
        if path=='/api/v3/time':return httpx.Response(200,json={'serverTime':1_800_000_000_000})
        if path.endswith('apiRestrictions'):return httpx.Response(200,json={'enableReading':True})
        if path.endswith('get-funding-asset'):return httpx.Response(200,json=[{'asset':'USDC','free':'10','locked':'1','freeze':'2','withdrawing':'3'}])
        if path.endswith('ticker/price'):return httpx.Response(200,json=[{'symbol':'USDCUSDT','price':'0.999'}])
        return httpx.Response(200,json={'data':{'currency':'USD','amount':'0.998'}})
    client=Binance('key','secret',httpx.Client(transport=httpx.MockTransport(handle)))
    snap=client.crypto('binance_funding',historical_parser_package('org.folio.binance'))
    assert ('POST','/sapi/v1/asset/get-funding-asset') in seen
    assert snap.holdings[0].quantity==16
    assert str(snap.holdings[0].price)=='0.997002'


def test_retired_earn_entry_preserves_last_success(vault,monkeypatch):
    snap=Snapshot(source='binance_earn',account='币安主账户',as_of='2026-09-01T00:00:00+08:00',holdings=[Holding(symbol='USDT',name='USDT',currency='USD',quantity=10,price=1)])
    save_snapshot(vault,snap)
    engine=Engine(vault)
    vault.put('job','binance_earn',{'status':'success','last_success':'2026-09-01T00:00:00+08:00'})
    def unused(*args,**kwargs):pytest.fail('Retired host entry must not read the source')
    monkeypatch.setattr(Binance,'crypto',unused)
    history=vault.all('snapshot');job=vault.get('job','binance_earn')
    with pytest.raises(LegacyConnectorRetired):engine.run('binance_earn')
    assert dashboard(vault)['gross']=='10'
    assert vault.all('snapshot')==history and vault.get('job','binance_earn')==job


def test_reference_job_does_not_overlap(vault):
    engine=Engine(vault)
    engine.active.add('fx')
    assert engine.trigger('fx') is False
    engine.active.clear()


def test_imap_readonly_peek_account_match_and_dedup(vault,monkeypatch):
    import backend.connectors as mod
    calls=[]
    msg=EmailMessage();msg['From']='statements@example.com';msg['Subject']='Daily Statement';msg.set_content('Attachment')
    msg.add_attachment(b'%PDF-fixture',maintype='application',subtype='pdf',filename='statement.pdf')
    raw=msg.as_bytes()
    class Mail:
        def __init__(self,*a,**kw):pass
        def login(self,*a):return 'OK',[]
        def select(self,name,readonly):calls.append(('select',readonly));return 'OK',[]
        def response(self,*a):return 'UIDVALIDITY',[b'10']
        def uid(self,command,*args):
            calls.append((command,args))
            if command=='search':return 'OK',[b'1']
            if 'HEADER' in args[1]:return 'OK',[(f'1 (RFC822.SIZE {len(raw)} BODY[HEADER])'.encode(),b'From: statements@example.com\r\nSubject: Daily Statement\r\n')]
            return 'OK',[(b'1 BODY[]',raw)]
        def logout(self):pass
    monkeypatch.setattr(mod.imaplib,'IMAP4_SSL',Mail)
    snap=Snapshot(source='usmart',account='verified',as_of='2026-09-01T00:00:00+08:00',holdings=[],source_hash='same')
    monkeypatch.setattr(mod,'parse_statement_isolated',lambda *a:snap)
    config={'host':'imap.qq.com','username':'isolated@example.com','sender':'statements@example.com','subject':'Statement','expected_account':'verified'}
    secret={'auth_code':'fake','pdf_password':'fake'}
    sync_mail(vault,config,secret);sync_mail(vault,config,secret)
    assert len(vault.all('snapshot'))==1
    assert ('select',True) in calls
    assert all('BODY.PEEK' in args[1] for command,args in calls if command=='fetch')
    assert not any(command=='store' for command,args in calls)
