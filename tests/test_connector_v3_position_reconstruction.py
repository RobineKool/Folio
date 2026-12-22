"""Independent stock-position proof, with fixed synthetic amounts and history."""
import copy
import json
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

import pytest

from backend.adapters.package import canonical,digest
from backend.connector_v3.evidence import validate_method_proofs,verify
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.schema import Manifest,CandidateHolding
from backend.connector_v3.position_reconstruction import milliseconds,windows,timestamp,MAX_MILLISECONDS,CAPABILITY
from tests.test_connector_v3_http_numbered_pages import sample as numbered

TODAY=datetime.now(timezone.utc).replace(hour=0,minute=0,second=0,microsecond=0)
AT=TODAY.isoformat()
BASE=(TODAY-timedelta(days=14)).isoformat()
DAY=86400000


def sample(empty=False):
    manifest,output=numbered(total=0);raw=manifest.model_dump(mode='json')
    raw['id']='dev.independent.positions'
    raw['required_host_capabilities'] += [CAPABILITY,'portfolio.baseline.v1','portfolio.baseline.read']
    method=raw['methods']['api'];method['operations'].append('opening')
    method['baseline']={'scope':'fund','label':'完整股票基线','market':'us_stock','currency':'USD',
        'categories':['stock','etf'],'max_age_days':366,'max_holdings':1000}
    raw['operations']['opening']={'capability':'portfolio.baseline.read','purpose':'读取用户确认的完整持仓','spec':{'scope':'fund'}}
    operation=raw['operations']['fund'];operation['parameters'].update({name:{'label':name,'type':'integer','required':True,
        'minimum':0,'maximum':MAX_MILLISECONDS} for name in ('start','end')})
    spec=operation['spec'];spec['parameters'].update(startTime='start',endTime='end')
    fields=['id','symbol','side','quantity','executed','updated']
    spec['rows']['items']['fields']={n:{'path':n} for n in fields}
    proof=method['proof'];history=proof['operations']['fund']
    history.update(unique=['id','updated'],windows={'start_argument':'start','end_argument':'end','seconds':604800})
    rule=proof['scopes']['fund']
    for key in ('operation','symbol','quantity','unique','sources','catalog'):rule.pop(key,None)
    rule.update(market='us_stock',unknown_market='unmapped_stock',category='stock',aggregate=False,
        positions={'operation':'fund','baseline_operation':'opening','id':'id','symbol':'symbol','side':'side',
            'quantity':'quantity','executed_at':'executed','updated_at':'updated','buy':'BUY','sell':'SELL','currency':'USD'})
    manifest=Manifest.model_validate(raw)
    start=milliseconds(BASE);end=milliseconds(AT)
    base=[{'market':'us_stock','symbol':'AAPL','name':'Apple','category':'stock','currency':'USD','quantity':'1','cost':'100'},
        {'market':'us_stock','symbol':'SPY','name':'Index','category':'etf','currency':'USD','quantity':'3','cost':'600'}]
    oracle=json.loads(Path('tests/fixtures/binance_stage6_baseline.json').read_text(encoding='utf-8'))['stocks'][0]
    rows=[{'id':r['executionId'],'symbol':r['symbol'],'side':r['side'],'quantity':r['qty'],
        'executed':start+r['executionAt']-oracle['after_ms'],'updated':start+r['updatedAt']-oracle['after_ms']} for r in oracle['fills']]
    rows.append({'id':'boundary','symbol':'MSFT','side':'BUY','quantity':'2','executed':start+7*DAY,'updated':start+7*DAY})
    if empty:base=[];rows=[]
    receipts=[{'operation':'opening','data':{'baseline':{'as_of':BASE,'holdings':base,'complete':True},'revision':'1'*32},
        'complete':False,'empty':False,'at':AT}]
    identity=copy.deepcopy(next(iter(output.receipts.values())));identity['at']=AT
    receipts.append(copy.deepcopy(identity));second=[]
    for round in range(2):
        for left,right in windows(start,end,604800):
            items=[r for r in rows if left<=r['executed']<=right]
            for page in range(max(1,(len(items)+1)//2)):
                response={'f1':0,'f2':'123456','account_type':'FUND','total':len(items),'page':page+1,
                    'items':copy.deepcopy(items[page*2:page*2+2])}
                receipts.append({'operation':'fund','arguments':{'page':page+1,'start':left,'end':right},'at':AT,
                    'data':{'response':response,'response_hash':digest(canonical(response))},'complete':False,'empty':False})
                if round==1:second.append('r'+str(len(receipts)))
    receipts.append(copy.deepcopy(identity));refs=['r1',*second]
    holdings=[] if empty else [dict(base[0],quantity='1.1',cost=None),
        {'market':'us_stock','symbol':'MSFT','name':'MSFT','category':'stock','currency':'USD','quantity':'2','cost':None},dict(base[1],cost=None)]
    result={'identity':{'kind':'stable','value':'123456','evidence':['r2','r'+str(len(receipts))]},
        'batches':[{'scope':'fund','kind':'quantity','as_of':AT,'timestamp_kind':'retrieved','holdings':holdings,
            'evidence':refs,'empty_evidence':refs[-1] if empty else None,'warnings':rule['warnings']}]}
    return manifest,replace(output,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)},acquired_at=AT)


def test_complete_windows_revisions_partial_fills_and_baseline_cost_match_frozen_oracle():
    manifest,output=sample();validate_method_proofs(manifest)
    result=verify(manifest,output);batch=result.batches[0]
    assert [(h.symbol,h.quantity,h.cost) for h in batch.holdings]==[('AAPL','1.1',None),('MSFT','2',None),('SPY','3',None)]
    assert batch._position_reconstruction['remaining_costs']=={'us_stock:SPY':'600'}
    assert batch._position_reconstruction['baseline_revision']=='1'*32
    assert batch._position_reconstruction['fills']==4  # close, a, b, boundary


def test_explicit_empty_baseline_and_complete_empty_history_can_clear_scope():
    manifest,output=sample(empty=True);result=verify(manifest,output)
    assert result.batches[0].holdings==[] and result.batches[0].empty_evidence


@pytest.mark.parametrize('change',['gap','end','page','missing','extra','count','echo','short','cross_account','round_change',
    'baseline_missing','baseline_extra','baseline_late','baseline_complete','baseline_unknown','baseline_revision',
    'equal_revision_conflict','negative','zero','exponent','unknown_side','future_execution','future_revision',
    'old_revision_time','bool_time','missing_quantity','forged_quantity','forged_cost','forged_empty','forged_audit'])
def test_unverifiable_acquisition_and_guest_forgery_rejected(change):
    manifest,output=sample();pages=[r for r in output.receipts.values() if r['operation']=='fund']
    first=pages[0]['data']['response'];row=first['items'][1]
    if change=='gap':pages[0]['arguments']['start']+=1
    elif change=='end':pages[0]['arguments']['end']-=1
    elif change=='page':pages[0]['arguments']['page']=2
    elif change=='missing':output.receipts.pop('r3')
    elif change=='extra':output.receipts['r100']=copy.deepcopy(pages[0])
    elif change=='count':first['total']-=1
    elif change=='echo':first['page']=2
    elif change=='short':first['items'].pop()
    elif change=='cross_account':output.receipts['r2']['data']['response'][manifest.methods['api'].proof['identity_field']]='other'
    elif change=='round_change':row['quantity']='0.4'
    elif change=='baseline_missing':output.receipts.pop('r1')
    elif change=='baseline_extra':output.receipts['r100']=copy.deepcopy(output.receipts['r1'])
    elif change=='baseline_late':output.receipts['r1']=output.receipts.pop('r1')
    elif change=='baseline_complete':output.receipts['r1']['complete']=True
    elif change=='baseline_unknown':output.receipts['r1']['data']['baseline']['holdings'][0]['quantity']=None
    elif change=='baseline_revision':output.receipts['r1']['data']['revision']='bad'
    elif change=='forged_quantity':output.result['batches'][0]['holdings'][0]['quantity']='1.2'
    elif change=='forged_cost':output.result['batches'][0]['holdings'][0]['cost']='100'
    elif change=='forged_empty':output.result['batches'][0].update(holdings=[],empty_evidence='r1')
    elif change=='forged_audit':output.result['batches'][0]['_position_reconstruction']={'fills':0}
    else:
        for receipt in pages:
            for item in receipt['data']['response']['items']:
                if item['id']!='a':continue
                if change=='equal_revision_conflict':item['updated']=milliseconds(BASE)+3
                elif change in ('negative','zero','exponent'):item['quantity']={'negative':'-1','zero':'0','exponent':'1e2'}[change]
                elif change=='unknown_side':item['side']='TRANSFER'
                elif change=='future_execution':item['executed']=milliseconds(AT)+1
                elif change=='future_revision':item['updated']=milliseconds(AT)+1
                elif change=='old_revision_time':item['updated']=milliseconds(BASE)
                elif change=='bool_time':item['executed']=True
                elif change=='missing_quantity':item.pop('quantity')
    with pytest.raises(ConnectorError):verify(manifest,output)


@pytest.mark.parametrize('value',[True,False,-1,1.5,'01','+1',' 1','１','1.0','1e3',MAX_MILLISECONDS+1])
def test_millisecond_wire_rejects_ambiguous_and_unbounded_values(value):
    with pytest.raises(ConnectorError):timestamp(value)


def test_exact_inclusive_windows_and_millisecond_conversion():
    assert windows(10,20,1)==[(10,20)]
    assert windows(0,2001,1)==[(0,1000),(1000,2000),(2000,2001)]
    assert milliseconds('1970-01-01T00:00:00.123999Z')==123
    assert milliseconds('1970-01-01T01:00:00.123999+01:00')==123
    with pytest.raises(ConnectorError):windows(0,55000,1)


@pytest.mark.parametrize('change',['capability','scope','market','currency','baseline_op','baseline_scope','unauthenticated',
    'optional','aliased','unique','windows','arguments','bounds','numbered','variable','accrual','sources','buy_sell'])
def test_installation_rejects_ambiguous_position_contract(change):
    manifest,_=sample();raw=manifest.model_dump(mode='json');method=raw['methods']['api'];proof=method['proof']
    position=proof['scopes']['fund']['positions'];history=proof['operations']['fund'];operation=raw['operations']['fund']
    if change=='capability':raw['required_host_capabilities'].remove(CAPABILITY)
    elif change=='scope':method['baseline']['scope']='unknown'
    elif change=='market':method['baseline']['market']='crypto'
    elif change=='currency':position['currency']='EUR'
    elif change=='baseline_op':position['baseline_operation']='identity'
    elif change=='baseline_scope':raw['operations']['opening']['spec']['scope']='wrong'
    elif change=='unauthenticated':operation['spec']['auth']={'kind':'none'}
    elif change=='optional':operation['spec']['rows']['items']['fields']['updated']['optional']=True
    elif change=='aliased':operation['spec']['rows']['items']['fields']['updated']['path']='executed'
    elif change=='unique':history['unique']=['id']
    elif change=='windows':history['windows']['seconds']=1
    elif change=='arguments':operation['spec']['parameters']['startTime']='page'
    elif change=='bounds':operation['parameters']['start']['maximum']=2147483647
    elif change=='numbered':history['numbered_pages']=None
    elif change=='variable':history['variable_fields']=['total']
    elif change=='accrual':history['accruals']=[{'quantity':'quantity','counter':'updated'}]
    elif change=='sources':proof['scopes']['fund']['sources']=[{'operation':'fund','symbol':'symbol','quantities':['quantity']}]
    elif change=='buy_sell':position['sell']='BUY'
    with pytest.raises(Exception):validate_method_proofs(Manifest.model_validate(raw))


def test_signed_third_party_guest_reads_host_baseline_but_cannot_forge_history_or_cost(tmp_path,monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from backend.adapters.package import build_package
    from backend.connector_v3 import runtime
    from backend.connector_v3.baselines import BaselineBody
    from backend.connector_v3.http import acquire
    from backend.connector_v3.service import ConnectorService,ConnectionBody
    from backend.vault import Vault
    from tests.test_connector_v3_browser_service import sequence_wasm
    manifest,output=sample()
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}}
        for i,r in enumerate(output.receipts.values())]
    steps.append({'result':output.result})
    files={'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        **{name:b'{}' for name in manifest.tests}}
    state={'bad':False};calls=[]
    def fetch(url,**kw):
        parsed=urlsplit(url);query=parse_qs(parsed.query);calls.append(parsed.path)
        assert parsed.hostname=='broker.example' and kw['headers']=={'X-Key':'SYNTHETIC-KEY'}
        if parsed.path=='/v1/identity':return canonical(output.receipts['r2']['data']['response'])
        expected={'page':int(query['current'][0]),'start':int(query['startTime'][0]),'end':int(query['endTime'][0])}
        receipt=next(r for r in output.receipts.values() if r['operation']=='fund' and r['arguments']==expected)
        data=copy.deepcopy(receipt['data']['response'])
        if state['bad']:
            for row in data['items']:
                if row['id']=='a':row['quantity']='0.9'
        return canonical(data)
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    monkeypatch.setattr('backend.connector_v3.isolate.execute',lambda kind,payload,**limits:acquire(**payload))
    vault=Vault(tmp_path/'vault',test_key=b'P'*32);service=ConnectorService(vault,enabled=True)
    try:
        preview=service.inspect(build_package(files,Ed25519PrivateKey.generate()))
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
        account=service.create_account(manifest.id,'合成独立股票账户')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund'],
            accepted_digest=preview['digest'],accepted_permissions=preview['permission_hash']))['id']
        service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY'}})
        data=output.receipts['r1']['data']['baseline']
        service.save_baseline(connection,BaselineBody(**data,connection_revision=service.connection(connection)['revision']))
        assert vault.all('snapshot')==[]
        result=service.preview(connection);assert vault.all('snapshot')==[]
        service.commit(result['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        saved=before[0]
        assert {h['symbol']:(h['quantity'],h['cost']) for h in saved['holdings']}=={'AAPL':('1.1',None),'MSFT':('2',None),'SPY':('3','600')}
        assert saved['summary']['position_reconstruction']['remaining_costs']=={'us_stock:SPY':'600'}
        assert len(calls)>2 and not vault.all('api_policy')
        state['bad']=True
        with pytest.raises(ConnectorError,match='EVIDENCE'):service.preview(connection)
        assert vault.all('snapshot')==before
    finally:service.close();vault.db.close()


def test_sdk_and_frozen_legacy_permissions_are_compatible(tmp_path):
    from backend.connector_v3.cli import main
    from backend.connector_v3.host import HostBroker
    from backend.connector_v3.package import inspect_package,permission_digest
    from tests.fixtures.legacy_archives import bybit_203_manifest
    from backend.adapters.package import build_package
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from tests.test_connector_v3 import scripted
    main(['schemas',str(tmp_path)])
    schema=json.loads((tmp_path/'http-portfolio.schema.json').read_bytes())
    assert {'PositionReconstruction','TimeWindows'}<=schema['$defs'].keys()
    assert CAPABILITY in HostBroker.capabilities
    # Frozen tracked declaration, not a freshly regenerated manifest.
    original=Manifest.model_validate(bybit_203_manifest())
    assert permission_digest(original)=='49c471c7e0a3d8ee68e436ed25fb805d4016fa3ce717cbc2d3061c2f76fc07a1'
    manifest,_=sample()
    files={'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':scripted({'error':{'code':'INCOMPLETE'}}),
        **{name:b'{}' for name in manifest.tests}}
    archive=build_package(files,Ed25519PrivateKey.generate())
    assert inspect_package(archive,host_capabilities={'workflow.v1',*HostBroker.capabilities})
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):
        inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})


def direct(rows,holdings=None):
    from backend.connector_v3.position_reconstruction import holding_rows,baseline
    from backend.connector_v3.http_evidence import HttpPortfolioProof
    manifest,output=sample();method=manifest.methods['api'];proof=HttpPortfolioProof.model_validate(method.proof)
    basis=baseline(proof,manifest,method,['fund'],output)
    if holdings is not None:
        from backend.connector_v3.baselines import BaselineHolding
        basis['value'].baseline.holdings=[BaselineHolding.model_validate(h) for h in holdings]
    rule=proof.scopes['fund']
    return holding_rows(rule.positions,rule,basis,rows)


def fill(ident='fill',symbol='AAPL',side='BUY',quantity='0.1',time=1,revision=2):
    start=milliseconds(BASE)
    return {'id':ident,'symbol':symbol,'side':side,'quantity':quantity,'executed':start+time,'updated':start+revision}


@pytest.mark.parametrize('rows',[
    [fill(quantity='0.1',revision=2),fill(quantity='0.3',revision=3),fill(quantity='0.2',revision=2)],
    [fill(quantity='0.1',revision=2),fill(quantity='0.2',revision=2),fill(quantity='0.3',revision=3)],
])
def test_conflicting_old_revision_cannot_hide_behind_a_newer_version(rows):
    with pytest.raises(ConnectorError,match='INCOMPLETE'):direct(rows)


@pytest.mark.parametrize('rows,expected',[
    ([fill(quantity='1',side='SELL')],[('SPY','3')]),
    ([fill(quantity='1',side='SELL'),fill(ident='new-fill',quantity='0.5',time=3,revision=4)],[('AAPL','0.5'),('SPY','3')]),
    ([fill(quantity='0.2',revision=3),fill(quantity='0.3',revision=2)],[('AAPL','1.2'),('SPY','3')]),
    ([fill(),fill()],[('AAPL','1.1'),('SPY','3')]),
    ([fill(time=0,revision=0)],[('AAPL','1'),('SPY','3')]),
    ([fill(quantity='0.0000000000000000000000000000000001')],[('AAPL','1.0000000000000000000000000000000001'),('SPY','3')]),
])
def test_fixed_position_arithmetic_and_closed_positions(rows,expected):
    holdings,audit=direct(rows)
    assert [(h.symbol,h.quantity) for h in holdings]==expected
    assert audit['remaining_costs']==({'us_stock:AAPL':'100','us_stock:SPY':'600'} if rows[0]['executed']==milliseconds(BASE) else {'us_stock:SPY':'600'})


def test_unexplained_negative_position_requires_a_fresh_baseline():
    with pytest.raises(ConnectorError,match='BASELINE'):direct([fill(quantity='1.00000001',side='SELL')])


def test_empty_basis_unknown_cost_and_bounded_decimal_arithmetic():
    holdings,audit=direct([fill(quantity='0.00000000000000000000000000000000001')],holdings=[])
    assert holdings[0].quantity=='0.00000000000000000000000000000000001' and not audit['remaining_costs']
    with pytest.raises(Exception):direct([fill(quantity='12345678901234567890123456789012345'),fill(ident='b',quantity='0.1')],holdings=[])


def test_position_reconstruction_obeys_the_verifier_cancellation_budget():
    import threading
    manifest,output=sample();cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):verify(manifest,output,cancel=cancel)


@pytest.mark.parametrize('precision',[6,28,80,160])
@pytest.mark.parametrize('field',['quantity','cost','price','value','settled'])
def test_candidate_amount_bounds_do_not_depend_on_decimal_context(precision,field):
    from decimal import localcontext
    from pydantic import ValidationError
    # settled has no native max_digits constraint; wire length still applies.
    row={'market':'us_stock','symbol':'AAA','name':'Synthetic','category':'stock','currency':'USD','quantity':'1'}
    with localcontext() as context:
        context.prec=precision
        valid=CandidateHolding.model_validate({**row,field:'12345678901234567890123456789012345'})
        assert getattr(valid,field)=='12345678901234567890123456789012345'
        if field!='settled':
            with pytest.raises(ValidationError):CandidateHolding.model_validate({**row,field:'12345678901234567890123456789012345.1'})
            with pytest.raises(ValidationError):CandidateHolding.model_validate({**row,field:'0.'+'0'*35+'1'})
        with pytest.raises(ValidationError):CandidateHolding.model_validate({**row,field:'9'*73})


def test_position_scope_and_wallet_can_share_api_without_widening_wallet_authorization():
    manifest,output=sample();wallet_manifest,wallet_output=numbered(total=1)
    raw=manifest.model_dump(mode='json');method=raw['methods']['api'];method['scopes'].append('wallet');method['operations'].append('wallet')
    raw['scopes']['wallet']=copy.deepcopy(wallet_manifest.scopes['fund'].model_dump(mode='json'))
    raw['operations']['wallet']=copy.deepcopy(wallet_manifest.operations['fund'].model_dump(mode='json'))
    raw['operations']['wallet']['spec']['path']='/v1/wallet'
    proof=method['proof'];proof['operations']['wallet']=copy.deepcopy(wallet_manifest.methods['api'].proof['operations']['fund'])
    proof['scopes']['wallet']=copy.deepcopy(wallet_manifest.methods['api'].proof['scopes']['fund'])
    proof['scopes']['wallet']['sources'][0]['operation']='wallet'
    proof['scopes']['wallet']['evidence']=['wallet']
    manifest=Manifest.model_validate(raw);validate_method_proofs(manifest)
    original=list(output.receipts.items());history=original[2:-1];half=len(history)//2
    wallet=copy.deepcopy(wallet_output.receipts['r2']);wallet.update(operation='wallet',at=AT)
    combined=[];mapping={};wallet_ref=None
    def append(item):
        ref,receipt=item;combined.append(receipt);mapping[ref]='r'+str(len(combined))
    for item in original[:2]:append(item)
    for item in history[:half]:append(item)
    combined.append(copy.deepcopy(wallet))
    for item in history[half:]:append(item)
    combined.append(copy.deepcopy(wallet));wallet_ref='r'+str(len(combined))
    append(original[-1])
    result=copy.deepcopy(output.result)
    result['identity']['evidence']=[mapping[r] for r in result['identity']['evidence']]
    result['batches'][0]['evidence']=[mapping[r] for r in result['batches'][0]['evidence']]
    batch=copy.deepcopy(wallet_output.result['batches'][0]);batch.update(scope='wallet',as_of=AT,evidence=[wallet_ref])
    result['batches'].append(batch)
    mixed=replace(output,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(combined)})
    checked=verify(manifest,mixed)
    assert {b.scope:[(h.symbol,h.quantity) for h in b.holdings] for b in checked.batches}=={
        'fund':[('AAPL','1.1'),('MSFT','2'),('SPY','3')],'wallet':[('T00','1')]}
    from backend.connector_v3.authorization import method_operations
    assert method_operations(manifest,'api',['wallet'])==['identity','wallet']
    # Wallet-only has no baseline read and no stock requests or requirements.
    subset=replace(output,receipts={'r1':original[1][1],'r2':wallet,'r3':copy.deepcopy(wallet),'r4':original[-1][1]},
        result={'identity':{'kind':'stable','value':'123456','evidence':['r1','r4']},'batches':[{**batch,'evidence':['r3']}]})
    assert verify(manifest,subset).batches[0].scope=='wallet'
