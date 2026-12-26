"""Exercise the built UIs and real journal API against disposable synthetic vaults."""
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import re
import socket
import tempfile
from threading import Thread
import time

from playwright.sync_api import expect, sync_playwright
import uvicorn

from preview_abyss import Holding, NOW, Snapshot, TestClient, Vault, create_app, save_snapshot, seed, seed_realized
from tests.test_realized_pnl import pending_receipt

OUT = Path(__file__).resolve().parents[1] / 'tmp' / 'realized-checks'
ACCOUNT_IDS = ('a' * 26 + 'f297bc', 'b' * 26 + '13ea05')


def seed_boundaries(vault, client, cross_platform=False):
    pending_receipt(vault, client)
    def reduction(account_id, account, symbol, name, source='manual', partition='holdings'):
        def position(day, qty):
            save_snapshot(vault, Snapshot(source=source, platform_id=source.removeprefix('custom.'),
                account=account, account_id=account_id, partition_id=partition,
                as_of=NOW - timedelta(days=day), holdings=[Holding(symbol=symbol, name=name,
                    category='stock', currency='USD', quantity=qty, value=15 * qty)]))

        position(1, 2)
        h = next(h for h in client.get('/api/dashboard').json()['holdings'] if h['account_id'] == account_id)
        client.post('/api/holdings/' + h['id'] + '/cost', json={'snapshot_id': h['snapshot_id'], 'cost': '20'}).raise_for_status()
        position(0, 1)

    for account_id, suffix in zip(ACCOUNT_IDS, 'AB'):
        if cross_platform:
            ident = 'dev.synth.' + suffix.lower()
            vault.put('platform', ident, {'id': ident, 'name': '模拟平台 ' + suffix})
            reduction(account_id, '长期账户', 'SAIL', '双桅科技', 'custom.' + ident, '主仓')
        else:
            reduction(account_id, '长期账户', 'SAIL', '双桅科技')
    reduction('c' * 32, '普通股票账户', 'RECEIPT', '示例普通股')


def exercise(channel, width, classic=False, reduced=False, empty=False, cross_platform=False):
    name = f'{channel}-{width}' + ('-classic' if classic else '') + ('-cross' if cross_platform else '')
    with tempfile.TemporaryDirectory(dir=OUT) as folder, closing(socket.socket()) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        url = f'http://127.0.0.1:{port}'
        vault = Vault(Path(folder), test_key=b'R' * 32)
        app = create_app(vault, run_scheduler=False, local_port=port)
        with closing(vault.db), TestClient(app, base_url=url) as client:
            client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
            seed(vault, client, empty)
            if not empty:
                seed_realized(vault, client)
                seed_boundaries(vault, client, cross_platform)
            baseline = client.get('/api/dashboard').json()
            server = uvicorn.Server(uvicorn.Config(app, log_level='error', access_log=False))
            thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if server.started:
                        break
                    time.sleep(.05)
                assert server.started
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel=channel)
                    page = browser.new_page(viewport={'width': width, 'height': 900},
                                            reduced_motion='reduce' if reduced else 'no-preference')
                    page.set_default_timeout(10000)
                    page.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    dialog = page.get_by_role('dialog')

                    def capture(label):
                        page.wait_for_timeout(500)
                        page.screenshot(path=str(OUT / f'{name}-{label}.png'))
                        assert not errors, errors
                        assert not page.locator('.rp-ledger, .rp-tools, .rp-form, .am-body, .rp-record, .rp-totals').evaluate_all(
                            """els=>els.filter(e=>e.getBoundingClientRect().width && (e.getBoundingClientRect().right>innerWidth+1
                            ||e.getBoundingClientRect().left < -1 || (e.matches('.am-body,.rp-form') && e.scrollWidth>e.clientWidth+1)))
                            .map(e=>[e.className,e.scrollWidth,e.clientWidth])""")

                    def visit():
                        if classic:
                            page.goto(url + '/?ui=classic')
                            page.get_by_role('button', name=re.compile('盈亏分析')).first.click()
                        else:
                            page.goto(url + '/?ui=new#analysis')
                        expect(page.locator('.rp-tools')).to_be_visible()
                        page.locator('.rp-tools').evaluate("el=>{el.scrollIntoView({block:'start', behavior:'instant'});window.scrollBy({top:-120,behavior:'instant'})}")

                    def tab(text):
                        page.locator('.rp-tools').get_by_role('button', name=re.compile(text)).click()

                    def action(text):
                        dialog.get_by_role('button', name=text, exact=True).click()

                    def amount(text):
                        expect(page.locator('.rp-totals strong').first).to_contain_text(text)

                    def closed():
                        expect(dialog).to_have_count(0)

                    try:
                        visit()
                        tab('已实现')
                        currency = page.get_by_role('combobox', name='已实现盈亏币种')
                        if empty:
                            expect(page.locator('.rp-empty')).to_be_visible()
                            page.locator('.rp-empty button').click()
                            dialog.get_by_placeholder('名称或代码').fill('已清仓标的')
                            dialog.get_by_placeholder('0.00', exact=True).fill('0.002')
                            action('保存记录')
                            closed()
                            amount('+0.002')
                            expect(currency).to_have_value('USD')
                            currency.select_option(label='全部')
                            expect(page.locator('.rp-record .rp-amount small')).to_have_text('USD')
                            capture('first')
                            assert not client.get('/api/dashboard').json()['holdings']
                            print('PASS empty journal', name, flush=True)
                            return
                        amount('+664.30')
                        expect(currency).to_have_value('USD')
                        page.wait_for_timeout(450)
                        capture('ledger')
                        currency.select_option('CNY')
                        amount('+895.36')
                        currency.select_option(label='全部')
                        expect(page.locator('.rp-totals')).to_have_count(2)
                        expect(page.locator('.rp-totals[aria-label="USD"] strong').first).to_contain_text('+664.30')
                        expect(page.locator('.rp-totals[aria-label="CNY"] strong').first).to_contain_text('+895.36')
                        expect(page.locator('.rp-record .rp-amount small')).to_have_text(['USD', 'USD', 'CNY', 'USD'])
                        capture('all')
                        if width >= 1000:
                            base = page.get_by_role('combobox', name='记账货币', exact=True)
                            base.select_option('CNY')
                            expect(currency).to_have_value('CNY')
                            amount('+895.36')
                            base.select_option('HKD')
                            expect(currency).to_have_value('HKD')
                            expect(page.locator('.rp-empty')).to_contain_text('暂无 HKD 记录')
                            page.get_by_role('button', name=re.compile('查看全部 4 笔')).click()
                            expect(currency).to_have_value('all')
                            tab('记一笔')
                            expect(dialog.locator('input[list="rp-currencies"]')).to_have_value('HKD')
                            action('取消')
                            closed()
                            base.select_option('USD')
                            expect(currency).to_have_value('USD')
                            currency.select_option(label='全部')
                        for _ in range(2):
                            tab('持仓盈亏')
                            tab('已实现')
                        expect(currency).to_have_value('all')
                        tab('记一笔')
                        dialog.get_by_placeholder('名称或代码').fill('清仓示例')
                        action('− 亏损')
                        money = dialog.get_by_placeholder('0.00', exact=True)
                        money.fill('-23.5')
                        expect(dialog.get_by_role('button', name='保存记录')).to_be_disabled()
                        money.fill('23.5')
                        expect(dialog.locator('.rp-preview')).to_contain_text('-23.50')
                        capture('loss')
                        action('保存记录')
                        closed()
                        expect(currency).to_have_value('all')
                        amount('+640.80')
                        page.reload()
                        if classic:
                            page.get_by_role('button', name=re.compile('盈亏分析')).first.click()
                        tab('已实现')
                        expect(currency).to_have_value('USD')
                        amount('+640.80')
                        record = page.locator('.rp-record').filter(has_text='清仓示例')
                        tab('记一笔')
                        dialog.get_by_placeholder('名称或代码').fill('清仓示例')
                        action('− 亏损')
                        money.fill('23.50')
                        action('保存记录')
                        expect(dialog).to_contain_text('请确认这是另一笔')
                        action('取消')
                        closed()
                        expect(record).to_have_count(1)
                        record.click()
                        action('＋ 盈利')
                        money.fill('0')
                        action('保存修改')
                        closed()
                        amount('+664.30')
                        record.click()
                        action('作废记录')
                        action('确认作废')
                        closed()
                        expect(record).to_have_count(0)
                        after = client.get('/api/dashboard').json()
                        assert (baseline['net'], baseline['pnl']) == (after['net'], after['pnl'])
                        tab('持仓盈亏')
                        target = page.locator('tr' if classic else '.pl-row').filter(has_text='TIDE')
                        target.get_by_role('button', name=re.compile('记一笔')).click()
                        expect(dialog.get_by_placeholder('名称或代码')).to_have_value('远帆科技')
                        action('取消')
                        closed()
                        target.get_by_role('button', name=re.compile('核对成本')).click()
                        expect(dialog.locator('.rp-sale')).to_have_count(0)
                        dialog.locator('.am-quick-field input').fill('12.5')
                        action('持仓均价不变')
                        dialog.locator('.rp-sale label').first.click()
                        expect(dialog.get_by_role('button', name='保存成本并记一笔')).to_be_disabled()
                        expect(dialog.locator('.rp-preview')).to_be_in_viewport(ratio=0.9)
                        dialog.get_by_placeholder('无费用请填 0').fill('1.5')
                        expect(dialog.locator('.rp-preview')).to_contain_text('+98.50')
                        capture('reduction')
                        action('保存成本并记一笔')
                        closed()
                        amount('+762.80')
                        page.locator('.rp-tools').evaluate("el=>{el.scrollIntoView({block:'start', behavior:'instant'});window.scrollBy({top:-120,behavior:'instant'})}")
                        capture('saved')
                        data = client.get('/api/dashboard').json()
                        tide = next(h for h in data['holdings'] if h['symbol'] == 'TIDE')
                        assert Decimal(tide['cost']) == 600 and Decimal(tide['unrealized']) == 210
                        assert len(client.get('/api/realized-pnl').json()) == 5
                        tab('持仓盈亏')
                        receipt = page.locator('tr' if classic else '.pl-row').filter(has_text='R-BTC')
                        receipt.get_by_role('button', name=re.compile('核对成本')).click()
                        dialog.locator('.am-quick-field input').fill('15')
                        for method in ('按减仓均价摊薄', '持仓均价不变'):
                            action(method)
                            expect(dialog).to_contain_text('凭证份额变化不能用于推算')
                            expect(dialog.locator('.rp-sale, .am-quick-pnl')).to_have_count(0)
                            expect(dialog.get_by_role('button', name='应用并保存')).to_be_enabled()
                        capture('receipt')
                        if not classic:
                            expect(dialog.get_by_text(re.compile('凭证份额变化不能用于推算'))).to_be_in_viewport()
                            selected = dialog.get_by_role('button', name='持仓均价不变')
                            selected.hover()
                            ink = dialog.get_by_role('button', name='便捷成本核对').evaluate('el => getComputedStyle(el).color')
                            expect(selected).to_have_css('color', ink)
                        action('取消')
                        closed()
                        receipt.get_by_role('button', name=re.compile('记一笔')).click()
                        expect(dialog.locator('.rp-context')).to_contain_text('R-BTC')
                        action('取消')
                        closed()

                        for account_id in ACCOUNT_IDS:
                            tab('记一笔')
                            picker = dialog.get_by_label('关联持仓')
                            options = picker.locator('option').filter(has_text='SAIL')
                            expect(options).to_have_count(2)
                            tag = '#' + account_id[-6:]
                            option = options.filter(has_text=tag)
                            expect(option).to_have_count(1)
                            picker.select_option(label=option.inner_text())
                            expect(dialog.locator('.rp-context')).to_contain_text(tag)
                            money.fill('5')
                            if account_id == ACCOUNT_IDS[0]:
                                capture('account')
                            action('保存记录')
                            closed()
                            expect(page.locator('.rp-record').filter(has_text=tag)).to_have_count(1)
                            entry = client.get('/api/realized-pnl').json()[0]
                            assert entry['location']['account_id'] == account_id and entry['sale'] is None
                        page.reload()
                        if classic:
                            page.get_by_role('button', name=re.compile('盈亏分析')).first.click()
                        tab('已实现')
                        amount('+772.80')
                        capture('history')
                        for account_id in ACCOUNT_IDS:
                            tag = '#' + account_id[-6:]
                            page.locator('.rp-record').filter(has_text=tag).click()
                            expect(dialog.locator('.rp-context')).to_contain_text(tag)
                            action('取消')
                            closed()

                        tab('持仓盈亏')
                        holdings = page.locator('tr' if classic else '.pl-row')
                        ordinary = holdings.filter(has_text='示例普通股')
                        expect(ordinary).to_contain_text('RECEIPT')
                        ordinary.get_by_role('button', name=re.compile('核对成本')).click()
                        action('持仓均价不变')
                        dialog.locator('.am-quick-field input').fill('15')
                        expect(dialog.locator('.am-quick-pnl')).to_contain_text('+5.00')
                        expect(dialog.locator('.rp-sale')).to_be_visible()
                        action('取消')
                        closed()
                        twins = holdings.filter(has_text='SAIL')
                        expect(twins).to_have_count(2)
                        twins.first.evaluate("el=>el.scrollIntoView({block:'center', behavior:'instant'})")
                        capture('same-name-rows')
                        for index, account_id in enumerate(ACCOUNT_IDS):
                            tag = '#' + account_id[-6:]
                            row = twins.filter(has_text=tag)
                            expect(row).to_have_count(1)
                            provider = '模拟平台 ' + 'AB'[index] if cross_platform else '其他平台'
                            expect(row).to_contain_text(provider)
                            row.get_by_role('button', name=re.compile('核对成本')).click()
                            expect(dialog).to_have_accessible_name(re.compile(tag))
                            expect(dialog.locator('.am-sub')).to_contain_text(provider)
                            action('持仓均价不变')
                            dialog.locator('.am-quick-field input').fill('15')
                            confirm = dialog.locator('.rp-sale .am-confirm')
                            expect(confirm).to_contain_text(tag)
                            expect(confirm).to_contain_text(provider)
                            confirm.click()
                            expect(dialog.locator('.rp-preview')).to_be_in_viewport(ratio=0.9)
                            dialog.get_by_placeholder('无费用请填 0').fill('1')
                            expect(dialog.locator('.rp-preview')).to_contain_text('+4.00')
                            if index == 0:
                                capture('same-name-confirm')
                                action('取消')
                                closed()
                            else:
                                action('保存成本并记一笔')
                                closed()
                        amount('+776.80')
                        sale = page.locator('.rp-record').filter(has_text='SAIL').filter(has_text='减仓核对')
                        expect(sale).to_contain_text('#' + ACCOUNT_IDS[1][-6:])
                        saved = client.get('/api/realized-pnl').json()[0]
                        assert saved['location']['account_id'] == ACCOUNT_IDS[1] and saved['sale']
                        if cross_platform:
                            expect(sale).to_contain_text('模拟平台 B')
                            assert saved['location']['source'] == 'custom.dev.synth.b'
                        updated = {h['account_id']: h for h in client.get('/api/dashboard').json()['holdings']}
                        assert updated[ACCOUNT_IDS[0]]['pnl_needs_review']
                        assert not updated[ACCOUNT_IDS[1]]['pnl_needs_review']
                        assert Decimal(updated[ACCOUNT_IDS[1]]['cost']) == 10
                        assert not errors, errors
                    except Exception:
                        page.screenshot(path=str(OUT / f'{name}-failed.png'))
                        print('Browser errors', errors, flush=True)
                        raise
                    finally:
                        browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=15)
                assert not thread.is_alive()
    print('PASS', name, flush=True)


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    exercise('msedge', 1440)
    exercise('chrome', 390, reduced=True)
    exercise('chrome', 1366, classic=True)
    exercise('msedge', 320, reduced=True, empty=True)
    exercise('chrome', 390, reduced=True, cross_platform=True)
    exercise('msedge', 1440, classic=True, cross_platform=True)
