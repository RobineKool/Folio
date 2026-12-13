"""Normalized shares and crypto coexist; current coverage keeps one equity head."""
from datetime import datetime,timedelta
from decimal import Decimal

from backend.connector_v3.coverage import describe as coverage_description
from backend.connector_v3.evidence import verify
from backend.connector_v3.instrument_evidence import describe as instrument_description
from backend.connector_v3.schema import Batch,CandidateHolding,Manifest
from backend.models import Holding,Snapshot
from backend.portfolio import dashboard,holding_id,save_snapshot
from backend.vault import Vault
from tests.test_connector_v3_instruments import mixed,AT


def test_mixed_equity_coverage_and_empty_head_preserve_crypto_raw_codes_and_history(tmp_path):
    original,value,_=mixed();raw=original.model_dump(mode='json')
    raw['coverage']={'equities':{'label':'Equities','holdings':[{'market':'us_stock'}]},'rest':{'label':'Other wallet assets','remaining_holdings':True}}
    raw['scopes']['fund'].update(covers=['equities','rest'])
    raw['scopes']['stocks']={'label':'Equity source','description':'Complete equity inventory','kind':'quantity','covers':['equities'],'identity_partition':'fund'}
    manifest=Manifest.model_validate(raw);batch=verify(manifest,value).batches[0]
    vault=Vault(tmp_path,test_key=b'F'*32)
    vault.put('account','account',{'id':'account','platform_id':manifest.id,'name':'Synthetic','partitions':['fund','stocks']})
    def snapshot(b):
        return Snapshot(source='custom.'+manifest.id,platform_id=manifest.id,account_id='account',account='account',
            partition_id=b.scope,method='connector',as_of=b.as_of,adapter={'protocol':3},
            holdings=[Holding(**h.model_dump(exclude={'reported_returns'}),quote_approved=True) for h in b.holdings],
            summary={'kind':'quantity','connector_scope':b.scope,'valuation':'quantity','provider':manifest.name,
                **coverage_description(manifest,b),**instrument_description(b)})
    try:
        first=save_snapshot(vault,snapshot(batch));original_snapshot=vault.get('snapshot',first['id'])
        for key,price in [('crypto:AAPL','2'),('crypto:BTC','10'),('crypto:USDC','1'),('us:AAPL','100')]:
            vault.put('market_data',key,{'quote':{'price':price,'currency':'USD','as_of':AT,'kind':'quote','source':'Synthetic independent quote'}})
        view=dashboard(vault);assert Decimal(view['gross'])==157 and view['missing_valuations']==4
        old=next(h for h in original_snapshot['holdings'] if h['market']=='us_stock')
        after=Batch(scope='stocks',kind='quantity',as_of=datetime.fromisoformat(AT)+timedelta(seconds=1),timestamp_kind='retrieved',
            holdings=[CandidateHolding(market='us_stock',symbol='AAPL',name='AAPL',category='stock',currency='USD',quantity='2')],evidence=['synthetic'])
        second=save_snapshot(vault,snapshot(after));current=vault.get('snapshot',second['id'])
        assert holding_id(original_snapshot,old)==holding_id(current,current['holdings'][0])
        view=dashboard(vault);assert Decimal(view['gross'])==232 and view['missing_valuations']==4
        assert len([h for h in view['holdings'] if h['instrument_id']=='us:AAPL'])==1
        crypto=next(h for h in view['holdings'] if h['instrument_id']=='crypto:AAPL')
        assert crypto['quantity']=='10' and crypto['category']=='crypto'
        empty=Batch(scope='stocks',kind='quantity',as_of=datetime.fromisoformat(AT)+timedelta(seconds=2),timestamp_kind='retrieved',
            holdings=[],evidence=['synthetic'],empty_evidence='synthetic')
        save_snapshot(vault,snapshot(empty));view=dashboard(vault)
        assert Decimal(view['gross'])==32 and not any(h['instrument_id']=='us:AAPL' for h in view['holdings'])
        assert len(vault.all('snapshot'))==3 and vault.get('snapshot',first['id'])==original_snapshot
        assert original_snapshot['summary']['instrument_mapping']['sources']['us_stock:AAPL']['symbol']=='SHR:AAPL'
    finally:vault.db.close()
