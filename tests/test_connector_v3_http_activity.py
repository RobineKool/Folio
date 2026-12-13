"""Host-reconstructed activity, using synthetic Binance-shaped trade fields."""
import copy
import math
from dataclasses import replace

import pytest

from backend.adapters.package import canonical,digest
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.http_activity import CAPABILITY,ActivitySource,HttpActivity,events,intervals
from backend.connector_v3.http_evidence import HttpPortfolioProof
from backend.connector_v3.position_reconstruction import milliseconds
from backend.connector_v3.schema import Manifest
from backend.pooled_costs import reconstruct
from tests.test_connector_v3_http_numbered_pages import sample as numbered,AT

END=milliseconds(AT)
ALIASES={'quoteQty':'amount','isBuyer':'side','commission':'fee','commissionAsset':'fee_asset'}


def sample(rows=None,*,windowed=False,occurrences=False):
    old,value=numbered(total=1);raw=old.model_dump(mode='json')
    raw['id']='dev.independent.activity';raw['required_host_capabilities'].append(CAPABILITY)
    method=raw['methods']['api'];method['operations'].append('ledger')
    proof=method['proof'];proof['scopes']['fund']['evidence'].append('ledger')
    operation=copy.deepcopy(raw['operations']['fund']);operation['spec'].update(path='/v1/ledger')
    operation['spec']['fields']={'total':{'path':'total'},'page':{'path':'page'}}
    operation['spec']['rows']['items']['fields']={ALIASES.get(key,key):{'path':key} for key in
        ('symbol','id','time','qty','quoteQty','isBuyer','commission','commissionAsset')}
    for key in ('amount','fee','fee_asset'):operation['spec']['rows']['items']['fields'][key]['optional']=True
    raw['operations']['ledger']=operation
    rule={'rows':'items','unique':[] if occurrences else ['id'],'max_pages':4,
        'numbered_pages':{'argument':'page','total_field':'total','page_field':'page','size_parameter':'size'}}
    proof['operations']['ledger']=rule
    source={'operation':'ledger','namespace':'spot','id':[] if occurrences else ['id'],'occurrences':occurrences,
        'asset':'symbol','asset_suffix':'USDT','time':'time','quantity':'qty','amount':'amount',
        'side':'side','directions':[{'value':True,'kind':'buy'},{'value':False,'kind':'sell'}],
        'fees':[{'asset':'fee_asset','quantity':'fee'}]}
    proof['activity']={'scopes':['fund'],'quote_asset':'USDT','lookback_days':1,'sources':[source]}
    if windowed:
        rule['activity_windows']={'start_argument':'start','end_argument':'end','seconds':86400}
        for key in ('start','end'):
            operation['parameters'][key]={'label':key,'type':'integer','required':True,'minimum':0,'maximum':9007199254740991}
        operation['spec']['parameters'].update(startTime='start',endTime='end')
    manifest=Manifest.model_validate(raw)
    rows=copy.deepcopy(rows) if rows is not None else [dict(symbol='TESTUSDT',id=7,time=END-1,qty='2',quoteQty='10',
        isBuyer=True,commission='0.02',commissionAsset='TEST')]
    rows=[{ALIASES.get(key,key):value for key,value in row.items()} for row in rows]
    bounds=intervals(HttpActivity.model_validate(proof['activity']),
        HttpPortfolioProof.model_validate(proof).operations['ledger'].activity_windows,END)
    original=list(value.receipts.values());receipts=[copy.deepcopy(original[0])];refs=[]
    for run in range(2):
        run_refs=['r'+str(len(receipts)+1)];receipts.append(copy.deepcopy(original[run+1]))
        for interval in bounds:
            selected=[row for row in rows if interval is None or interval[0]<=row['time']<=interval[1]]
            for page in range(max(1,math.ceil(len(selected)/2))):
                response={'total':len(selected),'page':page+1,'items':selected[page*2:(page+1)*2]}
                arguments={'page':page+1}
                if interval:arguments.update(start=interval[0],end=interval[1])
                run_refs.append('r'+str(len(receipts)+1))
                receipts.append({'operation':'ledger','arguments':arguments,'data':{'response':copy.deepcopy(response),
                    'response_hash':digest(canonical(response))},'complete':False,'empty':False,'at':AT})
        refs.append(run_refs)
    receipts.append(copy.deepcopy(original[-1]));result=copy.deepcopy(value.result)
    result['identity']['evidence']=['r1','r'+str(len(receipts))];result['batches'][0]['evidence']=refs[1]
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)})


def ledger_receipts(value):return [r for r in value.receipts.values() if r['operation']=='ledger']


@pytest.mark.parametrize('windowed',[False,True])
def test_complete_sources_are_rebuilt_by_host_with_known_fee_and_no_guest_cost_claim(windowed):
    manifest,value=sample(windowed=windowed);validate_method_proofs(manifest)
    result=verify(manifest,value);batch=result.batches[0];audit=batch._pooled_activity
    assert 'pooled_activity' not in batch.model_dump(mode='json') and batch.cost_activity is None
    assert audit['quote_asset']=='USDT' and audit['window']=={'start':END-86400000,'end':END}
    assert audit['sources'][0]['rows']==1 and audit['sources'][0]['namespace']=='spot'
    assert all(len(item['sha256'])==64 and item['at']==AT for item in audit['sources'][0]['observations'])
    event=audit['events'][0]
    assert event['asset']=='TEST' and event['fees']==[{'asset':'TEST','quantity':'0.02'}]
    assert reconstruct('TEST','1.98',audit['events'],quote_asset='USDT').candidate_cost=='10'
    # Interpretation stays private and is never accepted as a wire assertion.
    value.result['batches'][0]['pooled_activity']=audit
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('field',['commission','commissionAsset','quoteQty'])
def test_missing_optional_fee_or_amount_remains_unknown(field):
    manifest,value=sample()
    for receipt in ledger_receipts(value):receipt['data']['response']['items'][0].pop(ALIASES[field])
    audit=verify(manifest,value).batches[0]._pooled_activity
    event=audit['events'][0]
    if field=='quoteQty':assert event['amount'] is None
    else:assert event['fees'] is None
    assert reconstruct('TEST','1.98',audit['events'],quote_asset='USDT').candidate_cost is None


@pytest.mark.parametrize('bad',['fee','quantity','side','time','empty','missing_page','extra_page','arguments','account'])
def test_changed_or_incomplete_sources_cannot_hide_behind_a_normal_inventory_candidate(bad):
    manifest,value=sample(windowed=True);receipts=ledger_receipts(value)
    nonempty=next(r for r in receipts if r['data']['response']['items'])
    row=nonempty['data']['response']['items'][0]
    if bad=='fee':row['fee']='0.01'
    elif bad=='quantity':row['qty']='9'
    elif bad=='side':row['side']=False
    elif bad=='time':row['time']=END+1
    elif bad=='empty':nonempty['data']['response']['items']=[]
    elif bad=='missing_page':value.receipts.pop(next(ref for ref,r in value.receipts.items() if r is nonempty))
    elif bad=='extra_page':value.receipts['r100']=copy.deepcopy(nonempty)
    elif bad=='arguments':nonempty['arguments']['start']+=1
    else:list(value.receipts.values())[-1]['data']['response'][manifest.methods['api'].proof['identity_field']]='OTHER'
    with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('bad',['missing_capability','public','scope_dependency','identity','fee_alias','quantity_alias',
    'side_alias','window_unbound','window_alias','duplicate_namespace','duplicate_wire','invented_kind','foreign_auth'])
def test_installation_rejects_ambiguous_or_unauthorized_source_declarations(bad):
    manifest,_=sample();proof=manifest.methods['api'].proof;source=proof['activity']['sources'][0]
    operation=manifest.operations['ledger'];fields=operation.spec['rows']['items']['fields']
    if bad=='missing_capability':manifest.required_host_capabilities.remove(CAPABILITY)
    elif bad=='public':operation.spec['auth']={'kind':'none'}
    elif bad=='scope_dependency':proof['scopes']['fund']['evidence'].remove('ledger')
    elif bad=='identity':source['id']=['time']
    elif bad=='fee_alias':fields['fee']['path']='qty'
    elif bad=='quantity_alias':fields['qty']['path']='symbol'
    elif bad=='side_alias':fields['side']['path']='time'
    elif bad=='window_unbound':proof.pop('activity');proof['operations']['ledger']['activity_windows']={'start_argument':'start','end_argument':'end','seconds':86400}
    elif bad=='window_alias':proof['operations']['ledger']['activity_windows']={'start_argument':'page','end_argument':'page','seconds':86400}
    elif bad=='duplicate_namespace':proof['activity']['sources'].append(copy.deepcopy(source))
    elif bad=='duplicate_wire':
        manifest.operations['ledger2']=operation.model_copy(deep=True);manifest.methods['api'].operations.append('ledger2')
        proof['operations']['ledger2']=copy.deepcopy(proof['operations']['ledger']);proof['scopes']['fund']['evidence'].append('ledger2')
        proof['activity']['sources'].append({**source,'operation':'ledger2','namespace':'other'})
    elif bad=='invented_kind':source['directions'][0]['kind']='purchase'
    else:operation.spec['origin']='https://unrelated.example'
    with pytest.raises(ConnectorError):validate_method_proofs(manifest)


def test_occurrence_identity_preserves_legitimate_identical_rows_and_survives_page_reordering():
    rows=[dict(symbol='TESTUSDT',id=i,time=END-1,qty='1',quoteQty='10',isBuyer=True,commission='0',commissionAsset='TEST') for i in [7,7,9]]
    manifest,value=sample(rows,occurrences=True);first=verify(manifest,value).batches[0]._pooled_activity['events']
    assert len(first)==3 and len({e['id'] for e in first})==3
    for receipt in ledger_receipts(value):receipt['data']['response']['items'].reverse()
    assert verify(manifest,value).batches[0]._pooled_activity['events']==first
    manifest,_=sample();source=ActivitySource.model_validate(manifest.methods['api'].proof['activity']['sources'][0])
    row={ALIASES.get(key,key):value for key,value in rows[0].items()}
    with pytest.raises(ConnectorError):events(source,[row,{**row,'qty':'2'}],{'start':END-2,'end':END})


def test_complete_empty_source_differs_from_a_missing_source_and_older_rows_are_not_new_rewards():
    manifest,value=sample([]);assert verify(manifest,value).batches[0]._pooled_activity['events']==[]
    manifest,value=sample([dict(symbol='TESTUSDT',id=7,time=END-86400001,qty='2',quoteQty='10',isBuyer=True,
        commission='0',commissionAsset='TEST')])
    assert verify(manifest,value).batches[0]._pooled_activity['events']==[]


def test_plain_boolean_directions_never_accept_integers_or_strings():
    for bad in [1,'true','True',0]:
        manifest,value=sample()
        for receipt in ledger_receipts(value):receipt['data']['response']['items'][0]['side']=bad
        with pytest.raises(ConnectorError):verify(manifest,value)


@pytest.mark.parametrize('change',[
    {'qty':'-1'},{'qty':1.0},{'qty':'1e-2'},{'fee':'-1'},{'fee':0},{'fee_asset':''},
    {'symbol':'USDT'},{'symbol':'TESTBTC'},{'side':None},{'id':True},{'time':True},{'time':'01'},
])
def test_same_bad_rows_on_both_reads_still_fail(change):
    manifest,value=sample()
    for receipt in ledger_receipts(value):receipt['data']['response']['items'][0].update(change)
    with pytest.raises(ConnectorError):verify(manifest,value)


def test_reward_source_explicit_zero_fee_and_full_row_occurrence_keys():
    source=ActivitySource(operation='rewards',namespace='flexible',occurrences=True,asset='asset',time='time',
        quantity='rewards',kind='reward',fees=[],reward_group='flexible')
    rows=[{'asset':'TEST','time':END-1,'rewards':'0.02','product':'TEST001','type':'BONUS'}]*2
    normalized=events(source,rows,{'start':END-2,'end':END})
    assert len(normalized)==2 and all(e.fees==[] and e.reward_group=='flexible' and e.amount is None for e in normalized)
    assert reconstruct('TEST','0.04',normalized,quote_asset='USDT').candidate_cost=='0'
    assert events(source,list(reversed(rows)),{'start':END-2,'end':END})==normalized


def test_window_endpoints_are_disjoint_exact_and_bounded():
    from backend.connector_v3.http_activity import ActivityWindows
    from pydantic import ValidationError
    activity=HttpActivity(scopes=['fund'],quote_asset='USDT',lookback_days=89,sources=[
        ActivitySource(operation='ledger',namespace='spot',id=['id'],asset='asset',time='time',quantity='qty',kind='buy')])
    chunks=intervals(activity,ActivityWindows(start_argument='start',end_argument='end',seconds=29*86400),END)
    assert len(chunks)==4 and chunks[0][0]==END-89*86400000 and chunks[-1][1]==END
    assert all(left[1]+1==right[0] for left,right in zip(chunks,chunks[1:]))
    assert sum(b-a+1 for a,b in chunks)==89*86400000+1
    with pytest.raises(ValidationError):ActivityWindows(start_argument='start',end_argument='end',seconds=2678401)
    with pytest.raises(ConnectorError,match='LIMIT'):
        intervals(activity,ActivityWindows(start_argument='start',end_argument='end',seconds=1),END)


def test_pooled_scopes_must_be_acquired_together_and_activity_is_stored_once():
    manifest,value=sample();raw=manifest.model_dump(mode='json');method=raw['methods']['api']
    raw['scopes']['other']=copy.deepcopy(raw['scopes']['fund'])
    method['scopes']=method['default_scopes']=['fund','other']
    method['proof']['scopes']['other']=copy.deepcopy(method['proof']['scopes']['fund'])
    method['proof']['activity']['scopes']=['other','fund']
    manifest=Manifest.model_validate(raw)
    with pytest.raises(ConnectorError):verify(manifest,value)
    result=copy.deepcopy(value.result);second=copy.deepcopy(result['batches'][0]);second['scope']='other';result['batches'].append(second)
    verified=verify(manifest,replace(value,result=result))
    assert [batch.scope for batch in verified.batches if batch._pooled_activity]==['other']


def test_activity_normalization_checks_cancellation_budget_between_rows():
    source=ActivitySource(operation='rewards',namespace='flexible',occurrences=True,asset='asset',time='time',
        quantity='rewards',kind='reward',fees=[],reward_group='flexible')
    count=[]
    def budget():
        count.append(True)
        if len(count)==50:raise ConnectorError('CANCELLED')
    with pytest.raises(ConnectorError,match='CANCELLED'):
        events(source,[{'asset':'TEST','time':END-1,'rewards':'0.01'}]*1000,{'start':END-2,'end':END},budget=budget)
    assert len(count)==50


def test_sdk_and_old_host_capability_checks(tmp_path):
    from backend.connector_v3.cli import main
    from backend.connector_v3.host import HostBroker
    from backend.connector_v3.package import inspect_package,permission_digest
    from backend.adapters.package import build_package,read_json
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from tests.test_connector_v3 import scripted
    manifest,_=sample();main(['schemas',str(tmp_path)])
    schema=read_json((tmp_path/'http-portfolio.schema.json').read_bytes())
    assert {'HttpActivity','ActivitySource','FeeSource','ActivityWindows'}<=schema['$defs'].keys()
    archive=build_package({'manifest.json':canonical(manifest.model_dump(mode='json')),
        'connector.wasm':scripted({'error':{'code':'INCOMPLETE'}}),**{path:b'{}' for path in manifest.tests}},Ed25519PrivateKey.generate())
    assert inspect_package(archive,host_capabilities={'workflow.v1',*HostBroker.capabilities})
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):
        inspect_package(archive,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    old=permission_digest(manifest);manifest.methods['api'].proof['activity']['lookback_days']=2
    assert permission_digest(manifest)!=old


def test_real_signed_wasm_service_persists_only_host_activity_and_failed_queries_keep_prior_snapshot(tmp_path,monkeypatch):
    from datetime import datetime
    from urllib.parse import urlsplit,parse_qs
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from backend.adapters.package import build_package
    from backend.connector_v3 import runtime
    from backend.connector_v3.http import acquire
    from backend.connector_v3.service import ConnectorService,ConnectionBody
    from backend.vault import Vault
    from tests.test_connector_v3_browser_service import sequence_wasm
    manifest,value=sample();receipts=list(value.receipts.values())
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime.fromisoformat(AT)
    monkeypatch.setattr(runtime,'datetime',Clock)
    steps=[{'request':{'operation':r['operation'],'arguments':r.get('arguments',{})},'state':{'phase':i+1}} for i,r in enumerate(receipts)]
    steps.append({'result':value.result})
    fixture={'context':{'connection_id':'synthetic','account_id':'synthetic','method':'api','scopes':['fund']},
        'transcript':[{'request':{'capability':'http.request','spec':manifest.operations[r['operation']].spec,
            'arguments':r.get('arguments',{})},'response':{'data':r['data'],'complete':False,'empty':False}} for r in receipts],
        'expected':value.result}
    archive=build_package({'manifest.json':canonical(manifest.model_dump(mode='json')),'connector.wasm':sequence_wasm(steps),
        **{path:canonical(fixture) for path in manifest.tests}},Ed25519PrivateKey.generate())
    from backend.connector_v3.tooling import test_package as replay_package
    from backend.connector_v3.package import inspect_package
    assert replay_package(inspect_package(archive))['tests/pages.json']['operations']==6
    state={'bad':None,'ledger_calls':0}
    def fetch(url,**kwargs):
        parsed=urlsplit(url);query=parse_qs(parsed.query)
        assert parsed.hostname=='broker.example' and kwargs['headers']=={'X-Key':'SYNTHETIC-KEY'}
        if parsed.path=='/v1/identity':return canonical(receipts[0]['data']['response'])
        assert query['current']==['1'] and query['size']==['2']
        receipt=next(r for r in receipts if r['operation']==parsed.path.rsplit('/',1)[-1])
        data=copy.deepcopy(receipt['data']['response'])
        if parsed.path=='/v1/ledger':
            state['ledger_calls']+=1
            if state['bad']=='fee_change' and state['ledger_calls']%2==1:data['items'][0]['fee']='0.01'
            if state['bad']=='short_page':data['total']=2
            if state['bad']=='negative_fee':data['items'][0]['fee']='-1'
            if state['bad']=='missing_fee':data['items'][0].pop('fee')
            if state['bad']=='http':raise ConnectorError('HTTP')
            fields=manifest.operations['ledger'].spec['rows']['items']['fields']
            data['items']=[{fields[k]['path']:v for k,v in row.items()} for row in data['items']]
        return canonical(data)
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    def isolated(kind,payload,**limits):
        assert kind=='http'
        return acquire(**payload)
    monkeypatch.setattr('backend.connector_v3.isolate.execute',isolated)
    vault=Vault(tmp_path,test_key=b'A'*32);service=ConnectorService(vault,enabled=True)
    try:
        package=service.inspect(archive);service.install(package['preview_id'],package['digest'],package['permission_hash'])
        account=service.create_account(manifest.id,'合成活动账户')['id']
        connection=service.configure(ConnectionBody(adapter_id=manifest.id,account_id=account,method='api',scopes=['fund'],
            accepted_digest=package['digest'],accepted_permissions=package['permission_hash']))['id']
        service.credentials(connection,{'api':{'api_key':'SYNTHETIC-KEY'}})
        preview=service.preview(connection);assert vault.all('snapshot')==[]
        service.commit(preview['preview_id']);before=copy.deepcopy(vault.all('snapshot'))
        assert len(before)==1 and before[0]['summary']['pooled_activity']['events'][0]['fees']==[{'asset':'TEST','quantity':'0.02'}]
        assert before[0]['holdings'][0]['cost'] is None and not vault.all('cost_binance_basis')
        with pytest.raises(ConnectorError,match='EXPIRED'):service.commit(preview['preview_id'])
        repeated=service.preview(connection);service.commit(repeated['preview_id'])
        assert vault.all('snapshot')==before
        for bad in ['fee_change','short_page','negative_fee','http']:
            state.update(bad=bad,ledger_calls=0)
            with pytest.raises(ConnectorError):service.preview(connection)
            assert vault.all('snapshot')==before
        state.update(bad='missing_fee',ledger_calls=0)
        unknown=service.preview(connection);assert vault.all('snapshot')==before
        service.commit(unknown['preview_id'])
        after=vault.all('snapshot');assert len(after)==2
        latest=next(s for s in after if s not in before)
        assert latest['summary']['pooled_activity']['events'][0]['fees'] is None
        assert latest['holdings'][0]['cost'] is None and not vault.all('cost_binance_basis')
        assert b'SYNTHETIC-KEY' not in canonical([service.catalog(),service.connections(),before])
    finally:service.close();vault.db.close()
