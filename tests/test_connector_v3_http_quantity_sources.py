"""Independent component sums and multiple complete API sources.

Synthetic data and read-only endpoints only; expected totals are fixed before
host reconstruction and are never filled from the verifier's output.
"""
import copy
from dataclasses import replace
from decimal import localcontext

import pytest
from pydantic import ValidationError

from backend.adapters.package import canonical,digest,read_json
from backend.connector_v3.authorization import method_operations
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import validate_method_proofs,verify
from backend.connector_v3.http_evidence import validate
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_http_numbered_pages import AT,sample

CAPABILITY='http.quantity_sources.v1'
FUNDS=[{'coin':'BTC','available':'0.10','locked':'0.20'},{'coin':'ETH','available':'2','locked':'0'}]
PRODUCTS=[{'product':'A','coin':'BTC','principal':'0.40','pending':'0.10','frozen':'0','transfer':'0'},
    {'product':'B','coin':'BTC','principal':'0.20','pending':'0','frozen':'0','transfer':'0'},
    {'product':'C','coin':'USDT','principal':'1.25','pending':'0.75','frozen':'0','transfer':'0'}]
CATALOG=[{'product':p['product'],'coin':p['coin'],'enabled':True} for p in PRODUCTS]
SINGLE={'BTC':'0.3','ETH':'2'}
COMBINED={'BTC':'1','ETH':'2','USDT':'2'}


def composed(*,sources=2,root=False,catalog=False,empty=False,zero=False):
    original,value=sample(total=1);template=copy.deepcopy(value.result['batches'][0]['holdings'][0])
    raw=original.model_dump(mode='json');raw['id']='dev.independent.composed';raw['name']='合成多来源账户'
    raw['tests']=['tests/sources.json'];raw['required_host_capabilities'].append(CAPABILITY)
    proof=raw['methods']['api']['proof'];scope=proof['scopes']['fund']
    for key in ('operation','symbol','quantity','unique','catalog'):scope.pop(key,None)
    scope.update(aggregate=sources==2,sources=[{'operation':'fund','symbol':'coin','quantities':['available','locked']}])
    scope['evidence']=['fund']
    fund_spec=raw['operations']['fund']['spec']
    fund_spec['rows']['items']['fields']={n:{'path':n} for n in ('coin','available','locked')}
    fund_rows=[] if empty else copy.deepcopy(FUNDS)
    products=[] if empty else copy.deepcopy(PRODUCTS)
    if zero:
        for row in fund_rows:
            for name in ('available','locked'):row[name]='0.000'
        for row in products:
            for name in ('principal','pending','frozen','transfer'):row[name]='0.000'
    bodies={'fund':[(1,{'f1':0,'f2':'123456','account_type':'FUND','total':len(fund_rows),'page':1,'items':fund_rows})]}
    if sources==2:
        operation=copy.deepcopy(raw['operations']['fund']);spec=operation['spec'];spec['path']='/v1/locked'
        rule=copy.deepcopy(proof['operations']['fund']);rule.update(unique=['product'],checks=[{'field':'code','kind':'one_of','values':[0]}])
        row_fields={n:{'path':n} for n in ('product','coin','principal','pending','frozen','transfer')}
        spec['rows']['items']['fields']=row_fields
        if root:
            raw['required_host_capabilities'].append('http.structure.v1');operation['parameters']={}
            spec.update(constants={},parameters={},fields={'count':{'path':'$','kind':'length'}})
            spec['rows']['items']['path']='$'
            rule.update(subject=None,checks=[],numbered_pages=None,max_pages=1)
            bodies['locked']=[(None,products)]
        else:
            spec['fields']={n:{'path':n} for n in ('code','f2','total','page')}
            bodies['locked']=[(i+1,{'code':0,'f2':'123456','total':len(products),'page':i+1,'items':products[i*2:i*2+2]})
                for i in range(max(1,(len(products)+1)//2))]
        raw['operations']['locked']=operation;proof['operations']['locked']=rule
        source={'operation':'locked','symbol':'coin','quantities':['principal','pending','frozen','transfer']}
        scope['sources'].append(source);scope['evidence'].append('locked')
        if catalog:
            operation=copy.deepcopy(raw['operations']['fund']);spec=operation['spec']
            operation['parameters']={};spec.update(path='/v1/catalog',constants={},parameters={},
                fields={n:{'path':n} for n in ('code','f2')})
            spec['rows']['items']['fields']={n:{'path':n} for n in ('product','coin','enabled')}
            raw['operations']['catalog']=operation
            proof['operations']['catalog']={'rows':'items','subject':'f2','unique':['product'],
                'checks':[{'field':'code','kind':'one_of','values':[0]}]}
            bodies['catalog']=[(None,{'code':0,'f2':'123456','items':copy.deepcopy(CATALOG)})]
            source['catalog']={'operation':'catalog','key':'product','row_key':'product','symbol':'coin',
                'checks':[{'field':'enabled','kind':'one_of','values':[True]}]}
            scope['evidence'].append('catalog')
    scope['evidence'].sort();raw['methods']['api']['operations']=['identity',*scope['evidence']]
    manifest=Manifest.model_validate(raw)
    identity=copy.deepcopy(next(iter(value.receipts.values())));receipts=[identity];second=[]
    bodies['identity']=[(None,identity['data']['response'])]
    for turn in range(2):
        for name in scope['evidence']:
            for page,body in bodies[name]:
                response={'count':len(body),'items':body} if isinstance(body,list) else body
                receipts.append({'operation':name,'arguments':{'page':page} if page is not None else {},'at':AT,
                    'data':{'response':copy.deepcopy(response),'response_hash':digest(canonical(body))},'complete':False,'empty':False})
                if turn==1:second.append('r'+str(len(receipts)))
    receipts.append(copy.deepcopy(identity));result=copy.deepcopy(value.result)
    result['identity']['evidence']=['r1','r'+str(len(receipts))]
    expected={} if empty or zero else COMBINED if sources==2 else SINGLE
    batch=result['batches'][0];batch.update(evidence=second,empty_evidence=second[-1] if not expected else None,
        holdings=[{**template,'market':'crypto','symbol':s,'name':s,'quantity':q} for s,q in sorted(expected.items())])
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)}),bodies


def responses(value,name):return [r['data']['response'] for r in value.receipts.values() if r['operation']==name]


@pytest.mark.parametrize('sources,root,catalog',[(1,False,False),(2,False,False),(2,True,False),(2,False,True),(2,True,True)])
@pytest.mark.parametrize('empty,zero',[(False,False),(True,False),(False,True)])
def test_fixed_component_and_multisource_totals_include_complete_empty(sources,root,catalog,empty,zero):
    manifest,value,_=composed(sources=sources,root=root,catalog=catalog,empty=empty,zero=zero)
    validate_method_proofs(manifest)
    result=verify(manifest,value);batch=result.batches[0]
    assert {h.symbol:h.quantity for h in batch.holdings}==({} if empty or zero else COMBINED if sources==2 else SINGLE)
    assert bool(batch.empty_evidence)==(empty or zero)
    assert set(method_operations(manifest,'api',['fund']))==set(manifest.methods['api'].operations)


@pytest.mark.parametrize('field',['principal','pending','frozen','transfer'])
@pytest.mark.parametrize('bad',[None,1,True,1.0,'','-0.1','NaN','1e2','1'*73])
def test_every_declared_component_must_be_known_finite_nonnegative_money(field,bad):
    manifest,value,_=composed()
    for data in responses(value,'locked'):data['items'][0][field]=bad
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('change',[
    'missing_component','duplicate_product','null_key','empty_key','boolean_key','cross_account',
    'first_round_components_change','negative_netting','guest_total','guest_drops_asset','guest_claims_empty',
    'guest_omits_source_receipts','missing_page','wrong_page','extra_page','catalog_missing_product',
    'catalog_changed_coin','catalog_disabled','catalog_duplicate','catalog_missing_key',
])
def test_incomplete_sources_and_guest_aggregate_cannot_override_independent_evidence(change):
    manifest,value,_=composed(catalog=True);locked=responses(value,'locked');fund=responses(value,'fund')
    if change=='missing_component':
        for data in locked:data['items'][0].pop('pending')
    elif change=='duplicate_product':
        for data in locked:
            if len(data['items'])==2:data['items'][1]['product']='A'
    elif change.endswith('_key') and change!='catalog_missing_key':
        for data in locked:data['items'][0]['product']={'null_key':None,'empty_key':'','boolean_key':True}[change]
    elif change=='cross_account':
        for data in locked:data['f2']='OTHER-ACCOUNT'
    elif change=='first_round_components_change':fund[0]['items'][0].update(available='0.15',locked='0.15')
    elif change=='negative_netting':
        for data in fund:data['items'][0].update(available='0.4',locked='-0.1')
    elif change=='guest_total':value.result['batches'][0]['holdings'][0]['quantity']='777'
    elif change=='guest_drops_asset':value.result['batches'][0]['holdings'].pop()
    elif change=='guest_claims_empty':value.result['batches'][0].update(holdings=[],empty_evidence=value.result['batches'][0]['evidence'][-1])
    elif change in ('guest_omits_source_receipts','missing_page','wrong_page','extra_page'):
        names=[n for n,r in value.receipts.items() if r['operation']=='locked']
        if change=='guest_omits_source_receipts':
            for name in names:value.receipts.pop(name)
        elif change=='missing_page':value.receipts.pop(names[1])
        elif change=='wrong_page':value.receipts[names[0]]['arguments']['page']=2
        else:value.receipts['r100']=copy.deepcopy(value.receipts[names[0]])
    else:
        for data in responses(value,'catalog'):
            if change=='catalog_missing_product':data['items']=[r for r in data['items'] if r['product']!='A']
            elif change=='catalog_changed_coin':data['items'][0]['coin']='ETH'
            elif change=='catalog_disabled':data['items'][0]['enabled']=False
            elif change=='catalog_duplicate':data['items'].append(copy.deepcopy(data['items'][0]))
            else:data['items'][0].pop('product')
    with pytest.raises(ConnectorError):verify(manifest,value)


def test_changed_partition_with_the_same_total_is_valid_only_when_both_reads_agree():
    manifest,value,_=composed()
    for data in responses(value,'fund'):data['items'][0].update(available='0.15',locked='0.15')
    assert {h.symbol:h.quantity for h in verify(manifest,value).batches[0].holdings}==COMBINED


def test_same_symbol_across_distinct_sources_requires_explicit_aggregation():
    manifest,value,_=composed();manifest.methods['api'].proof['scopes']['fund']['aggregate']=False
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,value)


@pytest.mark.parametrize('empty_source',['fund','locked'])
def test_one_explicitly_empty_source_does_not_hide_another_nonempty_source(empty_source):
    manifest,value,_=composed(root=True,catalog=True)
    for data in responses(value,empty_source):
        data['items']=[]
        data['total' if empty_source=='fund' else 'count']=0
    expected={'BTC':'0.7','USDT':'2'} if empty_source=='fund' else SINGLE
    batch=value.result['batches'][0];template=copy.deepcopy(batch['holdings'][0])
    batch['holdings']=[{**template,'symbol':s,'name':s,'quantity':q} for s,q in sorted(expected.items())]
    result=verify(manifest,value).batches[0]
    assert {h.symbol:h.quantity for h in result.holdings}==expected and result.empty_evidence is None
    assert result.evidence==batch['evidence']


@pytest.mark.parametrize('change',[
    'missing_capability','mixed_operation','mixed_symbol','mixed_quantity','mixed_unique','mixed_catalog',
    'no_sources','repeated_source','repeated_component','missing_dependency','unknown_source',
    'no_row_keys','repeated_row_key','missing_projection','optional_component','metadata_component','length_component',
    'component_is_identifier','no_component','too_many_components','too_many_sources',
    'missing_catalog_dependency','catalog_no_rows','catalog_missing_key','catalog_optional_coin','catalog_condition_dependency',
])
def test_unverifiable_composition_rejected_before_any_acquisition(change):
    manifest,_,_=composed(catalog=True);raw=manifest.model_dump(mode='json');proof=raw['methods']['api']['proof']
    scope=proof['scopes']['fund'];source=scope['sources'][1];fields=raw['operations']['locked']['spec']['rows']['items']['fields']
    if change=='missing_capability':raw['required_host_capabilities'].remove(CAPABILITY)
    elif change=='mixed_operation':scope['operation']='fund'
    elif change=='mixed_symbol':scope['symbol']='coin'
    elif change=='mixed_quantity':scope['quantity']='available'
    elif change=='mixed_unique':scope['unique']=['coin']
    elif change=='mixed_catalog':scope['catalog']=copy.deepcopy(source['catalog'])
    elif change=='no_sources':scope['sources']=[]
    elif change=='repeated_source':scope['sources'].append(copy.deepcopy(source))
    elif change=='repeated_component':source['quantities']=['principal','principal']
    elif change=='missing_dependency':scope['evidence'].remove('locked')
    elif change=='unknown_source':source['operation']='missing'
    elif change=='no_row_keys':proof['operations']['locked']['unique']=[]
    elif change=='repeated_row_key':proof['operations']['locked']['unique']=['product','product']
    elif change=='missing_projection':fields.pop('pending')
    elif change=='optional_component':fields['pending']['optional']=True
    elif change=='metadata_component':source['quantities']=['code']
    elif change=='length_component':fields['pending']['kind']='length'
    elif change=='component_is_identifier':source['quantities']=['product']
    elif change=='no_component':source['quantities']=[]
    elif change=='too_many_components':source['quantities']=['x'+str(i) for i in range(11)]
    elif change=='too_many_sources':scope['sources']*=6
    elif change=='missing_catalog_dependency':scope['evidence'].remove('catalog')
    elif change=='catalog_no_rows':proof['operations']['catalog']['rows']=None
    elif change=='catalog_missing_key':raw['operations']['catalog']['spec']['rows']['items']['fields'].pop('product')
    elif change=='catalog_optional_coin':raw['operations']['catalog']['spec']['rows']['items']['fields']['coin']['optional']=True
    else:source['catalog']['checks'][0].update(when_operation='missing',when_field='state',when_values=[True])
    with pytest.raises((ConnectorError,ValidationError)):validate_method_proofs(Manifest.model_validate(raw))


@pytest.mark.parametrize('rename_argument',[False,True])
@pytest.mark.parametrize('case_change',['none','static_header','auth_header'])
def test_an_operation_alias_is_not_another_quantity_source(rename_argument,case_change):
    manifest,_,_=composed();raw=manifest.model_dump(mode='json');proof=raw['methods']['api']['proof']
    raw['operations']['locked']=copy.deepcopy(raw['operations']['fund'])
    raw['operations']['locked']['purpose']='Same synthetic request with a different display name.'
    proof['operations']['locked']=copy.deepcopy(proof['operations']['fund'])
    proof['scopes']['fund']['sources'][1]={'operation':'locked','symbol':'coin','quantities':['available','locked']}
    if rename_argument:
        operation=raw['operations']['locked'];operation['parameters']['other']=operation['parameters'].pop('page')
        operation['spec']['parameters']['current']='other'
        proof['operations']['locked']['numbered_pages']['argument']='other'
    if case_change=='static_header':
        raw['operations']['fund']['spec']['headers']={'X-Trace':'FIXED'}
        raw['operations']['locked']['spec']['headers']={'x-trace':'FIXED'}
    elif case_change=='auth_header':raw['operations']['locked']['spec']['auth']['key_header']='x-key'
    manifest=Manifest.model_validate(raw)
    with pytest.raises(ValueError,match='Aliased quantity source'):
        validate(manifest.methods['api'].proof,manifest,manifest.methods['api'])


@pytest.mark.parametrize('original',['principal','product','coin'])
def test_a_second_projection_name_cannot_duplicate_an_amount_or_relabel_an_identifier(original):
    manifest,_,_=composed(catalog=True);raw=manifest.model_dump(mode='json')
    fields=raw['operations']['locked']['spec']['rows']['items']['fields']
    fields['pending']['path']=fields[original]['path']
    manifest=Manifest.model_validate(raw)
    with pytest.raises(ValueError,match='Aliased quantity component projection'):
        validate(manifest.methods['api'].proof,manifest,manifest.methods['api'])


def test_clock_recipe_changes_do_not_turn_a_duplicate_request_into_a_new_balance_source():
    from tests.test_connector_v3_http import hmac_auth
    manifest,_,_=composed();raw=manifest.model_dump(mode='json');proof=raw['methods']['api']['proof']
    raw['credentials']['api_secret']={'label':'合成 Secret'}
    raw['required_host_capabilities']+=['auth.hmac_sha256.v1','auth.clock.v1']
    raw['operations']['locked']=copy.deepcopy(raw['operations']['fund'])
    proof['operations']['locked']=copy.deepcopy(proof['operations']['fund'])
    proof['scopes']['fund']['sources'][1]={'operation':'locked','symbol':'coin','quantities':['available','locked']}
    for code,name in enumerate(('fund','locked'),1):
        raw['operations'][name]['spec']['auth']=hmac_auth(clock_recovery={'error':'code','equals':code,'server_time':'time'})
    manifest=Manifest.model_validate(raw)
    with pytest.raises(ValueError,match='Aliased quantity source'):
        validate(manifest.methods['api'].proof,manifest,manifest.methods['api'])


def test_identity_framing_operation_cannot_skip_inventory_rule_validation():
    manifest,_,_=composed();raw=manifest.model_dump(mode='json');proof=raw['methods']['api']['proof']
    operation=raw['operations']['identity'];operation['spec']['rows']=copy.deepcopy(raw['operations']['fund']['spec']['rows'])
    proof['operations']['identity']={'rows':'items','unique':['coin']}
    proof['scopes']['fund']['sources'][0]['operation']='identity'
    proof['scopes']['fund']['evidence'].append('identity')
    manifest=Manifest.model_validate(raw)
    with pytest.raises(ValueError,match='Identity framing'):
        validate(manifest.methods['api'].proof,manifest,manifest.methods['api'])


def test_sum_preserves_small_units_and_canonicalizes_only_redundant_fractional_zeroes():
    manifest,value,_=composed(sources=1)
    tiny='0.'+'0'*34+'1'
    for data in responses(value,'fund'):
        data['items']=[{'coin':'BTC','available':tiny,'locked':tiny}];data['total']=1
    value.result['batches'][0]['holdings']=[{**value.result['batches'][0]['holdings'][0],'quantity':'0.'+'0'*34+'2'}]
    with localcontext() as context:
        context.prec=6
        assert verify(manifest,value).batches[0].holdings[0].quantity=='0.'+'0'*34+'2'
    for data in responses(value,'fund'):data['items'][0].update(available='1'+'0'*34,locked='0.'+'0'*69+'0')
    value.result['batches'][0]['holdings'][0]['quantity']='1'+'0'*34
    assert verify(manifest,value).batches[0].holdings[0].quantity=='1'+'0'*34
    for data in responses(value,'fund'):data['items'][0]['locked']=tiny
    # An exact amount that cannot fit the native 35-digit contract must fail; it
    # cannot be rounded to the guest's representable integer candidate.
    with pytest.raises(ConnectorError):verify(manifest,value)


def test_sdk_exports_composed_sources_without_rewriting_old_package_declarations(tmp_path):
    from backend.connector_v3.cli import main
    from backend.connector_v3.credentials import uses
    from backend.connector_v3.package import permission_digest
    from tests.fixtures.legacy_archives import bybit_203_manifest
    main(['schemas',str(tmp_path)])
    schema=read_json((tmp_path/'http-portfolio.schema.json').read_bytes())
    assert 'ApiQuantitySource' in schema['$defs']
    manifest=Manifest.model_validate(bybit_203_manifest())
    assert permission_digest(manifest)=='49c471c7e0a3d8ee68e436ed25fb805d4016fa3ce717cbc2d3061c2f76fc07a1'
    assert digest(canonical(uses(manifest,'api')))=='914dab7b7589fdb288669729884ae7dd7f68c8798f14c6ac4f8c09b610d80535'
