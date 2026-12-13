"""Actual Binance wallet Wasm through generic service; synthetic accounts only."""
import copy
import itertools
import json
import hashlib
import hmac
import time
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from backend.adapters.package import canonical,read_json,build_package,digest
from backend.connector_v3 import runtime
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import acquire,HttpBroker,HttpSpec
from backend.connector_v3.package import inspect_package
from backend.connector_v3.packages.binance import generate
from backend.connector_v3.schema import Step
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import load_files,test_package as replay_package
from backend.portfolio import latest_snapshots,dashboard
from backend.vault import Vault

ROOT=Path(__file__).parents[1]/'backend/connector_v3/packages/binance'
IDENT='org.folio.binance'


@pytest.fixture
def fast_wasm(monkeypatch):
    config=wasmtime.Config();config.consume_fuel=True;config.wasm_threads=False
    engine=wasmtime.Engine(config);binary=(ROOT/'connector.wasm').read_bytes();module=wasmtime.Module(engine,binary);modules={binary:module}
    assert not module.imports
    def step(content,payload,*,fuel,deadline,cancel):
        assert not cancel.is_set() and time.monotonic()<deadline
        if content not in modules:
            modules[content]=wasmtime.Module(engine,content)
            assert not modules[content].imports
        module=modules[content]
        store=wasmtime.Store(engine);store.set_fuel(fuel);store.set_limits(memory_size=128*1024*1024)
        exports=wasmtime.Instance(store,module,[]).exports(store);memory=exports['memory'];raw=canonical(payload)
        pointer=exports['alloc'](store,len(raw));memory.write(store,raw,pointer)
        try:packed=exports['step'](store,pointer,len(raw))&((1<<64)-1)
        except wasmtime.Trap as exc:pytest.fail(f'Wasm trap {exc.trap_code}; step fuel {fuel}, remaining {store.get_fuel()}')
        start,length=packed>>32,packed&0xffffffff
        return Step.model_validate(read_json(bytes(memory.read(store,start,start+length)))),store.get_fuel()
    monkeypatch.setattr(runtime,'execute_step',step)


@pytest.fixture
def api(monkeypatch):
    return mock_exchange(monkeypatch,generate.build())


def mock_exchange(monkeypatch,manifest):
    values=generate.synthetic();calls=[]
    def fetch(url,**kwargs):
        if urlsplit(url).path=='/api/v3/time':
            assert kwargs['headers']=={} and kwargs['method']=='GET'
            return 200,canonical({'serverTime':int(time.time()*1000)})
        material=kwargs['refresh_request']() if kwargs.get('refresh_request') else {'url':url,'headers':kwargs['headers']}
        parsed=urlsplit(material['url']);args=parse_qs(parsed.query)
        if parsed.path=='/api/v3/exchangeInfo':
            assert material['headers']=={} and not args
            source=values['trade_catalog'];calls.append(('trade_catalog',args))
            return 200,canonical(source(args) if callable(source) else source)
        assert parsed.netloc=='api.binance.com' and material['headers']['X-MBX-APIKEY']=='SYNTHETIC-KEY'
        if parsed.path!='/sapi/v1/equity/market/quote':
            query,_,signature=parsed.query.rpartition('&signature=')
            assert signature==hmac.new(b'SYNTHETIC-SECRET',query.encode(),hashlib.sha256).hexdigest()
            args.pop('signature');args.pop('timestamp')
        else:assert set(args)=={'symbol'}
        matches=[n for n,o in manifest.operations.items() if o.capability=='http.request' and o.spec['path']==parsed.path]
        # Return one full account response regardless of projection; identity-only
        # responses can be separately controlled to exercise a closing UID change.
        if parsed.path=='/api/v3/account':
            name='account';source=values.get('account',values['spot'])
        else:
            assert len(matches)==1;name=matches[0];source=values[name]
        calls.append((name,args))
        result=source(args) if callable(source) else source
        return 200,result if isinstance(result,bytes) else canonical(result)
    monkeypatch.setattr('backend.adapters.network.fetch_response',fetch)
    monkeypatch.setattr('backend.adapters.network.fetch',lambda url,**kwargs:fetch(url,**kwargs)[1])
    monkeypatch.setattr('backend.connector_v3.isolate.execute',lambda kind,payload,**kw:acquire(**payload))
    original=HttpBroker.execute
    def execute(self,*a,**kw):self.last_call=None;return original(self,*a,**kw)
    monkeypatch.setattr(HttpBroker,'execute',execute)
    return values,calls


@pytest.fixture
def installed(tmp_path,monkeypatch,fast_wasm):
    key=Ed25519PrivateKey.generate();publisher=digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    monkeypatch.setattr('backend.connector_v3.package.official_key',lambda:publisher)
    monkeypatch.setattr('backend.adapters.registry.official_key',lambda:publisher)
    monkeypatch.setattr('backend.adapters.archive_registry.official_key',lambda:publisher)
    monkeypatch.setattr('backend.adapters.registry.BUNDLED',tmp_path/'no-old-packages')
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED',tmp_path/'no-old-packages')
    vault=Vault(tmp_path/'vault',test_key=b'B'*32);service=ConnectorService(vault,enabled=True)
    files=load_files(ROOT)
    try:yield service,key,files
    finally:service.close();vault.db.close()


def connect(installed,selected=None,*,ident=IDENT,method='api'):
    service,key,files=installed
    preview=service.inspect(build_package(files,key));service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    account=service.create_account(ident,'合成币安账户')['id']
    connection=service.configure(ConnectionBody(adapter_id=ident,account_id=account,method=method,scopes=selected or generate.SCOPES,
        accepted_digest=preview['digest'],accepted_permissions=preview['permission_hash']))['id']
    service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    return service,connection


def test_generated_declarations_are_reproducible_and_package_has_no_host_imports():
    for name,value in generate.files().items():assert read_json((ROOT/name).read_bytes())==value
    manifest=generate.build()
    assert set(manifest.methods)=={'api','stock_history'}
    assert set(manifest.operations)=={'identity','authorization','spot','funding','flexible','locked','stock_history','stock_quote','opening'}
    for op in manifest.operations.values():
        if op.capability!='http.request':continue
        spec=HttpSpec.model_validate(op.spec)
        assert spec.origin=='https://api.binance.com'
        if spec.path.endswith('/market/quote'):assert spec.auth.kind=='header' and not spec.auth.secret
        elif spec.path=='/api/v3/exchangeInfo':assert spec.auth.kind=='none'
        else:assert spec.auth.external_clock.path=='/api/v3/time'
        assert (spec.method=='POST')==(spec.path=='/sapi/v1/asset/get-funding-asset')


def test_retired_method_stays_read_only_on_upgrade_rollback_and_restore(installed,api,tmp_path):
    from backend.adapters.package import read_signed_archive
    from backend.backup import export_backup,restore_backup
    from backend.connector_v3.authorization import Authorization
    from backend.connector_v3.cost_pools import REPORT
    from backend.models import Schedule
    from tests.pooled_cost_fixture import ARCHIVE

    service,key,new_files=installed
    old_files=read_signed_archive(ARCHIVE.read_bytes())['files']
    service,wallet=connect((service,key,old_files),['spot'])
    service.commit(service.preview(wallet)['preview_id'])
    v=service.vault;package=service.load(IDENT);record=v.get('connector_package',IDENT)
    original=v.all('snapshot');cid='legacy-costs';account=service.connection(wallet)['account_id']
    scopes=['spot','funding','earn']
    body=ConnectionBody(adapter_id=IDENT,account_id=account,method='costs',scopes=scopes,
        accepted_digest=package.digest,accepted_permissions=record['permissions'])
    # A connection, grant and due job committed by an earlier host.
    grant=Authorization.accept(package,accepted_digest=package.digest,accepted_permissions=record['permissions'],
        connection_id=cid,account_id=account,method='costs',scopes=scopes).wire()
    plan=Schedule(mode='interval',minutes=30).model_dump()
    v.put('connector_connection',cid,{**service.connection(wallet),'id':cid,'method':'costs','scopes':scopes,
        'partition_map':{s:s for s in scopes},'grant':grant,'verified':True,'schedule':plan,'pending_schedule':plan})
    v.put('connector_job',cid,{'next_run':'2020-01-01T00:00:00+00:00'})
    v.put(REPORT,cid,dict(id='a'*32,connection_id=cid,adapter_id=IDENT,account_id=account,publisher=package.publisher,
        method='costs',namespace='uid',binding='b'*64,identity='c'*64,market='crypto',at=original[0]['as_of'],
        label='历史报告',provider='历史来源',account='合成账户',scopes=['spot'],quote_asset='USDT',
        window={'start':0,'end':1},snapshot_ids=[original[0]['id']],rows=[],events=[]))
    backup=export_backup(v,'synthetic-retirement-password')
    started=ConnectorService(v,enabled=True)
    try:
        for process in (started,service):
            assert all(c['id']!=cid for c in process.connections())
            assert not v.get('connector_connection',cid)['grant'] and not v.get('connector_job',cid)['next_run']
            assert not v.get('connector_connection',cid).get('pending_schedule')
            assert process.cost_reports()[0]['retired'] and not process.cost_reports()[0]['can_refresh']
        calls=len(api[1])
        for operation in (lambda:service.configure(body),lambda:service.preview(cid),lambda:service.confirm_cost(cid,None)):
            with pytest.raises(ConnectorError,match='RETIRED_METHOD'):operation()
        service.tick()
        assert len(api[1])==calls and v.all('snapshot')==original
        update=service.inspect(build_package(new_files,key))
        service.install(update['preview_id'],update['digest'],update['permission_hash'])
        assert service.cost_reports()[0]['stale'] and not v.get('connector_connection',cid).get('pending_schedule')
        rollback=service.action(IDENT,'rollback',v.get('connector_package',IDENT)['revision'],package.digest)
        assert 'costs' not in rollback['manifest']['methods']
        assert 'trades' not in rollback['manifest']['operations']
        assert 'trades' not in {row['data'] for row in rollback['permissions']}
        service.install(rollback['preview_id'],rollback['digest'],rollback['permission_hash'])
        with pytest.raises(ConnectorError,match='RETIRED_METHOD'):service.configure(body)
    finally:started.close()
    restored=Vault(tmp_path/'restored',test_key=b'Z'*32)
    fresh=ConnectorService(restored,enabled=True)
    try:
        restore_backup(restored,backup,'synthetic-retirement-password')
        assert not restored.get('connector_connection',cid).get('pending_schedule')
        assert fresh.cost_reports()[0]['retired'] and fresh.cost_reports()[0]['stale']
        assert not fresh.cost_reports()[0]['can_refresh'] and all(c['id']!=cid for c in fresh.connections())
        assert restored.all('snapshot')==original
        with pytest.raises(ConnectorError,match='RETIRED_METHOD'):fresh.preview(cid)
    finally:fresh.close();restored.db.close()


def test_all_declared_replays_use_actual_isolated_wasm(monkeypatch):
    key=Ed25519PrivateKey.generate();publisher=digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    monkeypatch.setattr('backend.connector_v3.package.official_key',lambda:publisher)
    result=replay_package(inspect_package(build_package(load_files(ROOT),key)))
    assert len(result)==10 and result['tests/permission-rejected.json']['code']=='INCOMPLETE'


COMBINATIONS=[list(v) for n in range(1,4) for v in itertools.combinations(generate.SCOPES,n)]
@pytest.mark.parametrize('selected',COMBINATIONS)
def test_wallet_combinations_preview_and_commit_atomically(installed,api,selected):
    service,c=connect(installed,selected);p=service.preview(c)
    actual={s['summary']['connector_scope']:{h['symbol']:h['quantity'] for h in s['holdings']} for s in p['snapshots']}
    expected={'spot':{'BTC':'1','LDBTC':'10','LDUNKNOWN':'1'},'funding':{'USDC':'16'},'earn':{'BTC':'2.5'}}
    assert actual=={s:expected[s] for s in selected} and not service.vault.all('snapshot')
    service.commit(p['preview_id']);assert len(latest_snapshots(service.vault))==len(selected)
    assert service.connection(c)['verified']
    assert all(h['cost'] is None for s in latest_snapshots(service.vault) for h in s['holdings'])
    service.commit(service.preview(c)['preview_id']);assert len(latest_snapshots(service.vault))==len(selected)
    assert not service.vault.all('api_policy')


@pytest.mark.parametrize('flag',generate.DENIED+['unknownEnabled','unknownDisabled','enableReading'])
def test_permission_changes_reject_without_replacing_old_inventory(installed,api,flag):
    service,c=connect(installed,['funding']);service.commit(service.preview(c)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    api[0]['authorization'][flag]=False if flag in ('unknownDisabled','enableReading') else True
    with pytest.raises(ConnectorError,match='INCOMPLETE'):service.preview(c)
    assert service.vault.all('snapshot')==before


@pytest.mark.parametrize('variant',['fix_read_only','earlier_shape','permission_closing','uid_closing'])
def test_permissions_and_identity_are_rechecked_at_both_ends(installed,api,variant):
    values,calls=api
    if variant=='fix_read_only':values['authorization']['enableFixReadOnly']=True
    elif variant=='earlier_shape':
        for k in ('enableFixApiTrade','enableFixReadOnly','enablePortfolioMarginTrading'):values['authorization'].pop(k)
    elif variant=='permission_closing':
        original=copy.deepcopy(values['authorization']);seen=[]
        def permissions(args):
            seen.append(1);return {**original,'permitsUniversalTransfer':len(seen)==2}
        values['authorization']=permissions
    else:
        original=copy.deepcopy(values['spot']);seen=[]
        def account(args):
            seen.append(1);return {**original,'uid':123456 if len(seen)==1 else 654321}
        values['account']=account
    service,c=connect(installed,['funding'])
    if variant in ('permission_closing','uid_closing'):
        with pytest.raises(ConnectorError,match='INCOMPLETE' if variant=='permission_closing' else 'IDENTITY'):service.preview(c)
        assert not service.vault.all('snapshot')
    else:assert service.preview(c)['snapshots'][0]['holdings']


@pytest.mark.parametrize('bad',['missing','negative','boolean','duplicate','changed'])
def test_every_funding_component_is_mandatory_and_double_checked(installed,api,bad):
    rows=api[0]['funding']
    if bad=='missing':rows[0].pop('freeze')
    elif bad=='negative':rows[0]['withdrawing']='-1'
    elif bad=='boolean':rows[0]['locked']=True
    elif bad=='duplicate':rows.append(copy.deepcopy(rows[0]))
    else:
        original=copy.deepcopy(rows);seen=[]
        def funding(args):
            seen.append(1);v=copy.deepcopy(original)
            if len(seen)==2:v[0]['withdrawing']='4'
            return v
        api[0]['funding']=funding
    service,c=connect(installed,['funding'])
    with pytest.raises(ConnectorError):service.preview(c)
    assert not service.vault.all('snapshot')


@pytest.mark.parametrize('bad',[None,'short','empty','duplicate','total_change','over_limit'])
def test_complete_numbered_earn_pages_and_missing_pages(installed,api,bad):
    rows=[{'asset':'BTC','productId':'p'+str(i),'totalAmount':'0.01','cumulativeTotalRewards':'0'} for i in range(101)]
    def flexible(args):
        page=int(args['current'][0]);total=101;batch=copy.deepcopy(rows[(page-1)*100:page*100])
        if bad=='short' and page==1:batch.pop()
        if bad=='empty' and page==2:batch=[]
        if bad=='duplicate' and page==2:batch=[rows[0]]
        if bad=='total_change' and page==2:total=100
        if bad=='over_limit':total=10001
        return {'rows':batch,'total':total}
    api[0]['flexible']=flexible;service,c=connect(installed,['earn'])
    if bad:
        with pytest.raises(ConnectorError):service.preview(c)
        assert not service.vault.all('snapshot')
    else:
        p=service.preview(c);assert p['snapshots'][0]['holdings'][0]['quantity']=='1.385'
        assert [args['current'][0] for name,args in api[1] if name=='flexible']==['1','2','1','2']


def test_a_late_earn_failure_keeps_all_three_wallets_and_confirmation_state(installed,api):
    service,c=connect(installed);service.commit(service.preview(c)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    api[0]['locked']['total']=2
    with pytest.raises(ConnectorError):service.preview(c)
    assert service.vault.all('snapshot')==before and len(latest_snapshots(service.vault))==3


@pytest.mark.parametrize('change',['growth','quantity_only','counter_only','decrease','product_change','cross_product_offset'])
def test_live_style_accrual_is_per_product_exact_and_never_a_balance_tolerance(installed,api,change):
    original=copy.deepcopy(api[0]['flexible']);calls=[]
    def flexible(arguments):
        calls.append(1);data=copy.deepcopy(original)
        if len(calls)==2:
            row=data['rows'][0]
            if change in ('growth','quantity_only'):row['totalAmount']='2.000000000001'
            if change in ('growth','counter_only'):row['cumulativeTotalRewards']='0.100000000001'
            if change=='decrease':row.update(totalAmount='1.99',cumulativeTotalRewards='0.09')
            if change=='product_change':row['productId']='OTHER'
            if change=='cross_product_offset':row['totalAmount']='2.01';data['rows'][1]['totalAmount']='0.115'
        return data
    api[0]['flexible']=flexible;service,c=connect(installed,['earn'])
    if change=='growth':assert service.preview(c)['snapshots'][0]['holdings'][0]['quantity']=='2.500000000001'
    else:
        with pytest.raises(ConnectorError,match='INCOMPLETE'):service.preview(c)
        assert not service.vault.all('snapshot')


@pytest.mark.parametrize('field,value',[('enableReading',1),('enableFixReadOnly',None),('enableFixApiTrade',None),('permitsUniversalTransfer',0)])
def test_permission_values_are_typed_and_absent_is_not_false(installed,api,field,value):
    api[0]['authorization'][field]=value;service,c=connect(installed,['spot'])
    with pytest.raises(ConnectorError):service.preview(c)
    assert not service.vault.all('snapshot')


def test_complete_empty_wallets_need_preview_confirmation_before_replacing_current(installed,api):
    service,c=connect(installed);service.commit(service.preview(c)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    api[0]['spot']['balances']=[];api[0]['funding']=[]
    for op in ('flexible','locked'):api[0][op]={'rows':[],'total':0}
    preview=service.preview(c)
    assert all(not s['holdings'] for s in preview['snapshots']) and service.vault.all('snapshot')==before
    service.commit(preview['preview_id'])
    assert latest_snapshots(service.vault)==[] and len(service.vault.all('current'))==3
    assert dashboard(service.vault)['sources']==[] and dashboard(service.vault)['holdings']==[]
    assert all(not service.vault.get('snapshot',s['id'])['holdings'] for s in service.vault.all('current'))
    assert all(s in service.vault.all('snapshot') for s in before)


def test_thousand_positions_fit_original_fuel_and_keep_exact_totals(installed,api):
    rows=[{'asset':'BTC','productId':'p'+str(i),'totalAmount':'0.00001','cumulativeTotalRewards':'0'} for i in range(1000)]
    def flexible(args):
        page=int(args['current'][0]);return {'rows':rows[(page-1)*100:page*100],'total':1000}
    api[0]['flexible']=flexible;service,c=connect(installed,['earn'])
    preview=service.preview(c)
    assert preview['snapshots'][0]['holdings'][0]['quantity']=='0.385'
    assert len([x for x in api[1] if x[0]=='flexible'])==20


def test_exact_receipts_use_flexible_group_and_unknown_receipts_are_preserved(installed,api):
    service,c=connect(installed);p=service.preview(c);service.commit(p['preview_id'])
    snap=next(s for s in latest_snapshots(service.vault) if s['summary']['connector_scope']=='earn')
    assert snap['summary']['representations']['groups']=={'flexible':{'crypto:BTC':'2.125'},'locked':{'crypto:BTC':'0.375'}}
    rows={h['symbol']:h for h in dashboard(service.vault)['holdings']}
    assert rows['LDBTC']['excluded'] and rows['LDBTC']['quantity']=='10'
    assert rows['LDBTC']['receipt_match']['flexible_quantity']=='2.125'
    assert not rows['LDUNKNOWN']['excluded'] and rows['LDUNKNOWN']['market']=='none'
    spot=next(s for s in latest_snapshots(service.vault) if s['summary']['connector_scope']=='spot')
    assert next(h for h in spot['holdings'] if h['symbol']=='LDUNKNOWN')['market']=='binance_receipt'
    before=copy.deepcopy(service.vault.all('snapshot'))
    api[0]['flexible']={'rows':[],'total':0};service.commit(service.preview(c)['preview_id'])
    rows={h['symbol']:h for h in dashboard(service.vault)['holdings']}
    assert not rows['LDBTC']['excluded'] and rows['LDBTC']['receipt_match'] is None
    assert all(s in service.vault.all('snapshot') for s in before)


def test_same_wasm_can_run_under_independent_developer_id_and_key(installed,api):
    service,key,files=installed;raw=read_json(files['manifest.json']);raw['id']='dev.independent.binancewallet'
    files['manifest.json']=canonical(raw);service,c=connect(installed,['funding'],ident=raw['id'])
    service.commit(service.preview(c)['preview_id'])
    assert len(latest_snapshots(service.vault))==1 and not service.vault.all('api_policy')


def test_host_reconstructs_quantities_even_if_guest_returns_a_forged_candidate(installed,api,monkeypatch):
    service,c=connect(installed,['funding']);service.commit(service.preview(c)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    original=runtime.execute_step
    def dishonest(*args,**kwargs):
        step,fuel=original(*args,**kwargs)
        if step.result:step.result.batches[0].holdings[0].quantity='999'
        return step,fuel
    monkeypatch.setattr(runtime,'execute_step',dishonest)
    with pytest.raises(ConnectorError,match='EVIDENCE'):service.preview(c)
    assert service.vault.all('snapshot')==before


def test_zero_balance_nonstandard_codes_do_not_hide_or_invent_positive_positions(installed,api):
    api[0]['spot']['balances'].append({'asset':'SYNTHETIC/DELISTED','free':'0.000','locked':'0'})
    service,c=connect(installed,['spot']);preview=service.preview(c)
    assert {h['symbol']:h['quantity'] for h in preview['snapshots'][0]['holdings']}=={'BTC':'1','LDBTC':'10','LDUNKNOWN':'1'}
    assert service.vault.all('snapshot')==[]
    # A later real positive balance remains visible in its original namespace,
    # without silently assigning a quote or treating it as an LD receipt.
    api[0]['spot']['balances'][-1]['free']='0.01'
    unknown=next(h for h in service.preview(c)['snapshots'][0]['holdings'] if h['symbol']=='SYNTHETIC/DELISTED')
    assert unknown['market']=='binance_unknown' and unknown['quantity']=='0.01' and unknown['price'] is None
