"""Host-only optional quote enrichment and scoped wallet coverage boundaries."""
import copy
import threading
import time
from datetime import datetime,timezone
from types import SimpleNamespace

import pytest

from backend.connector_v3 import position_quotes as quotes,runtime
from backend.connector_v3.broker import Observation
from backend.connector_v3.evidence import validate_method_proofs
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.packages.binance.generate import build
from backend.connector_v3.schema import Manifest,Batch,Result


@pytest.mark.parametrize('bad',['capability','origin','post','signed','clock','argument','optional','alias','extra_field','rows',
    'oversized','argument_length','argument_default','argument_optional','identity_role','history_role','unknown','evidence'])
def test_invalid_quote_contract_cannot_install(bad):
    raw=build().model_dump(mode='json');method=raw['methods']['stock_history'];position=method['proof']['scopes']['stocks']['positions']
    operation=raw['operations']['stock_quote'];spec=operation['spec']
    if bad=='capability':raw['required_host_capabilities'].remove(quotes.CAPABILITY)
    elif bad=='origin':spec['origin']='https://other.example'
    elif bad=='post':spec['method']='POST'
    elif bad=='signed':spec['auth']=copy.deepcopy(raw['operations']['stock_history']['spec']['auth'])
    elif bad=='clock':spec['auth']['external_clock']=copy.deepcopy(raw['operations']['stock_history']['spec']['auth']['external_clock'])
    elif bad=='argument':spec['parameters']['extra']='symbol'
    elif bad=='optional':spec['fields']['bid_price']['optional']=True
    elif bad=='alias':spec['fields']['bid_price']['path']=spec['fields']['ask_price']['path']
    elif bad=='extra_field':spec['fields']['secret']={'path':'secret'}
    elif bad=='rows':spec['rows']={'items':{'path':'items','fields':{'value':{'path':'value'}}}}
    elif bad=='oversized':spec['max_bytes']=65537
    elif bad=='argument_length':operation['parameters']['symbol']['max_length']=2000
    elif bad=='argument_default':operation['parameters']['symbol']['default']='AAPL'
    elif bad=='argument_optional':operation['parameters']['symbol']['required']=False
    elif bad=='identity_role':position['quote']['operation']='identity'
    elif bad=='history_role':position['quote']['operation']='stock_history'
    elif bad=='unknown':position['quote']['operation']='unknown'
    elif bad=='evidence':method['proof']['scopes']['stocks']['evidence'].append('stock_quote')
    with pytest.raises(Exception):validate_method_proofs(Manifest.model_validate(raw))


@pytest.mark.parametrize('bad',['capability','unknown','duplicate','consent','overlap','identity'])
def test_scope_coverage_cannot_hide_another_wallet_without_explicit_consent(bad):
    raw=build().model_dump(mode='json')
    if bad=='capability':raw['required_host_capabilities'].remove('portfolio.scoped_coverage.v1')
    elif bad=='unknown':raw['coverage']['spot']['scopes']=['unknown']
    elif bad=='duplicate':raw['coverage']['spot']['scopes']=['spot','spot']
    elif bad=='consent':raw['coverage']['spot']['scopes']=['spot','earn']
    elif bad=='overlap':raw['coverage']['earn']['scopes']=['spot']
    elif bad=='identity':raw['scopes']['stocks']['identity_partition']='unknown'
    with pytest.raises(Exception):Manifest.model_validate(raw)


@pytest.fixture
def enrichment(monkeypatch):
    state={'calls':[],'error':None,'closed':False}
    class Broker(quotes.HttpBroker):
        def execute(self,operation,args,*,deadline,cancel):
            assert not self.worker.closed
            self.calls+=1;state['calls'].append((args,deadline));assert set(args)=={'symbol'}
            if state['error']:
                self.worker.close()
                raise ConnectorError(state['error'])
            value={'symbol':args['symbol'],'bid_price':'100','ask_price':'102'}
            return Observation({'response':value,'response_hash':'a'*64},False,False)
        def close(self):super().close();state['closed']=True
    monkeypatch.setattr(quotes,'HttpBroker',Broker)
    monkeypatch.setattr('backend.connector_v3.credentials.load',lambda *args:{'api_key':'SYNTHETIC-KEY'})
    manifest=build();at=datetime.now(timezone.utc).isoformat()
    batch=Batch(scope='stocks',kind='quantity',as_of=at,timestamp_kind='retrieved',evidence=['r1'],holdings=[
        dict(market='us_stock',symbol=symbol,name=symbol,category='stock',currency='USD',quantity='2') for symbol in ('AAPL','MSFT')])
    result=Result(identity={'kind':'stable','value':'SYNTHETIC','evidence':['r1']},batches=[batch])
    output=SimpleNamespace(receipts={'r1':{'data':{}}},deadline=time.monotonic()+20)
    previous=SimpleNamespace(http=SimpleNamespace(calls=0,last_call=None))
    def run():quotes.enrich(SimpleNamespace(get=lambda *args:{}),None,manifest,{'method':'api','scopes':['stocks']},
        result,output,previous,cancel=state.get('cancel') or threading.Event())
    return state,batch,output,previous,run


def test_only_host_verified_symbols_are_sent_and_midpoints_are_exact(enrichment):
    state,batch,output,previous,run=enrichment;previous.http.calls=198;run()
    assert [args for args,deadline in state['calls']]==[{'symbol':'AAPL'},{'symbol':'MSFT'}]
    assert all(deadline<time.monotonic()+6 for args,deadline in state['calls'])
    assert {key:(value['price'],value['value']) for key,value in batch._position_quotes['prices'].items()}=={
        'us_stock:AAPL':('101','202'),'us_stock:MSFT':('101','202')}
    assert all(h.price is None and h.value is None for h in batch.holdings) and state['closed']


@pytest.mark.parametrize('budget',['calls','deadline','observations'])
def test_quote_budget_is_shared_with_inventory_and_never_raises_unknown_quantity(enrichment,budget):
    state,batch,output,previous,run=enrichment
    if budget=='calls':previous.http.calls=199
    elif budget=='deadline':output.deadline=time.monotonic()-1
    else:output.receipts={'r1':{'data':{'padding':'x'*(16*1024*1024-32768)}}}
    run();assert len(state['calls'])==(1 if budget=='calls' else 0)
    assert batch._position_quotes['observations']['us_stock:MSFT']=={'available':False,'reason':'budget'}
    assert [(h.symbol,h.quantity) for h in batch.holdings]==[('AAPL','2'),('MSFT','2')]


def test_failed_quote_consumes_the_last_request_without_resetting_budget(enrichment):
    state,batch,_,previous,run=enrichment
    previous.http.calls=199
    state['error']='HTTP'
    run()
    assert len(state['calls'])==1
    assert batch._position_quotes['observations']=={
        'us_stock:AAPL':{'available':False,'reason':'unavailable'},
        'us_stock:MSFT':{'available':False,'reason':'budget'}}


@pytest.mark.parametrize('code',['HTTP','INPUT','EVIDENCE','TIMEOUT','LIMIT'])
def test_optional_quote_failures_have_no_zero_or_stale_fallback(enrichment,code):
    state,batch,output,previous,run=enrichment;state['error']=code;run()
    assert batch._position_quotes['prices']=={} and all(h.quantity=='2' for h in batch.holdings)
    assert all(not observation['available'] for observation in batch._position_quotes['observations'].values())


@pytest.mark.parametrize('code',['CANCELLED','AUTHORIZATION','CREDENTIALS','OPERATION'])
def test_cancellation_or_authority_error_is_not_an_optional_market_failure(enrichment,code):
    state,batch,output,previous,run=enrichment;state['error']=code
    with pytest.raises(ConnectorError,match=code):run()
    assert state['closed']


def test_a_guest_cannot_request_quote_operations_even_if_in_its_consent(tmp_path):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from backend.adapters.package import canonical,build_package
    from backend.connector_v3.package import inspect_package,permission_digest
    from backend.connector_v3.authorization import Authorization
    from tests.test_connector_v3 import scripted
    manifest=build();manifest.id='dev.independent.quotes';files={'manifest.json':canonical(manifest.model_dump(mode='json')),
        'connector.wasm':scripted({'request':{'operation':'stock_quote','arguments':{'symbol':'UNVERIFIED'}}}),
        **{name:b'{}' for name in manifest.tests}}
    package=inspect_package(build_package(files,Ed25519PrivateKey.generate()))
    grant=Authorization.accept(package,accepted_digest=package.digest,accepted_permissions=permission_digest(manifest),
        connection_id='c',account_id='a',method='api',scopes=['stocks'])
    class Broker:
        capabilities=frozenset(manifest.required_host_capabilities);simulation=False
        def validate(self,*args):pass
        def execute(self,*args,**kwargs):raise AssertionError('No guest quote request may reach I/O')
        def close(self):pass
    with pytest.raises(ConnectorError,match='OPERATION'):
        runtime.run(package,grant,runtime.RunContext(connection_id='c',account_id='a',method='api',scopes=['stocks']),Broker())
