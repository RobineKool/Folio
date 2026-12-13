"""Exercise the shared import dialog with a temporary synthetic portfolio in Chrome."""
from pathlib import Path
import sys

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.capture_new_ui_guide import preview_server  # noqa: E402


def run():
    out = ROOT / 'tmp' / 'import-review'
    out.mkdir(parents=True, exist_ok=True)
    csv = ('symbol,name,category,risk,currency,quantity,price,value,cost,note\n'
           'AAPL,苹果,stock,medium,USD,2,100,200,180,\n'
           'USD,美元现金,cash,low,USD,50,1,50,,\n').encode()
    with preview_server(empty=True) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        for ui, width, height, motion, account in [
            ('new', 1440, 900, 'no-preference', '演示投资账户'),
            ('new', 390, 844, 'reduce', '日常投资账户'),
            ('classic', 1280, 800, 'reduce', '经典界面演示'),
            ('classic', 320, 640, 'reduce', '窄屏演示'),
        ]:
            page = browser.new_page(viewport={'width': width, 'height': height}, reduced_motion=motion)
            page.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
            page.goto(f'{url}/?ui={ui}#overview')
            dialog = page.get_by_role('dialog')
            for duplicate in (False, True):
                page.get_by_role('button', name='导入持仓', exact=True).first.click()
                dialog.get_by_role('button', name='CSV 导入', exact=True).click()
                dialog.get_by_label('账户名称').fill(account)
                dialog.locator('input[type=file]').set_input_files({
                    'name': 'holdings.csv', 'mimeType': 'text/csv', 'buffer': csv,
                })
                dialog.get_by_role('button', name='预览导入结果').click()
                badge = dialog.get_by_role('status')
                expect(badge).to_have_text('解析完成 · 待保存')
                expect(dialog.get_by_role('heading', name=account)).to_be_focused()
                expect(dialog.locator('tbody tr')).to_have_count(2)
                assert badge.bounding_box()['height'] < 60, (ui, width)
                assert dialog.locator('.preview-table').evaluate(
                    'el => el.scrollWidth <= el.clientWidth + 1'), (ui, width)
                assert dialog.locator('.modal-body').evaluate(
                    'el => el.scrollWidth <= el.clientWidth + 1'), (ui, width)
                if motion == 'reduce':
                    assert badge.locator('svg > *').first.evaluate(
                        "el => getComputedStyle(el).animationName !== 'import-check-draw'")
                if not duplicate and ui == 'new':
                    page.evaluate('document.fonts.ready')
                    dialog.screenshot(path=out / f'review-{width}.png', animations='disabled')
                dialog.get_by_role('button', name='确认并保存').click()
                expect(dialog).to_have_count(0)
                toast = page.locator('.toast').filter(has_text=account).last
                expect(toast).to_contain_text('这份快照已导入' if duplicate else '持仓已保存')
                expect(toast).to_contain_text('2 项持仓')
            if ui == 'new' and width == 1440:
                page.get_by_role('button', name='导入持仓', exact=True).first.click()
                code = dialog.get_by_placeholder('基金代码 / AAPL')
                code.fill('AAPL')
                preview = dialog.get_by_role('button', name='预览导入结果')
                preview.click()
                expect(dialog.locator('tbody tr')).to_have_count(1)
                expect(dialog.locator('.import-review-state')).to_be_visible()
                dialog.get_by_role('button', name='返回修改').click()
                expect(code).to_have_value('AAPL')
                preview.click()
                save = dialog.get_by_role('button', name='确认并保存')
                endpoint = '**/api/import/commit/*'
                page.route(endpoint, lambda route: route.fulfill(status=409, json={'detail': '合成测试：保存失败'}))
                save.click()
                expect(dialog).to_contain_text('合成测试：保存失败')
                expect(dialog.locator('.import-review-state')).to_contain_text('待保存')
                page.unroute(endpoint)
                save.click()
                expect(dialog).to_have_count(0)
                expect(page.locator('.toast').filter(has_text='1 项持仓')).to_contain_text('持仓已保存')
                print('PASS manual preview, back, save failure and retry', flush=True)
            page.close()
            print(f'PASS {ui} at {width}px: preview, save, duplicate', flush=True)
        browser.close()


if __name__ == '__main__':
    run()
