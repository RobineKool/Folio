"""Source totals and every numbered receipt are checked independently of guests.

Synthetic accounts, endpoints, keys and quantities only. No live API or browser.
"""
import copy
import math
from dataclasses import replace
from datetime import datetime
from urllib.parse import parse_qs,urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from backend.adapters.package import build_package,canonical,digest,read_json
from backend.connector_v3 import runtime
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import validate_method_proofs,verify
from backend.connector_v3.host import HostBroker
from backend.connector_v3.http import acquire
from backend.connector_v3.http_evidence import ApiOperation
from backend.connector_v3.package import inspect_package,permission_digest
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.tooling import test_package as replay_package
from backend.vault import Vault
from tests.test_connector_v3 import scripted
from tests.test_connector_v3_browser_service import sequence_wasm
from tests.test_connector_v3_http_evidence import output

CAPABILITY='http.numbered_pages.v1'
AT='2026-01-01T00:00:00+00:00'


def sample(total=5,size=2,first=1,echo=True,strings=False):
    original,value=output('fund');raw=original.model_dump(mode='json')
    raw.update(id='dev.independent.numbered',version='1.0.0',name='合成页码账户',description='页码证明测试；没有真实平台连接。')
    raw['tests']=['tests/pages.json']
    raw['required_host_capabilities']=['workflow.v1','http.v1','http.request','auth.header.v1','http.quantity_sources.v1',CAPABILITY]
    raw['credentials']={'api_key':{'label':'合成只读密钥'}}
    raw['scopes']={'fund':raw['scopes']['fund']};raw['scopes']['fund']['label']='合成资产'
    method=raw['methods']['api'];method['scopes']=method['default_scopes']=['fund']
    method['operations']=['identity','fund']
    proof=method['proof'];proof['operations']={'fund':proof['operations']['fund']}
    proof['scopes']={'fund':proof['scopes']['fund']};proof['scopes']['fund']['unknown_market']='unmapped_synthetic'
    proof['scopes']['fund'].pop('instruments',None)
    rule=proof['operations']['fund'];rule['max_pages']=4
    rule['numbered_pages']={'argument':'page','total_field':'total','size_parameter':'size','first':first,
        **({'page_field':'page'} if echo else {})}
    raw['operations']={n:raw['operations'][n] for n in ('identity','fund')}
    for name,operation in raw['operations'].items():
        spec=operation['spec'];spec.update(origin='https://broker.example',path='/v1/'+name,
            auth={'kind':'header','key':'api_key','key_header':'X-Key'},headers={},constants={})
        spec['fields']={n:{'path':n} for n in spec['fields']}
        operation['purpose']='读取合成账户；字段和金额均为测试输入。'
    operation=raw['operations']['fund'];spec=operation['spec']
    operation['parameters']={'page':{'label':'页码','type':'integer','required':True,'minimum':first,'maximum':first+3}}
    spec.update(constants={'size':size},parameters={'current':'page'})
    spec['fields']['total']={'path':'total'}
    if echo:spec['fields']['page']={'path':'page'}
    spec['rows']['items'].update(path='items',fields={'coin':{'path':'coin'},'quantity':{'path':'quantity'}})
    manifest=Manifest.model_validate(raw)
    rows=[{'coin':f'T{i:02}','quantity':str(i+1)} for i in range(total)]
    identity=copy.deepcopy(value.receipts['r1']);identity['at']=AT
    receipts=[copy.deepcopy(identity)];round_refs=[]
    for _ in range(2):
        refs=[]
        for page in range(max(1,math.ceil(total/size))):
            data={'f1':0,'f2':'123456','account_type':'FUND','total':str(total) if strings else total,
                'items':copy.deepcopy(rows[page*size:(page+1)*size])}
            if echo:data['page']=str(first+page) if strings else first+page
            receipts.append({'operation':'fund','arguments':{'page':first+page},'data':{
                'response':data,'response_hash':digest(canonical(data))},'complete':False,'empty':False,'at':AT})
            refs.append('r'+str(len(receipts)))
        round_refs.append(refs)
    receipts.append(copy.deepcopy(identity))
    result=copy.deepcopy(value.result);result['identity']['evidence']=['r1','r'+str(len(receipts))]
    batch=result['batches'][0];template=copy.deepcopy(batch['holdings'][0]);batch.update(as_of=AT,evidence=round_refs[1],holdings=[])
    for row in rows:batch['holdings'].append({**template,'symbol':row['coin'],'name':row['coin'],
        'market':'unmapped_synthetic','quantity':row['quantity']})
    batch['holdings'].sort(key=lambda h:h['symbol'])
    batch['empty_evidence']=round_refs[1][-1] if not rows else None
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)},acquired_at=AT)


@pytest.mark.parametrize('total',[0,1,2,4,5])
@pytest.mark.parametrize('first',[0,1])
@pytest.mark.parametrize('echo',[False,True])
@pytest.mark.parametrize('strings',[False,True])
def test_exact_full_partial_and_empty_pages_reconstruct_on_both_rounds(total,first,echo,strings):
    manifest,value=sample(total=total,first=first,echo=echo,strings=strings)
    validate_method_proofs(manifest)
    result=verify(manifest,value)
    assert [h.quantity for h in result.batches[0].holdings]==[str(i+1) for i in range(total)]
    assert bool(result.batches[0].empty_evidence)==(total==0)


@pytest.mark.parametrize('change',[
    'skip_first','skip_middle','wrong_argument_type','missing_middle','stop_early','extra_page',
    'total_changes','total_type_changes','total_negative','total_bool','total_float','total_signed',
    'total_leading_zero','total_space','total_unicode','total_fraction','total_over_limit','total_over_pages',
    'missing_total','missing_echo','wrong_echo','echo_bool','short_first','overfull_last','empty_middle',
    'duplicate_row','duplicate_key_changed_quantity','null_key','empty_key','boolean_key','guard_type_changes',
    'cross_account','round_changed','forged_quantity',
    'guest_omits_last','guest_claims_empty',
])
def test_incomplete_numbered_acquisitions_or_forged_candidates_fail(change):
    manifest,value=sample();pages=[r for r in value.receipts.values() if r['operation']=='fund']
    first=pages[0]['data']['response'];last=pages[2]['data']['response']
    if change=='skip_first':pages[0]['arguments']['page']=2
    elif change=='skip_middle':pages[1]['arguments']['page']=3
    elif change=='wrong_argument_type':pages[0]['arguments']['page']=True
    elif change=='missing_middle':value.receipts.pop('r3')
    elif change=='stop_early':value.receipts.pop('r4')
    elif change=='extra_page':value.receipts['r100']=copy.deepcopy(pages[0])
    elif change=='total_changes':pages[1]['data']['response']['total']=4
    elif change=='total_type_changes':pages[1]['data']['response']['total']='5'
    elif change.startswith('total_'):
        first['total']={'negative':-1,'bool':True,'float':5.0,'signed':'+5','leading_zero':'05',
            'space':' 5','unicode':'５','fraction':'5.0','over_limit':10001,'over_pages':9}[change[6:]]
    elif change=='missing_total':first.pop('total')
    elif change=='missing_echo':first.pop('page')
    elif change=='wrong_echo':first['page']=2
    elif change=='echo_bool':first['page']=True
    elif change=='short_first':first['items'].pop()
    elif change=='overfull_last':last['items'].append({'coin':'EXTRA','quantity':'1'})
    elif change=='empty_middle':pages[1]['data']['response']['items']=[]
    elif change.endswith('_key'):first['items'][0]['coin']={'null_key':None,'empty_key':'','boolean_key':True}[change]
    elif change=='guard_type_changes':first['f1']=False
    elif change in ('duplicate_row','duplicate_key_changed_quantity'):
        pages[1]['data']['response']['items'][0]=copy.deepcopy(first['items'][0])
        if change.endswith('quantity'):pages[1]['data']['response']['items'][0]['quantity']='777'
    elif change=='cross_account':pages[1]['data']['response']['f2']='OTHER'
    elif change=='round_changed':pages[3]['data']['response']['items'][0]['quantity']='7'
    elif change=='forged_quantity':value.result['batches'][0]['holdings'][0]['quantity']='777'
    elif change=='guest_omits_last':value.result['batches'][0]['holdings'].pop()
    elif change=='guest_claims_empty':
        value.result['batches'][0].update(holdings=[],empty_evidence='r7')
    # Repeat exactly the same bad page content on both rounds. These cases must
    # fail their own page/identity/row proof, not just the final repeat comparison.
    if change not in ('round_changed','forged_quantity','guest_omits_last','guest_claims_empty'):
        for opening,closing in zip(pages[:3],pages[3:]):closing['data']=copy.deepcopy(opening['data'])
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('change',[
    'missing_capability','cursor_and_number','no_rows','no_unique','size_missing','size_zero','size_large',
    'size_string','size_bool','wire_missing','extra_wire','extra_argument','string_argument','optional_argument',
    'wrong_minimum','wrong_maximum','total_missing','total_optional','total_keys','total_length','echo_conflict',
    'subject_counter','key_missing','key_optional','key_keys','echo_assertion','echo_condition','total_variable',
    'echo_variable',
])
def test_unverifiable_numbered_declarations_reject_before_execution(change):
    manifest,_=sample();raw=manifest.model_dump(mode='json');rule=raw['methods']['api']['proof']['operations']['fund']
    operation=raw['operations']['fund'];spec=operation['spec'];numbered=rule['numbered_pages']
    if change=='missing_capability':raw['required_host_capabilities'].remove(CAPABILITY)
    elif change=='cursor_and_number':rule.update(cursor_field='total',cursor_argument='page')
    elif change=='no_rows':rule['rows']=None
    elif change=='no_unique':rule['unique']=[]
    elif change=='size_missing':spec['constants']={}
    elif change.startswith('size_'):spec['constants']['size']={'zero':0,'large':1001,'string':'2','bool':True}[change[5:]]
    elif change=='wire_missing':spec['parameters']={}
    elif change=='extra_wire':spec['parameters']['other']='other'
    elif change=='extra_argument':operation['parameters']['other']={'label':'不明参数'}
    elif change=='string_argument':operation['parameters']['page']['type']='string'
    elif change=='optional_argument':operation['parameters']['page']['required']=False
    elif change=='wrong_minimum':operation['parameters']['page']['minimum']=2
    elif change=='wrong_maximum':operation['parameters']['page']['maximum']=2
    elif change=='total_missing':spec['fields'].pop('total')
    elif change=='total_optional':spec['fields']['total']['optional']=True
    elif change=='total_keys':spec['fields']['total']['kind']='keys'
    elif change=='total_length':spec['fields']['total']['kind']='length'
    elif change=='echo_conflict':numbered['page_field']='total'
    elif change=='subject_counter':rule['subject']='total'
    elif change=='key_missing':rule['unique']=['missing']
    elif change=='key_optional':spec['rows']['items']['fields']['coin']['optional']=True
    elif change=='key_keys':spec['rows']['items']['fields']['coin']['kind']='keys'
    elif change=='echo_assertion':rule['checks'].append({'field':'page','kind':'zero'})
    elif change=='echo_condition':rule['checks'].append({'field':'f1','kind':'zero',
        'when_operation':'fund','when_field':'page','when_values':[1]})
    else:
        field='total' if change=='total_variable' else 'page'
        raw['required_host_capabilities'].append('http.variable_fields.v1')
        rule['variable_fields']=[field,'other'];spec['fields']['other']={'path':'other'}
        rule['checks'].append({'field':field,'kind':'equal_decimal','other':'other'})
    with pytest.raises((ConnectorError,ValidationError)):validate_method_proofs(Manifest.model_validate(raw))


@pytest.mark.parametrize('first',[-1,2,True,1.0,'1'])
def test_page_origins_are_explicit_zero_or_one_based_integers(first):
    manifest,_=sample();rule=copy.deepcopy(manifest.methods['api'].proof['operations']['fund'])
    rule['numbered_pages']['first']=first
    with pytest.raises(ValidationError):ApiOperation.model_validate(rule)


def test_required_page_capability_and_rules_are_bound_to_the_package():
    manifest,_=sample();assert CAPABILITY in HostBroker.capabilities
    raw=build_package({'manifest.json':canonical(manifest.model_dump(mode='json')),
        'connector.wasm':scripted({'error':{'code':'INCOMPLETE'}}),**{p:b'{}' for p in manifest.tests}},Ed25519PrivateKey.generate())
    assert inspect_package(raw,host_capabilities={'workflow.v1',*HostBroker.capabilities})
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):
        inspect_package(raw,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    old=permission_digest(manifest)
    manifest.methods['api'].proof['operations']['fund']['numbered_pages']['first']=0
    assert permission_digest(manifest)!=old


def test_page_rows_stay_bounded_and_empty_does_not_authorize_an_extra_page():
    manifest,value=sample(total=0)
    receipts=list(value.receipts.items());extra=copy.deepcopy(receipts[1][1]);extra['arguments']['page']=2
    receipts.insert(2,('r100',extra));value=replace(value,receipts=dict(receipts))
    with pytest.raises(ConnectorError):verify(manifest,value)
    manifest,value=sample(total=5);manifest.methods['api'].proof['operations']['fund']['max_pages']=2
    with pytest.raises(ConnectorError,match='INCOMPLETE'):verify(manifest,value)


def test_large_numbered_inventory_reconciles_every_product_and_exact_total():
    manifest,value=sample(total=1000,size=1000)
    assert len(verify(manifest,value).batches[0].holdings)==1000
    # Up to 10,000 source rows may aggregate into a bounded holdings batch.
    rule=manifest.methods['api'].proof['operations']['fund'];rule.update(max_pages=10,unique=['product'])
    operation=manifest.operations['fund'];operation.parameters['page'].maximum=10
    operation.spec['rows']['items']['fields']['product']={'path':'product'}
    manifest.required_host_capabilities.append('http.instruments.v1')
    manifest.methods['api'].proof['scopes']['fund'].update(aggregate=True,
        instruments={'TEST':dict(category='crypto',market='crypto')})
    original=copy.deepcopy(value.receipts['r2']);identity=copy.deepcopy(value.receipts['r1'])
    receipts=[identity]
    for _ in range(2):
        for page in range(10):
            receipt=copy.deepcopy(original);receipt['arguments']['page']=page+1
            receipt['data']['response'].update(total=10000,page=page+1,items=[
                {'product':str(i),'coin':'TEST','quantity':'1'} for i in range(page*1000,(page+1)*1000)])
            receipt['data']['response_hash']=digest(canonical(receipt['data']['response']))
            receipts.append(receipt)
    receipts.append(copy.deepcopy(identity))
    result=copy.deepcopy(value.result);result['identity']['evidence']=['r1','r22']
    batch=result['batches'][0];batch['evidence']=['r'+str(i) for i in range(12,22)]
    batch['holdings']=[{**batch['holdings'][0],'market':'crypto','symbol':'TEST','name':'TEST','quantity':'10000'}]
    value=replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)})
    assert verify(manifest,value).batches[0].holdings[0].quantity=='10000'
    value.receipts['r21']['data']['response']['items'].append({'product':'10000','coin':'TEST','quantity':'1'})
    with pytest.raises(ConnectorError,match='LIMIT'):verify(manifest,value)


def test_sdk_exports_numbered_proof_schema(tmp_path):
    from backend.connector_v3.cli import main
    main(['schemas',str(tmp_path)])
    schema=read_json((tmp_path/'http-portfolio.schema.json').read_bytes())
    assert 'NumberedPages' in schema['$defs']
    assert schema['$defs']['NumberedPages']['additionalProperties'] is False


@pytest.mark.parametrize('bad',['short_page','unknown_last_row','missing_last_request','total_changes'])
def test_signed_third_party_wasm_cannot_commit_incomplete_numbered_source(tmp_path,monkeypatch,bad):
    manifest,value=sample()
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    # Reuse the pure test state-machine compiler. The guest always returns the
    # frozen normal candidate, deliberately ignoring later malformed responses.
    receipts=list(value.receipts.values())
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}}
        for i,r in enumerate(receipts)]
    steps.append({'result':value.result})
    fixture={'context':{'connection_id':'synthetic','account_id':'synthetic','method':'api','scopes':['fund']},
        'transcript':[{'request':{'capability':'http.request','spec':manifest.operations[r['operation']].spec,
            'arguments':r.get('arguments',{})},'response':{'data':r['data'],'complete':False,'empty':False}} for r in receipts],
        'expected':value.result}
    files={'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        'tests/pages.json':canonical(fixture)}
    archive=build_package(files,Ed25519PrivateKey.generate())
    if bad=='short_page':assert replay_package(inspect_package(archive))['tests/pages.json']['operations']==8
    state={'bad':False};calls=[]
    def fetch(url,**kwargs):
        parsed=urlsplit(url);query=parse_qs(parsed.query);calls.append((parsed.path,query))
        assert parsed.hostname=='broker.example' and kwargs['headers']=={'X-Key':'SYNTHETIC-KEY'}
        if parsed.path=='/v1/identity':return canonical(receipts[0]['data']['response'])
        page=int(query['current'][0]);assert query['size']==['2']
        data=copy.deepcopy(receipts[page]['data']['response'])
        if state['bad']:
            if bad=='short_page' and page==1:data['items'].pop()
            elif bad=='unknown_last_row' and page==3:data['items'][0]['quantity']='777'
            elif bad=='missing_last_request' and page==3:raise ConnectorError('HTTP')
            elif bad=='total_changes' and page==2:data['total']=4
        return canonical(data)
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    # Synthetic transport executes the production projection/authentication code;
    # Wasm still executes in the real isolated subprocess with original budgets.
    def isolated(kind,payload,**limits):
        assert kind=='http'
        return acquire(**payload)
    monkeypatch.setattr('backend.connector_v3.isolate.execute',isolated)
    vault=Vault(tmp_path,test_key=b'N'*32);service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive)
        service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'合成页码验收')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY'}})
        preview=service.preview(connection);assert vault.all('snapshot')==[]
        service.commit(preview['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        assert len(before)==1 and len(before[0]['holdings'])==5 and not vault.all('api_policy')
        assert len(calls)==8
        state['bad']=True
        with pytest.raises(ConnectorError):service.preview(connection)
        assert vault.all('snapshot')==before
        assert b'SYNTHETIC-KEY' not in canonical([service.catalog(),service.connections(),before])
    finally:service.close();vault.db.close()
