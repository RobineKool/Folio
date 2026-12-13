"""Independent expectations for synthetic value-only DOM portfolios."""
import copy
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from backend.adapters.package import read_json
from backend.connector_v3.browser_evidence import reconstruct,validate
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.schema import Manifest,Result

AT='2026-09-01T02:03:04+00:00'
LABELS={'coin':('昨日收益(元)','累计收益(元)'),'etf':('昨日浮动盈亏(元)','累计浮动盈亏(元)')}


def declaration():
    scalar=lambda root,fields:{'page':'account','root':root,'max_rows':1,'fields':{name:{'selector':'.'+name,'required':name!='empty'} for name in fields}}
    return {'network':{'rules':{'page':{'purpose':'Synthetic assets','origin':'https://account.example.test',
        'path':'/assets','resources':['document'],'mime_types':['text/html']}}},
        'pages':{'account':{'rule':'page','guards':[{'selector':'#loaded','text':'loaded','error':'INCOMPLETE'}]}},
        'views':{'identity':scalar('#identity',['subject']),
            'summary':scalar('#summary',['total','count','daily','cumulative','empty']),
            'inventory':{'page':'account','root':'#assets','rows':'.row','max_rows':1000,'fields':{
                **{name:{'selector':'.'+name} for name in ('symbol','name','value','daily','cumulative','daily_label','cumulative_label')},
                'section':{'selector':':scope','attribute':'id','parent':True}}}},
        'controls':{'refresh':{'page':'account','selector':'#refresh','tag':'button','label':'刷新','text':'刷新','actions':['invoke']}}}


def proof():
    number=lambda field:{'field':field,'scale':2,'unknown':['--']}
    groups=[]
    for section,category in [('coin','money_fund'),('etf','other')]:
        daily,cumulative=LABELS[section]
        groups.append({'when':{'cell':{'field':'section'},'values':[section]},
            'checks':[{'cell':{'field':'daily_label'},'values':[daily]},{'cell':{'field':'cumulative_label'},'values':[cumulative]}],
            'symbol':{'field':'symbol'},'name':{'field':'name'},'value':number('value'),
            'market':'cn_fund','category':category,'note':'合成来源；份额、净值和成本未知。',
            'returns':{'daily':number('daily'),'cumulative':number('cumulative'),'daily_label':daily,'cumulative_label':cumulative}})
    return {'kind':'browser_portfolio','scope':'holdings','identity_operation':'identity','identity':{'field':'subject'},
        'summary_operation':'summary','total':number('total'),'count':{'field':'count','scale':0},
        'reported_totals':{'daily':number('daily'),'cumulative':number('cumulative'),
            'daily_label':'页头昨日收益','cumulative_label':'页头累计收益'},
        'empty':{'cell':{'field':'empty','optional':True},'values':['EMPTY']},
        'table_operation':'inventory','currency':'CNY','groups':groups,'warnings':['合成网页市值；不推算份额或成本。']}


def manifest():
    value=read_json((Path(__file__).parents[1]/'backend/connector_v3/examples/statement/manifest.json').read_bytes())
    value['scopes']['holdings']['kind']='value'
    ops={name:{'capability':'browser.read','purpose':'Synthetic '+name,'spec':{'view':name}} for name in ('identity','summary','inventory')}
    ops.update(navigate={'capability':'browser.navigate','purpose':'Open synthetic assets','spec':{'page':'account'}},
        waiting={'capability':'browser.wait','purpose':'Wait for synthetic login','spec':{'page':'account','milliseconds':100}},
        settling={'capability':'browser.wait','purpose':'Wait for stable synthetic data','spec':{'page':'account','milliseconds':1000,'settle_ms':500}},
        refresh={'capability':'browser.invoke','purpose':'Refresh synthetic assets','spec':{'control':'refresh'},
            'parameters':{'handle':{'label':'Opaque handle','required':True,'max_length':100}}})
    value['operations']=ops
    value['methods']={'web':{'kind':'browser','label':'Synthetic web assets','scopes':['holdings'],
        'operations':list(ops),'browser':declaration(),'proof':proof()}}
    value['required_host_capabilities']=['workflow.v1','browser.v1','browser.portfolio.v1',*list(dict.fromkeys(op['capability'] for op in ops.values()))]
    return Manifest.model_validate(value)


def rows():
    result=[]
    for section,symbol,name,value,daily,cumulative in [('coin','000001','合成货币基金','100.00','0.10','--'),
            ('etf','000002','合成指数基金','25.00','--','-1.50')]:
        d,c=LABELS[section]
        result.append(dict(section=section,symbol=symbol,name=name,value=value,daily=daily,cumulative=cumulative,daily_label=d,cumulative_label=c))
    return result


def receipts():
    result={}
    def add(op,data):
        result['r'+str(len(result)+1)]={'operation':op,'data':copy.deepcopy(data),'complete':False,'empty':False,'at':AT}
        if op in ('identity','summary','inventory'):result['r'+str(len(result))]['monotonic_ms']=len(result)*1000
    add('navigate',{'navigated':True});add('waiting',{'page':'account','ready':False,'reason':'LOGIN_REQUIRED'})
    add('waiting',{'page':'account','ready':True,'document':'d'*32})
    for _ in range(2):
        for op,items in [('identity',[{'subject':'合成昵称'}]),('summary',[{'total':'125.00','count':'2','daily':'0.10','cumulative':'-1.50','empty':None}]),
                         ('inventory',rows()),('identity',[{'subject':'合成昵称'}])]:
            add(op,{'page':'account','view':op,'document':'d'*32,'items':items})
    return result


def expected():
    refs=['r'+str(n) for n in range(4,12)]
    return Result.model_validate({'identity':{'kind':'weak','value':'合成昵称','evidence':refs},'batches':[{
        'scope':'holdings','kind':'value','as_of':AT,'timestamp_kind':'retrieved','valuation':'source','evidence':refs,
        'totals':{'CNY':'125.00'},'warnings':['合成网页市值；不推算份额或成本。'],
        'reported_totals':{'currency':'CNY','daily_label':'页头昨日收益','cumulative_label':'页头累计收益','daily':'0.10','cumulative':'-1.50'},
        'holdings':[
            {'symbol':'000001','name':'合成货币基金','market':'cn_fund','category':'money_fund','currency':'CNY','value':'100.00',
             'note':'合成来源；份额、净值和成本未知。','reported_returns':{'daily_label':LABELS['coin'][0],'cumulative_label':LABELS['coin'][1],'daily':'0.10','cumulative':None}},
            {'symbol':'000002','name':'合成指数基金','market':'cn_fund','category':'other','currency':'CNY','value':'25.00',
             'note':'合成来源；份额、净值和成本未知。','reported_returns':{'daily_label':LABELS['etf'][0],'cumulative_label':LABELS['etf'][1],'daily':None,'cumulative':'-1.50'}}]}]})


def reconstruct_test(ledger=None,m=None,**limits):
    m=m or manifest();method=m.methods['web']
    return reconstruct(method.proof,m,method,ledger or receipts(),AT,deadline=limits.get('deadline',time.monotonic()+5),cancel=limits.get('cancel',threading.Event()))


def output(ledger=None,result=None):
    return RunOutput('synthetic-run','a'*64,'b'*64,(result or expected()).model_dump(mode='json'),
        ledger or receipts(),False,'web',AT,time.monotonic()+20)


def edit_all(ledger,op,edit):
    for receipt in ledger.values():
        if receipt['operation']==op:edit(receipt['data']['items'])


def test_host_rebuilds_value_and_source_returns_against_independent_expected_values():
    m=manifest();validate_method_proofs(m)
    actual=reconstruct_test(m=m)
    assert actual==expected()
    assert all(h.quantity is None and h.price is None and h.cost is None for h in actual.batches[0].holdings)
    assert actual.identity.kind=='weak'
    assert verify(m,output())==expected()  # Actual bounded verifier subprocess.


def test_all_unknown_returns_keep_labels_and_explicit_unavailable_instead_of_zero():
    ledger=receipts();edit_all(ledger,'inventory',lambda rows:rows[0].update(daily='--',cumulative='--'))
    result=reconstruct_test(ledger)
    values=result.batches[0].holdings[0].reported_returns
    assert values.unavailable and values.daily is None and values.cumulative is None
    assert values.daily_label=='昨日收益(元)' and values.model_dump()['unavailable'] is True
    assert 'unavailable' not in expected().batches[0].holdings[0].reported_returns.model_dump()


@pytest.mark.parametrize('op,edit,code',[
    ('summary',lambda rows:rows[0].update(total='124.00'),'INCOMPLETE'),
    ('summary',lambda rows:rows[0].update(count='3'),'INCOMPLETE'),
    ('summary',lambda rows:rows[0].update(total='NaN'),'EVIDENCE'),
    ('inventory',lambda rows:rows[0].update(section='insurance'),'INCOMPLETE'),
    ('inventory',lambda rows:rows[0].update(value='-100.00'),'EVIDENCE'),
    ('inventory',lambda rows:rows[0].update(value='100.000'),'EVIDENCE'),
    ('inventory',lambda rows:rows[0].update(daily_label='未知收益率'),'EVIDENCE'),
    ('inventory',lambda rows:rows[1].update(symbol='000001'),'EVIDENCE'),
    ('inventory',lambda rows:rows.pop(),'INCOMPLETE'),
])
def test_partial_duplicate_unknown_product_and_mislabelled_values_fail_whole_portfolio(op,edit,code):
    ledger=receipts();edit_all(ledger,op,edit)
    with pytest.raises(ConnectorError,match=code):reconstruct_test(ledger)


@pytest.mark.parametrize('edit,code',[
    (lambda r:r['r10']['data']['items'][0].update(value='99.00'),'INCOMPLETE'),
    (lambda r:r['r11']['data'].update(document='e'*32),'IDENTITY'),
    (lambda r:r['r11']['data']['items'][0].update(subject='另一昵称'),'IDENTITY'),
    (lambda r:r.pop('r11'),'EVIDENCE'),
    (lambda r:r.update(r12=copy.deepcopy(r['r11'])),'EVIDENCE'),
    (lambda r:r.update(r12={'operation':'refresh','data':{'performed':True},'complete':False,'empty':False}),'EVIDENCE'),
    (lambda r:r.update(r12={'operation':'waiting','data':{'ready':False},'complete':False,'empty':False}),'EVIDENCE'),
    (lambda r:r['r8'].update(monotonic_ms=7499),'INCOMPLETE'),
    (lambda r:r['r8'].pop('monotonic_ms'),'EVIDENCE'),
])
def test_last_two_rounds_identity_document_and_post_read_barriers_cannot_be_ignored(edit,code):
    ledger=receipts();edit(ledger)
    with pytest.raises(ConnectorError,match=code):reconstruct_test(ledger)


def test_empty_requires_count_marker_zero_total_and_explicit_signed_permission():
    ledger=receipts();edit_all(ledger,'inventory',lambda rows:rows.clear())
    edit_all(ledger,'summary',lambda rows:rows[0].update(total='0.00',count='0',empty='EMPTY'))
    with pytest.raises(ConnectorError,match='INCOMPLETE'):reconstruct_test(ledger)
    m=manifest();m.methods['web'].proof['allow_empty']=True
    result=reconstruct_test(ledger,m)
    assert not result.batches[0].holdings and result.batches[0].empty_evidence=='r10'
    assert verify(m,output(ledger,result))==result
    edit_all(ledger,'summary',lambda rows:rows[0].update(empty=None))
    with pytest.raises(ConnectorError,match='INCOMPLETE'):reconstruct_test(ledger,m)


def test_masked_identity_does_not_become_stable_and_weak_is_not_upgraded():
    m=manifest();m.methods['web'].proof['identity_kind']='stable'
    ledger=receipts();edit_all(ledger,'identity',lambda rows:rows[0].update(subject='12****34'))
    with pytest.raises(ConnectorError,match='IDENTITY'):reconstruct_test(ledger,m)


@pytest.mark.parametrize('field,value',[('value','126.00'),('cost','0'),('quantity','1'),('price','0')])
def test_guest_cannot_change_amounts_or_invent_unknown_quantity_price_or_cost(field,value):
    m=manifest();raw=expected().model_dump(mode='json');raw['batches'][0]['holdings'][0][field]=value
    acquired=replace(output(),result=raw)
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(m,acquired)


@pytest.mark.parametrize('edit',[
    lambda value:value['identity'].update(kind='stable'),
    lambda value:value['batches'][0]['reported_totals'].update(daily='9.00'),
    lambda value:value['batches'][0]['holdings'][0]['reported_returns'].update(cumulative='0'),
    lambda value:value['batches'][0]['holdings'][0]['reported_returns'].update(daily_label='修改标签'),
])
def test_guest_cannot_upgrade_weak_identity_or_change_source_return_values_and_labels(edit):
    m=manifest();raw=expected().model_dump(mode='json');edit(raw)
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(m,replace(output(),result=raw))


def test_publisher_regex_runs_under_verifier_process_deadline():
    m=manifest();m.methods['web'].proof['identity']['capture']={'pattern':'(?P<value>(a+)+)$'}
    ledger=receipts();edit_all(ledger,'identity',lambda rows:rows[0].update(subject='a'*180+'!'))
    before=time.monotonic()
    with pytest.raises(ConnectorError,match='TIMEOUT'):
        verify(m,replace(output(ledger),deadline=time.monotonic()+2))
    assert time.monotonic()-before<7


def test_cancel_and_timeout_stop_verification():
    cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):reconstruct_test(cancel=cancel)
    with pytest.raises(ConnectorError,match='TIMEOUT'):reconstruct_test(deadline=time.monotonic()-1)


@pytest.mark.parametrize('edit',[
    lambda m:m.required_host_capabilities.remove('browser.portfolio.v1'),
    lambda m:setattr(m.scopes['holdings'],'kind','quantity_value'),
    lambda m:m.methods['web'].proof.update(identity_operation='inventory'),
    lambda m:m.methods['web'].proof.update(allow_empty=True,count=None),
    lambda m:m.methods['web'].proof.update(settle_ms=0),
])
def test_invalid_proof_or_missing_capability_is_rejected_before_execution(edit):
    m=manifest();edit(m)
    with pytest.raises(ConnectorError,match='EVIDENCE'):validate_method_proofs(m)


def test_runtime_adds_private_monotonic_acquisition_metadata_instead_of_trusting_observation_data():
    from test_connector_v3 import signed,fixture,candidate
    from backend.connector_v3.broker import Simulator
    from backend.connector_v3.authorization import Authorization
    from backend.connector_v3.package import permission_digest
    from backend.connector_v3.runtime import RunContext,run
    def edit(value):
        selected=value['methods']['api'];selected['kind']='browser'
        selected['browser']=declaration();selected['operations']=['positions']
        value['operations']={'positions':{'capability':'browser.read','purpose':'Synthetic DOM read','spec':{'view':'inventory'}}}
        value['required_host_capabilities']=['workflow.v1','browser.v1','browser.read']
    package=signed(manifest_edit=edit,first={'request':{'operation':'positions','arguments':{}}},second={'result':candidate()})
    m,_=package.contents();context=RunContext.model_validate(fixture()['context'])
    grant=Authorization.accept(package,accepted_digest=package.digest,accepted_permissions=permission_digest(m),
        connection_id=context.connection_id,account_id=context.account_id,method=context.method,scopes=context.scopes)
    broker=Simulator([{'request':{'capability':'browser.read','spec':{'view':'inventory'},'arguments':{}},
        'response':{'data':{'monotonic_ms':0}}}],frozenset({'browser.v1','browser.read'}))
    result=run(package,grant,context,broker)
    assert type(result.receipts['r1']['monotonic_ms']) is int and result.receipts['r1']['monotonic_ms']>0
    assert result.receipts['r1']['data']['monotonic_ms']==0 and result.simulation
