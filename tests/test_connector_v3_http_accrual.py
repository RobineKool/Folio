"""Exact source counter growth; synthetic financial evidence only."""
import copy
from dataclasses import replace
from decimal import localcontext

import pytest

from backend.adapters.package import canonical,read_json
from backend.connector_v3.evidence import validate_method_proofs,verify
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http import HttpBroker
from backend.connector_v3.http_evidence import ApiOperation,check_accruals
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_http_quantity_sources import composed,responses


def accrued():
    original,value,_=composed(sources=1);raw=original.model_dump(mode='json')
    raw['required_host_capabilities'].append('http.accrual.v1')
    raw['operations']['fund']['spec']['rows']['items']['fields']['reward']={'path':'cumulative'}
    raw['methods']['api']['proof']['operations']['fund']['accruals']=[{'quantity':'available','counter':'reward'}]
    manifest=Manifest.model_validate(raw)
    value=replace(value,result=copy.deepcopy(value.result),receipts=copy.deepcopy(value.receipts))
    before,after=responses(value,'fund')
    for data in (before,after):
        for row in data['items']:row['reward']='0.001'
    after['items'][0].update(available='0.100000000001',reward='0.001000000001')
    value.result['batches'][0]['holdings'][0]['quantity']='0.300000000001'
    return manifest,value


def test_per_product_counter_explains_exact_quantity_growth_without_inventing_cost_or_price():
    manifest,value=accrued();validate_method_proofs(manifest)
    with localcontext() as context:
        context.prec=3
        result=verify(manifest,value)
    assert result.batches[0].holdings[0].quantity=='0.300000000001'
    assert result.batches[0].holdings[0].cost is None and result.batches[0].holdings[0].price is None
    assert 'http.accrual.v1' in HttpBroker.capabilities


@pytest.mark.parametrize('bad',[
    'quantity_only','counter_only','unequal_delta','both_decrease','counter_decrease','negative_counter',
    'counter_number','missing_counter','new_product','deleted_product','changed_asset','other_component',
    'guest_old_quantity','guest_extra_quantity','row_offset','metadata','duplicate_key','boolean_key',
])
def test_growth_never_exempts_other_inventory_or_evidence_requirements(bad):
    manifest,value=accrued();before,after=responses(value,'fund');row=after['items'][0]
    if bad=='quantity_only':row['reward']='0.001'
    elif bad=='counter_only':row['available']='0.1'
    elif bad=='unequal_delta':row['reward']='0.001000000002'
    elif bad=='both_decrease':row.update(available='0.099',reward='0')
    elif bad=='counter_decrease':row['reward']='0'
    elif bad=='negative_counter':row['reward']='-1'
    elif bad=='counter_number':row['reward']=1
    elif bad=='missing_counter':row.pop('reward')
    elif bad=='new_product':after['items'].append({'coin':'NEW','available':'1','locked':'0','reward':'0'})
    elif bad=='deleted_product':after['items'].pop()
    elif bad=='changed_asset':row['coin']='NEW'
    elif bad=='other_component':row['locked']='0.200000000001'
    elif bad=='guest_old_quantity':value.result['batches'][0]['holdings'][0]['quantity']='0.3'
    elif bad=='guest_extra_quantity':value.result['batches'][0]['holdings'][0]['quantity']='0.300000000002'
    elif bad=='row_offset':
        row['available']='0.2';row['reward']='0.001';after['items'][1]['available']='1.9'
    elif bad=='metadata':after['account_type']='OTHER'
    elif bad=='duplicate_key':after['items'][1]['coin']='BTC'
    elif bad=='boolean_key':row['coin']=True
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('bad',[
    'capability','quantity_missing','counter_missing','counter_optional','counter_shape','quantity_optional',
    'same_alias','same_path','identifier_path','counter_is_source','quantity_not_source','quantity_is_symbol',
    'duplicate_pairs','overlapping_pairs','no_keys','no_rows','no_source',
])
def test_invalid_growth_declarations_fail_before_any_network_access(bad):
    manifest,_=accrued();raw=manifest.model_dump(mode='json');proof=raw['methods']['api']['proof']
    rule=proof['operations']['fund'];fields=raw['operations']['fund']['spec']['rows']['items']['fields']
    pair=rule['accruals'][0];source=proof['scopes']['fund']['sources'][0]
    if bad=='capability':raw['required_host_capabilities'].remove('http.accrual.v1')
    elif bad=='quantity_missing':pair['quantity']='missing'
    elif bad=='counter_missing':pair['counter']='missing'
    elif bad=='counter_optional':fields['reward']['optional']=True
    elif bad=='counter_shape':fields['reward']['kind']='length'
    elif bad=='quantity_optional':fields['available']['optional']=True
    elif bad=='same_alias':pair['counter']=pair['quantity']
    elif bad=='same_path':fields['reward']['path']=fields['available']['path']
    elif bad=='identifier_path':fields['reward']['path']=fields['coin']['path']
    elif bad=='counter_is_source':source['quantities'].append('reward')
    elif bad=='quantity_not_source':pair['quantity']='locked';source['quantities'].remove('locked')
    elif bad=='quantity_is_symbol':pair['quantity']='coin'
    elif bad=='duplicate_pairs':rule['accruals'].append(copy.deepcopy(pair))
    elif bad=='overlapping_pairs':rule['accruals'].append({'quantity':'locked','counter':'reward'})
    elif bad=='no_keys':rule['unique']=[]
    elif bad=='no_rows':rule['rows']=None
    elif bad=='no_source':source['operation']='unused'
    with pytest.raises(ConnectorError):validate_method_proofs(Manifest.model_validate(raw))


def test_unopted_operations_keep_strict_repeat_inventory():
    manifest,value=accrued();raw=manifest.model_dump(mode='json')
    raw['methods']['api']['proof']['operations']['fund'].pop('accruals')
    with pytest.raises(ConnectorError,match='INCOMPLETE'):verify(Manifest.model_validate(raw),value)
    assert 'accruals' not in ApiOperation(rows='items',unique=['id']).model_dump(mode='json')


def test_reordered_rows_and_unchanged_counters_are_valid():
    manifest,value=accrued();responses(value,'fund')[1]['items'].reverse()
    assert verify(manifest,value).batches[0].holdings[0].quantity=='0.300000000001'
    before,after=responses(value,'fund');after['items']=copy.deepcopy(before['items'])
    value.result['batches'][0]['holdings'][0]['quantity']='0.3'
    assert verify(manifest,value).batches[0].holdings[0].quantity=='0.3'


def test_counter_checks_remain_cancellable():
    rule=ApiOperation(rows='items',unique=['id'],accruals=[{'quantity':'q','counter':'c'}])
    def budget():raise ConnectorError('CANCELLED')
    with pytest.raises(ConnectorError,match='CANCELLED'):check_accruals(rule,[{'id':'x','q':'1','c':'0'}],[],budget=budget)


def test_sdk_schema_and_existing_bybit_declarations_are_compatible(tmp_path):
    from backend.connector_v3.cli import main
    from tests.fixtures.legacy_archives import bybit_203_manifest
    from backend.connector_v3.package import permission_digest
    main(['schemas',str(tmp_path)])
    assert {'quantity','counter'}==set(read_json((tmp_path/'http-portfolio.schema.json').read_bytes())['$defs']['ApiAccrual']['properties'])
    manifest=Manifest.model_validate(bybit_203_manifest())
    assert permission_digest(manifest)=='49c471c7e0a3d8ee68e436ed25fb805d4016fa3ce717cbc2d3061c2f76fc07a1'
    for rule in manifest.methods['api'].proof['operations'].values():
        assert 'accruals' not in ApiOperation.model_validate(rule).model_dump(mode='json')
