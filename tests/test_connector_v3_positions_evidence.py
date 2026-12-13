"""Host proof uses frozen trees and legacy expected results, never guest success."""
import copy
from dataclasses import replace

import pytest

from backend.adapters.package import read_json
from backend.connector_v3.desktop_positions import PositionProof,verify_positions
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.schema import Manifest,Result
from backend.connector_v3.runtime import RunOutput
from tests.test_connector_v3_desktop_evidence import ROOT,AT


@pytest.fixture
def evidence():
    manifest=Manifest.model_validate(read_json((ROOT/'manifest.json').read_bytes()))
    fixture=read_json((ROOT/'tests/stocks.json').read_bytes())
    expected=fixture['expected'];expected['batches'][0]['as_of']=AT
    receipts={}
    for i,item in enumerate(fixture['transcript']):
        op=next(name for name,op in manifest.operations.items()
                if op.capability==item['request']['capability'] and op.spec==item['request']['spec'])
        receipts['r'+str(i+1)]={'operation':op,**item['response'],'at':AT}
    output=RunOutput('synthetic','0'*64,'0'*64,Result.model_validate(expected).model_dump(mode='json'),receipts,False,'desktop_stocks',AT)
    return manifest.methods['desktop_stocks'].proof,manifest,output


def samples(output,op):
    return [r for r in output.receipts.values() if r['operation']==op]


def test_frozen_legacy_positions_are_rebuilt_without_complete_bit(evidence):
    spec,manifest,output=evidence
    assert all(not r['complete'] for r in output.receipts.values())
    assert verify_positions(spec,manifest,output,acquired_at=AT).batches[0].holdings[0].symbol=='SYNTH'
    validate_method_proofs(manifest)
    assert verify(manifest,output)==Result.model_validate(output.result)


@pytest.mark.parametrize('field',['quantity','price','value','cost','currency','symbol','name','note','daily','cumulative','percent','unit_cost'])
def test_guest_cannot_change_any_position_or_return(evidence,field):
    spec,manifest,output=evidence;h=output.result['batches'][0]['holdings'][0]
    if field in ('daily','cumulative','percent','unit_cost'):h['reported_returns'][field]='0'
    elif field=='currency':h[field]='SGD'
    elif field in ('symbol','name','note'):h[field]='INVENTED'
    else:h[field]='999'
    with pytest.raises(ConnectorError):verify(manifest,output)


@pytest.mark.parametrize('change',['missing_row','missing_cell','wrong_header','other_currency','quantity','cost','negative','duplicate','disabled','wrong_group','missing_table','wrong_value'])
def test_source_errors_fail_even_if_the_guest_claims_success(evidence,change):
    spec,manifest,output=evidence
    observation=samples(output,'fractional_positions')[-1]
    nodes=observation['data']['nodes']
    cells=[n for n in nodes if n.get('name')=='SYNTH'];symbol=cells[0]
    siblings=[n for n in nodes if n.get('parent')==symbol['parent']]
    if change=='missing_row':nodes[:]=[n for n in nodes if n.get('parent')!=symbol['parent']]
    if change=='missing_cell':nodes.remove(siblings[1])
    if change=='wrong_header':next(n for n in nodes if n['name']=='代码')['name']='unknown'
    if change=='other_currency':siblings[5]['name']='SGD'
    if change=='quantity':siblings[1]['name']='0.8'
    if change=='cost':siblings[7]['name']='99'
    if change=='negative':siblings[1]['name']='-1'
    if change=='duplicate':nodes.append(copy.deepcopy(symbol))
    if change=='disabled':siblings[1]['enabled']=False
    if change=='wrong_group':next(n for n in nodes if n['name'].startswith('美股碎股持仓('))['name']='美股持仓(1)'
    if change=='missing_table':nodes[:]=[n for n in nodes if n['kind']!='TableControl']
    if change=='wrong_value':siblings[6]['name']='800'
    with pytest.raises(ConnectorError):verify(manifest,output)


@pytest.mark.parametrize('change',['count','excluded','identity','missing_pair','unrefreshed','interrupted','early_final_count','incomplete_last','simulation','unbound_method','unbound_time'])
def test_incomplete_sequence_never_falls_back_to_earlier_success(evidence,change):
    spec,manifest,output=evidence
    if change in ('count','excluded'):
        nodes=samples(output,'group_counts')[-1]['data']['nodes']
        prefix='美股碎股持仓 (' if change=='count' else '港股持仓 ('
        next(n for n in nodes if n['name'].startswith(prefix))['name']=prefix+'9)'
    if change=='identity':
        next(n for n in samples(output,'fractional_positions')[-1]['data']['nodes'] if n['name'].startswith('盈立号：'))['name']='盈立号：99990002'
    if change=='missing_pair':
        del output.receipts[next(ref for ref,r in output.receipts.items() if r['operation']=='fractional_positions')]
    if change=='unrefreshed':samples(output,'refresh')[-1]['data']['performed']=False
    if change=='interrupted':
        # Initialization may refresh before the inventory count. Interrupt the
        # verified holding pair rather than an unrelated preparation refresh.
        entries=list(output.receipts.items());operation=spec['groups'][0]['operation']
        first=next(i for i,(_,r) in enumerate(entries) if r['operation']==operation)
        ref,refresh=entries[first-1]
        assert refresh['operation']==spec['refresh_operation']
        assert entries[first+1][1]['operation']==operation
        output.receipts[ref]=output.receipts.pop(ref)
    if change=='early_final_count':
        for ref,r in list(output.receipts.items()):
            if r['operation']=='group_counts':output.receipts[ref]=output.receipts.pop(ref)
    if change=='incomplete_last':
        ref=next(ref for ref,r in output.receipts.items() if r['operation']=='fractional_positions')
        output.receipts['extra']={**copy.deepcopy(output.receipts[ref]),'data':{'nodes':[]},'complete':True}
    if change=='simulation':output=replace(output,simulation=True)
    if change=='unbound_method':output=replace(output,method=None)
    if change=='unbound_time':output=replace(output,acquired_at=None)
    with pytest.raises(ConnectorError):verify(manifest,output)


@pytest.mark.parametrize('patch',[{'columns':{'symbol':0}}, {'price_rounding':'100'}, {'value_tolerance':'NaN'},
    {'identity_operation':'group_counts'}, {'name_column':9}, {'allow_first_total':False}])
def test_invalid_declarations_cannot_disable_verification(evidence,patch):
    spec,_,_=evidence;spec.update(patch)
    with pytest.raises(ValueError):PositionProof.model_validate(spec)


@pytest.mark.parametrize('patch',['target','scope','reference','capability','missing'])
def test_installation_rejects_proofs_not_bound_to_method_and_target(evidence,patch):
    spec,manifest,_=evidence
    if patch=='target':manifest.operations['fractional_positions'].spec['target']['title']='Other app'
    if patch=='scope':manifest.methods['desktop_stocks'].scopes=['desktop_usd_cash']
    if patch=='reference':manifest.methods['desktop_stocks'].operations.remove('group_counts')
    if patch=='capability':manifest.operations['group_counts'].capability='file.read_text'
    if patch=='missing':manifest.methods['desktop_stocks'].proof=None
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)
