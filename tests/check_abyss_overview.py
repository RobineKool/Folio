"""Exercise overview workflows against tests/preview_abyss.py's disposable vault.

Includes real manual/CSV saves, cash and holding edits, plus browser-only fixtures for
empty data and excluded receipts. No live account or external sync is used.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def run(url, out):
    with urlopen(url + '/api/bootstrap') as response:
        bootstrap = json.load(response)
    if bootstrap.get('instance_label') != '新界面预览 · 合成数据':
        raise RuntimeError('Refusing to run mutations outside the synthetic preview.')
    out.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    headers = {'X-Folio-Token': bootstrap['token']}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True,
                                    args=['--use-angle=d3d11', '--ignore-gpu-blocklist'])

        def page(width=1440, height=900, motion='reduce'):
            context = browser.new_context(viewport={'width': width, 'height': height}, reduced_motion=motion)
            context.set_default_timeout(10000)
            context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
            tab = context.new_page()
            tab.on('pageerror', lambda error: errors.append(str(error)))
            return tab

        def open_overview(tab):
            tab.goto(url + '/?ui=new')
            expect(tab.locator('#holdings')).to_be_visible()
            tab.evaluate('document.fonts.ready')

        def api(tab, path, body=None):
            response = (tab.request.get(url + '/api' + path, headers=headers) if body is None
                        else tab.request.post(url + '/api' + path, headers=headers, data=body))
            assert response.ok, (path, response.status, response.text())
            return response.json()

        def check(name):
            results.append(name)
            print('PASS', name, flush=True)

        tab = page()
        open_overview(tab)
        baseline = api(tab, '/dashboard?base=USD')
        rows = [r for r in baseline['holdings'] if not r.get('hidden_by_default')]
        original_count = len(rows)
        # An attention action must find its asset even when the current view hides it.
        tab.get_by_role('textbox', name='搜索标的', exact=True).fill('MSFT')
        expect(tab.locator('.item-list > li')).to_have_count(1)
        tab.locator('button.rl').hover()
        tooltip = tab.get_by_role('tooltip')
        cells = tooltip.locator('tbody tr td')
        expect(cells.nth(0)).to_contain_text('MSFT')
        expect(cells.nth(2)).to_have_text('100.0%')
        position = next(r for r in rows if r['symbol'] == 'MSFT')
        expect(cells.nth(3)).to_have_text(f"{float(position['base_value']) / float(baseline['gross']) * 100:.1f}%")
        tab.keyboard.press('Escape')
        expect(tooltip).to_have_count(0)
        # A single full circle has a painted stroke at the bottom of the ring.
        point = tab.locator('svg.donut').evaluate('''svg => {
            const p = new DOMPoint(120, 214).matrixTransform(svg.getScreenCTM());
            if (!document.elementFromPoint(p.x, p.y)?.closest('.ring-seg')) throw Error('Missed the sector');
            return [p.x, p.y];
        }''')
        tab.mouse.move(*point)
        sector = tab.locator('.ring-seg')
        tab.mouse.click(*point)
        expect(sector).to_have_attribute('aria-pressed', 'true')
        expect(tooltip).to_have_count(0)
        tab.mouse.click(*point)
        expect(sector).to_have_attribute('aria-pressed', 'false')
        check('only labels show the instrument and both weights, while painted sectors toggle the filter')
        tab.get_by_role('button', name='卡片显示').click()
        tab.locator('.fwrap > button').click()
        pop = tab.get_by_role('dialog', name='筛选持仓')
        pop.locator('.fp-row').nth(1).get_by_role('button', name='低风险', exact=True).click()
        pop.get_by_role('button', name='完成', exact=True).click()
        expect(tab.locator('.items-empty')).to_contain_text('没有符合条件')
        review = tab.locator('.al-item[data-kind=review]').filter(has_text='NVDA')
        review.click()
        expect(tab.get_by_role('dialog')).to_contain_text('NVDA')
        expect(tab.get_by_role('textbox', name='搜索标的', exact=True)).to_have_value('')
        expect(tab.locator('.fline')).to_have_count(0)
        expect(tab.locator('.card-grid > li')).to_have_count(original_count)
        tab.keyboard.press('Escape')
        expect(tab.get_by_role('dialog')).to_have_count(0)
        expect(review).to_be_focused()
        tab.get_by_role('button', name='列表显示').click()
        expect(tab.locator('.detail')).to_contain_text('NVDA')
        check('cost-review attention clears hiding filters, opens the right asset and restores keyboard focus')
        net = tab.locator('.slab-net .s-value').inner_text()
        ring = tab.locator('.ring-center > strong').inner_text()
        tab.locator('.fwrap > button').click()
        pop = tab.get_by_role('dialog', name='筛选持仓')
        filters = [
            (0, '盈立 SG', sum(r['source'] == 'usmart' for r in rows)),
            (1, '高风险', sum(r['risk'] == 'high' for r in rows)),
            (2, 'CNY', sum(r['currency'] == 'CNY' for r in rows)),
            (3, '尚未打标签', sum(not r.get('custom_tags') for r in rows)),
        ]
        for index, label, expected in filters:
            pop.locator('.fp-row').nth(index).get_by_role('button', name=label, exact=True).click()
            expect(tab.locator('.item-list > li')).to_have_count(expected)
            expect(tab.locator('.fline')).to_contain_text(label)
            assert tab.locator('.slab-net .s-value').inner_text() == net
            pop.get_by_role('button', name='全部重置').click()
            expect(tab.locator('.item-list > li')).to_have_count(original_count)
        pop.get_by_role('textbox', name='小额阈值', exact=True).fill('1000')
        pop.get_by_role('combobox', name='小额阈值币种').select_option('USD')
        pop.get_by_role('switch').click()
        # The broker cash and bank cash are two rows of the same USD instrument.
        expect(tab.locator('.fline')).to_contain_text('已隐藏小额 1 项')
        expect(tab.locator('.item-list > li')).to_have_count(original_count - 2)
        assert tab.locator('.ring-center > strong').inner_text() == ring
        assert tab.locator('.slab-net .s-value').inner_text() == net
        pop.get_by_role('button', name='完成', exact=True).click()
        tab.reload()
        expect(tab.locator('.item-list > li')).to_have_count(original_count - 2)
        tab.get_by_role('button', name='全部清除', exact=True).click()
        expect(tab.locator('.item-list > li')).to_have_count(original_count)
        for _ in range(6):
            tab.get_by_role('button', name='下一个分布维度').click()
        expect(tab.locator('.dim-sw b')).to_have_text('投资用途')
        tab.get_by_role('button', name=re.compile('^筛选 长期储备')).click()
        tagged = sum(any(t['name'] == '长期储备' for t in r.get('custom_tags', [])) for r in rows)
        expect(tab.locator('.item-list > li')).to_have_count(tagged)
        expect(tab.get_by_role('tab', name=re.compile('长期储备'))).to_have_attribute('aria-selected', 'true')
        check('platform/risk/currency/tag/small filters, persisted threshold and custom allocation')
        tab.context.close()

        tab = page(motion='no-preference')
        open_overview(tab)
        label = tab.locator('button.rl').first
        label.scroll_into_view_if_needed()
        tab.evaluate('''() => {
            window.tooltipTransitions = [];
            document.addEventListener('transitionrun', event => {
                const panel = event.target;
                if (panel.matches('[role="tooltip"]') && event.propertyName === 'opacity') {
                    window.tooltipTransitions.push(panel.dataset.leaving === 'true' ? 'exit' : 'enter');
                }
            });
        }''')
        label.hover()
        tooltip = tab.get_by_role('tooltip')
        expect(tooltip.locator('.allocation-tooltip-head strong')).to_have_text(label.locator('b').inner_text())
        expect(tooltip).to_have_css('opacity', '1')
        expect(tooltip).to_have_css('transform', 'none')
        tab.mouse.move(1, 1)
        expect(tab.locator('[role=tooltip]')).to_have_count(0)
        assert tab.evaluate('window.tooltipTransitions') == ['enter', 'exit']
        label.hover()
        alternate = tab.locator('button.rl').nth(1)
        alternate.hover()
        expect(tooltip.locator('.allocation-tooltip-head strong')).to_have_text(alternate.locator('b').inner_text())
        tab.keyboard.press('Escape')
        expect(tab.locator('[role=tooltip]')).to_have_count(0)
        alternate.hover()
        expect(tab.locator('[role=tooltip]')).to_have_count(0)
        motion = tab.get_by_role('button', name='动态视觉', exact=True)
        motion.click()
        expect(motion).to_have_attribute('aria-pressed', 'false')
        label.hover()
        expect(tooltip).to_have_attribute('data-moving', 'false')
        expect(tooltip).to_have_css('opacity', '1')
        assert tooltip.evaluate('panel => panel.getAnimations().map(a => a.transitionProperty)') == []
        tab.keyboard.press('Escape')
        expect(tab.locator('[role=tooltip]')).to_have_count(0)
        check('allocation labels animate in and out and respect the motion switch')
        tab.context.close()

        tab = page()
        open_overview(tab)
        # Remove only the exact test snapshots afterwards so the shared preview remains representative.
        imported = []
        try:
            for mode, symbol in [('manual', 'UI-MANUAL'), ('csv', 'UI-CSV')]:
                tab.get_by_role('button', name='导入持仓', exact=True).click()
                dialog = tab.get_by_role('dialog')
                dialog.get_by_label('账户名称', exact=True).fill('首页验收 ' + symbol)
                if mode == 'manual':
                    dialog.get_by_role('button', name='预览导入结果').click()
                    expect(dialog).to_contain_text('请填写每行的标的代码')
                    dialog.get_by_placeholder('基金代码 / AAPL').fill(symbol)
                    dialog.get_by_placeholder('名称', exact=True).fill('首页手动录入示例')
                    dialog.get_by_placeholder('数量', exact=True).fill('2')
                    dialog.get_by_placeholder('单价 / 净值').fill('150')
                    dialog.get_by_placeholder('未知请留空').fill('250')
                else:
                    dialog.get_by_role('button', name='CSV 导入', exact=True).click()
                    content = 'symbol,name,category,risk,currency,quantity,price,value,cost\nUI-CSV,首页 CSV 示例,stock,medium,USD,3,120,,300\n'
                    dialog.locator('input[type=file]').set_input_files({'name': 'overview-test.csv', 'mimeType': 'text/csv', 'buffer': content.encode('utf-8')})
                dialog.get_by_role('button', name='预览导入结果').click()
                expect(dialog.get_by_role('status')).to_have_text('解析完成 · 待保存')
                expect(dialog).to_contain_text(symbol)
                assert not any(r['symbol'] == symbol for r in api(tab, '/dashboard?base=USD')['holdings'])
                tab.screenshot(path=str(out / (mode + '-preview.png')))
                dialog.get_by_role('button', name='确认并保存').click()
                expect(dialog).to_have_count(0)
                expect(tab.locator('.row').filter(has_text=symbol)).to_be_visible()
                current = next(r for r in api(tab, '/dashboard?base=USD')['holdings'] if r['symbol'] == symbol)
                imported.append(current['snapshot_id'])
                assert float(current['value']) == (300 if mode == 'manual' else 360)
                check(mode + ' import validates, previews without saving, then commits')
        finally:
            for snapshot_id in imported:
                target = {'snapshot_id': snapshot_id}
                plan = api(tab, '/imports/removal-preview', target)
                assert plan['count'] == 1
                api(tab, '/imports/remove', {**target, 'revision': plan['revision']})
        tab.reload()
        expect(tab.locator('.item-list > li')).to_have_count(original_count)

        tab.get_by_role('button', name='场外现金', exact=True).click()
        dialog = tab.get_by_role('dialog')
        cash = next(a for a in api(tab, '/cash')['accounts'] if a['name'] == '示例银行')
        dialog.get_by_role('combobox', name=re.compile('^现金账户')).select_option(cash['id'])
        expect(dialog.get_by_label('当前余额', exact=True)).to_have_value(cash['balance'])
        try:
            dialog.get_by_label('当前余额', exact=True).fill(str(float(cash['balance']) + 25))
            dialog.get_by_role('button', name='保存余额').click()
            expect(dialog).to_have_count(0)
            expect(tab.locator('.row').filter(has_text='示例银行')).to_contain_text(f"{float(cash['balance']) + 25:,.2f}")
        finally:
            latest = next(a for a in api(tab, '/cash')['accounts'] if a['id'] == cash['id'])
            if latest['balance'] != cash['balance']:
                api(tab, '/cash/' + cash['id'], {**latest, 'balance': cash['balance'], 'as_of': datetime.now(timezone.utc).isoformat()})
        check('existing cash account saves its balance using version control')

        tab.locator('.row').filter(has_text='AAPL').click()
        tab.get_by_role('button', name='调整分类与风险', exact=True).click()
        dialog = tab.get_by_role('dialog')
        dialog.get_by_role('combobox', name=re.compile('^资产类型')).select_option('etf')
        dialog.get_by_role('combobox', name=re.compile('^风险判定方式')).select_option('manual')
        dialog.get_by_role('combobox', name=re.compile('^风险分类')).select_option('high')
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(dialog).to_have_count(0)
        expect(tab.locator('.detail .dt-tags')).to_contain_text('高风险')
        expect(tab.locator('.detail .dt-tags')).to_contain_text('ETF')
        tab.get_by_role('button', name='调整分类与风险', exact=True).click()
        original = next(r for r in rows if r['symbol'] == 'AAPL')
        dialog = tab.get_by_role('dialog')
        dialog.get_by_role('combobox', name=re.compile('^资产类型')).select_option(original['category'])
        dialog.get_by_role('combobox', name=re.compile('^风险分类')).select_option(original['risk'])
        dialog.get_by_role('combobox', name=re.compile('^风险判定方式')).select_option(original.get('risk_mode', 'auto'))
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(dialog).to_have_count(0)
        tab.get_by_role('button', name='修改盈亏', exact=True).click()
        dialog = tab.get_by_role('dialog')
        dialog.get_by_placeholder('盈利填正数，亏损填负数').fill('-123.45')
        dialog.get_by_role('button', name='保存盈亏', exact=True).click()
        expect(dialog).to_have_count(0)
        expect(tab.locator('.detail')).to_contain_text('-123.45')
        tab.get_by_role('button', name='修改盈亏', exact=True).click()
        tab.get_by_role('button', name='恢复自动盈亏', exact=True).click()
        expect(tab.get_by_role('dialog')).to_have_count(0)
        expect(tab.locator('.detail')).to_contain_text('+300.00')
        check('holding classification/risk and manual profit save and restore')

        # Exercise the real drag handlers with the browser's DataTransfer object.
        row = tab.locator('.item-list > li').filter(has_text='MSFT')
        transfer = tab.evaluate_handle('new DataTransfer()')
        row.dispatch_event('dragstart', {'dataTransfer': transfer})
        tab.locator('.trash').dispatch_event('drop', {'dataTransfer': transfer})
        dialog = tab.get_by_role('dialog')
        expect(dialog).to_contain_text('确认移除 1 项资产')
        expect(dialog).to_contain_text('MSFT')
        dialog.get_by_role('button', name='取消', exact=True).click()
        expect(dialog).to_have_count(0)
        scopes = api(tab, '/assets/manage')
        msft = next(r for r in rows if r['symbol'] == 'MSFT')
        for scope in scopes:
            if any(h['id'] == msft['id'] for h in scope['holdings']):
                scope['snapshot_id'] = 'synthetic-newer-snapshot'
        tab.route('**/api/assets/manage', lambda route: route.fulfill(json=scopes))
        row.dispatch_event('dragstart', {'dataTransfer': transfer})
        tab.locator('.trash').dispatch_event('drop', {'dataTransfer': transfer})
        expect(tab.get_by_role('dialog')).to_contain_text('持仓刚刚更新过')
        expect(tab.get_by_role('button', name='移除所选', exact=True)).to_be_disabled()
        tab.keyboard.press('Escape')
        tab.unroute('**/api/assets/manage')
        check('drag removal requests confirmation and rejects a stale snapshot')
        tab.context.close()

        tab = page(width=390, height=844)
        receipt = {**rows[0], 'id': 'synthetic-receipt', 'symbol': 'LDUSDT', 'name': '凭证示例',
                   'excluded': True, 'hidden_by_default': True, 'exclusion_reason': 'representation_receipt',
                   'quantity': '1800', 'receipt_match': {'symbol': 'USDT', 'matched_quantity': '1800',
                   'as_of': rows[0]['as_of'], 'label': 'Simple Earn 活期'}}
        tab.route('**/api/dashboard?*', lambda route: route.fulfill(json={**baseline, 'holdings': [*baseline['holdings'], receipt]}))
        open_overview(tab)
        expect(tab.locator('.item-list > li')).to_have_count(original_count)
        expect(tab.locator('.slab-count strong')).to_have_text(str(original_count))
        tab.locator('.ledger summary').click()
        expect(tab.get_by_role('table', name='凭证记账对账明细')).to_contain_text('已排除重复统计')
        expect(tab.locator('.row').filter(has_text='LDUSDT')).to_have_count(0)
        tab.locator('.ledger').scroll_into_view_if_needed()
        tab.screenshot(path=str(out / 'receipt-390.png'))
        check('excluded receipt is reconciled separately without inflating holdings')
        tab.context.close()

        tab = page(width=390, height=844)
        empty = {**baseline, 'holdings': [], 'sources': [], 'jobs': [], 'events': [], 'net': '0',
                 'gross': '0', 'liabilities': '0', 'missing_valuations': 0,
                 'pnl': {**baseline['pnl'], 'unrealized': None, 'percent': None, 'coverage': '0'}}
        tab.route('**/api/dashboard?*', lambda route: route.fulfill(json=empty))
        open_overview(tab)
        expect(tab.locator('.slab-net strong')).to_have_text('0.00')
        expect(tab.locator('.ring-empty')).to_be_visible()
        expect(tab.locator('.items-empty')).to_contain_text('还没有持仓')
        expect(tab.get_by_role('button', name='导出 CSV')).to_be_disabled()
        tab.screenshot(path=str(out / 'empty-390.png'))
        check('empty overview has clear import actions and no invalid totals')
        tab.context.close()

        tab = page()
        tab.goto(url + '/?ui=new&welcome')
        expect(tab.get_by_role('complementary', name='新界面说明')).to_be_visible()
        tab.get_by_role('button', name='先用新界面').click()
        expect(tab.get_by_role('complementary', name='新界面说明')).to_have_count(0)
        tab.context.close()
        assets = (ROOT / 'frontend/dist/assets').glob('*.js')
        abyss_chunk = next(asset.name for asset in assets if '持仓簿换上了新界面' in asset.read_text(encoding='utf-8'))
        tab = page()
        tab.route('**/assets/' + abyss_chunk, lambda route: route.abort())
        tab.goto(url + '/?ui=new')
        expect(tab.get_by_role('button', name='试用新界面')).to_be_visible()
        assert tab.evaluate("localStorage.getItem('folio-ui')") == 'new'
        assert not tab.locator('html.abyss-ui').count()
        tab.unroute('**/assets/' + abyss_chunk)
        tab.reload()
        expect(tab.locator('#holdings')).to_be_visible()
        check('welcome is replayable; failed new chunk falls back once and later recovers')
        tab.context.close()
        browser.close()

    assert not errors, errors
    report = {'passed': len(results), 'checks': results, 'page_errors': errors}
    (out / 'workflows-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:8799')
    parser.add_argument('--out', type=Path, default=ROOT / 'tmp/frontend-redesign/out/real-acceptance')
    args = parser.parse_args()
    run(args.url.rstrip('/'), args.out)
