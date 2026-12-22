"""Run with python -m tests.check_microkernel_ui after building the frontend.

Uses a temporary vault, no installed or bundled platforms at startup, synthetic
API transport and real headless Chrome. No user settings or accounts are read.
"""
import csv
import json
from contextlib import closing
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect
from pytest import MonkeyPatch
import uvicorn

from backend.app import create_app
from backend.connector_v3.examples.standalone import build
from backend.connector_v3.service import ConnectionBody
from backend.portfolio import dashboard
from backend.vault import Vault
from tests.test_microkernel import configure, seed_manual, synthetic_api

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'tmp'/'microkernel-ui-revised'
PORT=8957
URL=f'http://127.0.0.1:{PORT}'


def visit_all(page):
    page.goto(URL+'/?ui=new#overview')
    for name in ('ANALYSIS', 'COLLECTION', 'SYNC', 'ADAPTERS', 'SETTINGS', 'OVERVIEW'):
        page.locator('.menu .mi').filter(has_text=name).first.click()
        expect(page).to_have_url(re.compile('#'+name.lower()+'$'))
        active=page.locator('.page.is-current')
        expect(active).to_be_visible()
        expect(active.locator('[role=alert]')).to_have_count(0)
        if name=='OVERVIEW':
            expect(page.locator('#holdings')).to_contain_text('模拟持仓')
        else:
            expect(active.locator('.hub')).to_be_visible()


def export(page):
    with page.expect_download() as download:
        page.locator('#holdings button.text-link').filter(has_text='CSV').first.click()
    with download.value.path().open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def check_settings(page, vault):
    page.locator('.menu .mi').filter(has_text='ANALYSIS').click()
    costs = page.locator('#analysis-costs')
    expect(costs).to_contain_text('手动填写成本')
    expect(costs.locator('.cost-card')).to_have_count(0)
    costs.scroll_into_view_if_needed()
    page.screenshot(path=OUT/'manual-costs.png')
    # Simulate a changed extension on disk. Opening either UI cannot accept it.
    from backend.market import SOURCES
    settings = vault.get('settings','market')
    settings['source_revisions']['crypto'] = '0'*64
    vault.put('settings','market',settings)
    page.reload()
    page.locator('.menu .mi').filter(has_text='SETTINGS').click()
    page.get_by_role('button',name='管理设置 ›',exact=True).click()
    dialog=page.get_by_role('dialog')
    expect(dialog).to_contain_text('公开查询已暂停')
    expect(dialog.get_by_label('加密资产行情',exact=True)).to_have_value('off')
    page.screenshot(path=OUT/'market-paused.png')
    dialog.get_by_label('加密资产行情',exact=True).select_option('coinbase')
    source=dialog.get_by_label('同步时获取来源报价',exact=True)
    expect(source).to_have_value('on')
    source.select_option('off')
    page.screenshot(path=OUT/'market.png')
    dialog.get_by_role('button',name='保存设置',exact=True).click()
    expect(dialog).to_have_count(0)
    assert vault.get('settings','market')['sources']['crypto']=='coinbase'
    assert vault.get('settings','market')['source_revisions']['crypto']==SOURCES['coinbase'].revision
    page.goto(URL+'/?ui=classic#overview')
    page.reload()
    expect(page.locator('#holdings-detail')).to_contain_text('模拟持仓')
    page.get_by_role('button',name='行情更新设置').first.click()
    expect(dialog.get_by_label('加密资产行情',exact=True)).to_have_value('coinbase')
    expect(source).to_have_value('off')
    assert vault.get('settings','market')['include_source_quotes'] is False
    page.screenshot(path=OUT/'market-classic.png')
    source.select_option('on')
    dialog.get_by_label('基金净值',exact=True).select_option('off')
    dialog.get_by_role('button',name='保存设置',exact=True).click()
    expect(dialog).to_have_count(0)
    assert vault.get('settings','market')['sources']['cn_fund']=='off'
    assert vault.get('settings','market')['include_source_quotes'] is True


def check_signed_partitions(service, page, patch):
    from tests.test_connector_v3_binance import mock_exchange,generate
    values,_=mock_exchange(patch,generate.build())
    values['spot']['balances']=[
        {'asset':'LDU','free':'9','locked':'0'}, {'asset':'LDO','free':'2','locked':'0'},
        {'asset':'LDUSDC','free':'13','locked':'0'}, {'asset':'USDC','free':'0.11111111','locked':'0.00000001'}]
    values['flexible']={'rows':[
        {'asset':'U','productId':'U001','totalAmount':'10.5','cumulativeTotalRewards':'1'},
        {'asset':'USDC','productId':'USDC001','totalAmount':'14.00000001','cumulativeTotalRewards':'1'}],'total':2}
    values['locked']={'rows':[],'total':0}
    values['stock_quote']={'symbol':'AAPL','bidPrice':'100','askPrice':'102'}
    ident='org.folio.binance'
    raw=(ROOT/'backend/adapters/bundled'/f'{ident}.folio-adapter').read_bytes()
    preview=service.inspect(raw)
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    account=service.create_account(ident,'币安演示')['id']
    task=ConnectionBody(adapter_id=ident,account_id=account,method='api',scopes=['spot','funding','earn','stocks'],
        accepted_digest=preview['digest'],accepted_permissions=preview['permission_hash'])
    key=service.configure(task)['id']
    service.credentials(key,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    service.commit(service.preview(key)['preview_id'])
    page.goto(URL+'/?ui=new#overview')
    page.reload()
    expect(page.locator('.wallet-view')).to_have_count(0)
    expect(page.locator('.s-foot').filter(has_text='个账户分区')).to_contain_text('6 个账户分区')
    listing=page.locator('#holdings .row')
    expect(listing.filter(has_text='USDC')).to_have_count(1)
    assert not listing.filter(has_text='LDU').count()
    listing.filter(has_text='USDC').click()
    page.locator('.detail .dt-actions button').first.click()
    expect(page.get_by_text('USDC · 选择分区')).to_be_visible()
    page.screenshot(path=OUT/'chooser.png')
    def usdc():
        return {h['partition_name']: h for h in dashboard(service.vault)['holdings'] if h['symbol']=='USDC'}
    before=usdc()
    assert set(before)=={'理财','资金','现货'}
    page.locator('.partition-picker button').filter(has_text='资金').click()
    editor=page.get_by_role('dialog')
    expect(editor).to_contain_text('当前持有数量')
    editor.get_by_placeholder('未知请留空').fill('15.25')
    with page.expect_response(lambda r:r.url.endswith('/cost') and r.request.method=='POST') as response:
        editor.get_by_role('button',name='保存成本',exact=True).click()
    assert response.value.ok
    assert response.value.url.endswith('/holdings/'+before['资金']['id']+'/cost')
    assert response.value.request.post_data_json['snapshot_id']==before['资金']['snapshot_id']
    expect(editor).to_have_count(0)
    after=usdc()
    assert after['资金']['cost']=='15.25'
    for part in ('理财','现货'):
        assert after[part]['cost']==before[part]['cost']
    print('PASS actual cost edit bound to original funding holding and snapshot only',flush=True)
    page.locator('#holdings').evaluate("el=>el.scrollIntoView({block:'start'})")
    for name,qty in [('全部','30.11111113'),('资金','16'),('理财','14.00000001'),('现货','0.11111112')]:
        page.locator('#holdings button.sel').filter(has_text='筛选').first.click()
        if name=='全部':
            page.locator('.fp-row').filter(has_text='平台').get_by_role('button',name='币安',exact=True).click()
        strip=page.locator('.fp-row').filter(has_text='分区')
        strip.get_by_role('button',name=name,exact=True).click()
        if name=='资金':
            page.wait_for_timeout(350)
            page.screenshot(path=OUT/'partition.png')
        page.keyboard.press('Escape')
        rows=export(page)
        assert [r['quantity'] for r in rows if r['symbol']=='USDC']==[qty], (name,rows)
        if name=='全部':
            assert [r['quantity'] for r in rows if r['symbol']=='U']==['10.5']
            assert all(r['symbol'] not in ('LDU','LDUSDC') for r in rows)
    page.goto(URL+'/?ui=classic#overview')
    page.reload()
    expect(page.locator('.metrics')).to_contain_text('6 个账户分区')
    page.get_by_label('账户分区',exact=True).select_option(label='币安演示 · 资金')
    expect(page.locator('#holdings-detail')).to_contain_text('AAPL')
    expect(page.locator('#holdings-detail')).not_to_contain_text('LDO')
    page.get_by_label('账户分区',exact=True).scroll_into_view_if_needed()
    page.screenshot(path=OUT/'classic.png')
    # A granted subset with no completed import must not look like the full account.
    partial=service.create_account(ident,'单范围演示')['id']
    service.configure(ConnectionBody(adapter_id=ident,account_id=partial,method='api',scopes=['stocks'],
        accepted_digest=preview['digest'],accepted_permissions=preview['permission_hash']))
    for mode,route in [('new','sync'),('classic','adapters')]:
        page.goto(URL+'/?ui='+mode+'#'+route)
        page.reload()
        if mode=='classic':
            page.get_by_role('button',name='平台与适配包',exact=True).click()
        verified=page.get_by_role('group',name='币安演示的同步范围',exact=True)
        subset=page.get_by_role('group',name='单范围演示的同步范围',exact=True)
        expect(verified).to_contain_text('最近已核验 4')
        expect(subset).to_contain_text('已选 1')
        expect(subset).to_contain_text('最近已核验 0')
        expect(subset.locator('.scope-detail').filter(has_text='真实美股')).to_contain_text('已授权 · 待核验')
        expect(subset.get_by_text('未选',exact=True)).to_have_count(3)
        subset.evaluate("el=>el.scrollIntoView({block:'center'})")
        page.wait_for_timeout(400)
        assert subset.evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        page.screenshot(path=OUT/f'accounts-{mode}.png')
    print('PASS both account pages distinguish verified, selected and unselected scopes', flush=True)


def check_task_choices(service, page):
    """A signed method needs to be usable on the first setup, even with no retained plan."""
    release = json.loads((ROOT / 'packaging/connector-release.json').read_bytes())
    initial = service.vault.all('connector_connection')
    rows = []
    for record in release['packages']:
        ident = record['id']
        preview = service.inspect((ROOT / record['path']).read_bytes())
        if not service.vault.get('connector_package', ident):
            service.install(preview['preview_id'], preview['digest'], preview['permission_hash'])
        account = service.create_account(ident, '界面测试账户')['id']
        rows.append((ident, account, preview['manifest']['methods']))
    page.goto(URL+'/?ui=new#adapters')
    page.reload()
    examined = set()
    for ident, account, methods in rows:
        card = page.locator(f'.ad-card[data-adapter-id="{ident}"]')
        card.get_by_role('button', name='配置账户', exact=True).click()
        wizard = page.locator('.account-wizard')
        wizard.get_by_label('账户（必填）').select_option(account)
        forward = wizard.locator('.modal-actions button.primary')
        forward.click()
        choices = wizard.get_by_label('同步方式（必填）')
        expect(choices.locator('option')).to_have_count(len(methods))
        for method, spec in methods.items():
            choices.select_option(method)
            expect(choices).to_have_value(method)
            expect(choices.locator('option:checked')).to_have_text(spec['label'])
            forward.click()
            expect(choices).to_have_count(0)
            wizard.locator('.wizard-back').click()
            expect(choices).to_have_value(method)
            examined.add((ident, method))
        print('PASS new wizard', ident, list(methods), flush=True)
        page.keyboard.press('Escape')
        expect(wizard).to_have_count(0)
    assert len(examined) == 10
    assert service.vault.all('connector_connection') == initial


def run():
    OUT.mkdir(exist_ok=True)
    with TemporaryDirectory() as temp, MonkeyPatch.context() as patch:
        vault=Vault(Path(temp),test_key=b'K'*32)
        app=create_app(vault,run_scheduler=False,local_port=PORT,instance_label='本机验收 · 合成数据')
        service=app.state.engine.connectors
        # No bundles. Keep only the publisher trust root for later file imports.
        patch.setattr('backend.connector_v3.bundled.RELEASE_FILE',Path(temp)/'empty.json')
        server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=PORT,log_level='error'))
        thread=threading.Thread(target=server.run,daemon=True)
        with closing(vault.db), TestClient(app,base_url=URL) as client:
            client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
            assert not client.get('/api/adapters').json()['bundled']
            seed_manual(client,'ROUNDING.A')
            thread.start()
            try:
                for _ in range(100):
                    if server.started:break
                    time.sleep(.1)
                assert server.started
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(channel='chrome',headless=True)
                    page=browser.new_page(viewport={'width':1500,'height':940},reduced_motion='reduce')
                    page.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
                    errors=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    expect.set_options(timeout=20000)
                    try:
                        visit_all(page)
                        page.screenshot(path=OUT/'manual.png')
                        check_settings(page,vault)
                        print('PASS no packages, six pages, both settings dialogs, persisted source selection',flush=True)
                        with MonkeyPatch.context() as transport:
                            synthetic_api(transport)
                            ident='dev.harbor.ui'
                            key=configure(client,ident,build(ident))
                            service.commit(service.preview(key)['preview_id'])
                        page.goto(URL+'/?ui=new#overview')
                        page.reload()
                        expect(page.locator('#holdings')).to_contain_text('SYNTHA')
                        assert {r['symbol'] for r in export(page)}>={'SYNTHA','SYNTHB'}
                        page.screenshot(path=OUT/'standalone.png')
                        print('PASS independent signed platform display and browser CSV',flush=True)
                        check_signed_partitions(service,page,patch)
                        print('PASS verified receipt, three partitions, exact quantities, CSV, source chooser and classic',flush=True)
                        check_task_choices(service, page)
                        for record in vault.all('connector_package'):
                            service.action(record['id'],'uninstall',record['revision'])
                        assert not client.get('/api/dashboard').json()['installed_adapters']
                        visit_all(page)
                        assert {r['symbol'] for r in export(page)}>={'SYNTHA','USDC','ROUNDING.A'}
                        assert not errors,errors
                        print('PASS six pages after uninstalling every platform, historical rows and export',flush=True)
                    except Exception:
                        page.screenshot(path=OUT/'failure.png')
                        print('BROWSER',errors)
                        raise
                    finally:browser.close()
            finally:
                server.should_exit=True
                thread.join(8)


if __name__=='__main__':
    run()
