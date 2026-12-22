"""Mixed instrument codes are independently normalized, never guessed by host.

Synthetic balances, account and publisher-only rules; no live platform calls.
"""
import copy
from dataclasses import replace

import pytest
from pydantic import ValidationError

from backend.adapters.package import canonical,digest
from backend.connector_v3.evidence import validate_method_proofs,verify
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http_evidence import ApiScope
from backend.connector_v3.instrument_evidence import CAPABILITY,InstrumentPrefix
from backend.connector_v3.package import permission_digest
from backend.connector_v3.schema import Batch,CandidateHolding,Manifest
from tests.test_connector_v3_http_quantity_sources import composed
from tests.test_connector_v3_http_numbered_pages import AT

LETTERS='ABCDEFGHIJKLMNOPQRSTUVWXYZ'
STOCK={'prefix':'SHR:','strip_prefix':True,'first_characters':LETTERS,'characters':LETTERS+'0123456789.-',
    'max_length':15,'market':'us_stock','category':'stock','currency':'USD'}
CRYPTO={'prefix':'','first_characters':LETTERS+'0123456789','characters':LETTERS+'0123456789',
    'max_length':20,'market':'crypto','category':'crypto','currency':'USD'}
RECEIPT={**CRYPTO,'prefix':'RCP','market':'demo_receipt','category':'other','max_length':80}
ROWS=[{'coin':s,'available':a,'locked':b} for s,a,b in [
    ('AAPL','10','0'),('BTC','0.1','0.2'),('NEW/THING','0.5','0'),('R-BTC','2','0'),
    ('RCPBTC','4','0'),('SHR:1BAD','1','0'),('SHR:AAPL','1','0.25'),('USDC','8','1')]]
GOLDEN=[('crypto','AAPL','crypto','USD','10'),('crypto','BTC','crypto','USD','0.3'),
    ('unmapped_synthetic','NEW/THING','other','USD','0.5'),('demo_receipt','R-BTC','other','USD','2'),
    ('demo_receipt','RCPBTC','other','USD','4'),('unmapped_synthetic','SHR:1BAD','other','USD','1'),('us_stock','AAPL','stock','USD','1.25'),
    ('crypto','USDC','stablecoin','USD','9')]


def mixed(*,group=False,empty=False):
    original,value,_=composed(sources=1);raw=original.model_dump(mode='json')
    raw['id']='dev.independent.instruments';raw['name']='Synthetic mixed custodian'
    raw['tests']=['tests/instruments.json'];raw['required_host_capabilities'].append(CAPABILITY)
    rule=raw['methods']['api']['proof']['scopes']['fund']
    rule.update(unknown_market='unmapped_synthetic',category='other',instruments={'USDC':{'market':'crypto','category':'stablecoin'},
        'R-BTC':{'market':'demo_receipt','category':'other'}},instrument_prefixes=[copy.deepcopy(STOCK),copy.deepcopy(CRYPTO),copy.deepcopy(RECEIPT)])
    if group:
        raw['required_host_capabilities'].append('portfolio.representations.v1')
        rule['sources'][0]['group']='units'
    manifest=Manifest.model_validate(raw)
    rows=[] if empty else copy.deepcopy(ROWS);identity=copy.deepcopy(next(iter(value.receipts.values())))
    bodies={'identity':[(None,identity['data']['response'])],'fund':[]}
    for start in range(0,max(1,len(rows)),2):
        body={'f1':0,'f2':'123456','account_type':'FUND','total':len(rows),'page':start//2+1,'items':rows[start:start+2]}
        bodies['fund'].append((start//2+1,body))
    receipts=[copy.deepcopy(identity)];second=[]
    for turn in range(2):
        for page,body in bodies['fund']:
            receipts.append({'operation':'fund','arguments':{'page':page},'at':AT,'complete':False,'empty':False,
                'data':{'response':copy.deepcopy(body),'response_hash':digest(canonical(body))}})
            if turn==1:second.append('r'+str(len(receipts)))
    receipts.append(copy.deepcopy(identity));result=copy.deepcopy(value.result)
    result['identity']['evidence']=['r1','r'+str(len(receipts))]
    holdings=[CandidateHolding(market=m,symbol=s,name=s,category=c,currency=currency,quantity=q) for m,s,c,currency,q in GOLDEN]
    batch=Batch(scope='fund',kind='quantity',as_of=AT,timestamp_kind='retrieved',holdings=[] if empty else holdings,
        evidence=second,empty_evidence=second[-1] if empty else None)
    result['batches']=[batch.model_dump(mode='json')]
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)}),bodies


def compact(batch):return [(h.market,h.symbol,h.category,h.currency,h.quantity) for h in batch.holdings]


@pytest.mark.parametrize('empty',[False,True])
@pytest.mark.parametrize('group',[False,True])
def test_typed_mixed_identities_preserve_every_source_quantity_and_original_code(empty,group):
    manifest,value,_=mixed(empty=empty,group=group);validate_method_proofs(manifest)
    result=verify(manifest,value);batch=result.batches[0]
    assert compact(batch)==([] if empty else GOLDEN)
    metadata=batch._instrument_mapping
    assert metadata['version']==1 and len(metadata['policy'])==64
    if empty:assert metadata['sources']=={} and batch.empty_evidence
    else:
        assert metadata['sources']['us_stock:AAPL']=={'symbol':'SHR:AAPL','quantity':'1.25','mapped':True}
        assert metadata['sources']['crypto:AAPL']=={'symbol':'AAPL','quantity':'10','mapped':True}
        assert metadata['sources']['unmapped_synthetic:SHR:1BAD']['mapped'] is False
        assert len(metadata['sources'])==len(ROWS)
    if group:assert batch._quantity_groups==({'units':{key:row['quantity'] for key,row in metadata['sources'].items()}} if not empty else {})
    assert '_instrument_mapping' not in canonical(batch.model_dump(mode='json')).decode()


@pytest.mark.parametrize('bad',['missing_capability','legacy_assets','legacy_source','duplicate_selector','reordered_selector','invalid_market','empty_symbol','long_symbol','unknown_category'])
def test_invalid_or_unsupported_mapping_rejected_before_execution(bad):
    manifest,_,_=mixed();raw=manifest.model_dump(mode='json');rule=raw['methods']['api']['proof']['scopes']['fund']
    if bad=='missing_capability':raw['required_host_capabilities'].remove(CAPABILITY)
    elif bad=='legacy_assets':rule['assets']={'BTC':'BTC'}
    elif bad=='legacy_source':rule.update(operation='fund',symbol='coin',quantity='available',unique=['coin'],sources=[])
    elif bad=='duplicate_selector':rule['instrument_prefixes'].append({**rule['instrument_prefixes'][0],'market':'another'})
    elif bad=='reordered_selector':
        prefix={**rule['instrument_prefixes'][0],'characters':rule['instrument_prefixes'][0]['characters'][::-1]}
        rule['instrument_prefixes'].append(prefix)
    elif bad=='invalid_market':rule['instruments']['USDC']['market']='INVALID'
    elif bad in ('empty_symbol','long_symbol'):rule['instruments']['USDC']['symbol']='' if bad=='empty_symbol' else 'X'*81
    else:rule['instruments']['USDC']['category']='mystery'
    with pytest.raises((ConnectorError,ValidationError)):validate_method_proofs(Manifest.model_validate(raw))


@pytest.mark.parametrize('change',[
    {'min_length':0},{'max_length':81},{'min_length':True},{'min_length':16,'max_length':15},
    {'prefix':'','strip_prefix':True},{'strip_prefix':'true'},
    {'first_characters':'AA'},{'characters':'ABC\n'},{'characters':'ABC汉'},
    {'first_characters':'A','characters':'BC'},{'first_characters':''},{'characters':'A'*95}])
def test_prefix_grammar_is_bounded_ascii_data_without_regular_expression_execution(change):
    with pytest.raises(ValidationError):InstrumentPrefix.model_validate({**STOCK,**change})


@pytest.mark.parametrize('source,expected', [('SHR:A','A'),('SHR:BRK.B','BRK.B'),('SHR:BRK-B','BRK-B'),
    ('SHR:'+'X'*15,'X'*15),('SHR:'+'X'*16,None),('SHR:1BAD',None),('SHR:aapl',None),('shr:AAPL',None),
    ('SHR:A/B',None),('SHR:',None),('SHR:A\n',None),('SHR:Ａ',None)])
def test_prefix_symbol_boundaries_do_not_expand_or_clean_bad_codes(source,expected):
    assert InstrumentPrefix.model_validate(STOCK).symbol_for(source)==expected


@pytest.mark.parametrize('bad',['collision','ambiguous','category','symbol','market','currency','raw_source','private_metadata'])
def test_guest_cannot_rename_classify_or_forge_a_mixed_source(bad):
    manifest,value,_=mixed();raw=manifest.model_dump(mode='json');proof=raw['methods']['api']['proof']['scopes']['fund']
    result=copy.deepcopy(value.result)
    if bad=='collision':proof['instruments']['USDC']={'market':'crypto','category':'crypto','symbol':'BTC'}
    elif bad=='ambiguous':proof['instrument_prefixes'].append({**CRYPTO,'max_length':19})
    elif bad=='private_metadata':result['batches'][0]['_instrument_mapping']={'sources':{}}
    elif bad=='raw_source':
        for receipt in value.receipts.values():
            if receipt['operation']=='fund':
                for row in receipt['data']['response']['items']:
                    if row['coin']=='SHR:AAPL':row['coin']='SHR:MSFT'
    else:
        holding=next(h for h in result['batches'][0]['holdings'] if h['market']=='us_stock')
        holding[bad]={'category':'crypto','symbol':'MSFT','market':'crypto','currency':'USDT'}[bad]
    with pytest.raises(ConnectorError):verify(Manifest.model_validate(raw),replace(value,result=result))


def test_exact_instruments_override_general_prefix_and_change_permission_and_policy():
    manifest,value,_=mixed();before=verify(manifest,value).batches[0]
    assert before.holdings[-1].category=='stablecoin'
    raw=manifest.model_dump(mode='json');raw['methods']['api']['proof']['scopes']['fund']['instrument_prefixes'][0]['max_length']=14
    changed=Manifest.model_validate(raw)
    assert permission_digest(changed)!=permission_digest(manifest)
    after=verify(changed,value).batches[0]
    assert compact(after)==GOLDEN and after._instrument_mapping['policy']!=before._instrument_mapping['policy']


def test_new_optional_fields_and_private_metadata_do_not_change_old_wire_shape():
    original,value,_=composed(sources=1)
    result=verify(original,value);assert not result.batches[0]._instrument_mapping
    rule=ApiScope.model_validate(original.methods['api'].proof['scopes']['fund'])
    assert 'instruments' not in rule.model_dump() and 'instrument_prefixes' not in rule.model_dump()


def test_longest_prefix_precedes_general_code_rules_and_bad_reserved_codes_stay_unmapped():
    manifest,value,_=mixed();normal=verify(manifest,value).batches[0]
    assert next(h for h in normal.holdings if h.symbol=='RCPBTC').market=='demo_receipt'
    raw=manifest.model_dump(mode='json');raw['methods']['api']['proof']['scopes']['fund']['instrument_prefixes'][2]['max_length']=5
    result=copy.deepcopy(value.result)
    next(h for h in result['batches'][0]['holdings'] if h['symbol']=='RCPBTC')['market']='unmapped_synthetic'
    changed=verify(Manifest.model_validate(raw),replace(value,result=result)).batches[0]
    row=next(h for h in changed.holdings if h.symbol=='RCPBTC')
    assert row.market=='unmapped_synthetic' and row.quantity=='4' and row.category=='other'
    assert changed._instrument_mapping['sources']['unmapped_synthetic:RCPBTC']['mapped'] is False
