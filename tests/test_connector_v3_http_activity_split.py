"""Explicit more-data responses need complete disjoint children, not a shortcut."""
import copy
from dataclasses import replace

import pytest

from backend.adapters.package import canonical,digest
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.http_activity_split import CAPABILITY
from backend.connector_v3.http_activity import intervals
from backend.connector_v3.http_evidence import HttpPortfolioProof
from backend.connector_v3.schema import Manifest
from tests.test_connector_v3_http_activity import sample as activity,END,AT


def sample(count=7,*,size=2):
    old,value=activity(windowed=True);raw=old.model_dump(mode='json');raw['id']='dev.independent.activity_split'
    raw['required_host_capabilities'].append(CAPABILITY)
    proof=raw['methods']['api']['proof'];rule=proof['operations']['ledger'];rule.pop('numbered_pages');rule['max_pages']=1
    rule['split_windows']={'more_field':'more','size_parameter':'limit','start_field':'start','end_field':'end','limit_field':'limit'}
    operation=raw['operations']['ledger'];operation['parameters'].pop('page');operation['spec']['parameters'].pop('current')
    operation['spec']['constants']={'limit':size}
    operation['spec']['fields']={key:{'path':key} for key in ('more','start','end','limit')}
    manifest=Manifest.model_validate(raw);parsed=HttpPortfolioProof.model_validate(proof)
    original=list(value.receipts.values());identity=copy.deepcopy(original[0]);fund=copy.deepcopy(next(r for r in original if r['operation']=='fund'))
    rows=[dict(symbol='TESTUSDT',id=i,time=END-86400000+(i+1)*86400000//(count+1),qty='1',amount='10',side=True,
        fee='0',fee_asset='TEST') for i in range(count)]
    all_receipts=[identity];last=None
    for _ in range(2):
        refs=['r'+str(len(all_receipts)+1)];all_receipts.append(copy.deepcopy(fund))
        for start,stop in intervals(parsed.activity,parsed.operations['ledger'].activity_windows,END):
            queue=[(start,stop)]
            while queue:
                left,right=queue.pop();selected=[row for row in rows if left<=row['time']<=right]
                data={'items':selected[:size],'more':len(selected)>size,'start':left,'end':right,'limit':size}
                refs.append('r'+str(len(all_receipts)+1))
                all_receipts.append({'operation':'ledger','arguments':{'start':left,'end':right},'data':{'response':copy.deepcopy(data),
                    'response_hash':digest(canonical(data))},'complete':False,'empty':False,'at':AT})
                if data['more']:
                    mid=(left+right)//2;queue.extend([(mid+1,right),(left,mid)])
        last=refs
    all_receipts.append(copy.deepcopy(identity));result=copy.deepcopy(value.result)
    result['identity']['evidence']=['r1','r'+str(len(all_receipts))];result['batches'][0]['evidence']=last
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(all_receipts)})


def scans(value):return [r for r in value.receipts.values() if r['operation']=='ledger']


@pytest.mark.parametrize('count',[0,1,2,3,4,7,13])
@pytest.mark.parametrize('size',[1,2,5])
def test_parent_truncation_is_not_imported_and_complete_children_are_counted_once(count,size):
    manifest,value=sample(count,size=size);validate_method_proofs(manifest)
    audit=verify(manifest,value).batches[0]._pooled_activity
    assert len(audit['events'])==count and len({event['id'] for event in audit['events']})==count
    source=audit['sources'][0]
    assert source['rows']==count and source['scanned_rows']>=count
    if count>size:assert source['scanned_rows']>count


@pytest.mark.parametrize('bad',['missing_child','skip_parent','wrong_start','wrong_end','wrong_limit','limit_type','more_type',
    'row_outside_window','change_parent_only','bad_parent_quantity','parent_status_change','extra_child','children_omit_parent'])
def test_incomplete_splits_cannot_be_proved_by_a_normal_inventory_result(bad):
    manifest,value=sample();source=scans(value);parent=source[0]
    if bad=='missing_child':value.receipts.pop(next(ref for ref,r in value.receipts.items() if r is source[1]))
    elif bad=='skip_parent':parent['data']['response']['more']=False
    elif bad=='wrong_start':source[1]['arguments']['start']+=1
    elif bad=='wrong_end':source[1]['data']['response']['end']-=1
    elif bad=='wrong_limit':source[1]['data']['response']['limit']=999
    elif bad=='limit_type':parent['data']['response']['limit']='2'
    elif bad=='more_type':parent['data']['response']['more']=1
    elif bad=='row_outside_window':source[1]['data']['response']['items'][0]['time']=END+1
    elif bad=='change_parent_only':parent['data']['response']['items'][0]['fee']='0.01'
    elif bad=='bad_parent_quantity':
        for receipt in source:
            if receipt['data']['response']['more']:receipt['data']['response']['items'][0]['qty']='-1'
    elif bad=='parent_status_change':
        for receipt in source:
            if receipt['data']['response']['more']:receipt['data']['response']['items'][0]['qty']='2'
    elif bad=='children_omit_parent':
        for receipt in source:
            if not receipt['data']['response']['more']:
                receipt['data']['response']['items']=[row for row in receipt['data']['response']['items'] if row['id']!=0]
    else:value.receipts['r100']=copy.deepcopy(parent)
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('bad',['capability','no_window','cursor','page','scan','extra_argument','missing_more','optional_more',
    'same_echo','bad_size','unbounded_time','bad_depth','zero_requests','query','conditional_guard'])
def test_split_contract_is_fixed_and_does_not_add_hidden_requests(bad):
    manifest,_=sample();proof=manifest.methods['api'].proof;rule=proof['operations']['ledger'];op=manifest.operations['ledger'];split=rule['split_windows']
    if bad=='capability':manifest.required_host_capabilities.remove(CAPABILITY)
    elif bad=='no_window':rule.pop('activity_windows')
    elif bad=='cursor':rule.update(cursor_field='cursor',cursor_argument='cursor')
    elif bad=='page':rule['numbered_pages']={'argument':'page','total_field':'total','size_parameter':'limit'}
    elif bad=='scan':rule['scan_pages']={'argument':'cursor','size_parameter':'limit','kind':'offset'}
    elif bad=='extra_argument':op.spec['parameters']['symbol']='symbol'
    elif bad=='missing_more':op.spec['fields'].pop('more')
    elif bad=='optional_more':op.spec['fields']['more']['optional']=True
    elif bad=='same_echo':split['end_field']='start'
    elif bad=='bad_size':op.spec['constants']['limit']=1001
    elif bad=='unbounded_time':op.parameters['start'].maximum=2147483647
    elif bad=='bad_depth':split['max_depth']=21
    elif bad=='zero_requests':split['max_requests']=0
    elif bad=='query':rule['for_each']={'argument':'pair'}
    else:proof['operations']['fund']['checks'].append({'field':'f1','kind':'one_of','values':[0],
        'when_operation':'ledger','when_field':'more','when_values':[False]})
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


def test_depth_and_request_limits_are_failures_not_partial_completion():
    for key,value in [('max_depth',0),('max_requests',1)]:
        manifest,output=sample();manifest.methods['api'].proof['operations']['ledger']['split_windows'][key]=value
        with pytest.raises(ConnectorError):verify(manifest,output)


def test_initial_window_count_is_bounded_before_recursion():
    manifest,value=sample();proof=manifest.methods['api'].proof
    proof['activity']['lookback_days']=1;proof['operations']['ledger']['activity_windows']['seconds']=1
    # More than 90 initial windows is rejected before any unbounded recursion.
    with pytest.raises(ConnectorError,match='LIMIT'):verify(manifest,value)


def test_same_millisecond_overflow_stops_at_the_depth_limit_without_a_partial_result():
    from backend.connector_v3.http_activity_split import collect
    manifest,value=sample();proof=HttpPortfolioProof.model_validate(manifest.methods['api'].proof)
    calls=[];host_receipts={}
    rows=[dict(symbol='TESTUSDT',id=i,time=END-1,qty='1',amount='10',side=True,fee='0',fee_asset='TEST') for i in range(3)]
    def take(name,arguments):
        calls.append(arguments);ref='r'+str(len(calls));host_receipts[ref]={'at':AT}
        selected=[row for row in rows if arguments['start']<=row['time']<=arguments['end']]
        return ref,{'items':selected[:2],'more':len(selected)>2,'start':arguments['start'],'end':arguments['end'],'limit':2}
    with pytest.raises(ConnectorError,match='INCOMPLETE'):
        collect('ledger',proof.operations['ledger'],proof,manifest,{},take=take,subject='123456',
            receipts=host_receipts,acquired_at=AT,budget=lambda:None)
    assert len(calls)<=41
