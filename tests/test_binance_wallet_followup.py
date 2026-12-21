"""Normal Binance balance selections and quote consent; synthetic sources only."""
import copy
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.adapters.package import build_package,read_signed_archive
from backend.app import create_app
from backend.connector_v3.service import ConnectionBody
from backend.market import MarketEngine,quote
from backend.market_approvals import pending,approve,ApprovalBody
from backend.models import Snapshot,Holding
from backend.portfolio import dashboard,save_snapshot
from backend.profit import save_manual_profit
from backend.vault import Vault
from tests.test_connector_v3_binance import installed,api,fast_wasm,connect


@pytest.mark.parametrize('selected',[['funding'],['stocks'],['funding','stocks'],['spot','funding','earn','stocks']])
def test_funding_stocks_are_an_independent_current_balance_without_baseline(installed,api,selected):
    values,calls=api
    values['stock_quote']={'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    service,c=connect(installed,selected)
    preview=service.preview(c)
    assert not service.vault.all('snapshot') and not service.vault.all('connector_baseline')
    batches={s['summary']['connector_scope']:s for s in preview['snapshots']}
    if 'funding' in selected:
        assert {h['symbol']:h['quantity'] for h in batches['funding']['holdings']}=={'USDC':'16'}
        assert set(batches['funding']['summary']['coverage_units'])=={'funding'}
        assert batches['funding']['partition_id']=='funding_balance'
    if 'stocks' in selected:
        stock,=batches['stocks']['holdings']
        assert (stock['symbol'],stock['quantity'],stock['price'],stock['value'],stock['cost'])==('AAPL','0.3','101','30.3',None)
        assert set(batches['stocks']['summary']['coverage_units'])=={'equities'}
        assert 'position_reconstruction' not in batches['stocks']['summary']
    assert not any(name=='stock_history' for name,_ in calls)
    assert sum(name=='funding' for name,_ in calls)==2
    assert sum(name=='stock_quote' for name,_ in calls)==int('stocks' in selected)
    service.commit(preview['preview_id'])
    first=dashboard(service.vault)['holdings']
    service.commit(service.preview(c)['preview_id'])
    assert [(h['id'],h['quantity']) for h in dashboard(service.vault)['holdings']]==[(h['id'],h['quantity']) for h in first]


def test_old_mixed_funding_head_survives_new_filtered_read_with_stable_stock_id(installed,api):
    service,key,new_files=installed;values,calls=api
    old_files=read_signed_archive(Path('tests/fixtures/connector_packages/binance-2.3.0.folio-adapter').read_bytes())['files']
    p=service.inspect(build_package(old_files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account('org.folio.binance','Synthetic upgrade')['id']
    old=service.configure(ConnectionBody(adapter_id='org.folio.binance',account_id=account,method='api',scopes=['funding'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
    service.credentials(old,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    service.commit(service.preview(old)['preview_id'])
    original=copy.deepcopy(service.vault.all('snapshot'))
    before=next(h for h in dashboard(service.vault)['holdings'] if h['symbol']=='AAPL')
    save_manual_profit(service.vault,before,'unit_cost','50')
    p=service.inspect(build_package(new_files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    current=service.connection(old)
    body=dict(adapter_id='org.folio.binance',account_id=account,method='api',scopes=['funding'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash'],expected_revision=current['revision'])
    service.configure(ConnectionBody(**body),old)
    assert service.connection(old)['partition_map']=={'funding':'funding_balance'}
    assert not next(c for c in service.connections() if c['id']==old)['credentials']['api']
    service.credentials(old,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    service.commit(service.preview(old)['preview_id'])
    retained=next(h for h in dashboard(service.vault)['holdings'] if h['symbol']=='AAPL')
    assert retained['id']==before['id'] and retained['quantity']=='0.3'
    values['stock_quote']={'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    body.update(scopes=['funding','stocks'],expected_revision=service.connection(old)['revision'])
    service.configure(ConnectionBody(**body),old)
    if not next(c for c in service.connections() if c['id']==old)['credentials']['api']:
        service.credentials(old,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    service.commit(service.preview(old)['preview_id'])
    after=next(h for h in dashboard(service.vault)['holdings'] if h['symbol']=='AAPL')
    assert after['id']==before['id'] and after['quantity']=='0.3'
    assert Decimal(after['cost'])==15 and after['pnl_manual']['mode']=='unit_cost'
    assert all(s in service.vault.all('snapshot') for s in original)
    assert service.connection(old)['schedule']['mode']=='off'


@pytest.mark.parametrize('target',['flexible','locked','absent','ambiguous'])
def test_new_ldsol_receipt_uses_positive_flexible_product_evidence_not_a_coin_list(installed,api,target):
    values,_=api
    values['spot']['balances']=[{'asset':'LDSOL','free':'9','locked':'1'},{'asset':'LDO','free':'2','locked':'0'}]
    values['flexible']={'rows':[],'total':0};values['locked']={'rows':[],'total':0}
    if target in ('flexible','ambiguous'):
        values['flexible']={'rows':[{'asset':'SOL','productId':'SOL001','totalAmount':'0.25','cumulativeTotalRewards':'0'}],'total':1}
    if target=='ambiguous':
        values['flexible']['rows'].append({'asset':'LDSOL','productId':'LDSOL001','totalAmount':'3','cumulativeTotalRewards':'0'})
        values['flexible']['total']=2
    if target=='locked':values['locked']={'rows':[{'asset':'SOL','positionId':101,'amount':'0.25'}],'total':1}
    service,c=connect(installed,['spot','earn']);service.commit(service.preview(c)['preview_id'])
    rows=dashboard(service.vault)['holdings'];receipt=next(h for h in rows if h['symbol']=='LDSOL' and h['partition_label']=='现货')
    assert receipt['quantity']=='10' and receipt['excluded']==(target=='flexible')
    assert not next(h for h in rows if h['symbol']=='LDO')['excluded']
    if target=='flexible':assert receipt['receipt_match']['flexible_quantity']=='0.25'


def test_public_consent_then_prices_and_measured_risk_without_reimport_or_api_credentials(tmp_path,monkeypatch):
    vault=Vault(tmp_path/'vault',test_key=b'Q'*32)
    try:
        saved=save_snapshot(vault,Snapshot(source='custom.dev.example.funding',platform_id='dev.example.funding',account_id='synthetic',account='Synthetic stocks',
            as_of=datetime.now(timezone.utc).isoformat(),method='connector',adapter={'protocol':3,'id':'dev.example.funding'},holdings=[
                Holding(symbol='MSFT',name='Synthetic',market='us_stock',category='stock',currency='USD',quantity='2',quote_approved=False)]))
        original=copy.deepcopy(vault.all('snapshot'));calls=[]
        class Public:
            def __init__(self,vault,settings):self.settings=settings
            def fx_history(self):return {}
            def equity(self,symbol):calls.append(symbol);return quote('125','USD',datetime.now(timezone.utc).isoformat(),'Synthetic public','quote')
            def benchmark(self,symbol):return {'closed_history':[{'date':(datetime.now(timezone.utc).date()-timedelta(days=80-i)).isoformat(),'value':str(100+i)} for i in range(80)],'history_basis':'Synthetic completed daily prices'}
            def close(self):pass
        monkeypatch.setattr('backend.market.Providers',Public)
        engine=MarketEngine(vault);engine.run();assert not calls
        with TestClient(create_app(vault,run_scheduler=False)) as client:
            token=client.get('/api/bootstrap').json()['token'];headers={'X-Folio-Token':token}
            p=client.get('/api/market/approvals',headers=headers).json()
            assert len(p['items'])==1 and p['items'][0]['symbol']=='MSFT'
            assert not any(word in str(p) for word in ('quantity','cost','api_key','secret'))
            r=client.post('/api/market/approvals',headers=headers,json={'revision':p['revision'],'selected':[p['items'][0]['id']]})
            assert r.status_code==200
        engine.run();row,=dashboard(vault)['holdings']
        assert calls==['MSFT'] and Decimal(row['value'])==250 and row['quantity']=='2' and row['cost'] is None
        assert row['risk']=='medium' and row['volatility']['observations']==79
        assert pending(vault)['items']==[] and vault.all('snapshot')==original
        with pytest.raises(ValueError):approve(vault,ApprovalBody(revision=p['revision'],selected=[p['items'][0]['id']]))
    finally:vault.db.close()


def test_wallet_overview_uses_actual_balances_and_exact_ldu_exception(installed,api):
    values,_=api
    values['spot']['balances']=[
        {'asset':'LDU','free':'9','locked':'0'}, {'asset':'LDO','free':'2','locked':'0'},
        {'asset':'LDUSDC','free':'13','locked':'0'}, {'asset':'USDC','free':'0.11111111','locked':'0.00000001'}]
    values['flexible']={'rows':[
        {'asset':'U','productId':'U001','totalAmount':'10.5','cumulativeTotalRewards':'1'},
        {'asset':'USDC','productId':'USDC001','totalAmount':'14.00000001','cumulativeTotalRewards':'1'}],'total':2}
    values['locked']={'rows':[],'total':0}
    values['stock_quote']={'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    service,c=connect(installed,['spot','funding','earn','stocks'])
    service.commit(service.preview(c)['preview_id'])
    state=dashboard(service.vault)
    assert len(state['sources'])==4
    assert len({s['partition_key'] for s in state['sources']})==3
    rows=state['holdings']
    assert {h['symbol'] for h in rows if h.get('hidden_by_default')}=={'LDU','LDUSDC'}
    assert {h['symbol'] for h in rows if h.get('partition_name')=='理财'}=={'U','USDC'}
    assert {h['symbol'] for h in rows if h.get('partition_name')=='资金'}=={'AAPL','USDC'}
    assert {h['symbol'] for h in rows if h.get('partition_name')=='现货'}=={'LDO','USDC'}
    totals=[h['partition_total'] for h in rows if 'partition_total' in h]
    assert len(totals)==1 and totals[0]['quantity']=='30.11111113'
    assert totals[0]['cost'] is None and totals[0]['unrealized'] is None
    assert Decimal(state['gross'])==Decimal('30.3')
    assert len(totals[0]['partition_members'])==3
    assert next(h for h in rows if h['symbol']=='U')['category']=='stablecoin'
    assert next(h for h in rows if h['symbol']=='LDU')['receipt_match']['flexible_quantity']=='10.5'
    assert not any('partition_total' in h for s in service.vault.all('snapshot') for h in s['holdings'])


def test_partition_totals_do_not_mix_identities():
    from backend.portfolio_partitions import annotate
    rows=[dict(id=ident,account_id='same',snapshot_id=ident,quantity='1',excluded=False,
               hidden_by_default=False,instrument_id='crypto:USDC',currency='USD') for ident in ('a','b')]
    snapshots=[dict(id=ident,account_id='same',platform_id='org.folio.binance',method='connector',
                    summary=dict(kind='quantity',account_fingerprint=ident,identity_kind='stable',identity_namespace='uid',
                                 connector_scope=scope)) for ident,scope in [('a','spot'),('b','earn')]]
    annotate(rows,snapshots,'USD',{})
    assert not any('partition_total' in row for row in rows)


@pytest.mark.parametrize('scopes,visible', [
    (['stocks'], {'EQ_AAPL'}), (['funding'], {'USDC'}),
    (['funding','stocks'], {'USDC','EQ_AAPL'}),
])
def test_shared_inventory_is_redacted_before_the_actual_guest_step(installed, api, monkeypatch, scopes, visible):
    from backend.connector_v3 import runtime
    values, calls = api
    values['stock_quote'] = {'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    original = runtime.execute_step
    seen = []
    def traced(content, payload, **options):
        data = payload['event'].get('data', {})
        rows = data.get('response', {}).get('items')
        if rows is not None:
            seen.append({row['asset'] for row in rows})
            assert set(data) == {'response'}
        return original(content, payload, **options)
    monkeypatch.setattr(runtime, 'execute_step', traced)
    service, connection = connect(installed, scopes)
    service.commit(service.preview(connection)['preview_id'])
    assert seen == [visible,visible]
    assert sum(name=='funding' for name,_ in calls) == 2
    assert all(row['partition_name']=='资金' for row in dashboard(service.vault)['holdings'])
    assert len({row['partition_key'] for row in dashboard(service.vault)['holdings']})==1


@pytest.mark.parametrize('source_enabled,public_enabled',[(False, True),(False, False),(True,False)])
def test_source_quote_switch_is_independent_of_public_prices(installed,api,source_enabled,public_enabled):
    from backend.market import MarketSettings
    values,calls=api
    values['stock_quote']={'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    service,key=connect(installed,['stocks'])
    settings=MarketSettings(include_source_quotes=source_enabled,
        sources={} if public_enabled else dict.fromkeys(['us_stock','crypto','cn_fund'],'off'))
    service.vault.put('settings','market',settings.model_dump(mode='json'))
    snapshot,=service.preview(key)['snapshots']
    stock,=snapshot['holdings']
    assert stock['quantity']=='0.3'
    assert (stock['price'],stock['value']) == (('101','30.3') if source_enabled else (None,None))
    assert sum(name=='stock_quote' for name,_ in calls)==int(source_enabled)
