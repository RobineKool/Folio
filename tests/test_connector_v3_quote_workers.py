"""Signed stock previews with real spawned HTTP and Wasm workers, offline."""
import os
import threading
import time
from datetime import datetime,timedelta,timezone
from functools import partial
from pathlib import Path

import httpx
import pytest

from backend.connector_v3 import isolate
from backend.connector_v3.baselines import BaselineBody
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.packages.binance import generate
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.network import ApiNetwork,save_api_settings
from backend.vault import Vault
from tests.test_connector_v3_http import mock_http


SYMBOLS=('AAPL','MSFT','SPY')


def exchange_worker(pipe,kind,content,*,failure,trace):
    # Spawn imports the real worker in the child. Stub only DNS and the remote
    # HTTP server, so errors still travel over the production pipe.
    values=generate.synthetic()
    values['funding']=[dict(asset='EQ_'+s,free=str(i),locked='0',freeze='0',withdrawing='0')
                       for i,s in enumerate(SYMBOLS,1)]
    def remote(request):
        path=request.url.path
        if path=='/api/v3/time':
            return httpx.Response(200,json={'serverTime':int(time.time()*1000)})
        if path=='/api/v3/account':return httpx.Response(200,json=values['spot'])
        if path=='/sapi/v1/account/apiRestrictions':
            if failure=='mandatory':return httpx.Response(503)
            return httpx.Response(200,json=values['authorization'])
        if path=='/sapi/v1/asset/get-funding-asset':return httpx.Response(200,json=values['funding'])
        if path=='/sapi/v1/equity/trade/history':
            args=request.url.params
            return httpx.Response(200,json={'total':0,'page':int(args['current']),'size':int(args['size']),'rows':[]})
        assert path=='/sapi/v1/equity/market/quote'
        symbol=request.url.params['symbol']
        with trace.open('a',encoding='ascii') as file:
            print(symbol,os.getpid(),file=file)
        if failure in ('hang','cancel') and symbol==SYMBOLS[0]:
            time.sleep(30)  # Longer than the signed quote deadline.
        if isinstance(failure,tuple) and symbol in failure:
            return httpx.Response(200,content=b'') if symbol=='MSFT' else httpx.Response(503)
        return httpx.Response(200,json={'symbol':symbol,'bidPrice':'100','askPrice':'102'})

    with pytest.MonkeyPatch.context() as patch:
        mock_http(patch,remote)
        isolate._run_worker(pipe,kind,content)


@pytest.fixture
def stock_preview(tmp_path,monkeypatch):
    trace=tmp_path/'quotes.txt'
    vault=Vault(tmp_path/'ledger',test_key=b'Q'*32)
    save_api_settings(vault,ApiNetwork(mode='direct'))
    service=ConnectorService(vault,enabled=True)
    def preview(method,failure):
        monkeypatch.setattr(isolate,'_run_worker',partial(exchange_worker,failure=failure,trace=trace))
        package=service.inspect(Path('backend/adapters/bundled/org.folio.binance.folio-adapter').read_bytes())
        service.install(package['preview_id'],package['digest'],package['permission_hash'])
        ident=package['manifest']['id']
        account=service.create_account(ident,'Synthetic')['id']
        key=service.configure(ConnectionBody(adapter_id=ident,account_id=account,method=method,scopes=['stocks'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        service.credentials(key,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
        if method=='stock_history':
            holdings=[dict(market='us_stock',symbol=s,name=s,category='stock',currency='USD',quantity=str(i),cost='90')
                      for i,s in enumerate(SYMBOLS,1)]
            service.save_baseline(key,BaselineBody(as_of=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat(),
                holdings=holdings,complete=True,connection_revision=service.connection(key)['revision']))
        class CancelAtFirstQuote(threading.Event):
            def is_set(self):
                if trace.exists():self.set()
                return super().is_set()
        return service.preview(key,cancel=CancelAtFirstQuote() if failure=='cancel' else None)
    try:yield preview,trace,vault
    finally:service.close();vault.db.close()


@pytest.mark.parametrize('method',['api','stock_history'])
@pytest.mark.parametrize('failure',[(),('AAPL',),('MSFT',),('SPY',),SYMBOLS[:2],SYMBOLS],
                         ids=['success','first-503','middle-empty','last-503','two-fail','all-fail'])
def test_optional_quotes_preserve_other_prices_and_verified_quantities(stock_preview,method,failure):
    preview,trace,vault=stock_preview
    snapshot,=preview(method,failure)['snapshots']
    assert {h['symbol']:(h['quantity'],h['price'],h['value']) for h in snapshot['holdings']}=={
        s:(str(i),None if s in failure else '101',None if s in failure else str(i*101)) for i,s in enumerate(SYMBOLS,1)}
    calls=[line.split() for line in trace.read_text(encoding='ascii').splitlines()]
    assert [s for s,_ in calls]==list(SYMBOLS)
    assert all(int(pid)!=os.getpid() for _,pid in calls)
    if not failure:assert len({pid for _,pid in calls})==1
    assert not vault.all('snapshot') and not vault.all('current')


def test_timeout_only_skips_first_quote(stock_preview):
    preview,trace,vault=stock_preview
    snapshot,=preview('api','hang')['snapshots']
    assert {h['symbol']:(h['quantity'],h['price']) for h in snapshot['holdings']}=={
        'AAPL':('1',None),'MSFT':('2','101'),'SPY':('3','101')}
    calls=[line.split() for line in trace.read_text(encoding='ascii').splitlines()]
    assert [s for s,_ in calls]==list(SYMBOLS)
    assert calls[1][1]==calls[2][1]
    assert not vault.all('snapshot') and not vault.all('current')


def test_user_cancellation_stops_before_worker_replacement(stock_preview):
    preview,trace,vault=stock_preview
    with pytest.raises(ConnectorError,match='CANCELLED'):
        preview('stock_history','cancel')
    assert [line.split()[0] for line in trace.read_text(encoding='ascii').splitlines()]==['AAPL']
    assert not vault.all('snapshot') and not vault.all('current')


def test_required_http_failure_still_stops_before_optional_quotes(stock_preview):
    preview,trace,vault=stock_preview
    with pytest.raises(ConnectorError,match='HTTP'):preview('api','mandatory')
    assert not trace.exists() and not vault.all('snapshot') and not vault.all('current')
