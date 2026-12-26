"""Exercise quick cost reconciliation against an isolated vault and the production frontend.

Build frontend/dist, then run this script with the project's Python on Windows.
"""
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import re
import socket
import tempfile
from threading import Thread
import time

import uvicorn
from playwright.sync_api import expect, sync_playwright

from preview_abyss import NOW, Snapshot, TestClient, Vault, create_app, h, save_snapshot


def exercise(channel, width):
    with tempfile.TemporaryDirectory() as folder, closing(socket.socket()) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        url = f'http://127.0.0.1:{port}'
        vault = Vault(Path(folder), test_key=b'T' * 32)
        app = create_app(vault, run_scheduler=False, local_port=port)
        with closing(vault.db), TestClient(app, base_url=url) as client:
            client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']

            def snapshot(symbol, qty, day):
                row = h(symbol, symbol, 'stock', 'medium', 'USD', qty, '1500')
                save_snapshot(vault, Snapshot(source='usmart', account=symbol, as_of=NOW+timedelta(days=day), holdings=[row]))

            def row(symbol):
                return next(h for h in client.get('/api/dashboard').json()['holdings'] if h['symbol'] == symbol)

            for symbol, old, new, total in [('ADDX', '2000000', '3000000', '1000000'),
                                            ('SELLX', '10', '6', '100'), ('AVGX', '3000000000', '2000000000', '1'),
                                            ('STALEX', '5', '8', '25')]:
                snapshot(symbol, old, -2)
                base = row(symbol)
                client.post('/api/holdings/'+base['id']+'/cost', json={'cost_mode':'total','cost':total,
                            'snapshot_id':base['snapshot_id']}).raise_for_status()
                snapshot(symbol, new, -1)

            server = uvicorn.Server(uvicorn.Config(app, log_level='error', access_log=False))
            thread = Thread(target=server.run, kwargs={'sockets':[sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.05)
                assert server.started
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel=channel)
                    page = browser.new_page(viewport={'width':width,'height':900})
                    page.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
                    errors = []
                    page.on('pageerror', lambda exc: errors.append(str(exc)))
                    dialog = page.get_by_role('dialog')
                    page.goto(url+'/?ui=new#overview')
                    alerts = page.locator('.alert .al-item')
                    expect(alerts).to_have_count(3)
                    page.locator('.al-more').click()
                    assert alerts.count() >= 4
                    grid = page.locator('.alert ul')
                    assert grid.evaluate("""el => getComputedStyle(el).display === 'grid'
                        && Array.from(el.querySelectorAll('button')).every(b => {
                          const r = b.getBoundingClientRect();
                          return r.width > 0 && r.left + r.width/2 > 0 && r.left + r.width/2 < innerWidth;
                        })""")
                    alerts.filter(has_text='ADDX').click()
                    expect(dialog).to_contain_text('便捷成本核对')
                    dialog.press('Escape')
                    expect(dialog).to_have_count(0)
                    page.goto(url+'/?ui=new#analysis')

                    def open_cost(symbol):
                        page.locator('.pl-row').filter(has_text=symbol).get_by_role('button', name=re.compile('核对成本')).click()
                        expect(dialog).to_contain_text(symbol)

                    def button(name):
                        return dialog.get_by_role('button', name=name, exact=True)

                    open_cost('ADDX')
                    field = dialog.get_by_role('textbox')
                    save = button('应用并保存')
                    expect(save).to_be_disabled()
                    field.fill('-1')
                    expect(save).to_be_disabled()
                    field.fill('0')
                    expect(dialog.locator('.am-quick-grid')).to_contain_text('1,000,000.00')
                    dialog.get_by_role('button', name='填入单位成本框微调').click()
                    expect(field).to_have_value('0.333333')
                    button('取消').click()
                    expect(dialog).to_have_count(0)
                    assert row('ADDX')['pnl_needs_review']
                    open_cost('ADDX')
                    field.fill('0')
                    save.click()
                    expect(dialog).to_have_count(0)
                    page.reload()
                    assert Decimal(row('ADDX')['cost']) == 1000000 and not row('ADDX')['pnl_needs_review']
                    open_cost('ADDX')
                    expect(button('便捷成本核对')).to_have_count(0)
                    dialog.press('Escape')
                    expect(dialog).to_have_count(0)

                    open_cost('AVGX')
                    button('持仓均价不变').click()
                    results = dialog.locator('.am-quick-grid')
                    expect(results).to_contain_text('0.'+'6'*34+'7')
                    body = dialog.locator('.am-body')
                    assert body.evaluate('el => el.scrollWidth <= el.clientWidth + 1'), body.evaluate("""el =>
                        [el.clientWidth, el.scrollWidth, ...Array.from(el.querySelectorAll('*'))
                          .filter(e => e.getBoundingClientRect().right > el.getBoundingClientRect().right + 1)
                          .map(e => e.className || e.tagName).slice(0, 12)]""")
                    save.click()
                    expect(dialog).to_have_count(0)
                    assert Decimal(row('AVGX')['pnl_manual']['amount']) == Decimal('0.'+'6'*34+'7')
                    open_cost('SELLX')
                    field.fill('5')
                    expect(results).to_contain_text('80.00')
                    field.fill('40')
                    expect(dialog.locator('.am-quick-clamp')).to_be_visible()
                    button('按 0 成本保存').click()
                    expect(dialog).to_have_count(0)
                    assert Decimal(row('SELLX')['cost']) == 0
                    open_cost('STALEX')
                    field.fill('15')
                    snapshot('STALEX', '9', 0)
                    save.click()
                    expect(dialog).to_contain_text('持仓已更新')
                    assert row('STALEX')['pnl_needs_review'] and row('STALEX')['pnl_manual']['amount']=='25'
                    button('取消').click()
                    expect(dialog).to_have_count(0)
                    page.goto(url+'/?ui=new#overview')
                    selected = page.locator('.item-list .row').first
                    selected.click()
                    expect(selected).to_have_attribute('aria-pressed','true')
                    expect(page.locator('.is-tide-hot')).to_have_count(0)
                    page.evaluate("localStorage.setItem('folio-holdings-highlight','wave')")
                    page.reload()
                    selected.focus()
                    page.mouse.move(0,0)
                    expect(selected).to_have_class(re.compile('is-tide-hot'))
                    expect(page.locator('.item-list .is-tide-hot')).to_have_count(1)
                    if not page.locator('html.no-webgl').count():
                        canvas = selected.locator('.tide-canvas')
                        expect(canvas).to_be_attached()
                        assert canvas.evaluate("""c => c.clientWidth >= c.closest('.row').clientWidth""")
                    page.get_by_role('button', name='卡片显示').click()
                    card = page.locator('.card-grid .card').first
                    card.hover()
                    expect(card).to_have_class(re.compile('is-tide-hot'))
                    page.mouse.move(0, 0)
                    expect(page.locator('.card-grid .is-tide-hot')).to_have_count(0)
                    page.emulate_media(reduced_motion='reduce')
                    page.get_by_role('button', name='列表显示').click()
                    selected.focus()
                    expect(page.locator('.item-list .is-tide-hot')).to_have_count(0)
                    page.goto(url+'/?ui=classic')
                    expect(page.locator('.page-heading')).to_be_visible()
                    assert not errors, errors
                    browser.close()
            finally:
                server.should_exit = True
                thread.join(timeout=15)
                assert not thread.is_alive()
    print(f'PASS {channel} at {width}px', flush=True)


if __name__ == '__main__':
    for engine, viewport in [('chrome', 1440), ('msedge', 390), ('chrome', 320)]:
        exercise(engine, viewport)
