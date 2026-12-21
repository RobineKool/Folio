"""Compiled package + generic HTTP/verification/service, against frozen legacy inputs."""
import base64
import copy
import itertools
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs,urlsplit

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from backend.adapters.bybit_accounts import policy,example,synthetic_responses
from backend.adapters.package import build_package,canonical,read_json,digest,AdapterError
from backend.adapters.registry import permission_hash
from backend.adapters.service import AdapterService
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.adapters.schema import ConnectionBody as LegacyBody
from backend.connector_v3 import runtime
from backend.connector_v3.http import acquire
from backend.connector_v3.schema import Step
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import load_files
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.credentials import load as credentials
from backend.models import Schedule
from backend.portfolio import latest_snapshots,holding_id
from backend.vault import Vault

ROOT=Path(__file__).parents[1]/'backend/connector_v3/packages/bybit'
IDENT='org.folio.bybit.accounts'


@pytest.fixture
def fast_wasm(monkeypatch):
    config=wasmtime.Config();config.consume_fuel=True;config.wasm_threads=False
    engine=wasmtime.Engine(config);modules={}
    def step(content,payload,*,fuel,deadline,cancel):
        if content not in modules:
            module=wasmtime.Module(engine,content)
            assert not module.imports
            modules[content]=module
        assert not cancel.is_set() and time.monotonic()<deadline
        store=wasmtime.Store(engine);store.set_fuel(fuel);store.set_limits(memory_size=128*1024*1024)
        exports=wasmtime.Instance(store,modules[content],[]).exports(store);memory=exports['memory']
        raw=canonical(payload);pointer=exports['alloc'](store,len(raw));memory.write(store,raw,pointer)
        packed=exports['step'](store,pointer,len(raw))&((1<<64)-1);start,length=packed>>32,packed&0xffffffff
        return Step.model_validate(read_json(bytes(memory.read(store,start,start+length)))),store.get_fuel()
    monkeypatch.setattr(runtime,'execute_step',step)


@pytest.fixture
def api(monkeypatch):
    values=synthetic_responses();calls=[]
    def fetch(url,**kwargs):
        parsed=urlsplit(url);query=parse_qs(parsed.query);arguments=dict(query)
        query.pop('cursor',None)
        candidates=[n for n,o in policy()['operations'].items() if o['path']==parsed.path
            and query=={k:[str(v)] for k,v in o.get('constants',{}).items()}]
        assert len(candidates)==1 and parsed.netloc=='api.bybit.com'
        name=candidates[0];calls.append(name)
        response=values[name](arguments) if callable(values[name]) else values[name]
        return canonical(response)
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    def isolated(kind,payload,**limits):
        assert kind=='http'
        return acquire(**payload)
    monkeypatch.setattr('backend.connector_v3.isolate.execute',isolated)
    # Protocol pacing itself is tested separately; wide platform matrices do
    # not spend time waiting between synchronous synthetic responses.
    from backend.connector_v3.http import HttpBroker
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
    monkeypatch.setattr('backend.adapters.registry.BUNDLED',tmp_path/'empty-bundles')
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED',tmp_path/'empty-bundles')
    vault=Vault(tmp_path/'vault',test_key=b'A'*32);service=ConnectorService(vault,enabled=True)
    files=load_files(ROOT);raw=build_package(files,key)
    yield service,key,files,raw
    service.close();vault.db.close()


def install(service,raw):
    p=service.inspect(raw);service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=bool(p.get('migration')))


def configure(service,selected,account=None,existing=None):
    account=account or service.create_account(IDENT,'合成持仓')['id'];p=service.vault.get('connector_package',IDENT)
    old=service.connection(existing) if existing else None
    body=ConnectionBody(adapter_id=IDENT,account_id=account,method='api',scopes=selected,
        accepted_digest=p['active'],accepted_permissions=p['permissions'],expected_revision=old['revision'] if old else None)
    c=service.configure(body,existing)['id']
    if not old:service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    return c


SCOPES=['fund','unified','earn_flexible','earn_onchain']
COMBINATIONS=[list(c) for length in range(1,5) for c in itertools.combinations(SCOPES,length)]


@pytest.mark.parametrize('selected',COMBINATIONS)
def test_all_scope_combinations_match_frozen_legacy_baseline(installed,api,selected):
    service,_,_,raw=installed;install(service,raw);c=configure(service,selected)
    preview=service.preview(c)
    expected={'fund':{'USDT':'100'},'unified':{'BTC':'0.2'},'earn_flexible':{'USDT':'250'},'earn_onchain':{'ETH':'1.2'}}
    actual={s['summary']['connector_scope']:{h['symbol']:h['quantity'] for h in s['holdings']} for s in preview['snapshots']}
    assert actual=={s:expected[s] for s in selected}
    required={n for s in selected for n in policy()['scopes'][s]['evidence']}
    assert set(api[1])==required|{'identity'} and api[1].count('identity')==2
    assert all(api[1].count(n)==2 for n in required)
    assert service.vault.all('snapshot')==[]
    service.commit(preview['preview_id'],approve_quotes=True)
    assert service.connection(c)['verified'] and len(latest_snapshots(service.vault))==len(selected)
    assert all(h['quote_approved'] for s in latest_snapshots(service.vault) for h in s['holdings'])


def test_third_party_id_and_key_can_preview_and_commit_without_policy(installed,api):
    service,_,files,_=installed;key=Ed25519PrivateKey.generate()
    m=read_json(files['manifest.json']);m['id']='dev.independent.quantity';files['manifest.json']=canonical(m)
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    a=service.create_account(m['id'],'第三方合成账户')['id']
    c=service.configure(ConnectionBody(adapter_id=m['id'],account_id=a,method='api',scopes=['fund'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
    service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    result=service.preview(c);service.commit(result['preview_id'])
    assert latest_snapshots(service.vault)[0]['holdings'][0]['quantity']=='100'
    assert not service.vault.all('api_policy')
    assert service.connection(c)['grant']['operations']==('fund','identity') or service.connection(c)['grant']['operations']==['fund','identity']


def test_reconfigure_scopes_after_failed_preview_preserves_partitions_credentials_and_history(installed,api):
    service,_,_,raw=installed;install(service,raw);c=configure(service,['fund'])
    service.commit(service.preview(c)['preview_id'])
    before=copy.deepcopy(service.vault.all('snapshot'))
    connection=service.connection(c);account=service.vault.get('account',connection['account_id'])
    account['partitions'].append('legacy_fund');service.vault.put('account',account['id'],account)
    connection['partition_map']={'fund':'legacy_fund'};service.vault.put('connector_connection',c,connection)
    api[0]['identity']['result']['readOnly']=0
    with pytest.raises(ConnectorError):service.preview(c)
    api[0]['identity']['result']['readOnly']=1
    configure(service,SCOPES,account['id'],c)
    updated=service.connection(c)
    assert updated['partition_map']=={'fund':'legacy_fund',**{s:s for s in SCOPES if s!='fund'}}
    assert set(updated['grant']['scopes'])==set(SCOPES) and not updated['verified']
    assert service.connections()[0]['credentials']['api']
    assert len(service.preview(c)['snapshots'])==4
    configure(service,['fund'],account['id'],c)
    assert service.connection(c)['partition_map']=={'fund':'legacy_fund'}
    assert len(service.preview(c)['snapshots'])==1
    assert service.vault.all('snapshot')==before


@pytest.mark.parametrize('isolated',[False,True])
def test_cross_and_isolated_account_modes_are_preserved(installed,api,isolated):
    api[0].update(synthetic_responses(isolated=isolated))
    service,_,_,raw=installed;install(service,raw);c=configure(service,['unified'])
    assert service.preview(c)['snapshots'][0]['holdings'][0]['quantity']=='0.2'


def test_upgrade_recovers_isolated_spot_wallet_and_preserves_holdings_on_failure(installed,api):
    from backend.adapters.package import read_signed_archive
    from backend.connector_v3.host import HostBroker
    from backend.connector_v3.package import inspect_package
    service,key,_,raw=installed
    old=ROOT.parents[3]/'packaging/optional/bybit-accounts-2.0.3.folio-adapter'
    install(service,build_package(read_signed_archive(old.read_bytes())['files'],key))
    api[0].update(synthetic_responses(isolated=True))
    conn=configure(service,['unified'])
    account=service.connection(conn)['account_id']
    service.commit(service.preview(conn)['preview_id'])
    previous=copy.deepcopy(service.vault.all('snapshot'))
    coin=api[0]['unified']['result']['list'][0]['coin'][0]
    coin['accruedInterest']=''
    with pytest.raises(ConnectorError,match='INCOMPLETE'):service.preview(conn)
    assert service.vault.all('snapshot')==previous
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):
        inspect_package(raw,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{'http.conditional_empty.v1'})})
    install(service,raw)
    configure(service,['unified'],account,conn)
    preview=service.preview(conn)
    assert [(h['symbol'],h['quantity']) for h in preview['snapshots'][0]['holdings']]==[('BTC','0.2')]
    service.commit(preview['preview_id'])
    saved=copy.deepcopy(service.vault.all('snapshot'))
    for changes in ({'borrowAmount':'1','accruedInterest':''},
                    {'borrowAmount':'0','accruedInterest':'0.001'}):
        coin.update(changes)
        with pytest.raises(ConnectorError):service.preview(conn)
        assert service.vault.all('snapshot')==saved


def test_full_scope_large_paginated_catalog_fits_unchanged_host_fuel_budget(installed,api,monkeypatch):
    service,_,_,raw=installed;install(service,raw);c=configure(service,SCOPES)
    original=copy.deepcopy(api[0]['linear_catalog'])
    template=original['result']['list'][0]
    def page(arguments):
        value=copy.deepcopy(original);offset=500 if arguments.get('cursor',[''])[0] else 0
        value['result']['list']=[{**template,'symbol':f'SYNTHETIC{i}USDT'} for i in range(offset,offset+500)]
        value['result']['nextPageCursor']='SECOND' if not offset else ''
        return value
    api[0]['linear_catalog']=page
    execute=runtime.execute_step;remaining=[]
    def traced(*a,**kw):
        result,fuel=execute(*a,**kw);remaining.append(fuel);return result,fuel
    monkeypatch.setattr(runtime,'execute_step',traced)
    preview=service.preview(c)
    assert len(preview['snapshots'])==4 and api[1].count('linear_catalog')==4
    assert remaining[-1]>0 and runtime.Limits().fuel==500_000_000
    assert not service.vault.all('snapshot')


def test_market_valuation_changes_between_rounds_keep_quantities_and_reconcile_each_read(installed,api):
    service,_,_,raw=installed;install(service,raw);c=configure(service,['unified'])
    original=copy.deepcopy(api[0]['unified']);calls=0
    def changing(arguments):
        nonlocal calls
        calls+=1;value=copy.deepcopy(original)
        value['result']['list'][0]['totalEquity']=value['result']['list'][0]['totalWalletBalance']=str(10000+calls)
        return value
    api[0]['unified']=changing
    assert service.preview(c)['snapshots'][0]['holdings'][0]['quantity']=='0.2'
    assert not service.vault.all('snapshot')


@pytest.mark.parametrize('mode',['valid','repeat_cursor','missing_cursor','duplicate_row','empty_next_page'])
def test_cursor_pagination_completes_or_preserves_previous_holdings(installed,api,mode):
    service,_,_,raw=installed;install(service,raw);c=configure(service,['unified'])
    service.commit(service.preview(c)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    original=copy.deepcopy(api[0]['linear_catalog'])
    def page(arguments):
        value=copy.deepcopy(original)
        cursor=arguments.get('cursor',[''])[0]
        value['result']['list']=original['result']['list'][:1] if not cursor else original['result']['list'][1:]
        value['result']['nextPageCursor']='NEXT' if not cursor else ''
        if mode=='repeat_cursor' and cursor:value['result']['nextPageCursor']='NEXT'
        if mode=='missing_cursor' and cursor:value['result'].pop('nextPageCursor')
        if mode=='duplicate_row' and cursor:value['result']['list']=original['result']['list'][:1]
        if mode=='empty_next_page' and cursor:
            value['result']['list']=[];value['result']['nextPageCursor']='ANOTHER'
        return value
    api[0]['linear_catalog']=page
    if mode=='valid':
        preview=service.preview(c);assert preview['snapshots'][0]['holdings'][0]['quantity']=='0.2'
    else:
        with pytest.raises(ConnectorError):service.preview(c)
    assert service.vault.all('snapshot')==before


@pytest.mark.parametrize('change',[
    lambda v:v['identity']['result'].update(readOnly=0),
    lambda v:v['fund']['result'].update(memberId='ANOTHER'),
    lambda v:v['unified']['result']['list'][0].update(totalInitialMargin=''),
    lambda v:v['unified']['result']['list'][0]['coin'][0].update(borrowAmount='1'),
    lambda v:v['unified']['result']['list'][0]['coin'][0].update(spotBorrow='1'),
    lambda v:v['unified']['result']['list'][0]['coin'][0].update(totalOrderIM='1'),
    lambda v:v['unified']['result']['list'][0]['coin'][0].update(equity='0.3'),
    lambda v:v['account']['result'].update(marginMode='PORTFOLIO_MARGIN'),
    lambda v:v['positions_option']['result'].update(list=[{'symbol':'DEMO','size':'1'}]),
    lambda v:v['linear_catalog']['result']['list'][0].update(settleCoin='UNKNOWN'),
    lambda v:v['earn_flexible']['result']['list'][0].update(freezeDetails=[{'amount':'1'}]),
    lambda v:v['earn_onchain']['result']['list'][0].update(status='Processing'),
    lambda v:v['onchain_products']['result']['list'][0].update(swapCoin='bbETH'),
    lambda v:v['onchain_products']['result'].update(list=[]),
    lambda v:v['onchain_products']['result']['list'][0].update(coin='SOL'),
])
def test_unsafe_or_ambiguous_source_does_not_replace_existing_holdings(installed,api,change):
    service,_,_,raw=installed;install(service,raw);c=configure(service,SCOPES)
    service.commit(service.preview(c)['preview_id']);before=copy.deepcopy(service.vault.all('snapshot'))
    change(api[0])
    with pytest.raises(ConnectorError):service.preview(c)
    assert service.vault.all('snapshot')==before


def signed_policy(value,key):
    return canonical({'policy':value,'public_key':base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode(),
        'signature':base64.b64encode(key.sign(canonical(value))).decode()})


def legacy(installed,api):
    # Preparing ordinary retained records uses the old host's supported
    # library context; the actual migration below uses the current host.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr('backend.adapters.schema.APP_VERSION','0.4.0')
        return _legacy(installed,api)


def _legacy(installed,api):
    service,key,_,raw=installed;old=AdapterService(service.vault)
    files=example(IDENT,policy_document=signed_policy(policy(),key))
    p=old.registry.inspect(build_package(files,key));old.registry.install(p['preview_id'],p['digest'],permission_hash(p['manifest']))
    account=old.create_account(IDENT,'保留账户')['id'];a=service.vault.get('account',account)
    a['partitions']+=['custom_fund','custom_earn'];service.vault.put('account',account,a)
    c=old.configure(LegacyBody(adapter_id=IDENT,account_id=account,kind='api',
        partition_id='custom_fund',partition_map={'fund':'custom_fund','earn_flexible':'custom_earn'}))['id']
    service.vault.put('secret','adapter:'+c,{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'})
    old.commit(old.preview_api(c)['preview_id'],approve_quotes=True)
    connection=service.vault.get('adapter_connection',c);connection['schedule']=Schedule(mode='daily',times=['12:15']).model_dump()
    service.vault.put('adapter_connection',c,connection)
    return old,account,c


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
def test_migration_preserves_history_custom_partitions_credentials_and_cost_ids(installed,api,monkeypatch,host_version):
    service,_,_,raw=installed;old,account,c=legacy(installed,api);v=service.vault
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    before=copy.deepcopy(v.all('snapshot'));row=holding_id(before[0],before[0]['holdings'][0])
    v.put('override',row,{'cost':'123','cost_source':'manual'})
    install(service,raw)
    assert v.all('snapshot')==before and v.get('override',row)['cost']=='123'
    connection=service.connection(c)
    assert connection['partition_map']=={'fund':'custom_fund','earn_flexible':'custom_earn'}
    assert connection['schedule']['mode']=='off' and connection['pending_schedule']['times']==['12:15']
    assert not connection['grant'] and not connection['verified']
    assert not v.get('adapter_connection',c) and not v.get('secret','adapter:'+c)
    with pytest.raises(AdapterError,match='迁移'):old.registry.load(IDENT)
    configure(service,connection['scopes'],account,c)
    preview=service.preview(c);assert {s['partition_id'] for s in preview['snapshots']}=={'custom_fund','custom_earn'}
    service.commit(preview['preview_id'])
    assert len(v.all('account'))==1
    assert row in {holding_id(s,h) for s in latest_snapshots(v) for h in s['holdings']}
    assert v.get('override',row)['cost']=='123'
    api[0]['identity']['result']['userID']=987654;api[0]['fund']['result']['memberId']='987654'
    with pytest.raises(ConnectorError,match='IDENTITY'):service.preview(c)


@pytest.mark.parametrize('host_version',['0.4.0','0.5.0'])
@pytest.mark.parametrize('failure',['busy','changed','checkpoint','write'])
def test_migration_failure_rolls_back_and_preserves_legacy_archive(installed,api,monkeypatch,failure,host_version):
    service,_,_,raw=installed;old,_,c=legacy(installed,api);v=service.vault;p=service.inspect(raw)
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION',host_version)
    if failure=='busy':service.legacy_busy=lambda _:True
    elif failure=='changed':v.put('secret','adapter:'+c,{'api_key':'CHANGED','api_secret':'CHANGED'})
    elif failure=='checkpoint':monkeypatch.setattr(v,'migration_backup',lambda *a:(_ for _ in ()).throw(RuntimeError('synthetic')))
    else:
        original=v.put
        def put(kind,key,value):
            if kind=='connector_blob':raise RuntimeError('synthetic')
            original(kind,key,value)
        monkeypatch.setattr(v,'put',put)
    before={kind:copy.deepcopy(v.all(kind)) for kind in ('adapter','snapshot','account','secret','adapter_connection')}
    with pytest.raises((ConnectorError,RuntimeError)):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert all(v.all(kind)==rows for kind,rows in before.items())
    assert not v.all('connector_connection')
    assert LegacyAdapterMetadata(v).export(IDENT)['digest']==v.get('adapter',IDENT)['active']


def test_absence_checks_keep_position_symbols_out_of_guest_and_block_nonzero(installed, api, monkeypatch):
    from backend.connector_v3 import runtime
    service,_,_,raw = installed
    install(service, raw)
    connection = configure(service, ['unified'])
    values, calls = api
    position = {'symbol':'PRIVATE_PROOF_ONLY', 'size':'0'}
    values['positions_option']['result'].update(list=[position])
    original = runtime.execute_step
    def traced(content, payload, **options):
        assert 'PRIVATE_PROOF_ONLY' not in str(payload)
        return original(content, payload, **options)
    monkeypatch.setattr(runtime, 'execute_step', traced)
    ui = service._ui_manifest(service.load(IDENT).contents()[0])
    checks = ui['methods']['api']['absence_checks']
    assert 'positions_option' in checks['unified'] and not checks['fund']
    service.commit(service.preview(connection)['preview_id'])
    assert 'positions_option' in calls
    previous = service.vault.all('current')
    position['size'] = '1'
    with pytest.raises(ConnectorError, match='EVIDENCE'):
        service.preview(connection)
    assert service.vault.all('current') == previous


def test_migration_extends_catalog_without_inheriting_new_authorization(installed,api):
    from types import SimpleNamespace
    from backend.connector_v3.package import inspect_package
    from backend.connector_v3.migration import prepare

    service,_,_,raw=installed
    _,account,key=legacy(installed,api)
    old=service.vault.get('adapter_connection',key)
    package=inspect_package(raw)
    manifest,files=package.contents()
    manifest=manifest.model_copy(deep=True)
    # Exercise the conversion in isolation. No archive is modified or re-signed.
    fixture=SimpleNamespace(publisher=package.publisher,contents=lambda:(manifest,files))
    manifest.scopes['future']=manifest.scopes['fund'].model_copy(deep=True)
    manifest.methods['api'].scopes.append('future')
    plan=prepare(service.vault,fixture)
    assert plan['profile']==(IDENT,2,1)
    assert plan['state']['inherit_credentials']
    task,=plan['drafts']
    assert task['account_id']==account and not task.get('grant')
    assert set(task['scopes'])=={'fund','earn_flexible'}
    manifest.methods['api'].operations.append('future_read')
    manifest.operations['future_read']=next(iter(manifest.operations.values()))
    assert not prepare(service.vault,fixture)['state']['inherit_credentials']
    manifest.scopes['fund'].identity_partition='unified'
    with pytest.raises(ConnectorError,match='MIGRATION'):
        prepare(service.vault,fixture)
    assert service.vault.get('adapter_connection',key)==old
    assert not service.vault.get('connector_connection',key)
