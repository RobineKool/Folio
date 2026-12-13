"""Workflow and visual checks for the redesigned pages, on the synthetic preview only."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8799'
OUT = ROOT / 'tmp/frontend-redesign/out/real-acceptance'


def run():
    expect.set_options(timeout=30000)
    with urlopen(URL + '/api/bootstrap') as response:
        assert json.load(response)['instance_label'] == '新界面预览 · 合成数据'
    OUT.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
        context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))

        def check(name):
            results.append(name)
            print('PASS', name, flush=True)

        missing = [False]
        def history(route):
            response = route.fetch()
            data = response.json()
            data['history'] = [{'date': f'2026-10-{i:02d}', 'net': str(v), 'accounts': []}
                               for i, v in enumerate([30000, 30100, 29800, 31600, 32405], 1)]
            if missing[0]:
                data['missing_valuations'] = 1
            route.fulfill(response=response, json=data)

        page.route('**/api/dashboard*', history)
        page.goto(URL + '/?ui=new#analysis')
        expect(page.locator('#analysis-holdings')).to_be_visible()
        page.evaluate('document.fonts.ready')
        expect(page.locator('.pl-row').filter(has_text='MSFT')).to_contain_text('4,500.00')
        expect(page.locator('.pl-row').filter(has_text='MSFT')).to_contain_text('+420.00')
        chart = page.get_by_role('group', name=re.compile('净资产记录曲线'))
        chart.focus()
        chart.press('Home')
        expect(page.locator('.chart-tip')).to_contain_text('30,000.00')
        chart.press('End')
        expect(page.locator('.chart-tip')).to_contain_text('32,405.00')
        page.locator('.pl-row').filter(has_text='MSFT').get_by_role('button', name=re.compile('核对成本')).click()
        expect(page.get_by_role('dialog')).to_contain_text('MSFT')
        page.get_by_role('dialog').get_by_role('button', name='取消', exact=True).click()
        page.evaluate('scrollTo(0,0)')
        page.screenshot(path=str(OUT / 'analysis-1440.png'))
        check('analysis real P&L, cost dialog and keyboard history selection')

        page.get_by_role('button', name=re.compile('03.*COLLECTION')).click()
        expect(page.locator('.grp-pane')).to_be_visible()
        name = '浏览器验收分类'
        page.get_by_role('button', name='新建分类', exact=True).click()
        dialog = page.get_by_role('dialog')
        expect(dialog.get_by_role('button', name='保存', exact=True)).to_be_disabled()
        dialog.get_by_role('textbox').fill(name)
        dialog.get_by_role('button', name=re.compile('玫瑰')).click()
        dialog.get_by_role('button', name='保存', exact=True).click()
        group_button = page.locator('.grp').filter(has_text=name)
        expect(group_button).to_be_visible()
        group_button.click()
        page.get_by_role('button', name='添加标签', exact=True).click()
        dialog.get_by_role('textbox').fill('验收标签')
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(page.locator('.gp-tag')).to_contain_text('验收标签')
        page.get_by_role('button', name='添加标签', exact=True).click()
        dialog.get_by_role('textbox').fill('验收标签')
        expect(dialog.get_by_role('button', name='保存', exact=True)).to_be_disabled()
        dialog.get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='重命名标签 验收标签', exact=True).click()
        dialog.get_by_role('textbox').fill('已重命名')
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(page.locator('.gp-tag')).to_contain_text('已重命名')
        page.get_by_role('button', name='删除分类 ' + name, exact=True).click()
        expect(dialog).to_contain_text('1 个标签')
        dialog.get_by_role('button', name='确认删除', exact=True).click()
        expect(group_button).to_have_count(0)
        check('tag group create/color, tag create/rename, duplicate guard and delete')

        page.locator('.gp-tag .bm').first.click()
        expect(page.locator('#holdings')).to_be_visible()
        expect(page.locator('.fline')).to_be_visible()
        assert page.locator('.row').count() < 12
        page.get_by_role('button', name=re.compile('03.*COLLECTION')).click()
        page.evaluate('scrollTo(0,0)')
        page.screenshot(path=str(OUT / 'collection-1440.png'))
        check('collection bookmark filters overview')

        # These checks measure page layout, not a notification's timed exit. Resizing
        # while a prior action's toast disappears can race its pointer hit target.
        expect(page.locator('.toast')).to_have_count(0, timeout=12000)
        for width in [1920, 1440, 1280, 1024, 768, 640, 390, 320]:
            page.set_viewport_size({'width': width, 'height': 1000})
            for nav, key in [('02.*ANALYSIS', 'analysis'), ('03.*COLLECTION', 'collection'), ('04.*SYNC', 'sync'), ('05.*ADAPTERS', 'adapters'), ('06.*SETTINGS', 'settings')]:
                page.get_by_role('button', name=re.compile(nav)).click()
                expect(page.locator('.page.is-current .hub')).to_be_visible()
                if key == 'adapters':
                    expect(page.locator('.ad-card h3').first).to_be_visible()
                if key == 'sync':
                    expect(page.locator('#sync-imports .imp').first).to_be_attached()
                if page.get_by_role('button', name='关闭提示', exact=True).count():
                    page.get_by_role('button', name='关闭提示', exact=True).last.click()
                page.evaluate('document.fonts.ready')
                # Reduced-motion entrances still take a rendered frame to settle.
                # Fonts can already be cached when navigating after a resize.
                page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
                if width >= 1100:
                    page.wait_for_function("document.querySelector('.mi.is-active .mi-tip').getBoundingClientRect().right <= document.querySelector('.cmd').getBoundingClientRect().right - 8")
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), (width, key)
                issues = page.locator('.page.is-current').evaluate("""root => [...root.querySelectorAll('.hub-slab,.pnl,.pl-row,.grp,.gp-tag,.task,.acc,.ad-card,.rec,.imp')].filter(e => e.getBoundingClientRect().width && (e.getBoundingClientRect().right > innerWidth + 2 || e.getBoundingClientRect().left < -2)).map(e=>e.className)""")
                assert not issues, (width, key, issues)
                if width in [1440, 390, 320]:
                    page.evaluate('scrollTo(0,0)')
                    page.screenshot(path=str(OUT / f'{key}-{width}.png'), full_page=width < 600)
            check(f'all five pages responsive {width}px')

        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.get_by_role('button', name=re.compile('04.*SYNC')).click()
        expect(page.locator('#sync-imports .imp').first).to_be_visible()
        page.locator('#sync-imports .imp').first.get_by_role('button', name=re.compile('撤销导入')).click()
        expect(dialog).to_contain_text('删除后的持仓来源')
        expect(dialog.get_by_role('button', name='确认删除并回退', exact=True)).to_be_enabled()
        dialog.get_by_role('button', name='取消', exact=True).click()
        page.locator('#sync-records').get_by_role('button', name='仅失败', exact=True).click()
        assert page.locator('#sync-records .rec').count() >= 1
        assert all('失败' in row.inner_text() for row in page.locator('#sync-records .rec').all())
        page.locator('#sync-tasks').get_by_role('button', name='配置账户', exact=True).click()
        expect(dialog).to_contain_text('选择平台配置账户')
        dialog.get_by_role('button', name='关闭', exact=True).last.click()
        page.locator('#sync-cash').get_by_role('button', name='记录余额', exact=True).click()
        expect(dialog).to_contain_text('场外现金')
        dialog.get_by_role('button', name='取消', exact=True).click()
        check('sync records, import deletion preview, configure and cash entries')

        page.get_by_role('button', name=re.compile('01.*OVERVIEW')).click()
        page.locator('.al-item').filter(has_text='查看记录').first.click()
        expect(page.locator('#sync-records')).to_be_in_viewport()
        assert page.get_by_role('combobox', name='按任务筛选同步记录').input_value()
        check('overview failure opens filtered sync records and focuses target')

        page.get_by_role('button', name=re.compile('01.*OVERVIEW')).click()
        page.locator('.al-item').filter(has_text='去同步').first.click()
        expect(page.locator('#sync-accounts')).to_be_in_viewport()
        expect(page.locator('#sync-accounts')).to_contain_text('当前没有可执行的同步任务')
        page.get_by_role('button', name=re.compile('01.*OVERVIEW')).click()
        page.get_by_role('button', name='删除或恢复资产', exact=True).click()
        dialog.get_by_role('button', name=re.compile('删除同步')).click()
        expect(page.locator('#sync-imports')).to_be_in_viewport()
        check('overview stale source and delete sync entries focus the relevant account or import section')

        missing[0] = True
        page.goto(URL + '/?ui=new#overview')
        page.locator('.al-item').filter(has_text='去更新').click()
        expect(page.locator('#market-task')).to_be_in_viewport()
        expect(page.locator('#market-task')).to_be_focused()
        missing[0] = False
        check('missing quote attention focuses the market task')

        page.get_by_role('button', name=re.compile('06.*SETTINGS')).click()
        page.get_by_label('设置备份密码', exact=True).fill('synthetic-backup-test-2026')
        page.get_by_label('再次输入密码', exact=True).fill('different')
        expect(page.get_by_role('button', name='导出备份', exact=True)).to_be_disabled()
        page.get_by_label('再次输入密码', exact=True).fill('synthetic-backup-test-2026')
        with page.expect_download() as download:
            page.get_by_role('button', name='导出备份', exact=True).click()
        backup_file = OUT / 'synthetic-test-backup.folio'
        download.value.save_as(backup_file)
        assert backup_file.read_bytes().startswith(b'FOLIOBACKUP1')
        page.get_by_label('恢复文件', exact=True).set_input_files(backup_file)
        page.get_by_label('原备份密码', exact=True).fill('incorrect-password')
        page.get_by_role('button', name='核对内容', exact=True).click()
        expect(page.locator('.rs-body [role="alert"]')).to_be_visible()
        page.get_by_label('原备份密码', exact=True).fill('synthetic-backup-test-2026')
        page.get_by_role('button', name='核对内容', exact=True).click()
        expect(page.locator('.rs-table')).to_be_visible()
        expect(page.locator('.rs-table tfoot')).to_contain_text('0')
        page.get_by_role('button', name='确认合并恢复', exact=True).click()
        expect(page.locator('.rs-done')).to_contain_text('0')
        expect(page.locator('.rs-body')).to_contain_text('合并恢复完成')
        page.get_by_role('button', name=re.compile('管理共用邮箱')).click()
        expect(dialog).to_contain_text('投资资料邮箱')
        dialog.get_by_role('button', name='关闭', exact=True).last.click()
        page.get_by_role('button', name=re.compile('设置网络')).click()
        expect(dialog).to_contain_text('API 与行情网络连接')
        dialog.get_by_role('button', name='关闭', exact=True).last.click()
        page.get_by_role('button', name='管理设置 ›', exact=True).click()
        expect(dialog).to_contain_text('行情与风险设置')
        dialog.get_by_role('button', name='取消', exact=True).click()
        check('encrypted backup export, bad password, read-only preview and idempotent restore; settings dialogs')

        page.get_by_role('button', name=re.compile('05.*ADAPTERS')).click()
        page.get_by_role('button', name='导入适配包', exact=True).click()
        dialog.get_by_role('button', name='HTTPS 地址', exact=True).click()
        dialog.get_by_role('textbox').fill('http://example.com/a.folio-adapter')
        expect(dialog.get_by_role('button', name='检查适配包', exact=True)).to_be_disabled()
        dialog.get_by_role('textbox').fill('https://example.com/a.folio-adapter')
        expect(dialog.get_by_role('button', name='检查适配包', exact=True)).to_be_enabled()
        dialog.get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='导入适配包', exact=True).click()
        dialog.get_by_label('适配包文件', exact=True).set_input_files(ROOT / 'backend/adapters/bundled/org.folio.usmart.folio-adapter')
        with page.expect_response('**/api/adapters/inspect') as inspected:
            dialog.get_by_role('button', name='检查适配包', exact=True).click()
        inspected_preview = inspected.value.json()
        expect(dialog.get_by_role('button', name='确认安装此版本', exact=True)).to_be_disabled()
        expect(dialog).to_contain_text('发布者指纹')
        dialog.get_by_role('button', name='取消', exact=True).click()
        url_calls = []
        page.route('**/api/adapters/inspect-url', lambda route: (url_calls.append(route.request.post_data_json), route.fulfill(json=inspected_preview)))
        page.get_by_role('button', name='导入适配包', exact=True).click()
        dialog.get_by_role('button', name='HTTPS 地址', exact=True).click()
        dialog.get_by_role('textbox').fill('https://example.com/a.folio-adapter')
        dialog.get_by_role('button', name='检查适配包', exact=True).click()
        expect(dialog.get_by_role('button', name='确认安装此版本', exact=True)).to_be_disabled()
        assert url_calls == [{'url': 'https://example.com/a.folio-adapter'}]
        dialog.get_by_role('button', name='取消', exact=True).click()
        page.unroute('**/api/adapters/inspect-url')
        page.locator('.ad-card').filter(has_text='盈立').first.get_by_role('button', name=re.compile('权限与发布信息')).click()
        expect(dialog).to_contain_text('权限与发布信息')
        dialog.get_by_role('button', name='关闭', exact=True).last.click()
        check('adapter local file inspection, isolated HTTPS review, consent gates and publisher/permission details')
        browser.close()
    assert not errors, errors
    (OUT / 'pages-report.json').write_text(json.dumps({'passed': results, 'errors': errors}, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    run()
