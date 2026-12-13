"""Page retry, settings failures, accessibility and polling checks on the synthetic UI.

System settings writes are intercepted: this never changes Windows startup or proxy settings.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8799'
OUT = ROOT / 'tmp/frontend-redesign/out/real-acceptance'


def run():
    with urlopen(URL + '/api/bootstrap') as response:
        assert json.load(response)['instance_label'] == '新界面预览 · 合成数据'
    expect.set_options(timeout=30000)
    checks, errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))

        def check(name):
            checks.append(name)
            print('PASS', name, flush=True)

        def history(route):
            response = route.fetch()
            data = response.json()
            data['history'] = [{'date': '2026-11-01', 'net': '30000', 'accounts': []},
                               {'date': '2026-11-02', 'net': '32000', 'accounts': []}]
            route.fulfill(response=response, json=data)

        page.route('**/api/dashboard*', history)
        page.goto(URL + '/?ui=new#analysis')
        expect(page.locator('.ch-line')).to_be_visible()
        page.evaluate('document.fonts.ready')
        page.wait_for_timeout(1800)
        page.evaluate("window.replays=0; document.addEventListener('animationstart', e=>{if(e.target.matches('.hub-slab,.pl-row,.ch-line,.ch-area'))window.replays++})")
        page.wait_for_timeout(6000)
        assert page.evaluate('window.replays') == 0
        fonts = page.evaluate("performance.getEntriesByType('resource').filter(e=>/noto-sans-sc/.test(e.name)).map(e=>e.name.split('/').pop())")
        assert any('noto-sans-sc-00-' in f for f in fonts), fonts
        assert len(fonts) < 6, fonts
        page.get_by_role('group', name=re.compile('净资产记录曲线')).focus()
        page.keyboard.press('Home')
        expect(page.locator('.chart-tip')).to_contain_text('30,000.00')
        page.keyboard.press('End')
        expect(page.locator('.chart-tip')).to_contain_text('32,000.00')
        assert page.locator('.chart-tip').evaluate('e=>e.getBoundingClientRect().right <= innerWidth'), 'chart tooltip overflow'
        check('unchanged polling leaves chart/slab entrances alone; fonts load only required slices; keyboard chart is readable')

        fail = [True]
        def adapters(route):
            if fail[0]:
                route.fulfill(status=503, json={'detail': '合成目录暂时不可用'})
            else:
                route.continue_()
        page.route('**/api/adapters', adapters)
        page.locator('.menu .mi').filter(has_text='ADAPTERS').click()
        expect(page.locator('.page.is-current [role="alert"]')).to_contain_text('合成目录暂时不可用')
        fail[0] = False
        page.locator('.page.is-current').get_by_role('button', name='重试', exact=True).click()
        expect(page.locator('.ad-card h3').first).to_be_visible()
        page.unroute('**/api/adapters', adapters)
        check('page resource failure is visible and retry restores the platform catalog')

        startup, startup_calls, reject = [False], [], [True]
        def connections(route):
            response = route.fetch()
            data = response.json()
            data['autostart'] = startup[0]
            route.fulfill(response=response, json=data)
        def save_startup(route):
            body = route.request.post_data_json
            startup_calls.append(body)
            if reject[0]:
                reject[0] = False
                route.fulfill(status=500, json={'detail': '合成启动设置保存失败'})
            else:
                startup[0] = body['enabled']
                route.fulfill(json={})
        page.route('**/api/connections', connections)
        page.route('**/api/settings/autostart', save_startup)
        page.locator('.menu .mi').filter(has_text='SETTINGS').click()
        toggle = page.get_by_role('switch', name='登录 Windows 时后台启动', exact=True)
        expect(toggle).to_be_enabled()
        toggle.click()
        expect(page.locator('.toast').filter(has_text='启动设置未保存')).to_be_visible()
        expect(toggle).to_have_attribute('aria-checked', 'false')
        toggle.click()
        expect(toggle).to_have_attribute('aria-checked', 'true')
        assert startup_calls == [{'enabled': True}, {'enabled': True}]

        network_calls = []
        page.route('**/api/settings/binance-network', lambda route: (network_calls.append(route.request.post_data_json), route.fulfill(json={'route': '合成手动代理', 'error': ''})))
        page.get_by_role('button', name='设置网络 ›', exact=True).click()
        dialog = page.get_by_role('dialog')
        dialog.get_by_role('combobox').select_option('manual')
        dialog.get_by_label('HTTP／混合代理地址', exact=True).fill('http://127.0.0.1:19999')
        dialog.get_by_role('button', name='保存网络设置', exact=True).click()
        expect(dialog.get_by_role('status')).to_contain_text('已保存')
        assert network_calls == [{'mode': 'manual', 'proxy_url': 'http://127.0.0.1:19999'}]
        dialog.get_by_role('button', name='关闭', exact=True).last.click()
        check('startup failure keeps prior state; startup and network save retain existing API contracts without OS changes')

        market_calls = []
        page.route('**/api/market/settings', lambda route: (market_calls.append(route.request.post_data_json), route.fulfill(json={})))
        page.get_by_role('button', name='管理设置 ›', exact=True).click()
        dialog.get_by_role('combobox', name=re.compile('同步方式')).select_option('daily')
        dialog.get_by_label('每天执行时间（24 小时制，逗号分隔）', exact=True).fill('09:00, 21:00')
        dialog.get_by_role('checkbox', name='包含参考估值', exact=True).focus()
        before = dialog.get_by_role('checkbox', name='包含参考估值', exact=True).is_checked()
        page.keyboard.press('Space')
        assert dialog.get_by_role('checkbox', name='包含参考估值', exact=True).is_checked() != before
        dialog.get_by_role('button', name='保存设置', exact=True).click()
        expect(dialog).to_have_count(0)
        assert market_calls[0]['schedule']['times'] == ['09:00', '21:00']
        assert market_calls[0]['include_estimates'] != before
        page.get_by_role('button', name=re.compile('经典界面.*切换并记住选择')).click()
        expect(dialog).to_have_accessible_name('切换到经典界面')
        dialog.get_by_role('button', name='切换经典界面', exact=True).click()
        expect(page.get_by_role('button', name='试用新界面', exact=True)).to_be_visible()
        assert page.evaluate("localStorage.getItem('folio-ui')") == 'classic'
        page.get_by_role('button', name='试用新界面', exact=True).click()
        expect(page.locator('.menu')).to_be_visible()
        check('market schedule serialization, keyboard checkbox and settings classic/new switch')

        # Same-second balances must not be rounded back before the latest record.
        page.clock.set_fixed_time(datetime(2026, 11, 6, 10, 30, 45, 500000, tzinfo=timezone.utc))
        cash_calls = []
        cash = {'id': 'cash-ui-clock', 'name': '时间精度验收', 'currency': 'USD', 'balance': '0',
                'note': '', 'as_of': '2026-11-06T10:30:45.400Z', 'version': 'cash-r1'}
        page.route('**/api/cash', lambda route: route.fulfill(json={'accounts': [cash]}))
        page.route('**/api/cash/cash-ui-clock', lambda route: (cash_calls.append(route.request.post_data_json), route.fulfill(json={})))
        page.get_by_role('button', name='场外现金', exact=True).click()
        dialog.get_by_role('combobox', name=re.compile('^现金账户')).select_option(cash['id'])
        expect(dialog.get_by_label('当前余额', exact=True)).to_have_value('0')
        expect(dialog.get_by_role('combobox', name='币种', exact=True)).to_be_disabled()
        dialog.get_by_label('当前余额', exact=True).fill('-1')
        expect(dialog.get_by_role('button', name='保存余额', exact=True)).to_be_disabled()
        dialog.get_by_label('当前余额', exact=True).fill('10.25')
        page.set_viewport_size({'width': 320, 'height': 640})
        expect(dialog.get_by_role('button', name='保存余额', exact=True)).to_be_visible()
        dialog.get_by_role('button', name='保存余额', exact=True).click()
        expect(dialog).to_have_count(0)
        assert cash_calls == [{'name': cash['name'], 'currency': 'USD', 'balance': '10.25',
                               'as_of': '2026-11-06T10:30:45.500Z', 'note': '', 'version': 'cash-r1'}]
        check('cash preserves same-second timestamp precision, zero balance, currency and version; narrow save remains reachable')
        browser.close()
    assert not errors, errors
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'page-safety-report.json').write_text(json.dumps({'passed': checks, 'fonts': fonts, 'errors': errors}, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    run()
