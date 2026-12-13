"""Independent proof against frozen synthetic trees; no broker or native app."""
import copy
from dataclasses import replace
from pathlib import Path
import pytest

from backend.adapters.package import read_json
from backend.connector_v3.schema import Manifest,Result
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.desktop_evidence import BalanceProof,verify_balances
from backend.connector_v3.errors import ConnectorError

ROOT=Path(__file__).parents[1]/'backend/connector_v3/packages/usmart'
AT='2026-01-01T00:00:00+00:00'


@pytest.fixture
def evidence():
    manifest=Manifest.model_validate(read_json((ROOT/'manifest.json').read_bytes()))
    fixture=read_json((ROOT/'tests/cash.json').read_bytes())
    expected=fixture['expected'];expected['batches'][0]['as_of']=AT
    receipts={}
    for n,item in enumerate(fixture['transcript']):
        operation=next(name for name,op in manifest.operations.items()
            if op.capability==item['request']['capability'] and op.spec==item['request']['spec'])
        receipts['r'+str(n+1)]={'operation':operation,**item['response'],'at':AT}
    spec={'kind':'desktop_balances','scope':'desktop_usd_cash','identity_operation':'home','observation_operation':'trade',
        'identity':{'prefixes':['盈立号：','盈立号:']},'start':{'kind':'TextControl','name':'美股资产'},
        'end':{'kind':'TextControl','name':'证券交易'},'headers':['美股资产','资产总览','(美元)'],
        'fields':{'net':'净资产','stock':'股票市值','long':'多头市值','short':'空头市值',
            'frozen':'冻结资金','available':'可用现金','withdrawable':'可取现金'},
        'components':['available','frozen'],'crosscheck':{'net':1,'stock':-1},'zeros':['short'],
        'equal_pairs':[['stock','long']],'tolerance':'0.03','equal_tolerance':'0.02','currency':'USD','name':'美元现金',
        'note':expected['batches'][0]['holdings'][0]['note'],'warnings':expected['batches'][0]['warnings']}
    output=RunOutput('synthetic','0'*64,'0'*64,Result.model_validate(expected).model_dump(mode='json'),receipts,False)
    return spec,manifest,output


def test_host_reconstructs_cash_from_two_final_panels_and_independent_account_reads(evidence):
    spec,manifest,output=evidence
    result=verify_balances(spec,manifest,output,acquired_at=AT)
    assert result.batches[0].holdings[0].value=='28.00'
    assert all(not r['complete'] for r in output.receipts.values())


@pytest.mark.parametrize('tamper',['value','quantity','date','identity','scope','currency','note','warning','evidence','simulation'])
def test_guest_cannot_invent_or_remove_source_evidence(evidence,tamper):
    spec,manifest,output=evidence;b=output.result['batches'][0];h=b['holdings'][0]
    if tamper=='value':h['value']='29';b['totals']['USD']='29'
    if tamper=='quantity':h['quantity']='29'
    if tamper=='date':b['as_of']='2025-01-01T00:00:00Z'
    if tamper=='identity':output.result['identity']['value']='99990002'
    if tamper=='scope':b['scope']='other'
    if tamper=='currency':h['currency']='SGD';b['totals']={'SGD':'28.00'}
    if tamper=='note':h['note']='Different basis'
    if tamper=='warning':b['warnings']=[]
    if tamper=='evidence':b['evidence']=b['evidence'][:-1]
    if tamper=='simulation':output=replace(output,simulation=True)
    with pytest.raises(ConnectorError):verify_balances(spec,manifest,output,acquired_at=AT)


def final_panels(output):
    return [r['data']['nodes'] for r in output.receipts.values() if r['operation']=='trade'][-2:]


@pytest.mark.parametrize('declared',[False,True])
def test_quote_changes_only_allowed_when_explicit_and_each_observation_reconciles(evidence,declared):
    from decimal import Decimal
    spec,manifest,output=evidence;nodes=final_panels(output)[-1]
    if declared:spec['variable_fields']=['net','stock','long']
    for field in ('净资产','股票市值','多头市值'):
        i=next(i for i,n in enumerate(nodes) if n['name']==field)
        nodes[i+1]['name']=str(Decimal(nodes[i+1]['name'])+Decimal('1.23'))
    if declared:assert verify_balances(spec,manifest,output,acquired_at=AT)
    else:
        with pytest.raises(ConnectorError):verify_balances(spec,manifest,output,acquired_at=AT)


@pytest.mark.parametrize('change',['available','frozen','withdrawable','net','long','identity'])
def test_variable_valuations_do_not_allow_cash_changes_or_broken_crosschecks(evidence,change):
    from decimal import Decimal
    spec,manifest,output=evidence;spec['variable_fields']=['net','stock','long']
    nodes=final_panels(output)[-1]
    if change=='identity':
        nodes=[r['data']['nodes'] for r in output.receipts.values() if r['operation']=='home'][-1]
        next(n for n in nodes if n['name'].startswith('盈立号：'))['name']='盈立号：99990002'
    else:
        i=next(i for i,n in enumerate(nodes) if n['name']==spec['fields'][change])
        nodes[i+1]['name']=str(Decimal(nodes[i+1]['name'])+1)
        if change in ('available','frozen'):
            i=next(i for i,n in enumerate(nodes) if n['name']=='净资产')
            nodes[i+1]['name']=str(Decimal(nodes[i+1]['name'])+1)
    with pytest.raises(ConnectorError):verify_balances(spec,manifest,output,acquired_at=AT)


@pytest.mark.parametrize('change',['missing','duplicate','amount','negative','short','currency','total','loading','hidden','swapped_bounds'])
def test_incomplete_or_wrong_final_observation_does_not_fall_back_to_old_success(evidence,change):
    spec,manifest,output=evidence;nodes=final_panels(output)[-1]
    position=next(i for i,n in enumerate(nodes) if n['name']=='可用现金')
    if change=='missing':nodes.pop(position+1)
    if change=='duplicate':nodes.insert(position,copy.deepcopy(nodes[position]))
    if change=='amount':nodes[position+1]['name']='27.50'
    if change=='negative':nodes[position+1]['name']='-1'
    if change=='short':nodes[next(i for i,n in enumerate(nodes) if n['name']=='空头市值')+1]['name']='1'
    if change=='currency':next(n for n in nodes if n['name']=='(美元)')['name']='(新元)'
    if change=='total':nodes[next(i for i,n in enumerate(nodes) if n['name']=='净资产')+1]['name']='999'
    if change=='loading':nodes[position+1]['name']='--'
    if change=='hidden':nodes[position+1]['offscreen']=True
    if change=='swapped_bounds':nodes.reverse()
    with pytest.raises(ConnectorError):verify_balances(spec,manifest,output,acquired_at=AT)


def test_same_changed_total_on_both_reads_still_needs_independent_reconciliation(evidence):
    spec,manifest,output=evidence
    for nodes in final_panels(output):
        index=next(i for i,n in enumerate(nodes) if n['name']=='可用现金');nodes[index+1]['name']='29.50'
    b=output.result['batches'][0];b['totals']['USD']='32.00'
    b['holdings'][0].update(value='32.00',quantity='32.00')
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify_balances(spec,manifest,output,acquired_at=AT)


@pytest.mark.parametrize('change',['changed','missing','duplicate','late_start'])
def test_account_must_bracket_the_two_balance_readings(evidence,change):
    spec,manifest,output=evidence
    refs=[ref for ref,r in output.receipts.items() if r['operation']=='home']
    nodes=output.receipts[refs[-1]]['data']['nodes']
    index=next(i for i,n in enumerate(nodes) if n['name'].startswith('盈立号：'))
    if change=='changed':nodes[index]['name']='盈立号：99990002'
    if change=='missing':nodes.pop(index)
    if change=='duplicate':nodes.append(copy.deepcopy(nodes[index]))
    if change=='late_start':output.receipts[refs[0]]=output.receipts.pop(refs[0])
    with pytest.raises(ConnectorError,match='IDENTITY'):verify_balances(spec,manifest,output,acquired_at=AT)


@pytest.mark.parametrize('change',[
    {'crosscheck':{'available':1,'frozen':1}}, {'components':['available','available']},
    {'crosscheck':{'invented':1}}, {'tolerance':'NaN'}, {'tolerance':'1000000'},
    {'equal_pairs':[['stock','stock']]}, {'identity_operation':'trade'},
    {'variable_fields':['available']}, {'variable_fields':['frozen']}, {'variable_fields':['short']},
    {'variable_fields':['withdrawable']}, {'variable_fields':['unknown']}, {'variable_fields':['net','net']},
])
def test_declarations_cannot_turn_the_crosscheck_into_a_tautology(evidence,change):
    spec,_,_=evidence;spec.update(change)
    with pytest.raises(ValueError):BalanceProof.model_validate(spec)


def test_complete_flag_does_not_replace_missing_observations(evidence):
    spec,manifest,output=evidence
    for ref,receipt in list(output.receipts.items()):
        receipt['complete']=True
        if receipt['operation']=='trade':del output.receipts[ref]
    with pytest.raises(ConnectorError):verify_balances(spec,manifest,output,acquired_at=AT)
