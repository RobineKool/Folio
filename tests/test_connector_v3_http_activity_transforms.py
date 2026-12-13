"""Typed source states, explicit UTC timestamps and atomic exchange legs."""
import copy
from dataclasses import replace

import pytest

from backend.connector_v3.http_activity import ActivitySource,TRANSFORMS,events,source_time
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.errors import ConnectorError
from backend.pooled_costs import reconstruct
from tests.test_connector_v3_http_activity_pages import sample as scans,scans as receipts
from tests.test_connector_v3_http_activity import END


def sample(*,exchange=False):
    manifest,value=scans(1,kind='offset',derived=False,windowed=True)
    manifest.required_host_capabilities.append(TRANSFORMS)
    proof=manifest.methods['api'].proof;source=proof['activity']['sources'][0]
    source.update(status={'field':'status','include':[6],'exclude':[1,3,5]},fees=[{'asset':'symbol','quantity':'fee'}])
    source['asset_suffix']='';source['kind']='withdraw';source['side']=None;source['directions']=[];source['amount']=None
    source['time_format']='utc_seconds'
    fields=manifest.operations['ledger'].spec['rows']['items']['fields']
    fields['status']={'path':'status'}
    for receipt in receipts(value):
        for row in receipt['data']['response']['items']:
            row.update(symbol='TEST',status=6,time='2025-12-31 23:59:59')
    if exchange:
        for key in ('asset','quantity','kind'):source[key]=None
        source['time_format']='milliseconds';source['fees']=[]
        source['exchange']={'from_asset':'from_asset','from_quantity':'from_quantity','to_asset':'to_asset','to_quantity':'to_quantity'}
        for key in source['exchange'].values():fields[key]={'path':key}
        source['status']={'field':'status','include':['SUCCESS'],'exclude':['PROCESS','FAIL']}
        for receipt in receipts(value):
            for row in receipt['data']['response']['items']:
                row.update(time=END-1,status='SUCCESS',from_asset='USDT',from_quantity='20',to_asset='TEST',to_quantity='2')
    return manifest,value


def test_withdrawal_uses_declared_utc_seconds_and_same_asset_fee_without_guessing_timezone():
    manifest,value=sample();validate_method_proofs(manifest)
    event=verify(manifest,value).batches[0]._pooled_activity['events'][0]
    assert event['time']==END-1000 and event['asset']=='TEST' and event['kind']=='withdraw'
    assert event['fees']==[{'asset':'TEST','quantity':'0'}]
    assert reconstruct('TEST','1',[event],quote_asset='USDT').candidate_cost is None


@pytest.mark.parametrize('bad',['2025-12-31T23:59:59Z','2025-12-31 23:59:59+00:00','2025-2-31 23:59:59',
    '2025-02-31 00:00:00','2025-12-31 23:59:60','2025-12-31 23:59:59.001',True,END,END+1])
def test_time_format_is_exact_and_does_not_fall_back_to_local_time(bad):
    manifest,value=sample()
    for receipt in receipts(value):
        for row in receipt['data']['response']['items']:row['time']=bad
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('status',[1,3,5])
def test_known_nonfinancial_states_are_excluded_after_full_acquisition(status):
    manifest,value=sample()
    for receipt in receipts(value):
        for row in receipt['data']['response']['items']:row['status']=status
    audit=verify(manifest,value).batches[0]._pooled_activity
    assert audit['events']==[] and audit['sources'][0]['rows']==1


@pytest.mark.parametrize('status',[0,7,False,True,'6',None,'SUCCESS'])
def test_unknown_or_wrong_type_states_cannot_be_ignored(status):
    manifest,value=sample()
    for receipt in receipts(value):
        for row in receipt['data']['response']['items']:row['status']=status
    with pytest.raises(ConnectorError):verify(manifest,value)


def test_success_state_change_between_reads_is_not_an_empty_history():
    manifest,value=sample();row=next(r for r in receipts(value) if r['data']['response']['items'])['data']['response']['items'][0]
    row['status']=1
    with pytest.raises(ConnectorError,match='INCOMPLETE'):verify(manifest,value)


@pytest.mark.parametrize('left,right,expected',[
    ('USDT','TEST',[('TEST','buy','2','20')]),('TEST','USDT',[('TEST','sell','20','2')]),
    ('AAA','BBB',[('AAA','unsupported','20',None),('BBB','unsupported','2',None)]),
])
def test_atomic_exchange_preserves_paid_and_received_legs_without_market_valuation(left,right,expected):
    manifest,value=sample(exchange=True)
    for receipt in receipts(value):
        for row in receipt['data']['response']['items']:row.update(from_asset=left,to_asset=right)
    normalized=verify(manifest,value).batches[0]._pooled_activity['events']
    assert sorted((event['asset'],event['kind'],event['quantity'],event['amount']) for event in normalized)==expected
    if left=='USDT':assert reconstruct('TEST','2',normalized,quote_asset='USDT').candidate_cost=='20'
    if left=='AAA':
        assert len({event['id'] for event in normalized})==2
        assert reconstruct('AAA','20',normalized,quote_asset='USDT').candidate_cost is None
        assert reconstruct('BBB','2',normalized,quote_asset='USDT').candidate_cost is None


@pytest.mark.parametrize('change',[{'from_asset':'TEST'},{'from_quantity':'0'},{'to_quantity':'-1'},
    {'from_quantity':20},{'from_asset':''},{'to_asset':False},{'status':'UNKNOWN'},{'status':True}])
def test_invalid_exchange_records_are_rejected_even_if_both_reads_match(change):
    manifest,value=sample(exchange=True)
    for receipt in receipts(value):
        for row in receipt['data']['response']['items']:row.update(change)
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('bad',['capability','status_alias','status_overlap','optional_status','exchange_alias','mixed_legs','unknown_time_format'])
def test_transform_declaration_is_explicit_bounded_and_part_of_source_proof(bad):
    manifest,_=sample(exchange=True);proof=manifest.methods['api'].proof;source=proof['activity']['sources'][0]
    fields=manifest.operations['ledger'].spec['rows']['items']['fields']
    if bad=='capability':manifest.required_host_capabilities.remove(TRANSFORMS)
    elif bad=='status_alias':fields['status']['path']='fromQuantity';fields['from_quantity']['path']='fromQuantity'
    elif bad=='status_overlap':source['status']['exclude'].append('SUCCESS')
    elif bad=='optional_status':fields['status']['optional']=True
    elif bad=='exchange_alias':fields['to_quantity']['path']=fields['from_quantity']['path']
    elif bad=='mixed_legs':source['asset']='symbol'
    else:source['time_format']='local'
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)
