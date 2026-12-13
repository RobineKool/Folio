"""Critical A page flows: real local package/account actions and isolated browser API fixtures.

No external account is contacted. All network reads, commits and destructive fixture
operations are intercepted, while local install/account cleanup uses the synthetic vault.
"""
from __future__ import annotations

import copy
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
        bootstrap = json.load(response)
    assert bootstrap['instance_label'] == '新界面预览 · 合成数据'
    headers = {'X-Folio-Token': bootstrap['token']}
    results, errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
        context.set_default_timeout(30000)
        context.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))

        def check(name):
            results.append(name)
            print('PASS', name, flush=True)

        def api(path, body=None):
            r = (page.request.get(URL + '/api' + path, headers=headers) if body is None else
                 page.request.post(URL + '/api' + path, headers=headers, data=body))
            assert r.ok, (path, r.status, r.text())
            return r.json()

        def nav(key):
            page.locator('.menu .mi').filter(has_text=key).click()

        page.goto(URL + '/?ui=new#adapters')
        card = page.locator('[data-adapter-id="org.folio.binance"]')
        expect(card).to_be_visible()
        original = api('/adapters')
        # A prior interrupted run may have left just this local test setup behind.
        # This code is guarded by the synthetic instance label above and retains all imports.
        previous = next((a for a in original['installed'] if a['id'] == 'org.folio.binance'), None)
        if previous:
            api('/adapters/org.folio.binance/action', {'action': 'uninstall', 'revision': previous['revision']})
        for old in api('/accounts'):
            if old['name'] == '新界面关键流程验收':
                assert not old['has_imports']
                plan = api('/accounts/' + old['id'] + '/removal')
                api('/accounts/' + old['id'] + '/remove', {'revision': plan['revision']})
        page.reload()
        card.get_by_role('button', name='查看并安装', exact=True).click()
        dialog = page.get_by_role('dialog')
        expect(dialog.get_by_role('button', name='确认安装此版本', exact=True)).to_be_disabled()
        dialog.get_by_role('checkbox', name='我已核对发布者和本次数据访问范围', exact=True).check()
        migration = dialog.get_by_role('checkbox', name='我同意迁移现有连接，并在核对后自行恢复同步计划', exact=True)
        if migration.count():
            expect(dialog.get_by_role('button', name='确认安装此版本', exact=True)).to_be_disabled()
            migration.check()
        dialog.get_by_role('button', name='确认安装此版本', exact=True).click()
        expect(card).to_contain_text('已启用')
        installed = next(a for a in api('/adapters')['installed'] if a['id'] == 'org.folio.binance')
        card.get_by_role('button', name='配置账户', exact=True).click()
        dialog.get_by_label('账户名称（必填）', exact=True).fill('新界面关键流程验收')
        dialog.get_by_role('button', name='下一步', exact=True).click()
        expect(dialog).to_contain_text('同步方式（必填）')
        dialog.get_by_role('button', name='关闭', exact=True).click()
        account = next(a for a in api('/accounts') if a['name'] == '新界面关键流程验收')
        check('real bundled install requires permission and migration consent; reused wizard creates an isolated local account')

        schedule = {'mode': 'off', 'minutes': 5, 'times': [], 'timezone': 'Asia/Hong_Kong', 'catch_up': False}
        connection = {'id': 'abyss-browser-only', 'protocol_version': 3, 'adapter_id': installed['id'],
                      'account_id': account['id'], 'method': 'api', 'kind': 'api',
                      'scopes': installed['manifest']['methods']['api']['default_scopes'],
                      'config': {}, 'authorized': True, 'verified': True, 'running': False,
                      'credentials': {'api': True}, 'identity_kind': 'stable',
                      'schedule': schedule, 'revision': 'connection-r1',
                      'state': {'status': 'success', 'last_success': '2026-11-06T01:00:00Z'}}
        active, calls, disconnect_conflict = [True], [], [True]
        scope = connection['scopes'][0]
        preview = {'preview_id': 'ui-preview', 'account_name': account['name'], 'identity_kind': 'stable',
                   'snapshots': [{'partition_id': scope, 'as_of': '2026-11-06T01:00:00Z', 'holdings': [],
                                  'summary': {'connector_scope': scope, 'valuation': 'source', 'totals': {}},
                                  'warnings': []}]}

        def connectors(route):
            path = route.request.url.split('/api', 1)[1]
            body = route.request.post_data_json if route.request.method == 'POST' else None
            calls.append((path, body))
            if path == '/connectors/connections':
                route.fulfill(json=[copy.deepcopy(connection)] if active[0] else [])
            elif path.endswith('/preview'):
                route.fulfill(json=preview)
            elif path == '/connectors/commit':
                route.fulfill(json={'saved': True})
            elif path.endswith('/schedule'):
                connection['schedule'] = body['schedule']
                route.fulfill(json={'saved': True})
            elif path.endswith('/disconnect'):
                if disconnect_conflict[0]:
                    disconnect_conflict[0] = False
                    connection['revision'] = 'connection-r2'
                    route.fulfill(status=409, json={'detail': '连接设置已变化，请重新核对。'})
                else:
                    active[0] = False
                    route.fulfill(json={'removed': True})
            elif path.endswith('/cancel') or path.endswith('/progress'):
                route.fulfill(json={})
            else:
                route.abort('blockedbyclient')

        page.route('**/api/connectors/**', connectors)
        nav('SYNC')
        task = page.locator('[id="task-connector:abyss-browser-only"]')
        expect(task).to_be_visible()
        task.get_by_role('button', name='立即同步', exact=True).click()
        dialog.get_by_role('button', name='查询并预览', exact=True).click()
        expect(dialog).to_contain_text('该范围完整读取结果为空')
        assert not any(path == '/connectors/commit' for path, _ in calls)
        dialog.get_by_role('button', name='确认完整持仓并保存', exact=True).click()
        expect(dialog).to_contain_text('本次持仓已保存')
        expect(dialog.get_by_role('button', name='完成配置', exact=True)).to_be_enabled()
        dialog.get_by_role('combobox', name=re.compile('同步频率')).select_option('30')
        dialog.get_by_role('button', name='完成配置', exact=True).click()
        expect(task).to_contain_text('每 30 分钟')
        assert next(body for path, body in calls if path == '/connectors/commit')['preview_id'] == 'ui-preview'
        assert next(body for path, body in calls if path.endswith('/schedule'))['revision'] == 'connection-r1'
        check('sync opens existing read-preview-confirm workflow; schedule retains connection revision')

        plan = {'revision': 'removal-r1', 'count': 2, 'holding_count': 12, 'accounts': [account['name']],
                'connection_name': account['name'], 'remaining': [{'id': 'retained', 'account': account['name'],
                'partition_id': 'other', 'as_of': '2026-11-05T01:00:00Z', 'holding_count': 3}],
                'selected': [], 'observation_count': 2, 'paused_jobs': ['another-plan'], 'connection_notes': []}
        remove_calls, reject = [], [True]

        def removal(route):
            body = route.request.post_data_json
            assert body.get('connection_id') == connection['id']
            if route.request.url.endswith('removal-preview'):
                route.fulfill(json=copy.deepcopy(plan))
            else:
                remove_calls.append(body)
                if reject[0]:
                    reject[0] = False
                    plan['revision'] = 'removal-r2'
                    route.fulfill(status=409, json={'detail': '导入记录已变化，请重新核对删除范围。'})
                else:
                    active[0] = False
                    route.fulfill(json={'removed': 2})

        page.route('**/api/imports/removal-preview', removal)
        page.route('**/api/imports/remove', removal)
        task.get_by_role('button', name=re.compile('删除连接')).click()
        expect(dialog).to_contain_text('全部 2 条导入记录及 12 条持仓明细')
        dialog.get_by_role('button', name='确认删除连接', exact=True).click()
        expect(dialog).to_contain_text('连接设置已变化')
        expect(dialog.get_by_role('button', name='确认删除连接', exact=True)).to_be_disabled()
        dialog.get_by_role('button', name='重新核对删除范围', exact=True).click()
        dialog.get_by_role('button', name='确认删除连接', exact=True).click()
        expect(task).to_have_count(0)
        assert not remove_calls
        assert [body for path, body in calls if path.endswith('/disconnect')] == [{'revision': 'connection-r1'}, {'revision': 'connection-r2'}]
        active[0] = True
        page.reload()
        expect(task).to_be_visible()
        task.get_by_role('button', name=re.compile('删除连接')).click()
        dialog.get_by_role('checkbox', name='同时清理这条连接导入的持仓记录').check()
        expect(dialog).to_contain_text('2 条导入记录 · 12 条持仓明细')
        expect(dialog).to_contain_text('3 项持仓')
        dialog.get_by_role('button', name='确认删除并回退', exact=True).click()
        expect(dialog).to_contain_text('导入记录已变化')
        expect(dialog.get_by_role('button', name='确认删除并回退', exact=True)).to_be_disabled()
        dialog.get_by_role('button', name='重新核对删除范围', exact=True).click()
        dialog.get_by_role('button', name='确认删除并回退', exact=True).click()
        expect(task).to_have_count(0)
        assert [r['revision'] for r in remove_calls] == ['removal-r1', 'removal-r2']
        check('disconnect preserves records by default; cleanup lists scope and stale revision requires re-preview')
        page.unroute('**/api/imports/removal-preview', removal)
        page.unroute('**/api/imports/remove', removal)
        page.unroute('**/api/connectors/**', connectors)

        quote_calls = []
        page.route('**/api/market/refresh', lambda route: (quote_calls.append(route.request.post_data_json), route.fulfill(json={'started': True})))
        page.locator('#market-task').get_by_role('button', name='更新价格', exact=True).click()
        if page.get_by_role('button', name='仅更新已授权标的', exact=True).count():
            page.get_by_role('button', name='仅更新已授权标的', exact=True).click()
        expect(page.locator('.toast').filter(has_text='正在更新行情')).to_be_visible()
        assert len(quote_calls) == 1
        page.unroute('**/api/market/refresh')
        check('market update keeps approval step and makes one refresh request')

        # Real empty account removal and local package disable/enable/uninstall, no external data.
        page.reload()
        page.get_by_role('button', name='删除空账户 ' + account['name'], exact=True).click()
        expect(dialog).to_contain_text('0 条未完成连接')
        dialog.get_by_role('button', name='确认删除空账户', exact=True).click()
        expect(page.locator('.acc').filter(has_text=account['name'])).to_have_count(0)
        nav('ADAPTERS')
        card.get_by_role('button', name='管理 ›', exact=True).click()
        dialog.get_by_role('button', name='停用', exact=True).click()
        expect(dialog).to_contain_text('未启用')
        dialog.get_by_role('button', name='重新启用', exact=True).click()
        expect(dialog.get_by_role('button', name='确认安装此版本', exact=True)).to_be_disabled()
        dialog.get_by_role('checkbox', name='我已核对发布者和本次数据访问范围', exact=True).check()
        dialog.get_by_role('button', name='确认安装此版本', exact=True).click()
        expect(card).to_contain_text('已启用')
        with page.expect_response(lambda r: r.url.endswith('/adapters/org.folio.binance/updates')) as update_response:
            card.get_by_role('button', name=re.compile('检查随附版本')).click()
        update_result = update_response.value.json()
        update_message = update_result.get('message') or ('发现新版，请核对后安装' if update_result['releases'] else '未发现更高版本')
        expect(page.locator('.toast').filter(has_text=update_message)).to_be_visible()
        card.get_by_role('button', name='管理 ›', exact=True).click()
        dialog.get_by_role('button', name='卸载', exact=True).click()
        button = dialog.get_by_role('button', name=re.compile('保留数据并卸载|确认卸载'))
        expect(button).to_be_enabled()
        button.click()
        expect(card).to_contain_text('未安装')
        assert not any(a['id'] == account['id'] for a in api('/accounts'))
        check('real empty account deletion, disable, consent-based re-enable, update inspection and uninstall')

        # Cost and missing-data fixtures never write to the backend.
        holding = next(h for h in api('/dashboard')['holdings'] if h['symbol'] == 'MMF')
        carry = {'holding_id': holding['id'], 'snapshot_id': holding['snapshot_id'], 'previous_snapshot_id': 'previous-snapshot',
                 'symbol': 'MMF', 'name': holding['name'], 'quantity': holding['quantity'], 'cost': '20000',
                 'currency': 'CNY', 'previous_as_of': '2026-11-01T00:00:00Z', 'account': holding.get('account', '合成理财通账户')}
        carry_calls = []
        page.route('**/api/costs', lambda route: route.fulfill(json={'statement_known': 3, 'carry': [carry]}))

        def carry_save(route):
            carry_calls.append(route.request.post_data_json)
            route.fulfill(status=409, json={'detail': '本期持仓已变化，请刷新后重新核对。'})

        page.route('**/api/costs/carry', carry_save)
        nav('ANALYSIS')
        page.locator('.pl-row').filter(has_text='MMF').get_by_role('button', name=re.compile('核对并沿用')).click()
        expect(dialog.get_by_role('button', name='确认沿用', exact=True)).to_be_disabled()
        dialog.get_by_role('checkbox').check()
        dialog.get_by_role('button', name='确认沿用', exact=True).click()
        expect(dialog).to_contain_text('本期持仓已变化')
        assert carry_calls == [{'holding_id': carry['holding_id'], 'snapshot_id': carry['snapshot_id'],
                                'previous_snapshot_id': 'previous-snapshot', 'cost': '20000', 'confirmed_no_activity': True}]
        dialog.get_by_role('button', name='取消', exact=True).click()
        check('cost carry requires activity confirmation and preserves both snapshot identities on conflict')

        report = {'id': 'ui-report', 'connection_id': 'cost-only', 'connection_revision': 'cost-connection-r1',
                  'stale': False, 'provider': '合成平台', 'account': '合成成本账户', 'label': '三钱包',
                  'window': {'start': 1793491200000, 'end': 1793923200000}, 'events': [], 'quote_asset': 'USDT',
                  'rows': [{'basis_revision': 'basis-r1', 'used_counter': False, 'blockers': [], 'applied_cost': None,
                            'computation': {'asset': 'TEST', 'trades': 1, 'rewards': '0', 'quantity': '2',
                                            'accounted_quantity': '2', 'quantity_complete': True,
                                            'candidate_cost': '123.4567890123456789', 'issues': []}}]}
        confirmations = []
        page.route('**/api/connectors/costs', lambda route: route.fulfill(json=[report]))
        page.route('**/api/connectors/connections/cost-only/costs/confirm', lambda route: (confirmations.append(route.request.post_data_json), route.fulfill(json={})))
        page.reload()
        page.locator('.cost-details > summary').click()
        page.get_by_role('button', name='核对并应用', exact=True).click()
        confirm = page.get_by_role('region', name='确认合并成本')
        expect(confirm.get_by_role('button', name='确认保存成本', exact=True)).to_be_disabled()
        expect(confirm).to_contain_text('123.4567890123456789')
        confirm.get_by_role('checkbox').check()
        confirm.get_by_role('button', name='确认保存成本', exact=True).click()
        expect(confirm).to_have_count(0)
        assert confirmations == [{'report_id': 'ui-report', 'connection_revision': 'cost-connection-r1',
                                  'expected_basis_revision': 'basis-r1', 'asset': 'TEST', 'mode': 'history', 'cost': None, 'confirmed': True}]
        check('reused combined cost report retains exact values and report/connection/basis confirmation revisions')
        browser.close()
    assert not errors, errors
    (OUT / 'page-flows-report.json').write_text(json.dumps({'passed': results, 'errors': errors}, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    run()
