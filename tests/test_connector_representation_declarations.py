"""Ambiguous financial declarations reject during ordinary configuration parsing."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.connector_v3.representations import PREFIX_CAPABILITY,describe
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_representations import related


def declaration():
    original,_,_=related();raw=original.model_dump(mode='json')
    raw['required_host_capabilities'].append(PREFIX_CAPABILITY)
    scope=raw['scopes']['wallet'];scope['representations']=[]
    scope['representation_prefixes']=[{'market':'synthetic_receipt','prefix':'LD','target_scope':'fund',
        'target_market':'crypto','group':'flexible','label':'Synthetic flexible balance','min_suffix':2,'max_suffix':28}]
    return raw


def reserve(raw):
    raw['scopes']['reserve']={'kind':'quantity','label':'Reserve','description':'Independent reserve'}
    method=raw['methods']['api'];method['scopes'].append('reserve');method['default_scopes'].append('reserve')
    method['proof']['scopes']['reserve']=deepcopy(method['proof']['scopes']['fund'])


@pytest.mark.parametrize('overlap',[True,False])
def test_only_prefixes_that_can_match_the_same_full_source_code_are_ambiguous(overlap):
    raw=declaration();left=raw['scopes']['wallet']['representation_prefixes'][0]
    if not overlap:left.update(min_suffix=2,max_suffix=2)
    raw['scopes']['wallet']['representation_prefixes'].append({**left,'prefix':'LDB'})
    if overlap:
        with pytest.raises(ValidationError,match='Ambiguous receipt prefixes'):Manifest.model_validate(raw)
    else:assert Manifest.model_validate(raw).scopes['wallet'].representation_prefixes


@pytest.mark.parametrize('kind',['exact_to_prefix','prefix_to_exact','prefix_to_prefix'])
def test_exact_and_prefix_relationships_cannot_chain_through_a_target_receipt(kind):
    raw=declaration();reserve(raw)
    prefix=raw['scopes']['wallet']['representation_prefixes'][0]
    exact={'market':'crypto','symbol':'BTC','target_scope':'reserve','target_market':'crypto',
        'target_symbol':'BTC','label':'Synthetic explicit receipt'}
    if kind=='exact_to_prefix':
        prefix['target_scope']='reserve'
        raw['scopes']['fund']['representations']=[{**exact,'target_scope':'wallet','target_market':'synthetic_receipt','target_symbol':'LDBTC'}]
    elif kind=='prefix_to_exact':raw['scopes']['fund']['representations']=[exact]
    else:raw['scopes']['fund']['representation_prefixes']=[{**prefix,'market':'crypto','prefix':'B','target_scope':'reserve'}]
    with pytest.raises(ValidationError,match='chained'):Manifest.model_validate(raw)


def test_explicit_exception_precedes_a_general_prefix_and_unmatched_codes_stay_unchanged():
    raw=declaration();raw['scopes']['wallet']['representations']=[{'market':'synthetic_receipt','symbol':'LDBTC',
        'target_scope':'fund','target_market':'crypto','target_symbol':'ETH','group':'flexible','label':'Explicit exception'}]
    manifest=Manifest.model_validate(raw)
    batch=SimpleNamespace(scope='wallet',_quantity_groups={},holdings=[SimpleNamespace(market='synthetic_receipt',symbol=s) for s in ['LDBTC','LDSOL','LDX','LD-INVALID']])
    metadata=describe(manifest,batch,'synthetic-authority')['representations']
    assert [(r['symbol'],r['target_symbol']) for r in metadata['rules']]==[('LDBTC','ETH'),('LDSOL','SOL')]
