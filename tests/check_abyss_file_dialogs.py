"""File drop feedback and long sync previews, using only an isolated synthetic vault.

Connector responses are browser fixtures. No real credentials, external reads,
installs, commits or financial account changes are needed for these layout checks.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8799'
OUT = ROOT / 'tmp/frontend-redesign/out/file-dialogs'


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    results, errors, calls = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True, ignore_default_args=['--hide-scrollbars'])
        context = browser.new_context(viewport={'width': 1920, 'height': 1200}, reduced_motion='reduce')
        context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        def check(name):
            results.append(name)
            print('PASS', name, flush=True)

        def nav(key):
            page.locator('.menu .mi').filter(has_text=key).click()

        def transfer(names, size=16, directory=False):
            return page.evaluate_handle('''({names,size,directory}) => {
              const dt=new DataTransfer();
              for (const name of names) dt.items.add(new File([new Uint8Array(size)],name));
              if(directory) {
                window.__entry=DataTransferItem.prototype.webkitGetAsEntry;
                DataTransferItem.prototype.webkitGetAsEntry=()=>({isDirectory:true});
              }
              return dt;
            }''', {'names': names, 'size': size, 'directory': directory})

        def drag(zone, dt):
            page.locator('body').dispatch_event('dragenter', {'dataTransfer': dt})
            expect(zone).to_have_attribute('data-state', 'dragging')
            zone.dispatch_event('dragenter', {'dataTransfer': dt})
            zone.dispatch_event('dragover', {'dataTransfer': dt})
            expect(zone).to_have_attribute('data-state', 'over')
            expect(zone).to_contain_text('松开文件，放到这里')

        def bounds(dialog, head, body, actions):
            sizes = dialog.evaluate('''(d, selectors) => {
              const rect = e => {const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,bottom:r.bottom,right:r.right}};
              return {dialog:rect(d),...Object.fromEntries(Object.entries(selectors).map(([k,v])=>[k,rect(d.querySelector(v))]))};
            }''', {'head': head, 'body': body, 'actions': actions})
            w, h = page.viewport_size.values()
            for name, box in sizes.items():
                assert box['x'] >= 0 and box['y'] >= 0 and box['right'] <= w + 1 and box['bottom'] <= h + 1, (name, sizes, w, h)
            assert sizes['body']['h'] >= 60, sizes
            return sizes

        page.goto(URL + '/?ui=new#sync')
        bootstrap = page.request.get(URL + '/api/bootstrap').json()
        assert bootstrap['instance_label'] == '新界面预览 · 合成数据'
        headers = {'X-Folio-Token': bootstrap['token']}
        catalog = page.request.get(URL + '/api/adapters', headers=headers).json()
        package = copy.deepcopy(next(a for a in catalog['bundled'] if a['id'] == 'org.folio.binance'))
        package.update(enabled=True, installed=True, revision='fixture-package')
        catalog['installed'] = [package]
        account = {'id': 'drop-layout-account', 'name': '界面验收 · 合成账户',
                   'platform_id': package['id'], 'partitions': ['spot', 'funding', 'earn'], 'has_imports': False}
        connection = {'id': 'drop-layout-connection', 'protocol_version': 3, 'adapter_id': package['id'],
                      'account_id': account['id'], 'method': 'api', 'kind': 'api',
                      'scopes': ['spot', 'funding', 'earn'], 'config': {}, 'authorized': True,
                      'verified': True, 'running': False, 'credentials': {'api': True},
                      'identity_kind': 'stable', 'revision': 'fixture-connection',
                      'schedule': {'mode': 'off', 'minutes': 5, 'times': [], 'timezone': 'Asia/Hong_Kong'},
                      'state': {'status': 'success', 'last_success': '2026-11-07T01:00:00Z'}}
        preview = {'preview_id': 'fixture-preview', 'account_name': account['name'],
                   'identity_kind': 'stable', 'snapshots': [
                       {'partition_id': scope, 'as_of': '2026-11-07T01:00:00Z',
                        'summary': {'connector_scope': scope, 'valuation': 'quantity', 'totals': {}},
                        'warnings': ['仅核对本次钱包数量；请检查完整持仓后再确认。'],
                        'holdings': [{'name': f'示例资产 {i + 1:02}', 'symbol': f'TEST{i + 1:02}',
                                      'currency': 'USD', 'quantity': '0.00410776'} for i in range(24)]}
                       for scope in connection['scopes']]}

        page.route('**/api/adapters', lambda r: r.fulfill(json=catalog))
        page.route('**/api/accounts', lambda r: r.fulfill(json=[account]))

        def connectors(route):
            path = route.request.url.split('/api', 1)[1]
            calls.append(path)
            if path == '/connectors/connections':
                route.fulfill(json=[connection])
            elif path.endswith('/preview'):
                route.fulfill(json=preview)
            elif path.endswith(('/cancel', '/progress')):
                route.fulfill(json={})
            elif path.endswith('/baseline') and route.request.method=='GET':
                route.fulfill(json={'data':None,'revision':None,'valid':False})
            elif path.endswith('/baseline/parse-csv'):
                route.fulfill(json={'holdings':[{'symbol':'BASELINE-TEST','name':'基线示例','category':'stock',
                                                'quantity':'3','cost':'100'}]})
            else:
                route.abort('blockedbyclient')

        page.route('**/api/connectors/**', connectors)
        page.reload()
        page.locator('[id="task-connector:drop-layout-connection"]').get_by_role('button', name='立即同步', exact=True).click()
        dialog = page.get_by_role('dialog')
        dialog.get_by_role('button', name='查询并预览', exact=True).click()
        expect(dialog).to_contain_text('示例资产 24')
        sizes = [(2560,1440),(1920,1200),(1440,900),(1366,768),(1280,600),(1024,768),(800,450),(390,844),(320,568)]
        for width, height in sizes:
            page.set_viewport_size({'width': width, 'height': height})
            page.wait_for_function('''([w,h]) => {
              const root=document.documentElement,cw=root.clientWidth,ch=root.clientHeight;
              return innerWidth===w && innerHeight===h && Number(getComputedStyle(root).getPropertyValue('--uz'))===
                Number((cw<1100?1:Math.max(1,Math.min(1.35,cw/1440,ch/900))).toFixed(3));
            }''', arg=[width,height])
            # Chromium updates dynamic viewport units on the next rendering
            # opportunity, which can lag the resize event under parallel load.
            page.wait_for_function('''() => {
              const s=getComputedStyle(document.querySelector('dialog[open]'));
              return Math.abs(parseFloat(s.maxHeight)*Number(s.zoom)-(innerHeight-48))<1;
            }''')
            bounds(dialog, '.modal-head', '.modal-body', ':scope > .modal-actions')
            body = dialog.locator('.modal-body')
            assert body.evaluate('e=>e.scrollHeight>e.clientHeight')
            body.evaluate('e=>e.scrollTop=e.scrollHeight')
            last = dialog.locator('tbody tr').last
            expect(last).to_be_in_viewport()
            bounds(dialog, '.modal-head', '.modal-body', ':scope > .modal-actions')
            body.evaluate('e=>e.scrollTop=0')
            if width in (1920,320):
                page.screenshot(path=str(OUT / f'sync-long-{width}.png'))
        check('long three-wallet preview keeps header, steps and actions visible at nine viewport sizes; every row is reachable')
        assert '/connectors/commit' not in calls
        dialog.get_by_role('button', name='关闭', exact=True).click()
        expect(page.locator('[id="task-connector:drop-layout-connection"]').get_by_role('button', name='立即同步', exact=True)).to_be_focused()
        check('closing the preview restores focus and never confirms the fixture holdings')

        page.set_viewport_size({'width':1440,'height':900})
        nav('SETTINGS')
        backup = page.get_by_role('article', name='从备份恢复', include_hidden=True)
        zone = backup.locator('.file-drop-zone')
        expect(zone).to_contain_text('.folio · 单个文件 · 最大 12 MB')
        dt = transfer(['backup-test.folio'])
        drag(zone, dt)
        # Moving across icon/text descendants must not lose the accepted state.
        zone.locator('strong').dispatch_event('dragenter', {'dataTransfer':dt})
        zone.locator('strong').dispatch_event('dragover', {'dataTransfer':dt})
        expect(zone).to_have_attribute('data-state','over')
        page.locator('body').dispatch_event('dragover', {'dataTransfer':dt})
        expect(zone).to_have_attribute('data-state','dragging')
        page.locator('body').dispatch_event('drop', {'dataTransfer':dt})
        expect(backup.get_by_role('alert')).to_contain_text('请把文件拖到虚线区域内')
        drag(zone, dt)
        page.evaluate("window.dispatchEvent(new Event('dragend'))")
        expect(zone).to_have_attribute('data-state','idle')
        check('backup drag guidance distinguishes outside/inside, nested targets, missed drops and cancelled drags')

        for names, size, directory, message in [
            (['wrong.csv'],16,False,'文件类型不符'), (['empty.folio'],0,False,'文件为空'),
            (['a.folio','b.folio'],16,False,'请一次选择一个文件'),
            (['folder.folio'],16,True,'不支持拖入文件夹'),
            (['big.folio'],12*1024*1024+1,False,'文件过大')]:
            bad = transfer(names,size,directory)
            zone.dispatch_event('drop',{'dataTransfer':bad})
            if directory:
                page.evaluate('() => { DataTransferItem.prototype.webkitGetAsEntry=window.__entry; }')
            expect(backup.get_by_role('alert')).to_contain_text(message)
            bad.dispose()
        drag(zone,dt)
        zone.scroll_into_view_if_needed()
        backup.screenshot(path=str(OUT / 'backup-drag-over.png'))
        zone.dispatch_event('drop',{'dataTransfer':dt})
        expect(backup).to_contain_text('backup-test.folio')
        expect(backup.get_by_role('status')).to_contain_text('文件已接收')
        expect(backup.get_by_label('原备份密码',exact=True)).to_be_visible()
        backup.get_by_role('button',name='重选',exact=True).click()
        check('backup accepts a valid drop and rejects wrong type, empty, multiple, directory and oversized inputs')

        nav('ADAPTERS')
        page.get_by_role('button',name='导入适配包',exact=True).click()
        zone=dialog.locator('.file-drop-zone')
        expect(zone).to_have_attribute('data-state','idle')
        for width,height in sizes:
            page.set_viewport_size({'width':width,'height':height})
            page.wait_for_function('''() => {
              const box=document.querySelector('dialog[open] .am-box');
              const zoom=Number(getComputedStyle(box.parentElement).zoom);
              return Math.abs(parseFloat(getComputedStyle(box).maxHeight)*zoom-(innerHeight-48))<1;
            }''')
            bounds(dialog,'.am-head','.am-body','.am-actions')
        page.set_viewport_size({'width':1440,'height':900})
        package_dt=transfer(['package-test.folio-adapter'])
        drag(zone,package_dt)
        # Settings remains mounted but must not react while hidden or behind a modal.
        expect(backup.locator('.file-drop-zone')).to_have_attribute('data-state','idle')
        dialog.screenshot(path=str(OUT / 'adapter-drag-over.png'))
        zone.dispatch_event('drop',{'dataTransfer':package_dt})
        expect(dialog.get_by_role('status')).to_contain_text('点击“检查适配包”继续')
        expect(dialog.get_by_role('button',name='检查适配包',exact=True)).to_be_enabled()
        dialog.get_by_role('button',name='重新选择',exact=True).focus()
        with page.expect_file_chooser() as chooser:
            page.keyboard.press('Enter')
        chooser.value.set_files({'name':'keyboard.folio-adapter','mimeType':'application/octet-stream','buffer':b'fixture'})
        expect(zone).to_contain_text('keyboard.folio-adapter')
        dialog.screenshot(path=str(OUT / 'adapter-selected.png'))
        check('adapter import shares drop feedback and keyboard picker; hidden backup does not react; nine modal sizes fit')
        inspected=[]
        def inspect(route):
            inspected.append(route)
        page.route('**/api/adapters/inspect',inspect)
        assert not inspected
        dialog.get_by_role('button',name='检查适配包',exact=True).click()
        expect(zone).to_have_attribute('aria-disabled','true')
        expect(dialog.get_by_role('button',name='关闭',exact=True)).to_be_disabled()
        zone.dispatch_event('drop',{'dataTransfer':package_dt})
        expect(zone).to_contain_text('keyboard.folio-adapter')
        assert not page.evaluate('''() => {
          const dt=new DataTransfer();dt.items.add(new File(['fixture'],'busy.folio-adapter'));
          return document.body.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:dt}));
        }''')
        inspected[0].fulfill(status=400,json={'detail':'合成测试：请重新选择有效适配包。'})
        expect(dialog.get_by_role('alert')).to_contain_text('请重新选择有效适配包')
        assert len(inspected)==1
        dialog.get_by_role('button',name='关闭',exact=True).click()
        check('explicit adapter inspection locks selection, blocks outside file navigation and recovers from failure; drops never auto-install')

        nav('OVERVIEW')
        page.get_by_role('button',name='导入持仓',exact=True).click()
        dialog.get_by_role('button',name='CSV 导入',exact=True).click()
        zone=dialog.locator('.file-drop-zone')
        csv_dt=transfer(['holdings.csv'])
        drag(zone,csv_dt)
        zone.dispatch_event('drop',{'dataTransfer':csv_dt})
        expect(zone).to_contain_text('holdings.csv')
        expect(dialog.locator('.file-drop-feedback')).to_contain_text('预览导入结果')
        invalid_csv=transfer(['wrong.pdf'])
        zone.dispatch_event('drop',{'dataTransfer':invalid_csv})
        expect(dialog.get_by_role('alert')).to_contain_text('文件类型不符')
        expect(zone.locator('.file-drop-name')).to_have_count(0)
        dialog.get_by_role('button',name='关闭',exact=True).click()
        check('holdings CSV uses the same receiver and waits for explicit preview')

        # A long-lived connection can also expose a CSV baseline draft, or a PDF
        # file method. Both must use the same receiver without writing holdings.
        connection['method']='stock_history'
        connection['scopes']=package['manifest']['methods']['stock_history']['default_scopes']
        nav('SYNC')
        page.reload()
        page.locator('[id="task-connector:drop-layout-connection"]').get_by_role('button',name='立即同步',exact=True).click()
        zone=dialog.locator('.file-drop-zone')
        expect(zone).to_contain_text('最大 2 MB')
        csv_dt=transfer(['baseline.csv'])
        drag(zone,csv_dt)
        zone.dispatch_event('drop',{'dataTransfer':csv_dt})
        expect(dialog.get_by_label('第 1 项代码',exact=True)).to_have_value('BASELINE-TEST')
        expect(dialog.locator('.file-drop-feedback')).to_contain_text('文件已读入草稿')
        expect(dialog.get_by_role('button',name='确认并保存完整基线',exact=True)).to_be_disabled()
        dialog.get_by_role('button',name='关闭',exact=True).click()
        check('baseline CSV drop parses a draft and still requires confirmation before saving the baseline')

        pdf_package=copy.deepcopy(next(a for a in catalog['bundled'] if a['id']=='org.folio.usmart'))
        pdf_package.update(enabled=True,installed=True,revision='fixture-pdf-package')
        catalog['installed']=[pdf_package]
        account['platform_id']=pdf_package['id']
        connection.update(adapter_id=pdf_package['id'],method='file',kind='file',
                          scopes=pdf_package['manifest']['methods']['file']['default_scopes'])
        page.reload()
        page.locator('[id="task-connector:drop-layout-connection"]').get_by_role('button',name='立即同步',exact=True).click()
        zone=dialog.locator('.file-drop-zone')
        expect(zone).to_contain_text('.pdf')
        pdf_dt=transfer(['statement.pdf'])
        drag(zone,pdf_dt)
        zone.dispatch_event('drop',{'dataTransfer':pdf_dt})
        expect(zone).to_contain_text('statement.pdf')
        expect(dialog.locator('.file-drop-feedback')).to_contain_text('保存并继续')
        dialog.get_by_role('button',name='关闭',exact=True).click()
        check('account PDF input shares drag guidance and receipt without reading a real account')

        nav('SETTINGS')
        expect(backup.locator('.file-drop-zone')).to_have_attribute('data-state','idle')
        check('returning to the backup page retains a clean drag state')

        page.goto(URL+'/?ui=classic')
        page.get_by_role('button',name='导入持仓',exact=True).click()
        dialog.get_by_role('button',name='CSV 导入',exact=True).click()
        zone=dialog.locator('.file-drop-zone')
        classic_dt=transfer(['classic.csv'])
        drag(zone,classic_dt)
        zone.dispatch_event('drop',{'dataTransfer':classic_dt})
        expect(zone).to_contain_text('classic.csv')
        assert dialog.evaluate("d=>d.parentElement.tagName!=='BODY'")
        dialog.get_by_role('button',name='关闭',exact=True).click()
        check('shared file receiver also works in the classic import dialog without changing its mounting layout')
        assert not errors, errors
        (OUT / 'report.json').write_text(json.dumps({'passed':results,'page_errors':errors},ensure_ascii=False,indent=2),encoding='utf-8')
        print(f'{len(results)} checks passed; no page errors',flush=True)
        browser.close()


if __name__ == '__main__':
    run()
