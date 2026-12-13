"""Actual LCT web Wasm, signed workflow and network rules; synthetic accounts."""
import copy
import importlib.util
import json
import os
import time
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from backend.adapters.package import canonical,read_json
from backend.connector_v3.authorization import Authorization
from backend.connector_v3.broker import Simulator
from backend.connector_v3.browser_network import BrowserNetworkPolicy,BrowserRequest,authorize
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import verify
from backend.connector_v3.package import permission_digest
from backend.connector_v3.runtime import RunContext,run
from backend.connector_v3.schema import Result
from backend.connector_v3.service import ConnectionBody
from backend.connector_v3 import runtime
from backend.models import Schedule
from backend.portfolio import dashboard
from tests.test_connector_v3_licaitong import ROOT,package,compiled,fast_wasm,installed


def test_same_official_host_domain_cookies_survive_declared_session_capture():
    """Retain the domain-cookie form of the exact authenticated source host.

    This is the same authenticated source host, not another network origin.
    Cookies must retain their original domain semantics when saved/restored.
    """
    network=read_json((ROOT/'web-network.json').read_bytes())
    policy=BrowserNetworkPolicy.model_validate(network).storage_policy()
    state={'cookies':[{'name':name,'value':'synthetic-session-value',
        'domain':'.www.tencentwm.com','path':'/','expires':-1,
        'httpOnly':False,'secure':True,'sameSite':'Lax'} for name in ('qlskey','qluin')],
        'origins':[]}
    assert policy.capture(state)==state
    assert policy.storage(state)==state
    assert network['storage_origins']==['https://www.tencentwm.com']


def execute(package,fixture):
    manifest,_=package.contents();context=RunContext.model_validate(fixture['context'])
    grant=Authorization.accept(package,accepted_digest=package.digest,accepted_permissions=permission_digest(manifest),
        connection_id=context.connection_id,account_id=context.account_id,method='web',scopes=['web_holdings'])
    class Settled(Simulator):
        def execute(self,operation,arguments,**limits):
            if operation.capability=='browser.wait' and operation.spec.get('settle_ms'):time.sleep(operation.spec['settle_ms']/1000+.005)
            return super().execute(operation,arguments,**limits)
    broker=Settled(fixture['transcript'],frozenset(manifest.required_host_capabilities))
    return run(package,grant,context,broker)


def test_actual_web_wasm_matches_fixed_fixture_and_independent_proof(package,fast_wasm):
    fixture=read_json((ROOT/'tests/web.json').read_bytes());output=execute(package,fixture)
    expected=copy.deepcopy(fixture['expected']);expected['batches'][0]['as_of']=output.acquired_at
    assert output.result==Result.model_validate(expected).model_dump(mode='json')
    verified=verify(package.contents()[0],replace(output,simulation=False))
    assert verified.identity.kind=='weak' and verified.batches[0].reported_totals.cumulative=='20.00'


@pytest.mark.parametrize('change',[
    lambda items:items.clear(),
    lambda items:items.append(copy.deepcopy(items[0])),
    lambda items:items[0].update(section='secure_link_fund_list'),
    lambda items:items[0].update(lines=items[0]['lines']+'\n额外行'),
    lambda items:items[0].update(lines=items[0]['lines'].replace('昨日收益(元)','每日收益(元)')),
    lambda items:items[0].update(lines=items[0]['lines'].replace('234.56','234.560')),
])
def test_actual_web_wasm_rejects_partial_duplicate_unknown_or_changed_rows(package,fast_wasm,change):
    fixture=read_json((ROOT/'tests/web.json').read_bytes())
    for record in fixture['transcript']:
        if record['request']['spec'].get('view')=='inventory':change(record['response']['data']['items'])
    with pytest.raises(ConnectorError,match='INCOMPLETE'):execute(package,fixture)


def test_actual_web_wasm_preserves_wholly_unknown_rows_and_missing_page_returns(package,fast_wasm):
    fixture=read_json((ROOT/'tests/web.json').read_bytes())
    for record in fixture['transcript']:
        view=record['request']['spec'].get('view')
        if view=='inventory':
            items=record['response']['data']['items'];items[0]['lines']=items[0]['lines'].replace('\n0.30\n','\n计算中\n').replace('\n2.56','\n—')
        elif view=='summary':record['response']['data']['items'][0].update(yesterday=None,cumulative=None)
    output=execute(package,fixture);result=verify(package.contents()[0],replace(output,simulation=False))
    unknown=result.batches[0].holdings[0].reported_returns
    assert unknown.unavailable and unknown.daily is None and unknown.cumulative is None
    assert result.batches[0].reported_totals.daily is None and result.batches[0].reported_totals.cumulative is None


def test_manual_login_can_wait_but_a_lost_settling_guard_stops_the_workflow(package,fast_wasm):
    fixture=read_json((ROOT/'tests/web.json').read_bytes());waiting=copy.deepcopy(fixture['transcript'][1])
    waiting['response']['data']={'page':'account','ready':False,'reason':'LOGIN_REQUIRED'}
    fixture['transcript'].insert(1,waiting)
    output=execute(package,fixture)
    assert output.result['identity']['evidence'][0]=='r4'
    assert verify(package.contents()[0],replace(output,simulation=False)).identity.kind=='weak'
    fixture=read_json((ROOT/'tests/web.json').read_bytes())
    fixture['transcript'][6]['response']['data']={'page':'account','ready':False,'reason':'INCOMPLETE'}
    with pytest.raises(ConnectorError,match='INCOMPLETE'):execute(package,fixture)


def test_actual_web_wasm_thousand_rows_stays_inside_original_fuel_limit(package,fast_wasm,monkeypatch):
    fixture=read_json((ROOT/'tests/web.json').read_bytes());rows=[]
    for index in range(1,1001):
        rows.append({'section':'coin_fund_list','lines':f'合成货币基金 {index:06}\n持有资产(元)\n1.00\n昨日收益(元)\n0.00\n累计收益(元)\n0.00'})
    for record in fixture['transcript']:
        view=record['request']['spec'].get('view')
        if view=='inventory':record['response']['data']['items']=copy.deepcopy(rows)
        elif view=='summary':record['response']['data']['items'][0]['total']='1000.00'
    fuel=[];original=runtime.execute_step
    def measured(*args,**kwargs):
        result=original(*args,**kwargs);fuel.append(result[1]);return result
    monkeypatch.setattr(runtime,'execute_step',measured)
    output=execute(package,fixture)
    assert fuel[-1]>0 and len(output.result['batches'][0]['holdings'])==1000
    assert verify(package.contents()[0],replace(output,simulation=False)).batches[0].totals=={'CNY':'1000.00'}
    print({'synthetic_web_rows':1000,'fuel_remaining':fuel[-1]})


def test_web_money_does_not_use_exponents_or_round_legal_large_source_values(package,fast_wasm):
    fixture=read_json((ROOT/'tests/web.json').read_bytes())
    for record in fixture['transcript']:
        view=record['request']['spec'].get('view')
        if view=='inventory':
            items=record['response']['data']['items'];items[0]['lines']=items[0]['lines'].replace('234.56','12345678901234567890123456789012.34')
        elif view=='summary':record['response']['data']['items'][0]['total']='12345678901234567890123456790012.34'
    output=execute(package,fixture)
    assert output.result['batches'][0]['holdings'][0]['value']=='12345678901234567890123456789012.34'
    assert verify(package.contents()[0],replace(output,simulation=False)).batches[0].totals=={'CNY':'12345678901234567890123456790012.34'}


def test_network_generator_and_all_web_declarations_are_current(tmp_path):
    spec=importlib.util.spec_from_file_location('lct_network',ROOT/'web_network.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);module.ROOT=tmp_path;module.generate()
    assert (ROOT/'web-network.json').read_bytes()==(tmp_path/'web-network.json').read_bytes()
    manifest=read_json((ROOT/'manifest.json').read_bytes())
    assert manifest['methods']['web']['browser']['network']==read_json((ROOT/'web-network.json').read_bytes())


@pytest.mark.parametrize('path,method,resource',[
    ('/app/v2.0/pc_fund_login_info.cgi','GET','xhr'),
    ('/app/v2.0/pc_fund_qr_code_create_for_mqq.cgi','POST','xhr'),
    ('/fcgi/fund_reserve_redem.fcgi','POST','xhr'),
    ('/fund_act_fcg/report_acc_fcgi.fcgi','GET','image'),
    ('/web/v3/account/trans_detail.shtml','GET','document'),
    ('/web/v3/index.shtml','GET','document'),
])
def test_network_never_expands_to_other_login_methods_transactions_telemetry_or_navigation(path,method,resource):
    policy=BrowserNetworkPolicy.model_validate(read_json((ROOT/'web-network.json').read_bytes()))
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authorize(policy,BrowserRequest(url='https://www.tencentwm.com'+path,method=method,resource=resource),interactive=True)


def test_asset_query_only_accepts_its_fixed_form_and_static_resources_drop_cookies():
    policy=BrowserNetworkPolicy.model_validate(read_json((ROOT/'web-network.json').read_bytes()))
    request=BrowserRequest(url='https://www.tencentwm.com/fcgi/lct_qry_all_category_asset.fcgi',method='POST',resource='xhr',
        headers={'Content-Type':'application/x-www-form-urlencoded','Cookie':'session=PRIVATE-SYNTHETIC'},body=b'g_tk=123')
    assert authorize(policy,request,interactive=False)[0]=='assets'
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authorize(policy,replace(request,body=b'g_tk=123&order=1'),interactive=False)
    static=BrowserRequest(url='https://img-cdn.tencentwm.com/web/v3/js/a.js?0123abcd',method='GET',resource='script',
        headers={'Cookie':'session=PRIVATE-SYNTHETIC'})
    assert 'cookie' not in authorize(policy,static,interactive=True)[2]


def test_qr_is_interactive_child_only_and_keeps_fixed_wechat_domain_contract():
    policy=BrowserNetworkPolicy.model_validate(read_json((ROOT/'web-network.json').read_bytes()))
    image=BrowserRequest(url='https://www.tencentwm.com/app/v2.0/pc_fund_qr_code_create.cgi?type=1&channel_id=2&domain_type=2&domain=www.tencentwm.com&v=0.123456',
        method='GET',resource='image',child_frame=True)
    assert authorize(policy,image,interactive=True)[0]=='qr_image'
    for request,interactive in [(image,False),(replace(image,child_frame=False),True),
        (replace(image,url=image.url.replace('domain=www.tencentwm.com','domain=other.example')),True)]:
        with pytest.raises(ConnectorError,match='AUTHORIZATION'):authorize(policy,request,interactive=interactive)


def test_same_account_certificate_web_certificate_switch_keeps_one_coverage_and_holding_identity(installed,fast_wasm,monkeypatch):
    from datetime import datetime,timezone,timedelta
    from backend.connector_v3 import browser as browser_driver
    from tests.test_connector_v3_paged_evidence import certificate_pdf
    from tests.test_licaitong import certificate_pages
    service,account,p=installed
    source=read_json((ROOT/'tests/web.json').read_bytes())
    observations={r['request']['spec']['view']:r['response']['data'] for r in source['transcript'] if r['request']['capability']=='browser.read'}
    class Worker:
        def __init__(self,*args,**kwargs):pass
        def start(self):pass
        def close(self):pass
        def execute(self,command,**args):
            if command=='storage':return {'cookies':[],'origins':[]}
            op=args['operation']
            if op['capability']=='browser.navigate':return {'navigated':True}
            if op['capability']=='browser.wait':
                time.sleep(op['spec'].get('settle_ms',0)/1000+.005)
                return {'page':'account','ready':True,'document':'d'*32}
            return copy.deepcopy(observations[op['spec']['view']])
    monkeypatch.setattr(browser_driver,'BrowserWorker',Worker)
    def configure(method,scope):
        return service.configure(ConnectionBody(adapter_id='org.folio.licaitong',account_id=account,method=method,scopes=[scope],
            accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
    file=configure('file','holdings');web=configure('web','web_holdings');pages=certificate_pages()
    service.commit(service.preview(file,data=certificate_pdf(pages))['preview_id'])
    before=dashboard(service.vault,'CNY');ids={h['symbol']:h['id'] for h in before['holdings']}
    certificate_identity=copy.deepcopy(service.vault.get('account',account)['connector_identities'])
    service.commit(service.preview(web)['preview_id'])
    current=dashboard(service.vault,'CNY')
    assert current['gross']=='1234.56' and len(current['holdings'])==2
    assert all(h['quantity'] is None for h in current['holdings'])
    assert {h['symbol']:h['id'] for h in current['holdings']}==ids
    assert service.vault.get('account',account)['connector_identities']==certificate_identity
    time.sleep(1.1)
    cutoff=datetime.now(timezone(timedelta(hours=8)))
    import re
    newer=[re.sub(r'截止\d{4}年\d{2}月\d{2}日\d{2}时\d{2}分\d{2}秒',cutoff.strftime('截止%Y年%m月%d日%H时%M分%S秒'),page) for page in pages]
    service.commit(service.preview(file,data=certificate_pdf(newer))['preview_id'])
    latest=dashboard(service.vault,'CNY')
    assert latest['gross']=='1334.56' and len(latest['holdings'])==2
    assert all(h['quantity'] is not None for h in latest['holdings'])
    assert {h['symbol']:h['id'] for h in latest['holdings']}==ids


@pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in production Edge/worker/LCT Wasm test; synthetic HTTPS, no real login')
def test_actual_lct_wasm_bounded_edge_proof_and_manual_commit_do_not_upgrade_nickname_or_expose_cookie(installed,monkeypatch):
    from backend.connector_v3 import browser_process
    service,account,p=installed
    monkeypatch.setattr(browser_process,'_worker',_lct_renderer_worker)
    key=service.configure(ConnectionBody(adapter_id='org.folio.licaitong',account_id=account,method='web',scopes=['web_holdings'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
    preview=service.preview(key)
    assert preview['identity_hint']=='合成**账户' and preview['identity_kind']=='weak'
    assert not service.vault.all('snapshot') and preview['snapshots'][0]['summary']['totals']=={'CNY':'1234.56'}
    assert 'PRIVATE-SYNTHETIC-LCT' not in json.dumps(preview)
    service.commit(preview['preview_id'],save_browser_session=True)
    state=dashboard(service.vault,'CNY')
    assert '合成**账户' not in json.dumps(service.vault.all('snapshot'),ensure_ascii=False)
    assert state['gross']=='1234.56' and len(state['holdings'])==2
    assert all(h['quantity'] is None and h['cost'] is None for h in state['holdings'])
    assert {g['cumulative_label']:g['cumulative'] for g in state['reported_returns']}=={'累计收益(元)':'2.56','累计浮动盈亏(元)':'-50.00'}
    assert not service.vault.get('account',account).get('connector_identities')
    c=service.connection(key)
    assert c['verified'] and c['identity_kind']=='weak'
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):service.schedule(key,Schedule(mode='interval'),c['revision'])
    assert all(lease.released for lease in service.browser_sessions.leases)


def _lct_renderer_worker(pipe,*arguments):
    """Production job/worker with entirely synthetic www source transport."""
    import httpx
    from backend.connector_v3 import browser_network,browser_process
    from backend import network as settings
    from backend.adapters import network as shared
    real_client=httpx.Client
    html='''<!doctype html><meta charset="utf-8"><a class="js-login-out">退出</a><a class="btn-login" hidden>登录</a>
    <div id="account_info_wrap"><span class="name">合成**账户</span></div>
    <div class="js-show-right-account-info"><div class="property-box"><var class="js-data-product_balance">1,234.56</var>
    <span class="js-data-html_yesterday_profit"><var>+0.30</var></span><span class="js-data-html_sum_profit"><var>+20.00</var></span></div>
    <div id="my_fund_list"><div id="coin_fund_list"><div class="c-box"><div>合成货币基金 000001</div><div>持有资产(元)</div><div>234.56</div><div>昨日收益(元)</div><div>0.30</div><div>累计收益(元)</div><div>2.56</div></div></div>
    <div id="etf_fund_list"><div class="c-box"><div>合成指数联接A 000002</div><div>资产市值(元)</div><div>1,000.00</div><div>昨日浮动盈亏(元)</div><div>0.00</div><div>累计浮动盈亏(元)</div><div>-50.00</div></div></div></div></div>
    <script>fetch('/fcgi/lct_qry_all_category_asset.fcgi',{method:'POST'})</script>'''
    def remote(request):
        assert request.url.host=='93.184.216.34'
        if request.url.path=='/fcgi/lct_qry_all_category_asset.fcgi':
            assert request.headers['cookie']=='session=PRIVATE-SYNTHETIC-LCT'
            return httpx.Response(200,content=b'{"private":"RAW-SYNTHETIC-NOT-EXPORTED"}',headers={'Content-Type':'application/json'})
        assert request.url.path=='/web/v3/account/account.shtml'
        return httpx.Response(200,content=html.encode(),headers=[('Content-Type','text/html; charset=utf-8'),
            ('Set-Cookie','session=PRIVATE-SYNTHETIC-LCT; Path=/; Secure; HttpOnly; SameSite=Lax')])
    browser_network.httpx.Client=lambda **kw:real_client(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False)
    settings.read_system_proxy=lambda:None
    shared.socket.getaddrinfo=lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))]
    original=browser_process.launch_options
    browser_process.launch_options=lambda *a,**kw:{**original(*a,**kw),'headless':True}
    browser_process._worker(pipe,*arguments)
