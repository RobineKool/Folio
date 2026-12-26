"""Browser regression for the built A frontend, using the isolated preview only.

Start tests/preview_abyss.py, then run this script. Chrome and Playwright are test tools;
no production dependency is added. Mutations affect only the disposable synthetic vault.
"""
from __future__ import annotations

import argparse
import json
import re
import time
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

    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True,
                                    args=['--use-angle=d3d11', '--ignore-gpu-blocklist'])

        def page(width=1440, height=900, reduced=False):
            context = browser.new_context(viewport={'width': width, 'height': height},
                                          reduced_motion='reduce' if reduced else 'no-preference')
            context.set_default_timeout(10000)
            context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
            tab = context.new_page()
            tab.on('pageerror', lambda error: errors.append(str(error)))
            return tab

        def open_overview(tab):
            tab.goto(url + '/?ui=new')
            expect(tab.locator('#holdings')).to_be_visible()
            welcome = tab.get_by_role('button', name='先用新界面', exact=True)
            if welcome.count():
                welcome.click()
            tab.evaluate('document.fonts.ready')

        def check(name):
            results.append(name)
            print('PASS', name, flush=True)

        tab = page()
        tab.goto(url + '/?ui=new&wave=1')
        expect(tab.locator('html.wave-mode-active')).to_have_count(1, timeout=20000)
        assert tab.locator('.pages').evaluate('e => !e.style.filter')
        # Sample the first full navigation, including the frame at which a new
        # page mounts. Report timing separately from hardware-independent checks.
        samples = tab.evaluate("""() => new Promise(resolve => {
            const frames = [], wave = document.querySelector('.wave-canvas');
            const start = performance.now();
            document.querySelectorAll('.menu .mi')[1].click();
            function sample(t) {
                const pages = document.querySelectorAll('.page.is-current:not([hidden])');
                const active = wave.classList.contains('is-active');
                frames.push([t, active, pages.length, pages[0]?.ariaLabel]);
                if (!active || t-start > 3000) resolve(frames);
                else requestAnimationFrame(sample);
            }
            requestAnimationFrame(sample);
        })""")
        assert samples[0][1] and not samples[-1][1]
        assert all(n == 1 for _, _, n, _ in samples)
        assert list(dict.fromkeys(s[3] for s in samples)) == ['资产总览', '盈亏分析']
        assert tab.locator('.pages').evaluate('e => !e.style.filter')
        gaps = sorted(b[0] - a[0] for a, b in zip(samples, samples[1:]))
        check(f'first wave keeps one page visible ({len(samples)} frames, p95 {gaps[int(.95*len(gaps))]:.1f} ms)')
        tab.evaluate("""() => {
            const menu = document.querySelectorAll('.menu .mi');
            menu[2].click(); menu[5].click();
        }""")
        expect(tab.locator('.page.is-current')).to_have_attribute('aria-label', '备份与设置')
        expect(tab.locator('.wave-canvas.is-active')).to_have_count(0)
        tab.get_by_role('button', name='试播一次', exact=True).click()
        expect(tab.locator('.wave-canvas.is-active')).to_have_count(1)
        tab.emulate_media(reduced_motion='reduce')
        expect(tab.locator('.wave-canvas')).to_have_count(0)
        assert tab.locator('.pages').evaluate('e => !e.style.filter')
        expect(tab.locator('.page.is-current')).to_have_attribute('aria-label', '备份与设置')
        check('wave redirect, settings replay and reduced-motion cleanup')
        tab.context.close()

        tab = page(reduced=True)
        open_overview(tab)
        expect(tab.get_by_role('button', name='动态视觉', exact=True)).to_have_attribute('aria-pressed', 'false')
        original_count = tab.locator('.item-list > li').count()
        assert original_count >= 12
        net = tab.locator('.slab-net .s-value').inner_text()
        tab.get_by_role('button', name=re.compile(r'^筛选 加密资产')).click()
        expect(tab.locator('.item-list > li')).to_have_count(3)
        assert tab.locator('.slab-net .s-value').inner_text() == net
        tab.get_by_role('tab', name=re.compile('ALL')).click()
        expect(tab.locator('.item-list > li')).to_have_count(original_count)
        tab.get_by_role('button', name=re.compile('按风险筛选：中风险')).click()
        assert all('中风险' in row.inner_text() for row in tab.locator('.row').all())
        tab.get_by_role('tab', name=re.compile('ALL')).click()
        search = tab.get_by_role('textbox', name='搜索标的', exact=True)
        search.fill('MSFT')
        expect(tab.locator('.item-list > li')).to_have_count(1)
        with tab.expect_download() as download:
            tab.get_by_role('button', name='导出 CSV').click()
        csv = Path(download.value.path()).read_text(encoding='utf-8-sig')
        assert len(csv.splitlines()) == 2 and 'MSFT' in csv
        search.fill('')
        expect(tab.locator('.item-list > li')).to_have_count(original_count)
        check('allocation/risk/search filters and CSV preserve total assets')

        holdings = tab.locator('#holdings')

        def set_highlight(label):
            tab.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
            styles = tab.get_by_role('group', name='持仓高亮风格', exact=True)
            option = styles.get_by_role('button', name=label, exact=True)
            option.click()
            expect(option).to_have_attribute('aria-pressed', 'true')
            tab.get_by_role('button', name=re.compile('01.*OVERVIEW')).click()

        fund = tab.locator('.row').filter(has_text='示例货币基金')
        expect(holdings).to_have_attribute('data-highlight', 'cut')
        fund.click()
        expect(fund.locator('.asset-imprint')).to_have_text(fund.locator('.asset-tile').inner_text())
        expect(fund.locator('.asset-imprint')).to_have_css('rotate', '18deg')
        set_highlight('潮汐套印')
        expect(fund.locator('.holding-highlight')).to_have_css('opacity', '1')
        tab.get_by_role('button', name='卡片显示').click()
        expect(tab.locator('.card-grid > li')).to_have_count(original_count)
        source_card = tab.locator('.card').filter(has_text='BTC ·')
        other_card = tab.locator('.card').filter(has_text='MSFT ·')
        dialog = tab.get_by_role('dialog')
        for style, label in (('潮汐套印', '修改成本'), ('斜切反白', '标签')):
            set_highlight(style)
            trigger = source_card.get_by_role('button', name=label, exact=True)
            trigger.click()
            expect(dialog).to_be_visible()
            if label == '标签':
                tab.keyboard.press('Escape')
            else:
                dialog.get_by_role('button', name='关闭', exact=True).click()
            expect(dialog).to_have_count(0)
            other_card.hover()
            expect(trigger).to_be_focused()
            expect(source_card.locator('.holding-highlight')).to_have_css('opacity', '0')
            expect(other_card.locator('.holding-highlight')).to_have_css('opacity', '1')
            expect(other_card.locator('.asset-imprint img')).to_be_visible()
            expect(other_card.locator('.asset-imprint')).to_have_css('rotate', '18deg')
        tab.get_by_role('button', name='卡片显示').hover()
        expect(other_card.locator('.holding-highlight')).to_have_css('opacity', '0')
        expect(source_card.locator('.holding-highlight')).to_have_css('opacity', '0')
        check('closing card actions restores button focus and only the hovered card stays highlighted')
        tab.locator('.card').filter(has_text='MSFT').get_by_role('button', name='长期储备', exact=True).click()
        assert tab.locator('.card').count() < original_count
        tab.get_by_role('button', name='全部清除', exact=True).click()
        set_highlight('潮汐套印')
        tab.reload()
        expect(tab.get_by_role('button', name='卡片显示')).to_have_attribute('aria-pressed', 'true')
        expect(holdings).to_have_attribute('data-highlight', 'tide')
        expect(tab.locator('.card-grid > li')).to_have_count(original_count)
        tab.locator('#holdings').scroll_into_view_if_needed()
        tab.screenshot(path=str(out / 'overview-cards.png'))
        tab.get_by_role('button', name='列表显示').click()
        expect(holdings).to_have_attribute('data-highlight', 'tide')
        check('highlight preference persists across views and reloads; logos and initials use a fixed tilt')
        eth = tab.locator('.row').filter(has_text='ETH ·')
        eth.click()
        dimensions = 'row => [row.offsetWidth, row.offsetHeight]'
        original_size = eth.evaluate(dimensions)
        tab.get_by_role('button', name='打标签', exact=True).click()
        dialog = tab.get_by_role('dialog')
        first_tag = dialog.get_by_role('button', name='观察仓', exact=True)
        offset = """button => {
            const b = button.getBoundingClientRect(), t = button.querySelector('.tag-choice-label').getBoundingClientRect();
            return (t.left + t.right - b.left - b.right) / 2;
        }"""
        assert abs(first_tag.evaluate(offset)) < 1
        button_size = first_tag.evaluate(dimensions)
        for label in ('观察仓', '每月核对'):
            dialog.get_by_role('button', name=label, exact=True).click()
        assert first_tag.evaluate(offset) > 7 and first_tag.evaluate(dimensions) == button_size
        dialog.get_by_role('button', name='保存标签').click()
        expect(eth.locator('.row-tag-count')).to_have_text('+1')
        assert eth.evaluate(dimensions) == original_size
        expect(tab.locator('.dt-tags .bm')).to_have_count(2)
        expect(eth.locator('.bm small')).to_have_count(0)
        expect(tab.locator('.dt-tags .bm small')).to_have_count(0)
        tab.get_by_role('button', name=re.compile('03.*COLLECTION')).click()
        show_groups = tab.get_by_role('switch', name='标签显示分类名')
        expect(show_groups).not_to_be_checked()
        show_groups.click()
        tab.reload()
        expect(show_groups).to_be_checked()
        tab.get_by_role('button', name=re.compile('01.*OVERVIEW')).click()
        eth.click()
        expect(eth.locator('.bm small')).to_be_visible()
        expect(tab.locator('.dt-tags .bm small')).to_have_count(2)
        assert eth.evaluate(dimensions) == original_size
        tab.get_by_role('button', name=re.compile('03.*COLLECTION')).click()
        show_groups.click()
        tab.get_by_role('button', name=re.compile('01.*OVERVIEW')).click()
        eth.click()
        expect(eth.locator('.bm small')).to_have_count(0)
        check('tag options center then shift without resizing; category names are opt-in and survive reload')
        tab.get_by_role('button', name='编辑标签', exact=True).click()
        dialog.get_by_role('button', name='清空选择').click()
        dialog.get_by_role('button', name='保存标签').click()
        expect(eth.locator('.bm')).to_have_count(0)
        check('adding multiple tags keeps the holding row dimensions and shows both tags in detail')
        tab.locator('.row').filter(has_text='MSFT').click()
        expect(tab.locator('.detail')).to_contain_text('MSFT')
        tab.get_by_role('button', name='修改成本', exact=True).click()
        dialog = tab.get_by_role('dialog')
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text('MSFT')
        dialog.get_by_role('button', name='剩余持仓总成本', exact=True).click()
        entry = dialog.get_by_role('textbox', name=re.compile('剩余持仓总成本'))
        entry.fill('-10')
        expect(dialog.get_by_role('button', name='保存成本')).to_be_disabled()
        entry.fill('4500')
        dialog.get_by_role('button', name='单位持仓成本价', exact=True).click()
        expect(dialog.get_by_role('textbox', name=re.compile('单位持仓成本价'))).to_have_value('375')
        dialog.get_by_role('button', name='保存成本').click()
        expect(dialog).to_have_count(0)
        expect(tab.locator('.detail')).to_contain_text('4,500.00')
        tab.get_by_role('button', name='编辑标签', exact=True).click()
        dialog = tab.get_by_role('dialog')
        tag = dialog.get_by_role('button', name=re.compile('观察仓'))
        tag.click()
        dialog.get_by_role('button', name='保存标签').click()
        expect(dialog).to_have_count(0)
        expect(tab.locator('.detail')).to_contain_text('观察仓')
        tab.get_by_role('button', name='编辑标签', exact=True).click()
        tab.get_by_role('dialog').get_by_role('button', name=re.compile('观察仓')).click()
        tab.get_by_role('dialog').get_by_role('button', name='保存标签').click()
        expect(tab.get_by_role('dialog')).to_have_count(0)
        for label in ['调整分类与风险', '修改盈亏']:
            tab.get_by_role('button', name=label, exact=True).click()
            expect(tab.get_by_role('dialog')).to_be_visible()
            tab.keyboard.press('Escape')
            expect(tab.get_by_role('dialog')).to_have_count(0)
        tab.locator('.dt-value button').click()
        expect(tab.get_by_role('dialog')).to_be_visible()
        tab.keyboard.press('Escape')
        check('cards persist; tags and cost save; classic holding dialogs open')

        tab.get_by_role('button', name='删除或恢复资产', exact=True).click()
        tab.get_by_role('button', name=re.compile('PORTFOLIO')).click()
        dialog = tab.get_by_role('dialog')
        dialog.get_by_role('textbox', name='搜索资产').fill('MSFT')
        dialog.locator('.am-check').click()
        expect(dialog.get_by_role('checkbox')).to_be_checked()
        dialog.get_by_role('button', name='移除所选').click()
        expect(dialog.get_by_role('button', name='确认移除')).to_have_class(re.compile('btn-danger'))
        dialog.get_by_role('button', name='确认移除').click()
        expect(tab.locator('.item-list > li')).to_have_count(original_count - 1)
        tab.get_by_role('button', name='撤销', exact=True).click()
        expect(tab.locator('.item-list > li')).to_have_count(original_count)
        check('asset removal requires confirmation and toast undo restores it')

        tab.route('**/api/settings/base?*', lambda route: route.fulfill(status=503, json={'detail': 'synthetic save failure'}))
        old_base = tab.get_by_role('combobox', name='记账货币').input_value()
        tab.get_by_role('combobox', name='记账货币').select_option('CNY' if old_base == 'USD' else 'USD')
        expect(tab.locator('.toast').filter(has_text='synthetic save failure')).to_be_visible()
        expect(tab.get_by_role('combobox', name='记账货币')).to_have_value(old_base)
        tab.unroute('**/api/settings/base?*')
        tab.get_by_role('combobox', name='记账货币').select_option('CNY')
        expect(tab.locator('.slab-net .s-value small')).to_have_text('CNY')
        tab.get_by_role('combobox', name='记账货币').select_option('USD')
        expect(tab.locator('.slab-net .s-value small')).to_have_text('USD')
        tab.get_by_role('button', name=re.compile('02.*ANALYSIS')).click()
        expect(tab.locator('#analysis-holdings')).to_be_visible()
        tab.go_back()
        expect(tab.locator('#holdings')).to_be_visible()
        tab.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
        tab.get_by_role('button', name=re.compile('经典界面.*切换并记住选择')).click()
        tab.get_by_role('dialog').get_by_role('button', name='切换经典界面', exact=True).click()
        expect(tab.get_by_role('button', name='试用新界面')).to_be_visible()
        assert not tab.locator('html.abyss-ui').count()
        tab.get_by_role('button', name='试用新界面').click()
        expect(tab.locator('#holdings')).to_be_visible()
        check('currency success/failure, browser Back and classic/new switching')
        tab.context.close()

        tab = page(reduced=True)
        tab.route('**/api/dashboard?*', lambda route: route.fulfill(status=503, json={'detail': 'synthetic startup failure'}))
        tab.goto(url + '/?ui=new')
        expect(tab.locator('.boot')).to_contain_text('synthetic startup failure')
        expect(tab.get_by_role('button', name='打开经典界面')).to_be_visible()
        tab.unroute('**/api/dashboard?*')
        tab.get_by_role('button', name='重新连接').click()
        expect(tab.locator('#holdings')).to_be_visible()
        check('first dashboard error offers retry and recovers')
        tab.context.close()

        tab = page(reduced=True)
        session = tab.request.get(url + '/api/bootstrap').json()
        response = tab.request.get(url + '/api/dashboard?base=USD', headers={'X-Folio-Token': session['token']})
        assert response.ok, response.text()
        snapshot = response.json()
        held = []
        tab.route('**/api/dashboard?*', lambda route: held.append(route))
        tab.goto(url + '/?ui=new')
        deadline = time.monotonic() + 5
        while not held and time.monotonic() < deadline:
            tab.wait_for_timeout(100)
        assert held, 'No first dashboard request observed'
        tab.wait_for_timeout(5300)
        assert len(held) == 1, 'A slow dashboard request was superseded by polling'
        held[0].fulfill(json=snapshot)
        expect(tab.locator('#holdings')).to_be_visible()
        check('a dashboard request slower than the poll interval can finish')
        tab.context.close()

        # Disabled motion skips WebGL entirely. Test failed context creation separately
        # by explicitly choosing full effects, including on a small CI machine.
        tab = page()
        tab.add_init_script("""
            localStorage.setItem('folio-motion-preference', 'full');
            const get = HTMLCanvasElement.prototype.getContext;
            HTMLCanvasElement.prototype.getContext = function(k, ...args) {
                return k.includes('webgl') ? null : get.call(this, k, ...args);
            };
        """)
        open_overview(tab)
        expect(tab.locator('html')).to_have_class(re.compile('no-webgl'))
        expect(tab.locator('.slab-net')).to_be_visible()
        check('static sea fallback without WebGL')
        tab.context.close()

        def motion_page(memory, threads):
            tab = page()
            tab.add_init_script("""
                Object.defineProperty(navigator, 'deviceMemory', {value: %d});
                Object.defineProperty(navigator, 'hardwareConcurrency', {value: %d});
                window.oceanRequests = 0;
                const get = HTMLCanvasElement.prototype.getContext;
                HTMLCanvasElement.prototype.getContext = function(k, ...args) {
                    if (this.id === 'ocean' && k === 'webgl') {
                        this.dataset.requests = String(++window.oceanRequests);
                    }
                    return get.call(this, k, ...args);
                };
            """ % (memory, threads))
            return tab

        tab = motion_page(4, 4)
        open_overview(tab)
        expect(tab.locator('.abyss.motion-light')).to_be_visible()
        expect(tab.locator('.is-intro, .is-entering')).to_have_count(0)
        amount = tab.locator('.slab-net .s-value strong').inner_text()
        assert amount not in ('', '0.00', '—')
        tab.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
        modes = tab.get_by_role('group', name='动效模式')
        expect(modes.get_by_role('button', name='自动')).to_have_attribute('aria-pressed', 'true')
        assert tab.evaluate('window.oceanRequests') == 0
        modes.get_by_role('button', name='完整').click()
        expect(tab.locator('#ocean')).to_have_attribute('data-requests', '1')
        open_overview(tab)
        expect(tab.locator('.abyss.is-intro')).to_be_visible()
        expect(tab.locator('.slab-net .s-value strong')).to_have_text(amount)
        assert tab.evaluate('window.oceanRequests') == 1
        tab.emulate_media(reduced_motion='reduce')
        open_overview(tab)
        expect(tab.locator('.tb-btn')).to_have_attribute('aria-pressed', 'false')
        assert tab.evaluate('window.oceanRequests') == 0
        tab.emulate_media(reduced_motion='no-preference')
        expect(tab.locator('#ocean')).to_have_attribute('data-requests', '1')
        tab.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
        modes.get_by_role('button', name='自动').click()
        open_overview(tab)
        expect(tab.locator('.abyss.motion-light')).to_be_visible()
        expect(tab.locator('.slab-net .s-value strong')).to_have_text(amount)
        assert tab.evaluate('window.oceanRequests') == 0
        check('automatic light mode, saved full override, OS reduction and reset to auto')
        tab.context.close()

        tab = motion_page(8, 16)
        open_overview(tab)
        expect(tab.locator('.abyss.is-intro')).to_be_visible()
        expect(tab.locator('#ocean')).to_have_attribute('data-requests', '1')
        tab.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
        modes = tab.get_by_role('group', name='动效模式')
        modes.get_by_role('button', name='精简').click()
        expect(tab.locator('.abyss.motion-light')).to_be_visible()
        open_overview(tab)
        expect(tab.locator('.abyss.motion-light')).to_be_visible()
        expect(tab.locator('.slab-net .s-value strong')).to_have_text(amount)
        assert tab.evaluate('window.oceanRequests') == 0
        tab.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
        pause = tab.get_by_role('switch', name='设置动态视觉')
        pause.click()
        modes.get_by_role('button', name='自动').click()
        expect(pause).to_have_attribute('aria-checked', 'false')
        assert tab.evaluate('window.oceanRequests') == 0
        pause.click()
        expect(tab.locator('#ocean')).to_have_attribute('data-requests', '1')
        check('automatic full mode, saved light override and changing modes while paused')
        tab.context.close()

        tab = page()
        open_overview(tab)
        tab.wait_for_timeout(3200)
        tab.locator('.item-list').scroll_into_view_if_needed()
        tab.wait_for_timeout(800)
        tab.evaluate("window.replays=0; document.addEventListener('animationstart',e=>{if(e.target.matches('.row,.slab,.ring-seg circle'))window.replays++})")
        tab.wait_for_timeout(5400)
        assert tab.evaluate('window.replays') == 0
        tab.get_by_role('tab', name=re.compile('STOCKS')).click()
        tab.evaluate("document.querySelector('.tb-btn').click()")
        tab.wait_for_timeout(100)
        assert tab.locator('.item-list').evaluate("e=>!e.getAnimations({subtree:true}).some(a=>a.playState==='running')")
        pose = tab.locator('.crystal line').first.get_attribute('x1')
        tab.wait_for_timeout(200)
        assert pose == tab.locator('.crystal line').first.get_attribute('x1')
        check('unchanged polling does not replay entrances; motion off cancels list and crystal motion')
        tab.context.close()

        tab = page(reduced=True)
        open_overview(tab)
        headers = {'X-Folio-Token': tab.request.get(url + '/api/bootstrap').json()['token']}
        snapshot = tab.request.get(url + '/api/dashboard?base=USD', headers=headers).json()
        held = []
        def hold_old(route):
            if route.request.url.endswith('base=USD'):
                held.append(route)
            else:
                route.continue_()
        tab.route('**/api/dashboard?*', hold_old)
        deadline = time.monotonic() + 9
        while not held and time.monotonic() < deadline:
            tab.wait_for_timeout(100)
        assert held, 'No dashboard poll observed'
        tab.get_by_role('combobox', name='记账货币').select_option('CNY')
        expect(tab.locator('.slab-net .s-value small')).to_have_text('CNY')
        net = tab.locator('.slab-net .s-value').inner_text()
        held[0].fulfill(json={**snapshot, 'net': '999999999'})
        tab.wait_for_timeout(150)
        assert tab.locator('.slab-net .s-value').inner_text() == net
        tab.unroute('**/api/dashboard?*')
        tab.get_by_role('combobox', name='记账货币').select_option('USD')
        expect(tab.locator('.slab-net .s-value small')).to_have_text('USD')
        check('late old-currency response cannot overwrite new-currency values')
        tab.context.close()

        for width, height in [(1920, 1080), (1440, 900), (1280, 720), (1024, 768), (768, 1024), (640, 800), (390, 844), (320, 640)]:
            tab = page(width, height, reduced=True)
            open_overview(tab)
            tab.screenshot(path=str(out / f'overview-{width}.png'))
            # Check meaningful content boxes, not the decorative offscreen watermarks or tilted shadows.
            for selector in ['.stage', '.overview-status', '.ring', '.stats', '.items-head', '.s-value']:
                for node in tab.locator(selector).all():
                    box = node.bounding_box()
                    assert box and box['width'] > 0, (width, selector, box)
                    assert box['x'] >= -2 and box['x'] + box['width'] <= width + 2, (width, selector, box)
            # Content boxes alone miss skewed pseudo-elements, which used to be cut by .stage.
            stage_left = tab.locator('.stage').bounding_box()['x']
            for label in tab.locator('.rl').all():
                box = label.bounding_box()
                assert box['x'] >= max(0, stage_left) + 2, (width, 'clipped ring label', box)
                assert label.locator('b').evaluate('e => e.scrollWidth <= e.clientWidth + 1'), (width, label.inner_text())
            for selector in ['.row:not(.is-sel)', '.tabs[role=tablist] .tab']:
                shape = tab.locator(selector).first.evaluate("""e => {
                    const box = e.getBoundingClientRect(), style = getComputedStyle(e, '::before');
                    const scale = box.width / e.offsetWidth;
                    const matrix = new DOMMatrixReadOnly(style.transform);
                    const overhang = Math.abs(matrix.c) * parseFloat(style.height) * scale / 2;
                    return {left: box.left - overhang, scrollLeft: e.parentElement.getBoundingClientRect().left};
                }""")
                assert shape['left'] >= max(0, stage_left) + 1, (width, selector, shape)
                if selector.startswith('.tabs'):
                    assert shape['left'] >= shape['scrollLeft'], (width, 'tab clips its own slanted edge', shape)
            if width in (1440, 1920):
                tab.locator('.ring').evaluate('e => window.scrollTo(0, e.getBoundingClientRect().top + scrollY - 100)')
                crop = tab.locator('.ring').evaluate("""e => {
                    const rects = [e, ...e.querySelectorAll('.rl')].map(n => n.getBoundingClientRect());
                    const x = Math.max(0, Math.floor(Math.min(...rects.map(r => r.left))) - 18);
                    const y = Math.max(0, Math.floor(Math.min(...rects.map(r => r.top))) - 18);
                    return {x, y, width: Math.ceil(Math.max(...rects.map(r => r.right))) + 18 - x,
                        height: Math.ceil(Math.max(...rects.map(r => r.bottom))) + 18 - y};
                }""")
                tab.screenshot(path=str(out / f'ring-{width}.png'), clip=crop)
            tab.locator('#holdings').evaluate('e => window.scrollTo(0, e.getBoundingClientRect().top + scrollY - 24)')
            expect(tab.locator('.row').first).to_be_visible()
            tab.screenshot(path=str(out / f'holdings-{width}.png'))
            tab.locator('.row').filter(has_text='MSFT').click()
            tab.get_by_role('button', name='修改成本', exact=True).click()
            dialog = tab.get_by_role('dialog')
            expect(dialog).to_be_visible()
            tab.evaluate("async () => { await Promise.all(document.querySelector('dialog').getAnimations().map(a=>a.finished.catch(()=>{}))); }")
            for button in dialog.get_by_role('button').all():
                if button.is_visible():
                    box = button.bounding_box()
                    assert box['x'] >= -2 and box['x'] + box['width'] <= width + 2, (width, 'dialog button', box)
            tab.screenshot(path=str(out / f'cost-{width}.png'))
            tab.keyboard.press('Escape')
            expect(dialog).to_have_count(0)
            tab.context.close()
            check(f'{width}x{height} layout, unclipped ring/row/tab edges and dialog')

        assert not errors, errors
        browser.close()
    report = {'passed': len(results), 'checks': results, 'page_errors': errors}
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:8799')
    parser.add_argument('--out', type=Path, default=ROOT / 'tmp/frontend-redesign/out/real-acceptance')
    args = parser.parse_args()
    run(args.url.rstrip('/'), args.out)
