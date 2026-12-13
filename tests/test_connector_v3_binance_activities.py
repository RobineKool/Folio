"""Historical activity Wasm under a test-only package ID; no live accounts, credentials or API calls."""
import copy
import time

import pytest

from backend.adapters.package import build_package
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectionBody
from backend.pooled_costs import reconstruct
from backend.connector_v3.runtime import execute_step as isolated_step
from tests.test_connector_v3_binance import installed,fast_wasm
from tests.pooled_cost_fixture import api,IDENT,package_files


def history_values(api):
    values,calls=api;at=int(time.time()*1000)-86400000
    values['trade_catalog']={'symbols':[{'symbol':'BTCUSDT'},{'symbol':'USDCUSDT'}]}
    values['trades']=lambda query:[{'symbol':'BTCUSDT','id':1,'qty':'3.38','quoteQty':'33800','isBuyer':True,
        'commission':'0','commissionAsset':'BTC','time':at}] if query['symbol']==['BTCUSDT'] and query['fromId']==['0'] else []
    def rewards(query):
        rows=[{'asset':'BTC','rewards':'0.12','projectId':'BTC001','type':'REALTIME','time':at}]
        selected=[row for row in rows if int(query['startTime'][0])<=row['time']<=int(query['endTime'][0])]
        return {'rows':selected,'total':len(selected)}
    values['rewards_flexible']=rewards;values['rewards_locked']={'rows':[],'total':0}
    values['conversions']=lambda query:{'startTime':int(query['startTime'][0]),'endTime':int(query['endTime'][0]),
        'limit':1000,'moreData':False,'list':[]}
    values['deposits']=[];values['withdrawals']=[]
    return values,calls,at


def setup(installed,api):
    service,key,_=installed;files=package_files();values,calls,at=history_values(api)
    package=service.inspect(build_package(files,key));service.install(package['preview_id'],package['digest'],package['permission_hash'])
    account=service.create_account(IDENT,'合成币安流水账户')['id']
    connection=service.configure(ConnectionBody(adapter_id=IDENT,account_id=account,method='costs',scopes=['spot','funding','earn'],
        accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
    service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    return service,values,calls,connection,at


def test_actual_package_acquires_all_activity_sources_without_guest_cost_or_fee_assertion(installed,api):
    service,values,calls,connection,at=setup(installed,api)
    preview=service.preview(connection);assert service.vault.all('snapshot')==[]
    parsed=service._take(preview['preview_id'],'import');snapshots=parsed['snapshots']
    anchors=[snapshot for snapshot in snapshots if snapshot.summary.get('pooled_activity')]
    assert len(anchors)==1 and anchors[0].summary['connector_scope']=='spot'
    audit=anchors[0].summary['pooled_activity'];assert len(audit['sources'])==6 and len(audit['events'])==2
    assert reconstruct('BTC','3.5',audit['events'],quote_asset='USDT').candidate_cost=='33800'
    assert all(holding.cost is None for snapshot in snapshots for holding in snapshot.holdings)
    assert {tuple(query['symbol']) for name,query in calls if name=='trades'}=={('BTCUSDT',),('USDCUSDT',)}
    assert all('stock' not in name for name,_ in calls)
    assert len([1 for name,_ in calls if name=='conversions'])==8
    service.commit(preview['preview_id']);assert len(service.vault.all('snapshot'))==3
    before=copy.deepcopy(service.vault.all('snapshot'))
    service.commit(service.preview(connection)['preview_id'])
    assert len([snapshot for snapshot in service.vault.all('snapshot') if snapshot['id'] in {s['id'] for s in before}])==3
    assert not service.vault.all('cost_binance_basis')


@pytest.mark.parametrize('bad',['missing_fee','foreign_fee','deposit','withdrawal','convert_buy','convert_cross','pair_unavailable'])
def test_actual_source_interpretations_preserve_unknown_and_external_flow_boundaries(installed,api,bad):
    service,values,calls,connection,at=setup(installed,api)
    if bad in ('missing_fee','foreign_fee'):
        original=values['trades']
        def trades(query):
            rows=original(query)
            for row in rows:
                if bad=='missing_fee':row.pop('commission')
                else:row.update(commission='0.01',commissionAsset='BNB')
            return rows
        values['trades']=trades
    elif bad=='deposit':values['deposits']=lambda query:[{'id':'deposit1','coin':'BTC','insertTime':at,'amount':'0.1','status':1}]
    elif bad=='withdrawal':
        from datetime import datetime,timezone
        stamp=datetime.fromtimestamp(at/1000,timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        values['withdrawals']=lambda query:[{'id':'withdraw1','coin':'BTC','applyTime':stamp,'amount':'0.1','transactionFee':'0.001','status':6}]
    elif bad.startswith('convert'):
        def conversions(query):
            row={'orderId':9,'orderStatus':'SUCCESS','fromAsset':'USDT' if bad=='convert_buy' else 'BTC','fromAmount':'1',
                'toAsset':'BTC' if bad=='convert_buy' else 'ETH','toAmount':'0.01','createTime':at}
            return {'startTime':int(query['startTime'][0]),'endTime':int(query['endTime'][0]),'limit':1000,'moreData':False,
                'list':[row] if int(query['startTime'][0])<=at<=int(query['endTime'][0]) else []}
        values['conversions']=conversions
    else:values['trade_catalog']['symbols']=[{'symbol':'USDCUSDT'}]
    if bad in ('deposit','withdrawal'):
        original=values['deposits' if bad=='deposit' else 'withdrawals']
        def external(query):return original(query) if int(query['startTime'][0])<=at<=int(query['endTime'][0]) else []
        values['deposits' if bad=='deposit' else 'withdrawals']=external
    preview=service.preview(connection);audit=next(s for s in service._take(preview['preview_id'],'import')['snapshots'] if s.summary.get('pooled_activity')).summary['pooled_activity']
    result=reconstruct('BTC','3.5',audit['events'],quote_asset='USDT')
    if bad=='pair_unavailable':assert audit['sources'][0]['queries']['unavailable']==[{'asset':'BTC','query':'BTCUSDT'}]
    elif bad=='convert_buy':assert any(event['amount']=='1' and event['quantity']=='0.01' for event in audit['events'])
    elif bad=='convert_cross':assert len([event for event in audit['events'] if event['kind']=='unsupported'])==2
    else:assert result.candidate_cost is None
    assert service.vault.all('snapshot')==[]


def test_activity_method_executes_in_real_isolated_wasm_processes(installed,api,monkeypatch):
    service,values,calls,connection,at=setup(installed,api)
    monkeypatch.setattr('backend.connector_v3.runtime.execute_step',isolated_step)
    preview=service.preview(connection)
    snapshots=service._take(preview['preview_id'],'import')['snapshots']
    assert len(next(s for s in snapshots if s.summary.get('pooled_activity')).summary['pooled_activity']['events'])==2
    service.commit(preview['preview_id']);assert len(service.vault.all('snapshot'))==3


@pytest.mark.parametrize('kind',['trades','rewards','split'])
def test_full_trade_and_reward_pages_and_recursive_convert_source_fit_original_budgets(installed,api,kind):
    service,values,calls,connection,at=setup(installed,api)
    if kind=='trades':
        def trades(query):
            if query['symbol']!=['BTCUSDT'] or query['fromId']!=['0']:return []
            return [{'symbol':'BTCUSDT','id':9007199254740993+i,'qty':'0.00338','quoteQty':'33.8','isBuyer':True,
                'commission':'0','commissionAsset':'BTC','time':at+i} for i in range(1000)]
        values['trades']=trades
    elif kind=='rewards':
        def rewards(query):
            if not int(query['startTime'][0])<=at<=int(query['endTime'][0]):return {'rows':[],'total':0}
            start=(int(query['current'][0])-1)*100
            rows=[{'asset':'BTC','rewards':'0.0012','projectId':'BTC001','type':'REALTIME','time':at+i} for i in range(101)]
            return {'rows':rows[start:start+100],'total':101}
        values['rewards_flexible']=rewards
    else:
        rows=[{'orderId':i,'orderStatus':'SUCCESS','fromAsset':'USDT','fromAmount':'1','toAsset':'BTC','toAmount':'0.001',
            'createTime':at-100000+i*200} for i in range(1001)]
        def conversions(query):
            start=int(query['startTime'][0]);end=int(query['endTime'][0]);selected=[r for r in rows if start<=r['createTime']<=end]
            return {'list':selected[:1000],'startTime':start,'endTime':end,'limit':1000,'moreData':len(selected)>1000}
        values['conversions']=conversions
    preview=service.preview(connection);audit=next(s for s in service._take(preview['preview_id'],'import')['snapshots'] if s.summary.get('pooled_activity')).summary['pooled_activity']
    assert len(audit['events'])=={'trades':1001,'rewards':102,'split':1003}[kind]
    if kind=='trades':assert any(query['fromId']==['9007199254741993'] for name,query in calls if name=='trades')
    assert not service.vault.all('snapshot')


@pytest.mark.parametrize('bad',['permission','closing_uid','unknown_status','wrong_pair','wrong_window','second_read_change'])
def test_actual_package_failure_keeps_all_prior_wallets(installed,api,bad):
    service,values,calls,connection,at=setup(installed,api)
    service.commit(service.preview(connection)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    if bad=='permission':values['authorization']['enableSpotAndMarginTrading']=True
    elif bad=='closing_uid':
        count=[];original=copy.deepcopy(values['spot'])
        def account(query):
            count.append(True);return {**original,'uid':999 if len(count)==4 else original['uid']}
        values['account']=account
    elif bad=='unknown_status':values['deposits']=lambda query:[{'id':'bad1','coin':'BTC','amount':'0.1','insertTime':int(query['startTime'][0]),'status':99}]
    elif bad=='wrong_window':
        original=values['conversions']
        values['conversions']=lambda query:{**original(query),'startTime':int(query['startTime'][0])+1}
    else:
        original=values['trades'];count=[]
        def trades(query):
            rows=original(query)
            if rows:
                count.append(True)
                if bad=='wrong_pair':rows[0]['symbol']='ETHUSDT'
                elif len(count)==2:rows[0]['quoteQty']='999'
            return rows
        values['trades']=trades
    with pytest.raises(ConnectorError):service.preview(connection)
    assert service.vault.all('snapshot')==before


def test_partial_pool_is_rejected_before_credentials_or_source_requests(installed,api):
    service,values,calls,connection,at=setup(installed,api);current=service.connection(connection);count=len(calls)
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.configure(ConnectionBody(adapter_id=IDENT,account_id=current['account_id'],method='costs',scopes=['spot'],
            accepted_digest=current['grant']['package_digest'],accepted_permissions=current['grant']['permissions'],
            expected_revision=current['revision']),connection)
    assert service.connection(connection)['revision']==current['revision'] and len(calls)==count
