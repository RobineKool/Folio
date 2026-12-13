"""Layout regression on preview_abyss.py's disposable synthetic vault only."""
import json
import re
import uuid
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

URL = 'http://127.0.0.1:8799'
OUT = Path(__file__).resolve().parents[1] / 'tmp/frontend-redesign/out/layout-repairs'
SIZES = [(1920, 1080), (1440, 900), (1280, 720), (1024, 600), (390, 844), (320, 640)]


def run():
    with urlopen(URL + '/api/bootstrap') as response:
        assert json.load(response)['instance_label'] == '新界面预览 · 合成数据'
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context(reduced_motion='reduce')
        context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))

        def dialog_bounds():
            page.evaluate('document.fonts.ready')
            page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
            dialog = page.locator('dialog[open]')
            box = dialog.bounding_box()
            size = page.viewport_size
            assert box['x'] >= 0 and box['x'] + box['width'] <= size['width'], box
            assert box['y'] >= 0 and box['y'] + box['height'] <= size['height'], box
            for button in dialog.locator('.am-actions button, :scope > .modal-actions button').all():
                b = button.bounding_box()
                assert b['x'] >= box['x'] and b['x'] + b['width'] <= box['x'] + box['width'] + 1, b
                assert b['y'] + b['height'] <= size['height'], b
            return dialog

        def choices_align():
            labels = page.locator('dialog[open] label').filter(has=page.locator('input[type=checkbox]'))
            assert labels.count()
            for label in labels.all():
                label.scroll_into_view_if_needed()
                aligned = label.evaluate('''e => {
                  const check = (e.querySelector(':scope > i') || e.querySelector('input')).getBoundingClientRect();
                  const walker = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
                  let n; while(n = walker.nextNode()) {
                    if(!n.textContent.trim()) continue;
                    const range = document.createRange(); range.selectNodeContents(n);
                    const text = range.getClientRects()[0];
                    return text && text.left > check.right && text.top < check.bottom && text.bottom > check.top;
                  }
                  return false;
                }''')
                assert aligned, label.inner_text()

        # Empty ring stays separate from both number and dimension controls.
        def empty(route):
            response = route.fetch()
            data = response.json()
            data['holdings'] = []
            route.fulfill(response=response, json=data)
        page.route('**/api/dashboard*', empty)
        for width, height in SIZES:
            page.set_viewport_size({'width': width, 'height': height})
            page.goto(URL + '/?ui=new')
            expect(page.locator('.ring-empty')).to_be_visible()
            page.evaluate('document.fonts.ready')
            hint = page.locator('.ring-empty').bounding_box()
            center = page.locator('.ring-center .dim-sw').bounding_box()
            assert hint['y'] >= center['y'] + center['height'], (width, hint, center)
            assert hint['x'] >= 0 and hint['x'] + hint['width'] <= width, (width, hint)
        page.locator('.ring').screenshot(path=str(OUT / 'empty-ring.png'))
        page.unroute('**/api/dashboard*', empty)

        # The taxonomy input used to lose its left slanted edge inside the body scroller.
        for width, height in SIZES:
            page.set_viewport_size({'width': width, 'height': height})
            page.goto(URL + '/?ui=new#collection')
            page.get_by_role('button', name='新建分类', exact=True).click()
            dialog = dialog_bounds()
            dialog.get_by_role('textbox').fill('较长的自定义分类名称，用于检查换行与书签边缘')
            page.evaluate('document.fonts.ready')
            assert dialog.locator('.am-body').evaluate('e => e.scrollWidth <= e.clientWidth + 1')
            shape = dialog.locator('.inp').evaluate('''e => {
              const rect = e.getBoundingClientRect(), s = getComputedStyle(e, '::before');
              const m = new DOMMatrixReadOnly(s.transform);
              return {left: rect.left - Math.abs(m.c) * parseFloat(s.height) / 2,
                clip: e.closest('.am-body').getBoundingClientRect().left};
            }''')
            assert shape['left'] >= shape['clip'], shape
            if width in (1440, 390):
                dialog.screenshot(path=str(OUT / f'taxonomy-{width}.png'))
            page.keyboard.press('Escape')

        # Install and wizard choices use different markup and share the same alignment contract.
        page.set_viewport_size({'width': 1440, 'height': 900})
        page.goto(URL + '/?ui=new#adapters')
        card = page.locator('[data-adapter-id="org.folio.binance"]')
        expect(card).to_be_visible()
        install = card.get_by_role('button', name='查看并安装', exact=True)
        if install.count():
            install.click()
            for width, height in SIZES:
                page.set_viewport_size({'width': width, 'height': height})
                dialog_bounds()
                choices_align()
            page.set_viewport_size({'width': 1440, 'height': 900})
            for checkbox in page.locator('dialog[open] input[type=checkbox]').all():
                checkbox.check()
            page.get_by_role('button', name='确认安装此版本', exact=True).click()
        card.get_by_role('button', name='配置账户', exact=True).click()
        page.get_by_label('账户名称（必填）', exact=True).fill('布局回归合成账户-' + uuid.uuid4().hex[:6])
        page.get_by_role('button', name='下一步', exact=True).click()
        expect(page.get_by_role('combobox', name='同步方式（必填）', exact=True)).to_be_visible()
        page.get_by_role('combobox', name='同步方式（必填）', exact=True).select_option('api')
        for step in range(2):
            for width, height in SIZES:
                page.set_viewport_size({'width': width, 'height': height})
                dialog_bounds()
                choices_align()
                if width in (1440, 390):
                    page.locator('dialog[open]').screenshot(path=str(OUT / f'wizard-{step}-{width}.png'))
            if step == 0:
                page.get_by_role('button', name='下一步', exact=True).click()
                expect(page.get_by_role('checkbox', name='我已核对本连接的数据访问范围', exact=True)).to_be_attached()
        page.keyboard.press('Escape')
        assert not errors, errors
        browser.close()
    print('PASS empty ring, taxonomy edges, install and wizard choices, dialog bounds at six sizes', flush=True)


if __name__ == '__main__':
    run()
