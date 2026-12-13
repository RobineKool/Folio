"""Frozen protocol 2 Bybit financial/identity contracts in a local 0.4 context.

Only synthetic accounts, keys and transport; current host paths use protocol 3.
"""
import base64
import copy
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from backend.adapters.bybit_accounts import policy, example, synthetic_responses
from backend.adapters.bybit_example import policy as old_policy, example as old_example
from backend.adapters.gateway import acquire, required_operations, guard
from backend.adapters.policy_schema import validate, Guard
from backend.adapters.package import AdapterError, canonical, digest, read_json, build_package
from backend.adapters.registry import permission_hash
from backend.adapters.schema import ConnectionBody, Manifest
from backend.adapters.runtime import run_parser
from backend.adapters.service import AdapterService
from backend.vault import Vault


@pytest.fixture(autouse=True)
def historical_protocol_context(monkeypatch):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')


def manifest():return Manifest.model_validate(read_json(example()['manifest.json'])).model_dump()


def replay(monkeypatch, values=None, mutate=None):
    values=values or synthetic_responses();calls=[]
    def fetch(url,**kwargs):
        target=urlsplit(url)
        assert target.scheme=='https' and target.netloc=='api.bybit.com'
        for name,op in policy()['operations'].items():
            if target.path==op['path'] and parse_qs(target.query)=={k:[str(v)] for k,v in op.get('constants',{}).items()}:
                calls.append(name)
                assert kwargs['method']=='GET' and kwargs['content'] is None
                assert ('X-BAPI-API-KEY' in kwargs['headers']) is not op.get('public',False)
                response=copy.deepcopy(values[name])
                if mutate:mutate(name,calls.count(name),response)
                return canonical(response)
        raise AssertionError('Unreviewed request')
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    return calls


def query(scopes=None):
    return acquire(policy(),manifest(),{'api_key':'synthetic','api_secret':'synthetic'}, {},scopes=scopes)


@pytest.mark.parametrize('scopes', [['fund'],['unified'],['earn_flexible'],['earn_onchain'],['fund','unified'],['earn_flexible','earn_onchain'],list(policy()['scopes'])])
def test_only_selected_scopes_are_requested_and_parsed(monkeypatch,scopes):
    calls=replay(monkeypatch)
    result=query(scopes)
    required=set().union(*(set(policy()['scopes'][s]['evidence']) for s in scopes))
    assert set(calls)==required|{'identity'}
    assert calls.count('identity')==1 and all(calls.count(n)==2 for n in required)
    assert set(result.scopes)==set(scopes)
    parsed=run_parser({'manifest':manifest(),'files':example()},result.payload())
    assert {b.scope for b in parsed.batches}==set(scopes)
    assert b'PRIVATE_SYNTHETIC' not in canonical(result.payload())
    if 'earn_flexible' in scopes:assert result.scopes['earn_flexible']['inventory']=={('crypto','USDT'):Decimal(250)}
    if 'earn_onchain' in scopes:assert result.scopes['earn_onchain']['inventory']=={('crypto','ETH'):Decimal('1.2')}


@pytest.mark.parametrize('scopes',[[],['unknown'],['fund','unknown']])
def test_invalid_selection_rejected_before_credentials_used(monkeypatch,scopes):
    calls=replay(monkeypatch)
    with pytest.raises(AdapterError,match='API_SCOPE'):query(scopes)
    assert calls==[]


@pytest.mark.parametrize('isolated',[False,True])
@pytest.mark.parametrize('key', ['borrowAmount','spotBorrow','accruedInterest','bonus','unrealisedPnl','totalOrderIM','totalPositionIM','totalPositionMM','spotHedgingQty'])
def test_unified_debt_and_derivative_signals_are_not_plain_holdings(monkeypatch,key,isolated):
    values=synthetic_responses(isolated=isolated);values['unified']['result']['list'][0]['coin'][0][key]='0.00001'
    replay(monkeypatch,values)
    with pytest.raises(AdapterError,match='API_DEBT|API_DERIVATIVES'):query(['unified'])


@pytest.mark.parametrize('isolated',[False,True])
@pytest.mark.parametrize('operation',['positions_linear_usdt','positions_linear_usdc','positions_inverse','positions_option'])
def test_positions_rejected_even_with_zero_pnl_and_zero_margin(monkeypatch,operation,isolated):
    values=synthetic_responses(isolated=isolated);values[operation]['result']['list']=[{'symbol':'SYNTHETIC','size':'1'}]
    replay(monkeypatch,values)
    with pytest.raises(AdapterError,match='API_DERIVATIVES'):query(['unified'])


@pytest.mark.parametrize('change,code',[
    (lambda v:v['account']['result'].update(marginMode='PORTFOLIO_MARGIN'),'API_ACCOUNT_MODE'),
    (lambda v:v['account']['result'].update(unifiedMarginStatus=4),'API_ACCOUNT_MODE'),
    (lambda v:v['account']['result'].update(spotHedgingStatus='ON'),'API_ACCOUNT_MODE'),
    (lambda v:v['unified']['result']['list'].append(v['unified']['result']['list'][0]),'API_COVERAGE'),
    (lambda v:v['unified']['result']['list'][0]['coin'][0].pop('spotBorrow'),'API_DEBT'),
    (lambda v:v['unified']['result']['list'][0]['coin'][0].update(equity='1'),'API_DERIVATIVES'),
    (lambda v:v['linear_catalog']['result']['list'][0].update(settleCoin='NEW_COIN'),'API_COVERAGE'),
    (lambda v:v['positions_option']['result'].update(nextPageCursor='unfinished'),'API_PAGES'),
])
def test_unified_completeness_and_account_mode(monkeypatch,change,code):
    values=synthetic_responses();change(values);replay(monkeypatch,values)
    with pytest.raises(AdapterError,match=code):query(['unified'])


@pytest.mark.parametrize('all_blank',[False,True])
def test_isolated_spot_uses_coin_evidence_without_inapplicable_account_totals(monkeypatch,all_blank):
    values=synthetic_responses(isolated=True)
    if all_blank:
        values['unified']['result']['list'][0].update(**{f:'' for f in [
            'totalEquity','totalWalletBalance','totalPerpUPL','totalInitialMargin','totalMaintenanceMargin']})
    calls=replay(monkeypatch,values)
    result=query()
    assert len(result.scopes)==4
    assert result.scopes['unified']['inventory']=={('crypto','BTC'):Decimal('0.2')}
    assert not result.scopes['unified']['empty_confirmed']
    assert all(calls.count(name)==2 for name in policy()['scopes']['unified']['evidence'])
    parsed=run_parser({'manifest':manifest(),'files':example()},result.payload())
    assert len(parsed.batches)==4


@pytest.mark.parametrize('key',['totalEquity','totalWalletBalance','totalPerpUPL','totalInitialMargin','totalMaintenanceMargin'])
def test_cross_margin_still_requires_account_totals(monkeypatch,key):
    values=synthetic_responses();values['unified']['result']['list'][0][key]=''
    replay(monkeypatch,values)
    with pytest.raises(AdapterError,match='API_DERIVATIVES'):query(['unified'])


@pytest.mark.parametrize('key',['borrowAmount','spotBorrow','accruedInterest','bonus','unrealisedPnl','totalOrderIM','totalPositionIM','totalPositionMM','spotHedgingQty','equity','walletBalance'])
@pytest.mark.parametrize('missing',[False,True])
def test_isolated_missing_or_empty_coin_evidence_cannot_be_treated_as_zero(monkeypatch,key,missing):
    values=synthetic_responses(isolated=True);row=values['unified']['result']['list'][0]['coin'][0]
    if missing:row.pop(key)
    else:row[key]=''
    replay(monkeypatch,values)
    with pytest.raises(AdapterError,match='API_DEBT|API_DERIVATIVES'):query(['unified'])


@pytest.mark.parametrize('key,value,message',[
    ('unifiedMarginStatus',4,'账户版本'),('marginMode','PORTFOLIO_MARGIN','组合保证金'),
    ('spotHedgingStatus','ON','已开启现货对冲'),('marginMode','PRIVATE_SECRET','尚未识别'),
    ('marginMode',None,'模式缺失'),('spotHedgingStatus',None,'无法核实')])
def test_account_mode_error_identifies_condition_without_echoing_unknown_values(monkeypatch,key,value,message):
    values=synthetic_responses();values['account']['result'][key]=value;calls=replay(monkeypatch,values)
    with pytest.raises(AdapterError,match=message) as error:query(['unified'])
    assert 'PRIVATE_SECRET' not in str(error.value) and calls==['identity','account']


def test_mode_change_between_reads_rejects_inconsistent_account_evidence(monkeypatch):
    def change(name,count,response):
        if name=='account' and count==2:response['result']['marginMode']='ISOLATED_MARGIN'
    replay(monkeypatch,mutate=change)
    with pytest.raises(AdapterError,match='API_CHANGED'):query(['unified'])


def test_guard_condition_dependencies_are_executed_even_without_explicit_scope_evidence(monkeypatch):
    raw=policy();raw['scopes']['unified']['evidence'].remove('account')
    validated=validate(raw)
    assert 'account' in required_operations(validated,['unified'])
    calls=replay(monkeypatch,synthetic_responses(isolated=True))
    result=acquire(raw,manifest(),{'api_key':'synthetic','api_secret':'synthetic'}, {},scopes=['unified'])
    assert 'unified' in result.scopes and calls.count('account')==2


@pytest.mark.parametrize('change',[
    lambda p:p.update(min_app='0.3.2'),
    lambda p:p['operations']['unified']['guards'][2]['when'].update(operation='identity'),
    lambda p:p['operations']['unified']['guards'][2]['when'].update(operation='unknown'),
    lambda p:p['operations']['unified']['guards'][2]['when'].update(operation='unified'),
    lambda p:p['operations']['unified']['guards'][2]['when'].update(path='rawKey'),
    lambda p:p['operations']['account']['guards'][0].update(when={'operation':'unified','path':'mode','values':['x']}),
    lambda p:p['operations']['identity'].update(guards=[p['operations']['unified']['guards'][2]]),
    lambda p:p['scopes']['earn_onchain']['catalog']['guards'][0].update(when={'operation':'account','path':'mode','values':['REGULAR_MARGIN']}),
])
def test_conditional_guard_schema_rejects_untrusted_dependencies_before_network(monkeypatch,change):
    raw=policy();change(raw);calls=replay(monkeypatch)
    with pytest.raises(AdapterError,match='POLICY_SCHEMA'):
        acquire(raw,manifest(),{'api_key':'synthetic','api_secret':'synthetic'}, {})
    assert calls==[]


def test_conditional_guard_missing_metadata_is_not_false_and_enum_types_are_exact():
    rule=Guard(path='margin',kind='zero',error='API_DERIVATIVES',when={'operation':'account','path':'mode','values':[True]})
    with pytest.raises(AdapterError,match='API_FIELD'):guard({},rule,responses={})
    with pytest.raises(AdapterError,match='API_DERIVATIVES'):
        guard({'margin':'1'},rule,responses={'account':{'metadata':{'mode':True}}})
    guard({'margin':'1'},rule,responses={'account':{'metadata':{'mode':1}}})


@pytest.mark.parametrize('change,code',[
    (lambda v:v['earn_onchain']['result']['list'][0].update(status='Processing'),'API_STAKING'),
    (lambda v:v['earn_onchain']['result']['list'][0].update(estimateRedeemTime='1790000000000'),'API_STAKING'),
    (lambda v:v['earn_onchain']['result']['list'][0].update(freezeDetails=[{'amount':'1','description':'Loan'}]),'API_STAKING'),
    (lambda v:v['onchain_products']['result']['list'][0].update(swapCoin='bbETH',rewardDistributionType='Other'),'API_STAKING'),
    (lambda v:v['onchain_products']['result'].update(list=[]),'API_STAKING'),
    (lambda v:v['onchain_products']['result']['list'][0].update(coin='SOL'),'API_STAKING'),
    (lambda v:v['earn_onchain']['result']['list'].append(v['earn_onchain']['result']['list'][0]),'API_ASSET'),
])
def test_staking_never_double_counts_lst_or_ambiguous_positions(monkeypatch,change,code):
    values=synthetic_responses();change(values);replay(monkeypatch,values)
    with pytest.raises(AdapterError,match=code):query(['earn_onchain'])


def test_distinct_stakes_aggregate_and_redeemed_flexible_rows_are_zero(monkeypatch):
    values=synthetic_responses()
    values['earn_onchain']['result']['list'].append({**values['earn_onchain']['result']['list'][0],'id':'pos-2','amount':'0.3'})
    values['earn_flexible']['result']['list'].append({'coin':'ETH','productId':'old','amount':'0','freezeDetails':[]})
    replay(monkeypatch,values)
    result=query(['earn_flexible','earn_onchain'])
    assert result.scopes['earn_onchain']['inventory']=={('crypto','ETH'):Decimal('1.5')}
    assert result.scopes['earn_flexible']['inventory']=={('crypto','USDT'):Decimal(250)}


def test_incomplete_scope_is_not_silently_omitted_and_error_redacts_remote_text(monkeypatch):
    values=synthetic_responses();values['earn_flexible']={'retCode':10005,'retMsg':'PRIVATE_SECRET','result':{}}
    replay(monkeypatch,values)
    with pytest.raises(AdapterError,match='Earn 读取权限') as error:query()
    assert 'PRIVATE' not in str(error.value)


def test_quantity_change_between_reads_rejects_all_scopes(monkeypatch):
    def change(name,count,response):
        if name=='fund' and count==2:response['result']['balance'][0]['walletBalance']='90'
    replay(monkeypatch,mutate=change)
    with pytest.raises(AdapterError,match='API_CHANGED'):query()


def signed(value,key):
    return canonical({'policy':value,'public_key':base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode(),
        'signature':base64.b64encode(key.sign(canonical(value))).decode()})


@pytest.fixture
def installed(tmp_path,monkeypatch):
    # This historical fixture is also imported by connection-removal tests.
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')
    maintainer=Ed25519PrivateKey.generate();developer=Ed25519PrivateKey.generate()
    monkeypatch.setattr('backend.adapters.registry.official_key',lambda:digest(maintainer.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)))
    monkeypatch.setattr('backend.adapters.archive_registry.official_key',lambda:digest(maintainer.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)))
    monkeypatch.setattr('backend.adapters.registry.BUNDLED',tmp_path/'empty')
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED',tmp_path/'empty')
    vault=Vault(tmp_path/'vault',test_key=b'N'*32);service=AdapterService(vault)
    def install(modern):
        if modern=='1.1.0':
            from backend.adapters.cli import load_files
            files=load_files(Path(__file__).resolve().parents[1]/'backend/adapters/examples/bybit-accounts-1.1.0')
            previous=read_json(files['service.folio-policy'])['policy']
            files['service.folio-policy']=signed(previous,maintainer)
        else:
            files=example(policy_document=signed(policy(),maintainer)) if modern else old_example(policy_document=signed(old_policy(),maintainer))
        p=service.registry.inspect(build_package(files,developer))
        service.registry.install(p['preview_id'],p['digest'],permission_hash(p['manifest']))
        return p
    old=install(False)
    account=service.create_account('dev.example.bybit','Synthetic only')['id']
    connection=service.configure(ConnectionBody(adapter_id='dev.example.bybit',account_id=account,kind='api',partition_map={'fund':'fund'}))
    vault.put('secret','adapter:'+connection['id'],{'api_key':'synthetic','api_secret':'synthetic'})
    replay(monkeypatch);service.commit(service.preview_api(connection['id'])['preview_id'])
    yield service,connection,old,install
    vault.db.close()


def configure(service,connection,mapping):
    current=service.vault.get('adapter_connection',connection['id'])
    fields={k:v for k,v in current.items() if k in ConnectionBody.model_fields}
    fields.update(partition_map=mapping,expected_revision=current['revision'],schedule={'mode':'off'})
    return service.configure(ConnectionBody(**fields),current['id'])


def test_upgrade_select_preview_sync_rollback_preserve_identity_and_history(installed,monkeypatch):
    service,conn,old,install=installed
    previous=service.vault.all('current');fingerprint=service.vault.get('account',conn['account_id'])['fingerprint']
    install(True)
    assert set(service.vault.get('account',conn['account_id'])['partitions']) >= set(policy()['scopes'])
    updated=service.vault.get('adapter_connection',conn['id'])
    assert updated['partition_map']=={'fund':'fund'} and not updated['verified'] and updated['schedule']['mode']=='off'
    assert service.vault.get('secret','adapter:'+conn['id'])['api_key']=='synthetic'
    calls=replay(monkeypatch);preview=service.preview_api(conn['id'])
    assert len(preview['batches'])==1 and set(calls)=={'identity','fund'} and service.vault.all('current')==previous
    mapping={s:s for s in policy()['scopes']};configure(service,conn,mapping)
    with pytest.raises(AdapterError,match='版本、连接或账户'):service.commit(preview['preview_id'])
    preview=service.preview_api(conn['id']);assert len(preview['batches'])==4
    assert any(b['snapshot']['warnings'] for b in preview['batches'])
    service.commit(preview['preview_id']);assert len(service.vault.all('current'))==4
    assert service.vault.get('account',conn['account_id'])['fingerprint']==fingerprint
    service.run(conn['id']);assert service.vault.get('adapter_job',conn['id'])['status']=='success'
    # Insufficient Earn permissions never replace a successful multi-scope snapshot.
    current=service.vault.all('current');values=synthetic_responses();values['earn_onchain']['retCode']=10005
    replay(monkeypatch,values);service.run(conn['id'])
    assert service.vault.get('adapter_job',conn['id'])['status']=='error' and service.vault.all('current')==current
    record=service.vault.get('adapter',conn['adapter_id'])
    rollback=service.registry.change(conn['adapter_id'],'rollback',record['revision'],old['digest'])
    service.registry.install(rollback['preview_id'],rollback['digest'],permission_hash(rollback['manifest']))
    calls=replay(monkeypatch)
    with pytest.raises(AdapterError,match='API_SCOPE'):service.preview_api(conn['id'])
    assert calls==[] and service.vault.all('current')==current
    configure(service,conn,{'fund':'fund'});service.commit(service.preview_api(conn['id'])['preview_id'])
    assert len(service.vault.all('current'))==4  # rollback/deselection never deletes Earn history


def test_one_source_scope_cannot_be_duplicated_or_overwrite_another_partition(installed):
    service,conn,_,install=installed;install(True)
    for mapping in [{'fund':'unified'},{'unified':'fund'}]:
        with pytest.raises(AdapterError,match='V2_SCOPE_BINDING'):configure(service,conn,mapping)
    with pytest.raises(AdapterError,match='V2_SCOPE_BINDING'):
        service.configure(ConnectionBody(adapter_id=conn['adapter_id'],account_id=conn['account_id'],kind='api',partition_map={'fund':'holdings'}))


def test_four_scope_commit_remains_atomic_on_storage_failure(installed,monkeypatch):
    service,conn,_,install=installed;install(True);configure(service,conn,{s:s for s in policy()['scopes']})
    preview=service.preview_api(conn['id']);current=service.vault.all('current');history=service.vault.all('snapshot')
    original=service.save_parsed
    def fail(parsed,**kwargs):
        if 'snapshot' in parsed and parsed['snapshot'].partition_id=='unified':raise AdapterError('injected')
        return original(parsed,**kwargs)
    monkeypatch.setattr(service,'save_parsed',fail)
    with pytest.raises(AdapterError,match='injected'):service.commit(preview['preview_id'])
    assert service.vault.all('current')==current and service.vault.all('snapshot')==history


def test_patch_upgrade_preserves_four_scopes_credentials_and_old_policy_for_rollback(installed,monkeypatch):
    service,conn,_,install=installed
    previous=install('1.1.0')
    mapping={s:s for s in policy()['scopes']};configure(service,conn,mapping)
    service.commit(service.preview_api(conn['id'])['preview_id'])
    current=service.vault.all('current');secret=service.vault.get('secret','adapter:'+conn['id'])
    replay(monkeypatch,synthetic_responses(isolated=True))
    with pytest.raises(AdapterError,match='逐仓'):service.preview_api(conn['id'])
    newer=install(True)
    assert newer['manifest']['version']=='1.1.1'
    assert previous['manifest']['api_policy_hash']!=newer['manifest']['api_policy_hash']
    saved=service.vault.get('adapter_connection',conn['id'])
    assert saved['partition_map']==mapping and not saved['verified'] and saved['schedule']['mode']=='off'
    assert service.vault.get('secret','adapter:'+conn['id'])==secret and service.vault.all('current')==current
    preview=service.preview_api(conn['id']);assert len(preview['batches'])==4
    service.commit(preview['preview_id']);service.run(conn['id'])
    assert service.vault.get('adapter_job',conn['id'])['status']=='success'
    current=service.vault.all('current')
    record=service.vault.get('adapter',conn['adapter_id'])
    rollback=service.registry.change(conn['adapter_id'],'rollback',record['revision'],previous['digest'])
    service.registry.install(rollback['preview_id'],rollback['digest'],permission_hash(rollback['manifest']))
    with pytest.raises(AdapterError,match='逐仓'):service.preview_api(conn['id'])
    assert service.vault.all('current')==current
