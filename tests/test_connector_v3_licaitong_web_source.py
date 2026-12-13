"""Package-owned seven-line DOM proof against the unchanged native baseline.

Synthetic source data only. The combined development package now has a web
method; these component tests do not prove real QR or identity continuity.
"""
import asyncio
import copy
import importlib.util
import json
import os
import threading
import time
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from backend.adapters.package import read_json
from backend.connector_v3.browser_evidence import reconstruct
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import verify,validate_method_proofs
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.schema import Manifest
from backend.connectors import SyncError
from backend.licaitong_web import parse_page
from tests.test_licaitong_web import page

ROOT=Path(__file__).parents[1]/'backend/connector_v3/packages/licaitong'
AT='2026-09-01T02:03:04+00:00'
ORIGIN='https://www.tencentwm.com'
ASSET_PATH='/fcgi/lct_qry_all_category_asset.fcgi'


def manifest():
    value=read_json((ROOT/'manifest.json').read_bytes())
    value['scopes']['web_holdings']={'label':'网页基金资产','description':'合成网页明细证明组件测试，非完整网页方式。',
        'kind':'value','covers':['funds'],'identity_partition':'holdings'}
    network={'rules':{
        'account':{'purpose':'Synthetic source document','origin':ORIGIN,'path':'/web/v3/account/account.shtml',
            'resources':['document'],'mime_types':['text/html']},
        'assets':{'purpose':'Synthetic source asset query','origin':ORIGIN,'path':ASSET_PATH,
            'resources':['fetch','xhr'],'methods':['POST'],'encoding':'form','mime_types':['application/json']}}}
    # Only a synthetic minimum network policy. Real QR/static/credentialed
    # requests must be audited and declared before adding the package method.
    declaration={'network':network,**read_json((ROOT/'web-layout.json').read_bytes())}
    proof=read_json((ROOT/'web-proof.json').read_bytes())
    operations={name:{'capability':'browser.read','purpose':'Synthetic '+name,'spec':{'view':view}}
        for name,view in [('web_identity','identity'),('web_summary','summary'),('web_inventory','inventory')]}
    operations['web_navigate']={'capability':'browser.navigate','purpose':'Open synthetic source','spec':{'page':'account'}}
    operations['web_settle']={'capability':'browser.wait','purpose':'Wait for synthetic source','spec':{'page':'account','milliseconds':1000,'settle_ms':500}}
    value['operations'].update(operations)
    value['methods']['web']={'kind':'browser','label':'网页明细证明组件测试','scopes':['web_holdings'],
        'identity_namespace':'web_display','operations':list(operations),'browser':declaration,'proof':proof}
    value['required_host_capabilities']=list(dict.fromkeys([*value['required_host_capabilities'],'browser.v1','browser.portfolio.v1','browser.responses.v1',
        'browser.navigate','browser.wait','browser.read']))
    return Manifest.model_validate(value)


def observations(data):
    return {'identity':[{'subject':data['identity']}],
        'summary':[{'total':data['total'],'yesterday':data.get('yesterday'),'cumulative':data.get('cumulative')}],
        'inventory':[{'section':row['section'],'lines':'\n'.join(row['lines'])} for row in data['rows']]}


def ledger(data=None):
    source=observations(data or page());result={}
    for view in ['identity','summary','inventory','identity']*2:
        result['r'+str(len(result)+1)]={'operation':'web_'+view,'complete':False,'empty':False,'at':AT,
            'monotonic_ms':len(result)*1000,'data':{'page':'account','view':view,'document':'d'*32,'items':copy.deepcopy(source[view])}}
    return result


def rebuild(receipts=None,m=None):
    m=m or manifest()
    return reconstruct(m.methods['web'].proof,m,m.methods['web'],receipts or ledger(),AT,
        deadline=time.monotonic()+5,cancel=threading.Event())


def output(receipts,result):
    return RunOutput('synthetic-run','a'*64,'b'*64,result.model_dump(mode='json'),receipts,False,'web',AT,time.monotonic()+15)


def test_package_declarations_are_deterministic_and_used_by_the_development_web_method(tmp_path):
    spec=importlib.util.spec_from_file_location('lct_web_source',ROOT/'web_source.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);module.ROOT=tmp_path;module.generate()
    for name in ('web-layout.json','web-proof.json'):assert (ROOT/name).read_bytes()==(tmp_path/name).read_bytes()
    current=read_json((ROOT/'manifest.json').read_bytes())['methods']['web']
    assert current['proof']==read_json((ROOT/'web-proof.json').read_bytes())
    assert current['proof']['identity_kind']=='weak'
    validate_method_proofs(manifest())


def test_package_proof_matches_frozen_baseline_with_fixed_amounts_and_unknown_quantity_cost():
    data=page();old=parse_page(data);receipts=ledger(data);result=rebuild(receipts)
    assert result.identity.kind=='weak' and result.identity.value=='合成**账户'
    batch=result.batches[0]
    assert batch.scope=='web_holdings' and batch.timestamp_kind=='retrieved' and batch.as_of.isoformat()==AT
    assert batch.totals=={'CNY':'1234.56'} and batch.valuation=='source'
    assert [Decimal(h.value) for h in batch.holdings]==[Decimal('234.56'),Decimal('1000.00')]
    for actual,previous in zip(batch.holdings,old['holdings']):
        assert actual.model_dump(mode='json',exclude={'reported_returns'})==previous.model_dump(mode='json',exclude={'quote_approved'})
        reported=actual.reported_returns.model_dump(exclude={'percent','unit_cost'})
        assert reported==old['reported_returns'][actual.symbol]
        assert actual.quantity is None and actual.price is None and actual.cost is None
    assert batch.reported_totals.daily==old['page_yesterday']=='0.30'
    assert batch.reported_totals.cumulative==old['page_cumulative']=='20.00'
    assert sum(Decimal(h.reported_returns.cumulative) for h in batch.holdings)==Decimal('-47.44')
    assert verify(manifest(),output(receipts,result))==result


@pytest.mark.parametrize('edit',[
    lambda d:d.update(total='1234.55'),lambda d:d.update(rows=[]),
    lambda d:d['rows'].append(copy.deepcopy(d['rows'][0])),
    lambda d:d['rows'][0].update(section='secure_fund_list'),
    lambda d:d['rows'][0]['lines'].append('额外非空行'),
    lambda d:d['rows'][0]['lines'].__setitem__(1,'资产市值(元)'),
    lambda d:d['rows'][0]['lines'].__setitem__(3,'昨日浮动盈亏(元)'),
    lambda d:d['rows'][0]['lines'].__setitem__(5,'累计浮动盈亏(元)'),
    lambda d:d['rows'][0]['lines'].__setitem__(0,'合成基金 ABCDEF'),
    lambda d:d['rows'][0]['lines'].__setitem__(2,'234.560'),
    lambda d:d['rows'][0]['lines'].__setitem__(4,'0.1'),
    lambda d:d['rows'][0]['lines'].__setitem__(6,'NaN'),
])
def test_partial_unsupported_duplicate_or_changed_financial_lines_fail_in_both_readers(edit):
    data=page();edit(data)
    with pytest.raises(SyncError):parse_page(data)
    with pytest.raises(ConnectorError):rebuild(ledger(data))


def test_name_and_code_must_share_one_visible_line():
    data=page();data['rows'][0]['lines'][0]='合成基金\n000001'
    # The native DOM extractor would split this into eight nonblank lines.
    # Its parser accepts an artificial embedded newline in a pre-split item,
    # but the new full-row contract must not treat it as seven visible lines.
    with pytest.raises(ConnectorError):rebuild(ledger(data))


def test_unknown_returns_fullwidth_labels_and_whitespace_preserve_old_meaning():
    data=page();data.pop('yesterday');data.pop('cumulative')
    data['rows'][0]['lines'][1]='持有资产（元）'
    data['rows'][0]['lines'][4]='计算中';data['rows'][0]['lines'][6]='—'
    old=parse_page(data);receipts=ledger(data)
    for receipt in receipts.values():
        if receipt['operation']=='web_inventory':
            for row in receipt['data']['items']:row['lines']='\n \n'.join('  '+line+'  ' for line in row['lines'].split('\n'))
    result=rebuild(receipts);unknown=result.batches[0].holdings[0].reported_returns
    assert unknown.unavailable and unknown.daily is None and unknown.cumulative is None
    assert old['reported_returns']['000001']['daily'] is None
    assert result.batches[0].reported_totals.daily is None and result.batches[0].reported_totals.cumulative is None


def test_original_thousand_row_limit_is_preserved_in_the_bounded_independent_verifier():
    data=page();data['total']='1000.00'
    template=copy.deepcopy(data['rows'][0]);template['lines'][2]='1.00'
    data['rows']=[]
    for index in range(1,1001):
        row=copy.deepcopy(template);row['lines'][0]=f'合成货币基金 {index:06}';data['rows'].append(row)
    assert len(parse_page(data)['holdings'])==1000
    receipts=ledger(data);result=rebuild(receipts)
    assert len(result.batches[0].holdings)==1000 and result.batches[0].totals=={'CNY':'1000.00'}
    assert verify(manifest(),output(receipts,result))==result
    row=copy.deepcopy(template);row['lines'][0]='超出上限基金 001001';data['rows'].append(row)
    with pytest.raises(SyncError):parse_page(data)
    with pytest.raises(ConnectorError):rebuild(ledger(data))


@pytest.mark.parametrize('edit',[
    lambda r:r['identity'].update(kind='stable'),
    lambda r:r['batches'][0]['holdings'][0].update(quantity='1'),
    lambda r:r['batches'][0]['holdings'][0].update(cost='0'),
    lambda r:r['batches'][0]['reported_totals'].update(cumulative='-47.44'),
])
def test_guest_cannot_upgrade_nickname_invent_cost_or_replace_page_header_with_inventory_sum(edit):
    m=manifest();receipts=ledger();candidate=output(receipts,rebuild(receipts,m));raw=copy.deepcopy(candidate.result);edit(raw)
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(m,replace(candidate,result=raw))


@pytest.mark.skipif(os.name!='nt' or os.environ.get('RUN_CONNECTOR_BROWSER_TESTS')!='1',
    reason='Opt-in synthetic Edge selector/proof experiment; no real QR or login')
def test_actual_dom_selectors_and_private_query_gate_feed_the_same_independent_proof(monkeypatch):
    from html import escape
    from backend.connector_v3 import browser_network
    from backend.connector_v3.browser_routes import BrowserRoutes
    from backend.connector_v3.browser_dom import BrowserDom
    from backend.connector_v3.browser_process import launch_options,deny_connection
    from backend import network as settings
    from backend.adapters import network as shared
    real_client=httpx.Client
    async def run():
        from playwright.async_api import async_playwright
        m=manifest();declaration=m.methods['web'].browser;data=page();counts={'query':0,'business_error':False}
        sections=''.join('<div id="'+section+'">'+''.join('<div class="c-box">'+''.join('<div>'+escape(line)+'</div>' for line in row['lines'])+'</div>'
            for row in data['rows'] if row['section']==section)+'</div>' for section in ('coin_fund_list','etf_fund_list'))
        html=('<a class="js-login-out">退出</a><a class="btn-login" hidden>登录</a><div id="account_info_wrap"><span class="name">合成**账户</span></div>'
            '<div class="js-show-right-account-info"><div class="property-box"><var class="js-data-product_balance">1,234.56</var>'
            '<span class="js-data-html_yesterday_profit"><var>+0.30</var></span><span class="js-data-html_sum_profit"><var>+20.00</var></span></div>'
            '<div id="my_fund_list">'+sections+'</div></div><script>fetch("'+ASSET_PATH+'",{method:"POST"})</script>')
        def remote(request):
            if request.url.path==ASSET_PATH:
                counts['query']+=1
                body=b'{"retcode":1}' if counts['business_error'] else b'{}'
                return httpx.Response(200,content=body,headers={'Content-Type':'application/json'})
            return httpx.Response(200,content=html.encode(),headers={'Content-Type':'text/html; charset=utf-8'})
        monkeypatch.setattr(browser_network.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(remote),trust_env=False,follow_redirects=False))
        monkeypatch.setattr(settings,'read_system_proxy',lambda:None)
        monkeypatch.setattr(shared.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('93.184.216.34',443))])
        proxy=await asyncio.start_server(deny_connection,'127.0.0.1',0)
        try:
            async with async_playwright() as p:
                browser=await p.chromium.launch(**launch_options('http://127.0.0.1:'+str(proxy.sockets[0].getsockname()[1]),interactive=False));router=dom=None
                try:
                    router=await BrowserRoutes.create(browser,declaration['network'],deadline=time.monotonic()+30,cancel=threading.Event())
                    dom=await BrowserDom.create(router,declaration)
                    await router.navigate(ORIGIN+'/web/v3/account/account.shtml',timeout=10000)
                    assert (await dom.execute(m.operations['web_settle'],{}))['ready'] is True
                    receipts={}
                    for round in range(2):
                        if round:assert (await dom.execute(m.operations['web_settle'],{}))['ready'] is True
                        for view in ('identity','summary','inventory','identity'):
                            op='web_'+view;observation=await dom.execute(m.operations[op],{})
                            receipts['r'+str(len(receipts)+1)]={'operation':op,'data':observation,'at':AT,'complete':False,'empty':False,'monotonic_ms':int(time.monotonic()*1000)}
                    result=rebuild(receipts,m)
                    assert result.batches[0].totals=={'CNY':'1234.56'} and counts['query']==1
                    assert verify(m,output(receipts,result))==result
                    assert result.identity.kind=='weak' and result.batches[0].holdings[1].reported_returns.cumulative=='-50.00'

                    # Reported official-site state: logged-in sidebar, blank
                    # right panel. A successful HTTP response does not make a
                    # hidden default 0.00 or cached rows into asset evidence.
                    complete_html=html;counts['business_error']=True
                    html=complete_html.replace('class="js-show-right-account-info"',
                        'class="js-show-right-account-info" style="visibility:hidden"').replace('1,234.56','0.00')
                    await router.navigate(ORIGIN+'/web/v3/account/account.shtml',timeout=10000)
                    assert await dom.execute(m.operations['web_settle'],{})=={'page':'account','ready':False,'reason':'INCOMPLETE'}
                    assert counts['query']==2
                    for view in ('identity','summary','inventory'):
                        with pytest.raises(ConnectorError,match='INCOMPLETE'):
                            await dom.execute(m.operations['web_'+view],{})

                    # Even a visible default zero with an empty list cannot
                    # establish a complete empty portfolio after that response.
                    html=complete_html.replace('1,234.56','0.00').replace(
                        '<div id="my_fund_list">'+sections+'</div>','<div id="my_fund_list"></div>')
                    await router.navigate(ORIGIN+'/web/v3/account/account.shtml',timeout=10000)
                    assert (await dom.execute(m.operations['web_settle'],{}))['ready'] is True
                    assert counts['query']==3
                    empty_receipts={}
                    for round in range(2):
                        if round:assert (await dom.execute(m.operations['web_settle'],{}))['ready'] is True
                        for view in ('identity','summary','inventory','identity'):
                            op='web_'+view;observation=await dom.execute(m.operations[op],{})
                            empty_receipts['r'+str(len(empty_receipts)+1)]={'operation':op,'data':observation,'at':AT,
                                'complete':False,'empty':False,'monotonic_ms':int(time.monotonic()*1000)}
                    assert empty_receipts['r2']['data']['items'][0]['total']=='0.00'
                    assert empty_receipts['r3']['data']['items']==[]
                    with pytest.raises(ConnectorError,match='INCOMPLETE'):rebuild(empty_receipts,m)
                finally:
                    if dom:await dom.close()
                    if router:await router.close()
                    await browser.close()
        finally:proxy.close();await proxy.wait_closed()
    asyncio.run(run())
