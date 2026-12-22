"""Complete account activity scans with host-derived symbols and exact cursors."""
import copy
from dataclasses import replace

import pytest

from backend.adapters.package import canonical,digest
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http_activity import intervals
from backend.connector_v3.http_activity_pages import MAX_CURSOR,CAPABILITY,cursor
from backend.connector_v3.http_evidence import HttpPortfolioProof
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_http_activity import sample as activity,END,AT


def sample(count=3,*,kind='id',derived=True,windowed=False,catalog=None,empty=False,identifiers=None):
    previous,value=activity(windowed=windowed);raw=previous.model_dump(mode='json')
    raw.update(id='dev.independent.activity_scan',name='合成完整流水扫描')
    raw['required_host_capabilities'] += [CAPABILITY,'http.structure.v1']
    method=raw['methods']['api'];proof=method['proof'];scope=proof['scopes']['fund']
    raw['required_host_capabilities'].append('http.instruments.v1')
    scope['instruments']={'T00':dict(market='crypto',category='crypto',symbol='TEST')}
    rule=proof['operations']['ledger'];rule.pop('numbered_pages')
    rule['scan_pages']={'argument':'cursor','size_parameter':'limit','kind':kind,**({'id_field':'id'} if kind=='id' else {})}
    operation=raw['operations']['ledger'];operation['parameters'].pop('page')
    operation['parameters']['cursor']={'label':'游标','type':'integer','required':True,'minimum':0,'maximum':MAX_CURSOR}
    operation['spec']['parameters'].pop('current');operation['spec']['parameters']['fromId' if kind=='id' else 'offset']='cursor'
    operation['spec']['fields']={};operation['spec']['constants']={'limit':2};operation['spec']['rows']['items']['path']='$'
    source=proof['activity']['sources'][0]
    if derived:
        rule['unique']=source['id']=['symbol','id']
        rule['for_each']={'argument':'pair','scopes':['fund'],'market':'crypto','suffix':'USDT','exclude':['USDT'],
            'catalog_operation':'catalog','catalog_field':'symbol','row_field':'symbol'}
        operation['parameters']['pair']={'label':'交易对','required':True,'max_length':110}
        operation['spec']['parameters']['symbol']='pair'
        method['operations'].append('catalog');scope['evidence'].append('catalog')
        raw['operations']['catalog']={'capability':'http.request','purpose':'读取公开交易对目录','parameters':{},'spec':{
            'origin':'https://broker.example','path':'/v1/catalog','auth':{'kind':'none'},'fields':{},
            'rows':{'items':{'path':'$','fields':{'symbol':{'path':'symbol'}}}}}}
        proof['operations']['catalog']={'rows':'items','unique':['symbol']}
    manifest=Manifest.model_validate(raw);parsed=HttpPortfolioProof.model_validate(proof)
    identifiers=identifiers if identifiers is not None else list(range(count))
    rows=[dict(symbol='TESTUSDT',id=ident,time=END-1,qty='0.1',amount='1',side=True,fee='0',fee_asset='TEST') for ident in identifiers]
    catalog=['TESTUSDT'] if catalog is None else catalog
    original=list(value.receipts.values());fund=copy.deepcopy(next(r for r in original if r['operation']=='fund'))
    if empty:fund['data']['response'].update(total=0,items=[])
    receipts=[copy.deepcopy(original[0])];final_refs=None
    def add(name,args,data):
        ref='r'+str(len(receipts)+1)
        receipts.append({'operation':name,'arguments':args,'data':{'response':copy.deepcopy(data),'response_hash':digest(canonical(data))},
            'complete':False,'empty':False,'at':AT})
        return ref
    for _ in range(2):
        refs={name:[] for name in proof['operations']}
        if derived:refs['catalog'].append(add('catalog',{}, {'items':[{'symbol':symbol} for symbol in catalog]}))
        refs['fund'].append(add('fund',fund['arguments'],fund['data']['response']))
        queries=['TESTUSDT'] if not derived or not empty and 'TESTUSDT' in catalog else []
        for pair in queries:
            for interval in intervals(parsed.activity,parsed.operations['ledger'].activity_windows,END):
                selected=[row for row in rows if interval is None or interval[0]<=row['time']<=interval[1]]
                index=0;next_id=0
                while True:
                    batch=selected[index:index+2];args={'cursor':next_id,**({'pair':pair} if derived else {})}
                    if interval:args.update(start=interval[0],end=interval[1])
                    refs['ledger'].append(add('ledger',args,{'items':batch}))
                    if len(batch)<2:break
                    index+=2;next_id=max(int(row['id']) for row in batch)+1 if kind=='id' else next_id+2
        final_refs=[ref for name in scope['evidence'] for ref in refs[name]]
    receipts.append(copy.deepcopy(original[-1]));result=copy.deepcopy(value.result)
    result['identity']['evidence']=['r1','r'+str(len(receipts))]
    batch=result['batches'][0];batch['evidence']=final_refs
    batch['holdings']=[{**holding,'symbol':'TEST','name':'TEST','market':'crypto'} for holding in batch['holdings']] if not empty else []
    batch['empty_evidence']=final_refs[-1] if empty else None
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)})


def scans(value):return [r for r in value.receipts.values() if r['operation']=='ledger']


@pytest.mark.parametrize('kind',['id','offset'])
@pytest.mark.parametrize('derived',[False,True])
@pytest.mark.parametrize('windowed',[False,True])
@pytest.mark.parametrize('count',[0,1,2,3,4,7])
def test_full_partial_terminal_empty_and_windowed_scans(kind,derived,windowed,count):
    manifest,value=sample(count,kind=kind,derived=derived,windowed=windowed)
    validate_method_proofs(manifest)
    source=verify(manifest,value).batches[0]._pooled_activity
    assert len(source['events'])==count
    assert len({event['id'] for event in source['events']})==count
    assert source['sources'][0]['queries']=={'requests':[{'pair':'TESTUSDT'}] if derived else [{}],'unavailable':[]}
    assert all(event['fees']==[{'asset':'TEST','quantity':'0'}] for event in source['events'])


def test_unavailable_pair_is_a_gap_while_complete_empty_wallet_has_no_query():
    manifest,value=sample(catalog=[]);source=verify(manifest,value).batches[0]._pooled_activity['sources'][0]
    assert source['rows']==0 and source['observations']==[]
    assert source['queries']=={'requests':[],'unavailable':[{'asset':'TEST','query':'TESTUSDT'}]}
    manifest,value=sample(empty=True);source=verify(manifest,value).batches[0]._pooled_activity['sources'][0]
    assert source['queries']=={'requests':[],'unavailable':[]}


@pytest.mark.parametrize('bad',['missing_page','wrong_cursor','skip_start','foreign_pair','same_page','changed_fee','negative_fee',
    'early_terminal','too_many_rows','duplicate_id','cursor_bool','leading_zero','huge_cursor','window_gap','cross_account','extra_query'])
def test_incomplete_or_tampered_scans_cannot_borrow_the_normal_candidate(bad):
    manifest,value=sample(4,windowed=True);source=scans(value)
    first=next(r for r in source if r['data']['response']['items']);last=source[len(source)//2-2]
    if bad=='missing_page':value.receipts.pop(next(key for key,r in value.receipts.items() if r is first))
    elif bad=='wrong_cursor':source[1]['arguments']['cursor']+=1
    elif bad=='skip_start':first['arguments']['cursor']=1
    elif bad=='foreign_pair':first['data']['response']['items'][0]['symbol']='OTHERUSDT'
    elif bad=='same_page':source[1]['data']['response']=copy.deepcopy(first['data']['response'])
    elif bad=='changed_fee':first['data']['response']['items'][0]['fee']='0.01'
    elif bad=='negative_fee':
        for receipt in source:
            for row in receipt['data']['response']['items']:row['fee']='-1'
    elif bad=='early_terminal':first['data']['response']['items']=[]
    elif bad=='too_many_rows':first['data']['response']['items']*=2
    elif bad=='duplicate_id':first['data']['response']['items'][1]['id']=first['data']['response']['items'][0]['id']
    elif bad=='cursor_bool':first['data']['response']['items'][0]['id']=True
    elif bad=='leading_zero':first['data']['response']['items'][0]['id']='00'
    elif bad=='huge_cursor':first['data']['response']['items'][0]['id']=MAX_CURSOR+1
    elif bad=='window_gap':first['arguments']['start']+=1
    elif bad=='cross_account':list(value.receipts.values())[-1]['data']['response'][manifest.methods['api'].proof['identity_field']]='OTHER'
    else:value.receipts['r100']=copy.deepcopy(first)
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('bad',['capability','no_activity','no_source','mixed_paging','unknown_cursor_field','alias_cursor',
    'nonunique_cursor','optional_cursor','unbounded_cursor','default_cursor','variable_size','alias_argument','unknown_scope',
    'partial_scope','wrong_market_field','wrong_suffix','wrong_quote','missing_catalog_dependency','catalog_dynamic',
    'catalog_key','catalog_optional','query_not_string','query_default','query_unbounded','unbound_scan'])
def test_invalid_scan_or_derived_request_contract_is_rejected_before_execution(bad):
    manifest,_=sample();proof=manifest.methods['api'].proof;rule=proof['operations']['ledger'];op=manifest.operations['ledger']
    fields=op.spec['rows']['items']['fields'];query=rule['for_each']
    if bad=='capability':manifest.required_host_capabilities.remove(CAPABILITY)
    elif bad=='no_activity':proof.pop('activity')
    elif bad=='no_source':proof['activity']['sources'][0]['operation']='catalog'
    elif bad=='mixed_paging':rule['numbered_pages']={'argument':'cursor','size_parameter':'limit','total_field':'total'}
    elif bad=='unknown_cursor_field':rule['scan_pages']['id_field']='absent'
    elif bad=='alias_cursor':fields['id']['path']='qty'
    elif bad=='nonunique_cursor':rule['unique'].append('time');proof['activity']['sources'][0]['id'].append('time')
    elif bad=='optional_cursor':fields['id']['optional']=True
    elif bad=='unbounded_cursor':op.parameters['cursor'].maximum=MAX_CURSOR-1
    elif bad=='default_cursor':op.parameters['cursor'].default=1
    elif bad=='variable_size':op.spec['constants'].pop('limit')
    elif bad=='alias_argument':query['argument']='cursor'
    elif bad=='unknown_scope':query['scopes']=['absent']
    elif bad=='partial_scope':query['scopes']=[]
    elif bad=='wrong_market_field':query['row_field']='id'
    elif bad=='wrong_suffix':query['suffix']='BTC'
    elif bad=='wrong_quote':proof['activity']['quote_asset']='EUR'
    elif bad=='missing_catalog_dependency':proof['scopes']['fund']['evidence'].remove('catalog')
    elif bad=='catalog_dynamic':proof['operations']['catalog']['for_each']=copy.deepcopy(query)
    elif bad=='catalog_key':proof['operations']['catalog']['unique']=[]
    elif bad=='catalog_optional':manifest.operations['catalog'].spec['rows']['items']['fields']['symbol']['optional']=True
    elif bad=='query_not_string':op.parameters['pair'].type='integer'
    elif bad=='query_default':op.parameters['pair'].default='OTHERUSDT'
    elif bad=='query_unbounded':op.parameters['pair'].max_length=2000
    else:proof['operations']['catalog']['scan_pages']=copy.deepcopy(rule['scan_pages'])
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


@pytest.mark.parametrize('bad',[True,False,None,-1,1.0,'',' 1','01','+1','1e2',str(MAX_CURSOR+1)])
def test_exact_cursor_rejects_coercion_or_overflow(bad):
    with pytest.raises(ConnectorError):cursor(bad)


def test_cursor_above_javascript_safe_integer_is_exact_and_full_page_overflow_stops():
    identifiers=[9007199254740993,9007199254740999,9007199254741000]
    manifest,value=sample(identifiers=identifiers)
    assert len(verify(manifest,value).batches[0]._pooled_activity['events'])==3
    assert scans(value)[1]['arguments']['cursor']==9007199254741000
    manifest,value=sample(identifiers=[MAX_CURSOR-1,MAX_CURSOR])
    with pytest.raises(ConnectorError,match='LIMIT'):verify(manifest,value)


def test_last_full_page_requires_an_explicit_terminal_request_and_max_pages_is_not_completion():
    manifest,value=sample(4)
    manifest.methods['api'].proof['operations']['ledger']['max_pages']=2
    with pytest.raises(ConnectorError,match='INCOMPLETE'):verify(manifest,value)


def test_same_numeric_event_id_with_two_wire_types_cannot_create_two_fills():
    manifest,value=sample(identifiers=[1,'1'])
    with pytest.raises(ConnectorError,match='INCOMPLETE'):verify(manifest,value)


def test_activity_extensions_are_exported_and_require_supported_host_capabilities(tmp_path):
    from backend.connector_v3.cli import main
    from backend.connector_v3.host import HostBroker
    from backend.connector_v3.package import inspect_package
    from backend.adapters.package import build_package,read_json
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from tests.test_connector_v3 import scripted
    main(['schemas',str(tmp_path)])
    schema=read_json((tmp_path/'http-portfolio.schema.json').read_bytes())
    assert {'ScanPages','InventoryQueries','SplitWindows','ActivityStatus','ExchangeLegs'}<=schema['$defs'].keys()
    manifest,_=sample()
    archive=build_package({'manifest.json':canonical(manifest.model_dump(mode='json')),
        'connector.wasm':scripted({'error':{'code':'INCOMPLETE'}}),**{path:b'{}' for path in manifest.tests}},Ed25519PrivateKey.generate())
    assert inspect_package(archive,host_capabilities={'workflow.v1',*HostBroker.capabilities})
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):
        inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
