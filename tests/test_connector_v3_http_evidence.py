"""API evidence cannot be replaced by a connector's completeness assertions."""
import copy
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path

import pytest

from backend.adapters.package import read_json, canonical
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.schema import Manifest
from backend.connector_v3.evidence import verify, validate_method_proofs
from backend.connector_v3.errors import ConnectorError

PACKAGE=Path(__file__).parents[1]/'backend/connector_v3/packages/bybit'


def output(name='all'):
    manifest=Manifest.model_validate(read_json((PACKAGE/'manifest.json').read_bytes()))
    fixture=read_json((PACKAGE/'tests'/f'{name}.json').read_bytes())
    at=datetime.now(timezone.utc).isoformat()
    result=copy.deepcopy(fixture['expected'])
    for batch in result['batches']:batch['as_of']=at
    receipts={'r'+str(i+1):{'operation':next(n for n,op in manifest.operations.items()
        if op.spec==step['request']['spec']), 'arguments':step['request']['arguments'],
        'data':step['response']['data'],'complete':False,'empty':False,'at':at}
        for i,step in enumerate(fixture['transcript'])}
    return manifest,RunOutput('synthetic','a'*64,'b'*64,result,receipts,False,'api',at)


@pytest.mark.parametrize('name',['all','fund','empty'])
def test_host_reconstructs_frozen_quantity_baseline_including_complete_empty(name):
    manifest,value=output(name)
    validate_method_proofs(manifest)
    result=verify(manifest,value)
    assert result.identity.value=='123456'
    balances={b.scope:{h.symbol:h.quantity for h in b.holdings} for b in result.batches}
    expected={'fund':{'USDT':'100'},'unified':{'BTC':'0.2'},'earn_flexible':{'USDT':'250'},'earn_onchain':{'ETH':'1.2'}}
    assert balances==({'fund':{}} if name=='empty' else {'fund':expected['fund']} if name=='fund' else expected)


@pytest.mark.parametrize('change',[
    'quantity','identity','date','empty','omit_scope_evidence','omit_identity_evidence',
    'first_round_changed','missing_receipt','extra_receipt','reorder_receipts','different_cursor',
    'duplicate_row','cross_account','wrong_read_only','nonzero_debt','frozen_product',
    'lst_product','pending_product','derivative_position','unknown_settlement','nonterminal_cursor',
])
def test_tampered_incomplete_or_unsafe_acquisition_rejected(change):
    manifest,value=output();receipts=value.receipts;result=value.result
    def find(operation):return next(r for r in receipts.values() if r['operation']==operation)['data']['response']
    if change=='quantity':result['batches'][0]['holdings'][0]['quantity']='999'
    elif change=='identity':result['identity']['value']='OTHER-ACCOUNT'
    elif change=='date':result['batches'][0]['as_of']='2025-01-01T00:00:00Z'
    elif change=='empty':result['batches'][0]['holdings']=[];result['batches'][0]['empty_evidence']=result['batches'][0]['evidence'][-1]
    elif change=='omit_scope_evidence':result['batches'][1]['evidence']=result['batches'][1]['evidence'][:1]
    elif change=='omit_identity_evidence':result['identity']['evidence']=result['identity']['evidence'][:1]
    elif change=='first_round_changed':find('fund')['items'][0]['quantity']='101'
    elif change=='missing_receipt':receipts.pop('r2')
    elif change=='extra_receipt':receipts['r100']=copy.deepcopy(receipts['r2'])
    elif change=='reorder_receipts':value=replace(value,receipts=dict(reversed(list(receipts.items()))))
    elif change=='different_cursor':next(r for r in receipts.values() if r['operation']=='linear_catalog')['arguments']['cursor']='UNREQUESTED'
    elif change=='duplicate_row':find('fund')['items']*=2
    elif change=='cross_account':find('fund')['f2']='OTHER'
    elif change=='wrong_read_only':find('identity')['read_only']=0
    elif change=='nonzero_debt':find('unified')['items'][0]['f2']='1'
    elif change=='frozen_product':find('earn_flexible')['items'][0]['f3']=1
    elif change=='lst_product':find('onchain_products')['items'][0]['swap']='bbETH'
    elif change=='pending_product':find('earn_onchain')['items'][0]['f5']='Processing'
    elif change=='derivative_position':find('positions_option')['items']=[{'symbol':'DEMO','size':'1'}]
    elif change=='unknown_settlement':find('linear_catalog')['items'][0]['settle']='NEW'
    elif change=='nonterminal_cursor':find('linear_catalog')['cursor']='MISSING-NEXT-PAGE'
    repeat_changes={'nonzero_debt':'unified','frozen_product':'earn_flexible','lst_product':'onchain_products',
        'pending_product':'earn_onchain','derivative_position':'positions_option','unknown_settlement':'linear_catalog','duplicate_row':'fund'}
    if change in repeat_changes:
        op=repeat_changes[change];first=copy.deepcopy(find(op))
        for receipt in receipts.values():
            if receipt['operation']==op:receipt['data']['response']=copy.deepcopy(first)
    with pytest.raises(ConnectorError):verify(manifest,value)


def test_publisher_cannot_replace_proof_or_use_wrong_operation_kind():
    manifest,value=output()
    manifest.methods['api'].proof['identity_operation']='fund'
    with pytest.raises(ConnectorError):verify(manifest,value)
    manifest,value=output();manifest.operations['fund'].capability='file.read_text'
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


def test_simulation_cannot_be_committed_even_with_matching_observations():
    manifest,value=output()
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,replace(value,simulation=True))


def test_api_evidence_checks_deadline_and_cancellation_before_reconstruction():
    import threading,time
    manifest,value=output();cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):verify(manifest,value,cancel=cancel)
    with pytest.raises(ConnectorError,match='TIMEOUT'):verify(manifest,replace(value,deadline=time.monotonic()-1))


def test_paired_market_valuation_can_change_without_changing_inventory():
    manifest,value=output()
    first=next(r for r in value.receipts.values() if r['operation']=='unified')['data']['response']
    first['f6']=first['f7']='9000'
    assert verify(manifest,value).batches


@pytest.mark.parametrize('change',['unreconciled','margin','quantity','account_mode'])
def test_valuation_exception_never_hides_amount_debt_or_account_changes(change):
    manifest,value=output()
    first=next(r for r in value.receipts.values() if r['operation']=='unified')['data']['response']
    first['f6']=first['f7']='9000'
    if change=='unreconciled':first['f6']='8999'
    elif change=='margin':first['f4']='1'
    elif change=='quantity':first['items'][0]['quantity']='0.3'
    else:next(r for r in value.receipts.values() if r['operation']=='account')['data']['response']['mode']='ISOLATED_MARGIN'
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('change',[
    'none','numeric_zero','missing','null','whitespace','malformed','nonzero','blank_borrow',
    'spot_debt','equity','position_margin','derivative','cross','changed_between_reads',
])
def test_host_independently_checks_isolated_interest_and_spot_evidence(change):
    manifest,value=output('isolated-empty-interest')
    spec=manifest.operations['unified'].spec['rows']['items']['fields']
    alias={field['path']:key for key,field in spec.items()}
    for receipt in value.receipts.values():
        data=receipt['data']['response']
        if receipt['operation']=='unified':
            coin=data['items'][0]
            if change=='missing':coin.pop(alias['accruedInterest'])
            if change in ('numeric_zero','null','whitespace','malformed','nonzero'):
                coin[alias['accruedInterest']]={'numeric_zero':'0.'+'0'*70,'null':None,
                    'whitespace':' ','malformed':'0e0','nonzero':'0.00000001'}[change]
            if change=='blank_borrow':coin[alias['borrowAmount']]=''
            if change=='spot_debt':coin[alias['spotBorrow']]='1'
            if change=='equity':coin[alias['equity']]='0.3'
            if change=='position_margin':coin[alias['totalPositionIM']]='1'
        if change=='derivative' and receipt['operation']=='positions_option':
            data['items']=[{'symbol':'DEMO','size':'1'}]
        if change=='cross' and receipt['operation']=='account':
            data['mode']='REGULAR_MARGIN'
        if change=='cross' and receipt['operation']=='unified':
            # Supply valid cross-margin totals so only the interest guard can fail.
            for key,field in manifest.operations['unified'].spec['fields'].items():
                if field['path'].endswith(('.totalInitialMargin','.totalMaintenanceMargin')):data[key]='0'
    if change=='changed_between_reads':
        first=next(r for r in value.receipts.values() if r['operation']=='unified')
        first['data']['response']['items'][0][alias['accruedInterest']]='0'
    if change in ('none','numeric_zero'):
        result=verify(manifest,value)
        assert [(h.symbol,h.quantity) for h in result.batches[0].holdings]==[('BTC','0.2')]
    else:
        with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('change',['capability','unconditional','self_control','optional','missing_control'])
def test_conditional_empty_requires_a_declared_independent_mode_and_mandatory_field(change):
    manifest,_=output('isolated-empty-interest')
    rule=manifest.methods['api'].proof['operations']['unified']
    guard=next(c for c in rule['row_checks'] if c['kind']=='zero_or_empty')
    if change=='capability':manifest.required_host_capabilities.remove('http.conditional_empty.v1')
    elif change=='unconditional':guard.update(when_operation=None,when_field='',when_values=[])
    elif change=='self_control':guard['when_operation']='unified'
    elif change=='optional':manifest.operations['unified'].spec['rows']['items']['fields'][guard['field']]['optional']=True
    else:guard['when_field']='unknown'
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


@pytest.mark.parametrize('change',['half_pair','self_pair','zero_field','cursor','subject','guard_control','missing_capability'])
def test_variable_metadata_declaration_is_limited_to_reconciled_scalars(change):
    manifest,_=output();proof=manifest.methods['api'].proof;rule=proof['operations']['unified']
    if change=='half_pair':rule['variable_fields']=['f6']
    elif change=='self_pair':
        rule['variable_fields']=['f6'];rule['checks']=[c for c in rule['checks'] if c['kind']!='equal_decimal']
        rule['checks'].append({'field':'f6','kind':'equal_decimal','other':'f6'})
    elif change=='zero_field':rule['variable_fields']=['f3']
    elif change=='cursor':proof['operations']['linear_catalog']['variable_fields']=['cursor']
    elif change=='subject':rule['subject']='f6'
    elif change=='guard_control':
        proof['operations']['account']['checks'].append({'field':'mode','kind':'one_of','values':['REGULAR_MARGIN'],
            'when_operation':'unified','when_field':'f6','when_values':['10000']})
    else:manifest.required_host_capabilities.remove('http.variable_fields.v1')
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)
