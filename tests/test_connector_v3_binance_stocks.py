"""Actual Binance stock Wasm with synthetic HTTP, baseline and quote inputs."""
import copy
import itertools
import json
from pathlib import Path
from datetime import datetime,timedelta,timezone
from decimal import Decimal

import pytest

from backend.connector_v3.baselines import BaselineBody
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.position_reconstruction import milliseconds
from backend.connector_v3.packages.binance import generate
from backend.connector_v3.runtime import execute_step as isolated_step
from backend.portfolio import dashboard
from tests.test_connector_v3_binance import installed,api,fast_wasm,connect


@pytest.fixture
def stocks(api):
    values,calls=api;at=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=14)
    start=milliseconds(at)
    oracle=json.loads(Path('tests/fixtures/binance_stage6_baseline.json').read_text(encoding='utf-8'))['stocks'][0]
    rows=[{**r,'executionAt':start+r['executionAt']-1000,'updatedAt':start+r['updatedAt']-1000} for r in oracle['fills']]
    rows.append({'executionId':'boundary','symbol':'MSFT','side':'BUY','qty':'2','executionAt':start+7*86400000,'updatedAt':start+7*86400000})
    state={'rows':rows}
    def history(args):
        left,right,page,size=(int(args[k][0]) for k in ('startTime','endTime','current','size'))
        selected=[r for r in state['rows'] if left<=r['executionAt']<=right]
        return {'total':len(selected),'page':page,'size':size,'rows':copy.deepcopy(selected[(page-1)*size:page*size])}
    def quote(args):
        symbol=args['symbol'][0];bid,ask={'AAPL':('100','102'),'MSFT':('20','22'),'SPY':('200','202')}[symbol]
        return {'symbol':symbol,'bidPrice':bid,'askPrice':ask}
    values.update(stock_history=history,stock_quote=quote)
    base=[{'market':'us_stock','symbol':'AAPL','name':'Apple','category':'stock','currency':'USD','quantity':'1','cost':'100'},
        {'market':'us_stock','symbol':'SPY','name':'Index','category':'etf','currency':'USD','quantity':'3','cost':'600'}]
    return values,calls,state,{'as_of':at.isoformat(),'holdings':base,'complete':True}


def prepare(installed,stocks,scopes=None,empty=False):
    service,c=connect(installed,scopes or ['stocks'],method='stock_history')
    data=copy.deepcopy(stocks[3])
    if empty:data['holdings']=[];stocks[2]['rows']=[]
    service.save_baseline(c,BaselineBody(**data,connection_revision=service.connection(c)['revision']))
    return service,c


COMBINATIONS=[['stocks',*v] for n in range(4) for v in itertools.combinations(generate.SCOPES,n)]
@pytest.mark.parametrize('selected',COMBINATIONS)
def test_actual_stock_wasm_and_wallet_selections_preview_confirm_repeat(installed,stocks,selected):
    service,c=prepare(installed,stocks,selected);p=service.preview(c)
    assert service.vault.all('snapshot')==[]
    stock=next(s for s in p['snapshots'] if s['summary']['connector_scope']=='stocks')
    assert {h['symbol']:(h['quantity'],h['price'],h['value'],h['cost']) for h in stock['holdings']}=={
        'AAPL':('1.1','101','111.1',None),'MSFT':('2','21','42',None),'SPY':('3','201','603','600')}
    assert all(h['price_as_of'] for h in stock['holdings'])
    service.commit(p['preview_id']);assert service.baseline(c)['identity_bound']
    service.commit(service.preview(c)['preview_id'])
    assert len(service.vault.all('current'))==len(selected)
    current=dashboard(service.vault)
    equities=[h for h in current['holdings'] if h['instrument_id'].startswith('us:')]
    assert len(equities)==3 and {h['symbol']:h['quantity'] for h in equities}=={'AAPL':'1.1','MSFT':'2','SPY':'3'}
    assert all('买卖中价' in h['price_source'] and h['quote_timestamp_kind']=='retrieved' for h in equities)
    assert not service.vault.all('api_policy')
    quotes=[args for name,args in stocks[1] if name=='stock_quote']
    assert len(quotes)==6 and all(set(args)=={'symbol'} for args in quotes)


@pytest.mark.parametrize('bad',['empty_body','http','wrong_symbol','zero_bid','inverted','negative','missing','boolean','exponent','overflow'])
def test_optional_quote_failure_preserves_reconstructed_quantity_and_known_baseline_cost(installed,stocks,bad):
    values,calls,_,_=stocks;original=values['stock_quote']
    def quote(args):
        if bad=='empty_body':return b''
        if bad=='http':raise ConnectorError('HTTP')
        value=original(args)
        if bad=='wrong_symbol':value['symbol']='OTHER'
        elif bad=='zero_bid':value['bidPrice']='0'
        elif bad=='inverted':value['bidPrice']='999'
        elif bad=='negative':value['bidPrice']='-1'
        elif bad=='missing':value.pop('askPrice')
        elif bad=='boolean':value['bidPrice']=True
        elif bad=='exponent':value['bidPrice']='1e2'
        elif bad=='overflow':value.update(bidPrice='9'*35,askPrice='9'*35)
        return value
    values['stock_quote']=quote
    service,c=prepare(installed,stocks);p=service.preview(c);service.commit(p['preview_id'])
    snapshot=service.vault.all('snapshot')[0]
    assert {h['symbol']:h['quantity'] for h in snapshot['holdings']}=={'AAPL':'1.1','MSFT':'2','SPY':'3'}
    assert all(h['price'] is None and h['value'] is None for h in snapshot['holdings'])
    assert next(h['cost'] for h in snapshot['holdings'] if h['symbol']=='SPY')=='600'


def test_missing_baseline_stops_before_network_and_empty_baseline_can_clear(installed,stocks):
    service,c=connect(installed,['stocks'],method='stock_history')
    with pytest.raises(ConnectorError,match='BASELINE'):service.preview(c)
    assert stocks[1]==[]
    data={**stocks[3],'holdings':[]};stocks[2]['rows']=[]
    service.save_baseline(c,BaselineBody(**data,connection_revision=service.connection(c)['revision']))
    p=service.preview(c);assert p['snapshots'][0]['holdings']==[]
    service.commit(p['preview_id']);assert not any(name=='stock_quote' for name,args in stocks[1])


@pytest.mark.parametrize('bad',['negative_position','revision_conflict','permission','uid','short_page','changed_round'])
def test_stock_failure_preserves_previous_history(installed,stocks,bad):
    service,c=prepare(installed,stocks);service.commit(service.preview(c)['preview_id'])
    before=copy.deepcopy(service.vault.all('snapshot'));values,_,state,_=stocks
    if bad=='negative_position':state['rows'][3]['qty']='999'
    elif bad=='revision_conflict':state['rows'][1]['updatedAt']=state['rows'][2]['updatedAt']
    elif bad=='permission':values['authorization']['enableSpotAndMarginTrading']=True
    elif bad=='uid':values['spot']['uid']=654321
    else:
        original=values['stock_history'];seen=[]
        def history(args):
            result=original(args);seen.append(1)
            if result['rows'] and (bad=='short_page' or len(seen)>3 and len(result['rows'])>1):
                if bad=='short_page':result['rows'].pop()
                else:result['rows'][1]['qty']='0.7'
            return result
        values['stock_history']=history
    with pytest.raises(ConnectorError):service.preview(c)
    assert service.vault.all('snapshot')==before


def test_stock_path_runs_in_real_isolated_wasm_processes(installed,stocks,monkeypatch):
    service,c=prepare(installed,stocks)
    monkeypatch.setattr('backend.connector_v3.runtime.execute_step',isolated_step)
    preview=service.preview(c)
    assert service.vault.all('snapshot')==[]
    service.commit(preview['preview_id'])
    assert {h['symbol']:h['quantity'] for h in service.vault.all('snapshot')[0]['holdings']}=={'AAPL':'1.1','MSFT':'2','SPY':'3'}


def test_thousand_fills_fit_original_fuel_with_latest_revision_dedup(installed,stocks):
    state=stocks[2];base=milliseconds(stocks[3]['as_of'])
    state['rows']=[{'executionId':str(i),'symbol':'AAPL','side':'BUY','qty':'0.00001',
        'executionAt':base+i+1,'updatedAt':base+i+1} for i in range(1000)]
    service,c=prepare(installed,stocks);preview=service.preview(c)
    stock=preview['snapshots'][0]
    assert {h['symbol']:h['quantity'] for h in stock['holdings']}=={'AAPL':'1.01','SPY':'3'}
