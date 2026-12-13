"""Capture v0.5.4 documentation screenshots and yellow numbered SVG overlays.

Uses disposable synthetic vaults only; scheduler disabled; no platform requests
or personal credentials. Yellow numbered SVG overlays embed unmodified JPEG bytes.
"""
from __future__ import annotations

import json
import re
import socket
import sys
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'packaging'))

from annotate_guide import render, sha  # noqa: E402
from backend.app import create_app  # noqa: E402
from backend.models import Holding, Snapshot  # noqa: E402
from backend.portfolio import save_snapshot  # noqa: E402
from backend.vault import Vault  # noqa: E402
from tests.preview_abyss import seed  # noqa: E402

OUT = ROOT / 'docs/screenshots/v0.5.4'
WIDTH, HEIGHT = 1440, 1000


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@contextmanager
def preview_server(*, empty: bool = False, extra_seed=None):
    scratch = ROOT / 'tmp' / 'docs-capture'
    scratch.mkdir(parents=True, exist_ok=True)
    port = free_port()
    with TemporaryDirectory(prefix='folio-v054-docs-', dir=scratch) as directory:
        vault = Vault(Path(directory), test_key=b'D' * 32)
        with closing(vault.db):
            app = create_app(vault, run_scheduler=False, local_port=port,
                             instance_label='新界面预览 · 合成数据')
            with TestClient(app, base_url=f'http://127.0.0.1:{port}') as client:
                client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
                seed(vault, client, empty)
                if extra_seed is not None:
                    extra_seed(vault, client)
            config = uvicorn.Config(app, host='127.0.0.1', port=port,
                                    log_level='error', access_log=False)
            server = uvicorn.Server(config)
            thread = threading.Thread(target=server.run, daemon=True)
            thread.start()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    with urlopen(f'http://127.0.0.1:{port}/api/bootstrap', timeout=1) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.1)
            else:
                raise RuntimeError('Preview server did not start in time')
            try:
                yield f'http://127.0.0.1:{port}'
            finally:
                server.should_exit = True
                thread.join(timeout=5)


def seed_reduce_position(vault, client):
    """Give AAPL a manual cost at 24 shares, then reduce to 18 shares for reduce-cost demo."""
    rows = {r['symbol']: r for r in client.get('/api/dashboard?base=USD').json()['holdings']}
    aapl = rows['AAPL']
    client.post(f"/api/holdings/{aapl['id']}/cost",
                json={'snapshot_id': aapl['snapshot_id'], 'cost': '4140', 'cost_mode': 'total'}).raise_for_status()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    holdings = [
        Holding(symbol='MSFT', name='微软', category='stock', risk='medium', currency='USD',
                quantity='12', value='4920', cost='4500', price_as_of=now.isoformat()),
        Holding(symbol='AAPL', name='苹果', category='stock', risk='medium', currency='USD',
                quantity='18', value='3510', price_as_of=now.isoformat()),
        Holding(symbol='NVDA', name='英伟达', category='stock', risk='medium', currency='USD',
                quantity='30', value='3750', price_as_of=now.isoformat()),
    ]
    save_snapshot(vault, Snapshot(source='usmart', account='美股账户', as_of=now + timedelta(seconds=5), holdings=holdings))


def clamp_rect(box, pad=4):
    min_x = round(box.get('clip_left', 2))
    min_y = round(box.get('clip_top', 2))
    max_r = round(box.get('clip_right', WIDTH - 2))
    max_b = round(box.get('clip_bottom', HEIGHT - 2))
    x = max(2, min_x, min(WIDTH - 20, round(box['x']) - pad))
    y = max(2, min_y, min(HEIGHT - 20, round(box['y']) - pad))
    right = min(WIDTH - 2, max_r, round(box['x'] + box['width']) + pad)
    bottom = min(HEIGHT - 2, max_b, round(box['y'] + box['height']) + pad)
    w = max(16, right - x)
    h = max(16, bottom - y)
    return [x, y, w, h]


def place_badges(rects):
    placed = []
    out = []
    for label, rect in rects:
        x, y, w, h = rect
        bx = max(16, min(WIDTH - 16, x + 2))
        by = max(16, min(HEIGHT - 16, y + 2))
        for _ in range(14):
            if all((bx - px) ** 2 + (by - py) ** 2 >= 32 ** 2 for px, py in placed):
                break
            if bx + 34 <= min(WIDTH - 16, x + w):
                bx += 34
            elif by + 34 <= min(HEIGHT - 16, y + h):
                by += 34
            else:
                bx = min(WIDTH - 16, bx + 32)
        placed.append((bx, by))
        out.append({'label': label, 'rect': rect, 'badge': [bx, by]})
    return out


def visible_box(loc):
    box = loc.evaluate("""(el) => {
        const r = el.getBoundingClientRect();
        let left = r.left, top = r.top, right = r.right, bottom = r.bottom;
        let clipLeft = 2, clipTop = 2, clipRight = window.innerWidth - 2, clipBottom = window.innerHeight - 2;
        let p = el.parentElement;
        while (p && p !== document.body && p !== document.documentElement) {
            const cs = getComputedStyle(p);
            const isModalBody = p.matches('.modal-body, .am-body');
            const isScrollY = (cs.overflowY === 'auto' || cs.overflowY === 'scroll') && p.scrollHeight > p.clientHeight + 4;
            if (isModalBody || isScrollY) {
                const pr = p.getBoundingClientRect();
                left = Math.max(left, pr.left + 2);
                top = Math.max(top, pr.top + 3);
                right = Math.min(right, pr.right - 2);
                bottom = Math.min(bottom, pr.bottom - 3);
                clipLeft = Math.max(clipLeft, pr.left + 2);
                clipTop = Math.max(clipTop, pr.top + 3);
                clipRight = Math.min(clipRight, pr.right - 2);
                clipBottom = Math.min(clipBottom, pr.bottom - 2);
            }
            p = p.parentElement;
        }
        return {
            x: left,
            y: top,
            width: Math.max(0, right - left),
            height: Math.max(0, bottom - top),
            clip_left: clipLeft,
            clip_top: clipTop,
            clip_right: clipRight,
            clip_bottom: clipBottom,
        };
    }""")
    assert box and box['width'] >= 12 and box['height'] >= 12, f'Off-screen or tiny box: {box}'
    return box


def union_box(locators):
    boxes = [visible_box(loc) for loc in locators]
    assert boxes, 'No visible locator boxes for union'
    x0 = min(b['x'] for b in boxes)
    y0 = min(b['y'] for b in boxes)
    x1 = max(b['x'] + b['width'] for b in boxes)
    y1 = max(b['y'] + b['height'] for b in boxes)
    return {
        'x': x0,
        'y': y0,
        'width': x1 - x0,
        'height': y1 - y0,
        'clip_left': min(b['clip_left'] for b in boxes),
        'clip_top': min(b['clip_top'] for b in boxes),
        'clip_right': max(b['clip_right'] for b in boxes),
        'clip_bottom': max(b['clip_bottom'] for b in boxes),
    }


def above_box(main_loc, below_loc, gap=10):
    expect(main_loc).to_be_visible()
    expect(below_loc).to_be_visible()
    mb = visible_box(main_loc)
    bb = visible_box(below_loc)
    bottom = min(mb['y'] + mb['height'], bb['y'] - gap)
    mb['height'] = max(16, bottom - mb['y'])
    mb['clip_bottom'] = min(mb['clip_bottom'], bb['y'] - max(4, gap - 4))
    return mb


def run():
    expect.set_options(timeout=20000)
    OUT.mkdir(parents=True, exist_ok=True)
    annotated_dir = OUT / 'annotated'
    annotated_dir.mkdir(parents=True, exist_ok=True)
    scratch = ROOT / 'tmp' / 'docs-capture'
    scratch.mkdir(parents=True, exist_ok=True)
    demo_csv = scratch / 'folio-demo.csv'
    demo_csv.write_text(
        'symbol,name,category,risk,currency,quantity,price,value,cost,note\n'
        'DEMO.ASSET,合成演练资产,other,unclassified,USD,2.5,100,250,200,仅供操作演练\n'
        'USD,合成演练现金,cash,low,USD,50,1,50,,仅供操作演练\n',
        encoding='utf-8',
    )

    records = []
    errors = []

    with preview_server(extra_seed=seed_reduce_position) as main_url, preview_server(empty=True) as empty_url:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            ctx = browser.new_context(viewport={'width': WIDTH, 'height': HEIGHT}, reduced_motion='reduce')
            ctx.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
            page = ctx.new_page()
            page.on('pageerror', lambda e: errors.append(str(e)))

            def button(name, root=None):
                return (root if root is not None else page).get_by_role('button', name=name, exact=True)

            def nav(url_base, key):
                page.goto(url_base + '/?ui=new#' + key)
                expect(page.locator('#holdings') if key == 'overview' else page.locator('.page.is-current .hub')).to_be_visible()
                page.evaluate('document.fonts.ready')
                page.wait_for_timeout(350)

            def shot(name, title, marks, *, scroll_to=None, target_page=None):
                pg = target_page or page
                pg.evaluate("""() => {
                    if (!document.getElementById('__hide_toasts__')) {
                        const s = document.createElement('style');
                        s.id = '__hide_toasts__';
                        s.textContent = '.toast, .toasts { visibility: hidden !important; pointer-events: none !important; }';
                        document.head.appendChild(s);
                    }
                }""")
                if scroll_to is not None:
                    scroll_to.scroll_into_view_if_needed()
                pg.evaluate('document.fonts.ready')
                pg.wait_for_timeout(400)
                raw_rects = []
                for label, spec in marks:
                    if isinstance(spec, list):
                        for loc in spec:
                            expect(loc).to_be_visible()
                        box = union_box(spec)
                    elif callable(spec):
                        box = spec()
                    elif isinstance(spec, dict):
                        box = spec
                    else:
                        expect(spec).to_be_visible()
                        box = visible_box(spec)
                    assert box and box['width'] > 0 and box['height'] > 0, (name, label, box)
                    rect = clamp_rect(box)
                    raw_rects.append((label, rect))
                placed = place_badges(raw_rects)
                source = OUT / f'{name}.jpg'
                pg.screenshot(path=str(source), type='jpeg', quality=90)
                record = {
                    'source': source.name,
                    'title': title,
                    'dimensions': [WIDTH, HEIGHT],
                    'source_sha256': sha(source.read_bytes()),
                    'marks': placed,
                }
                (annotated_dir / f'{name}.svg').write_bytes(render(record, OUT))
                records.append(record)
                print('CAPTURE', name, len(placed), flush=True)

            # ---------------- 01 OVERVIEW & HOLDINGS ----------------
            nav(main_url, 'overview')
            page.evaluate('scrollTo(0, 0)')
            shot('overview', '资产总览：主导航、净资产、配置与待处理事项', [
                ('六大页面导航', page.locator('.menu')),
                ('净资产与快捷录入入口', page.locator('.slab-net')),
                ('动态视觉与记账货币切换', page.locator('.a-tools')),
                ('待处理事项直达栏', page.locator('.alert')),
            ])

            # Ring hover breakdown + Risk status
            ring_zone = page.locator('.ring-zone')
            ring_zone.scroll_into_view_if_needed()
            stock_label = page.locator('.ring-labels .rl').filter(has_text='真实股票').first
            stock_label.hover()
            page.wait_for_timeout(350)
            tooltip = page.locator('.alloc-tip, [role="tooltip"]').first
            ring_marks = [
                ('切换配置分布维度', page.locator('.ring-center')),
                ('悬停分类标签查看组内明细', [stock_label, tooltip] if tooltip.count() and tooltip.is_visible() else stock_label),
                ('点击风险条联动筛选', page.locator('.stats')),
            ]
            shot('allocation-ring', '资产配置环形图、悬停明细与风险分布', ring_marks)
            page.mouse.move(10, 10)
            page.wait_for_timeout(200)

            # Import Manual & CSV & CSV Preview
            page.evaluate('scrollTo(0, 0)')
            button('导入持仓').click()
            dialog = page.get_by_role('dialog')
            shot('import-manual', '导入持仓：手动录入完整快照', [
                ('切换手动录入或 CSV 导入', dialog.locator('.tabs')),
                ('选择平台、账户与持仓时间', dialog.locator('.form-grid.three')),
                ('逐行填写完整持仓明细', dialog.locator('.entry-table')),
                ('先预览核对再保存', button('预览导入结果', dialog)),
            ])
            button('CSV 导入', dialog).click()
            shot('import-csv', '导入持仓：选择 UTF-8 CSV 文件', [
                ('切换至 CSV 导入', dialog.locator('.tabs')),
                ('填写账户名与持仓时间', dialog.locator('.form-grid.three')),
                ('拖入或选择 CSV 文件', dialog.locator('.upload-dropzone, .file-drop-zone').first),
                ('预览导入结果', button('预览导入结果', dialog)),
            ])
            dialog.locator('.form-grid.three input').first.fill('CSV 演练账户')
            dialog.locator('input[type="file"]').set_input_files(str(demo_csv))
            button('预览导入结果', dialog).click()
            expect(dialog.locator('.preview-table')).to_be_visible()
            shot('import-csv-preview', '导入持仓：核对 CSV 预览结果后保存', [
                ('核对目标账户与快照时间', [dialog.locator('.preview-heading h3'), dialog.locator('.preview-heading p')]),
                ('逐行核对数量、市值与分类', dialog.locator('.preview-table')),
                ('确认无误后保存入账', button('确认并保存', dialog)),
            ])
            dialog.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # Holdings Filter Popover
            holdings_sec = page.locator('#holdings')
            holdings_sec.scroll_into_view_if_needed()
            page.locator('#holdings').get_by_role('button', name=re.compile('筛选')).click()
            fpop = page.get_by_role('dialog', name='筛选持仓')
            expect(fpop).to_be_visible()
            shot('holdings-filter', '持仓明细：多维筛选与小额隐藏', [
                ('按平台、风险、币种与标签筛选', [fpop.locator('.fp-row').nth(0), fpop.locator('.fp-row').nth(3)]),
                ('设置小额资产隐藏阈值', fpop.locator('.fp-row').nth(4)),
                ('搜索、视图切换与导出 CSV', page.locator('#holdings .hd-tools, #holdings .bar-tools').first if page.locator('#holdings .hd-tools, #holdings .bar-tools').count() else page.get_by_role('textbox', name=re.compile('搜索标的'))),
            ])
            button('完成', fpop).click()

            # Holding List + Detail panel
            page.locator('.row').filter(has_text='MSFT').click()
            expect(page.locator('.detail')).to_be_visible()
            shot('holding-detail', '持仓列表与右侧详情核对面板', [
                ('点击持仓行选中查看', page.locator('.row').filter(has_text='MSFT')),
                ('核对数量、市值、来源时间与盈亏', page.locator('.detail')),
                ('成本、标签与分类快捷操作', page.locator('.detail .dt-acts, .detail footer').first if page.locator('.detail .dt-acts, .detail footer').count() else page.locator('.detail').get_by_role('button', name=re.compile('成本'))),
            ], scroll_to=page.locator('#holdings'))

            # Manual Cost Dialog on MSFT
            page.locator('.detail').get_by_role('button', name=re.compile('成本')).click()
            cost_dlg = page.get_by_role('dialog')
            expect(cost_dlg).to_contain_text('MSFT')
            shot('cost-manual', '手动设置剩余总成本或单位成本价', [
                ('选择总成本或单位成本录入', cost_dlg.locator('.seg').first),
                ('输入原币种剩余持仓成本', cost_dlg.locator('.inp').first),
                ('实时预览盈亏并保存', button('保存成本', cost_dlg)),
            ])
            button('取消', cost_dlg).click()

            # 0.5.4 Quick Cost Reconcile: ADD position (NVDA 25 -> 30)
            page.locator('.row').filter(has_text='NVDA').click()
            page.locator('.detail').get_by_role('button', name=re.compile('成本')).click()
            expect(cost_dlg).to_contain_text('便捷成本核对')
            cost_dlg.locator('.am-quick-field input').fill('128')
            expect(cost_dlg.locator('.am-quick-result')).to_be_visible()
            shot('cost-quick-add', '便捷成本核对（加仓）：按买入均价加权换算', [
                ('自动对比数量变动与上次成本', cost_dlg.locator('.am-facts')),
                ('选择便捷成本核对模式', cost_dlg.locator('.seg').first),
                ('填写本次加仓买入均价', cost_dlg.locator('.am-quick-field')),
                ('核对新成本与公式后应用保存', [cost_dlg.locator('.am-quick-result'), button('应用并保存', cost_dlg)]),
            ])
            button('取消', cost_dlg).click()

            # 0.5.4 Quick Cost Reconcile: REDUCE position (AAPL 24 -> 18)
            page.locator('.row').filter(has_text='AAPL').click()
            page.locator('.detail').get_by_role('button', name=re.compile('成本')).click()
            expect(cost_dlg).to_contain_text('减仓核算方式')
            cost_dlg.locator('.am-quick-field input').fill('195')
            expect(cost_dlg.locator('.am-quick-result')).to_be_visible()
            shot('cost-quick-reduce', '便捷成本核对（减仓）：摊薄成本或保持原均价', [
                ('选择减仓摊薄或持仓均价不变', cost_dlg.locator('.am-quick-method')),
                ('填写本次减仓卖出均价', cost_dlg.locator('.am-quick-field')),
                ('查看新成本与参考已实现盈亏', cost_dlg.locator('.am-quick-result')),
                ('确认应用并保存', button('应用并保存', cost_dlg)),
            ])
            button('取消', cost_dlg).click()

            # Holding Cards view
            page.get_by_role('button', name='卡片显示', exact=True).click()
            expect(page.locator('.card').first).to_be_visible()
            shot('holding-cards', '持仓明细：切换卡片视图浏览', [
                ('列表与卡片视图切换', [page.get_by_role('button', name='列表显示', exact=True), page.get_by_role('button', name='卡片显示', exact=True)]),
                ('卡片集中展示市值、盈亏与书签标签', [page.locator('.card').nth(0), page.locator('.card').nth(1)]),
            ], scroll_to=page.locator('#holdings'))
            page.get_by_role('button', name='列表显示', exact=True).click()

            # Asset Cleanup / RemoveFlow
            page.get_by_role('button', name='删除或恢复资产', exact=True).click()
            rm_dlg = page.get_by_role('dialog')
            expect(rm_dlg).to_contain_text('整理资产与同步')
            shot('remove-choose', '整理入口：区分移除资产与删除同步', [
                ('删除或恢复资产（历史保留）', rm_dlg.locator('.am-opt').nth(0)),
                ('删除同步（管理导入记录与连接）', rm_dlg.locator('.am-opt').nth(1)),
            ])
            rm_dlg.locator('.am-opt').nth(0).click()
            expect(rm_dlg.locator('.am-checks')).to_be_visible()
            rm_dlg.locator('.am-check').first.click()
            shot('remove-pick', '删除或恢复资产：按单项或平台勾选', [
                ('切换已纳入与已移除列表', rm_dlg.locator('.am-row .seg').nth(0)),
                ('选择单项资产或整个平台', rm_dlg.locator('.am-row .seg').nth(1)),
                ('勾选目标资产项目', rm_dlg.locator('.am-check').first),
                ('进入移除确认页', button('移除所选', rm_dlg)),
            ])
            rm_dlg.get_by_role('button', name='取消', exact=True).last.click() if rm_dlg.get_by_role('button', name='取消', exact=True).count() else page.keyboard.press('Escape')
            if page.get_by_role('dialog').count():
                page.keyboard.press('Escape')

            # ---------------- 02 ANALYSIS ----------------
            def route_history(route):
                resp = route.fetch()
                data = resp.json()
                data['history'] = [
                    {'date': '2026-11-01', 'net': '29850.00', 'accounts': []},
                    {'date': '2026-11-02', 'net': '30240.00', 'accounts': []},
                    {'date': '2026-11-03', 'net': '29980.00', 'accounts': []},
                    {'date': '2026-11-04', 'net': '31120.00', 'accounts': []},
                    {'date': '2026-11-05', 'net': '31680.00', 'accounts': []},
                    {'date': '2026-11-06', 'net': '32090.00', 'accounts': []},
                    {'date': '2026-11-07', 'net': '32405.30', 'accounts': []},
                ]
                route.fulfill(response=resp, json=data)

            carry_item = {
                'holding_id': 'synthetic-carry-mmf',
                'snapshot_id': 'snap-curr',
                'previous_snapshot_id': 'snap-prev',
                'symbol': 'NDX-A',
                'name': '示例纳指 100 联接 A',
                'quantity': '9876.54',
                'cost': '14638.42',
                'currency': 'CNY',
                'previous_as_of': '2026-10-25T10:00:00+08:00',
                'provider': '理财通 · 资产证明',
                'account': '资产证明',
            }

            def route_costs(route):
                resp = route.fetch()
                data = resp.json()
                data['statement_known'] = 2
                data['carry'] = [carry_item]
                route.fulfill(response=resp, json=data)

            page.route('**/api/dashboard*', route_history)
            page.route('**/api/costs', route_costs)
            nav(main_url, 'analysis')
            expect(page.get_by_role('group', name=re.compile('净资产记录曲线'))).to_be_visible()
            chart = page.get_by_role('group', name=re.compile('净资产记录曲线'))
            chart.focus()
            chart.press('End')
            page.evaluate('scrollTo(0, 0)')
            shot('analysis-overview', '盈亏分析：覆盖率、净资产趋势曲线与逐项盈亏', [
                ('未实现盈亏、覆盖率与待核对汇总', page.locator('.page.is-current .hub')),
                ('净资产历史趋势曲线（支持键盘选日）', page.locator('section[aria-label="净资产记录"]')),
            ])

            cost_sec = page.locator('#analysis-costs')
            cost_sec.scroll_into_view_if_needed()
            expect(page.locator('.carry-list')).to_be_visible()
            shot('analysis-automation', '成本自动化：结单自动计算与上期成本沿用提示', [
                ('盈立日结单自动成本统计', page.locator('.cost-card').nth(0)),
                ('资产证明沿用上期成本提示', page.locator('.cost-card').nth(1)),
                ('待核对沿用清单与操作入口', page.locator('.carry-list')),
            ], scroll_to=cost_sec)

            page.locator('.carry-list').get_by_role('button', name='核对并沿用', exact=True).click()
            carry_dlg = page.get_by_role('dialog')
            expect(carry_dlg).to_contain_text('沿用上期成本')
            shot('cost-carry-dialog', '沿用上期成本：核对份额与期间活动后确认', [
                ('核对上期日期、一致份额与原成本', carry_dlg.locator('.am-facts')),
                ('勾选确认两期之间无申赎或成本变动', carry_dlg.locator('.am-confirm')),
                ('确认沿用上期成本', button('确认沿用', carry_dlg)),
            ])
            button('取消', carry_dlg).click()
            page.unroute('**/api/dashboard*', route_history)
            page.unroute('**/api/costs', route_costs)

            # ---------------- 03 COLLECTION ----------------
            nav(main_url, 'collection')
            page.evaluate('scrollTo(0, 0)')
            shot('collection', '分类与标签：自定义书签组与一键筛选', [
                ('切换左侧自定义分类组', page.locator('.grp-list')),
                ('标签显示分类名开关与新建分类', [page.get_by_role('switch', name='标签显示分类名'), button('新建分类')]),
                ('点击书签筛选持仓或管理标签', page.locator('.grp-pane')),
            ])
            button('新建分类').click()
            col_dlg = page.get_by_role('dialog')
            col_dlg.get_by_role('textbox').fill('长期配置')
            col_dlg.get_by_role('button', name=re.compile('雾蓝')).click()
            shot('collection-create', '新建自定义分类与书签配色预览', [
                ('输入分类名称', col_dlg.locator('.fld')),
                ('选择书签配色并查看实时预览', [col_dlg.locator('.tag-colors'), col_dlg.locator('.ed-preview')]),
                ('保存分类', button('保存', col_dlg)),
            ])
            button('取消', col_dlg).click()

            # ---------------- 05 ADAPTERS & WIZARD ----------------
            nav(main_url, 'adapters')
            page.evaluate('scrollTo(0, 0)')
            binance_card = page.locator('[data-adapter-id="org.folio.binance"]')
            shot('platforms', '平台与适配包：审阅安装随附包或导入可选包', [
                ('随附平台卡片与查看安装入口', binance_card),
                ('查看平台权限与发布者指纹', button('权限与发布信息 ›', binance_card)),
                ('导入本地或 HTTPS 适配包', button('导入适配包').first),
            ])

            # Import optional Bybit package
            button('导入适配包').first.click()
            imp_dlg = page.get_by_role('dialog')
            bybit_pkg = ROOT / 'packaging/optional/bybit-accounts-2.0.4.folio-adapter'
            imp_dlg.locator('input[type="file"]').set_input_files(str(bybit_pkg))
            shot('adapter-import', '导入适配包：选择本地签名包或 HTTPS 地址', [
                ('切换本地文件或 HTTPS 地址导入', imp_dlg.locator('.seg')),
                ('选择 .folio-adapter 适配包文件', imp_dlg.locator('.file-drop-zone')),
                ('先检查签名与权限范围', button('检查适配包', imp_dlg)),
            ])
            button('检查适配包', imp_dlg).click()
            install_dlg = page.get_by_role('dialog')
            expect(button('确认安装此版本', install_dlg)).to_be_visible()
            install_dlg.get_by_role('checkbox').last.scroll_into_view_if_needed()
            shot('adapter-install', '安装适配包前审阅发布者指纹与数据访问范围', [
                ('核对版本说明、发布者指纹与权限列表', lambda: above_box(install_dlg.locator('.am-body, .modal-body').first, install_dlg.locator('.am-confirm').last)),
                ('勾选确认发布者与数据访问范围', install_dlg.locator('.am-confirm').last),
                ('确认安装此版本', button('确认安装此版本', install_dlg)),
            ])
            for cb in install_dlg.get_by_role('checkbox').all():
                cb.check()
            button('确认安装此版本', install_dlg).click()
            bybit_card = page.locator('[data-adapter-id="org.folio.bybit.accounts"]')
            expect(bybit_card).to_contain_text('已启用')

            # Bybit scope selection screenshot
            button('配置账户', bybit_card).click()
            wiz = page.get_by_role('dialog')
            wiz.get_by_label('账户名称（必填）', exact=True).fill('Bybit 演示账户')
            button('下一步', wiz).click()
            expect(wiz.get_by_role('checkbox').first).to_be_visible()
            wiz.locator('.checkbox').nth(3).scroll_into_view_if_needed()
            shot('method-bybit', 'Bybit 可选包：按需勾选资金、统一现货与理财范围', [
                ('选择只读 API 同步方式', wiz.locator('select').first),
                ('默认勾选 FUND，可按需勾选其余范围', [wiz.locator('.checkbox').nth(0), wiz.locator('.checkbox').nth(3)]),
                ('下一步进入凭证与权限确认', button('下一步', wiz)),
            ])
            wiz.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # Platform Manage dialog (on Bybit or Binance)
            button('管理 ›', bybit_card).click()
            mgr_dlg = page.get_by_role('dialog')
            expect(mgr_dlg).to_contain_text('管理 ·')
            shot('adapter-manage', '适配包管理：导出、停用、卸载与清除本地数据', [
                ('导出适配包、停用或卸载（保留持仓历史）', mgr_dlg.locator('.manage-actions')),
                ('独立核对并清除该平台本地数据', mgr_dlg.get_by_role('button', name=re.compile('核对并清除本平台本地数据'))),
            ])
            button('关闭', mgr_dlg).last.click()
            expect(mgr_dlg).to_have_count(0)

            # Install Binance & walk 5-step wizard
            button('查看并安装', binance_card).click()
            inst_b = page.get_by_role('dialog')
            expect(inst_b.get_by_role('checkbox').first).to_be_visible()
            for cb in inst_b.get_by_role('checkbox').all():
                cb.check()
            button('确认安装此版本', inst_b).click()
            expect(binance_card).to_contain_text('已启用')

            button('配置账户', binance_card).click()
            wiz = page.get_by_role('dialog')
            wiz.get_by_label('账户名称（必填）', exact=True).fill('教程演示账户')
            shot('wizard-account', '五步配置向导（1/5）：选择已有账户或新建本地账户', [
                ('选择已有本地账户或输入新账户名称', [wiz.locator('select').first, wiz.get_by_label('账户名称（必填）', exact=True)]),
                ('进入下一步选择方式与范围', button('下一步', wiz)),
            ])
            button('下一步', wiz).click()
            expect(wiz.get_by_role('checkbox').first).to_be_visible()
            for cb in wiz.get_by_role('checkbox').all():
                cb.uncheck()
            wiz.get_by_role('checkbox').first.check()
            wiz.locator('.sync-data-summary').scroll_into_view_if_needed()
            shot('wizard-method', '五步配置向导（2/5）：选择同步方式、范围并查看数据能力', [
                ('选择同步方式', wiz.locator('select').first),
                ('勾选本次读取的持仓范围', wiz.locator('.checkbox').first),
                ('查看所选范围的成本与收益支持说明', wiz.locator('.sync-data-summary')),
                ('下一步填写连接信息', button('下一步', wiz)),
            ])
            button('下一步', wiz).click()
            expect(wiz.locator('.api-credentials input[type=password]').first).to_be_visible()
            for field in wiz.locator('.api-credentials input[type=password]').all():
                field.fill('SYNTHETIC-DEMO-NOT-A-REAL-KEY')
            consent = wiz.get_by_role('checkbox', name='我已核对本连接的数据访问范围', exact=True)
            consent_lbl = consent.locator('xpath=ancestor::label[1]')
            consent_lbl.scroll_into_view_if_needed()
            shot('wizard-credentials', '五步配置向导（3/5）：保存只读凭证并确认访问范围', [
                ('填写只读凭证并可独立加密保存', lambda: above_box(wiz.locator('.api-credentials'), consent_lbl)),
                ('勾选确认本次连接的数据访问范围', consent_lbl),
                ('保存并继续进入首次核对', button('保存并继续', wiz)),
            ])
            consent.check()
            button('保存并继续', wiz).click()
            expect(button('查询并预览', wiz)).to_be_visible()
            preview_payload = {
                'preview_id': 'guide-synthetic',
                'account_name': '教程演示账户',
                'identity_kind': 'stable',
                'snapshots': [{
                    'partition_id': 'spot',
                    'as_of': '2026-11-07T08:00:00Z',
                    'summary': {'connector_scope': 'spot', 'valuation': 'source', 'totals': {'USD': '100'}},
                    'holdings': [{'name': '合成演示 USDT', 'symbol': 'USDT', 'currency': 'USD',
                                  'quantity': '100', 'price': None, 'value': '100', 'cost': None}],
                    'warnings': [],
                }],
            }
            page.route('**/api/connectors/connections/*/preview', lambda r: r.fulfill(json=preview_payload))
            page.route('**/api/connectors/commit', lambda r: r.fulfill(json={'saved': True}))
            button('查询并预览', wiz).click()
            expect(button('确认完整持仓并保存', wiz)).to_be_visible()
            shot('wizard-preview', '五步配置向导（4/5）：逐项核对完整持仓预览再保存', [
                ('逐行核对账户、时间、数量与市值', wiz.locator('table').first),
                ('核对无误后确认完整持仓并保存', button('确认完整持仓并保存', wiz)),
            ])
            button('确认完整持仓并保存', wiz).click()
            expect(button('完成配置', wiz)).to_be_visible()
            shot('wizard-plan', '五步配置向导（5/5）：确认同步任务就绪并设置计划', [
                ('查看任务就绪提示卡片', wiz.locator('.wizard-milestone, .task-plan-result').first if wiz.locator('.wizard-milestone, .task-plan-result').count() else wiz.locator('h3, h4').first),
                ('首次保持仅手动，按需调整频率', wiz.get_by_role('combobox')),
                ('点击完成配置', button('完成配置', wiz)),
            ])
            wiz.locator('.icon-button, button[aria-label="关闭"]').first.click()
            page.unroute('**/api/connectors/connections/*/preview')
            page.unroute('**/api/connectors/commit')

            # Method-specific screens on clean empty server so no migration noise
            nav(empty_url, 'adapters')
            for adapter_id in ('org.folio.licaitong', 'org.folio.usmart'):
                mcard = page.locator(f'[data-adapter-id="{adapter_id}"]')
                button('查看并安装', mcard).click()
                idlg = page.get_by_role('dialog')
                expect(idlg.get_by_role('checkbox').first).to_be_visible()
                for cb in idlg.get_by_role('checkbox').all():
                    cb.check()
                button('确认安装此版本', idlg).click()
                expect(mcard).to_contain_text('已启用')

            def open_method(adapter_id, acct_name, method_label):
                mcard = page.locator(f'[data-adapter-id="{adapter_id}"]')
                button('配置账户', mcard).click()
                w = page.get_by_role('dialog')
                w.get_by_label('账户名称（必填）', exact=True).fill(acct_name)
                button('下一步', w).click()
                w.locator('select').first.select_option(label=method_label)
                button('下一步', w).click()
                expect(w.get_by_text('此连接的授权范围', exact=True)).to_be_attached()
                page.wait_for_timeout(300)
                return w

            # PDF method
            w = open_method('org.folio.licaitong', '理财通演示账户', '资产证明 PDF')
            w.locator('.secret-credential').first.scroll_into_view_if_needed()
            shot('method-pdf', 'PDF 文件方式：选择完整文件、按需填密码并确认范围', [
                ('拖入或选择完整原始 PDF 文件', w.locator('.file-drop-zone')),
                ('加密文件可独立保存当前连接 PDF 密码', w.locator('.secret-credential').first),
                ('核对下方授权范围后保存并继续', button('保存并继续', w)),
            ])
            w.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # Mail method
            w = open_method('org.folio.licaitong', '理财通邮件演示', '资产证明邮件')
            w.locator('.wizard-stage label.field').nth(0).evaluate("""(el) => {
                const mb = el.closest('.modal-body');
                if (mb) mb.scrollTop += el.getBoundingClientRect().top - mb.getBoundingClientRect().top - 8;
            }""")
            shot('method-mail', '邮箱附件方式：发件人规则、共用收件箱与独立附件密码', [
                ('填写实际收到的邮件头 From 与主题筛选', [w.locator('.wizard-stage label.field').nth(0), w.locator('.wizard-stage label.field').nth(1)]),
                ('保存共用投资邮箱地址与收件连接方式', w.locator('.mailbox-connection, .connection-form-section').first),
                ('继续向下填写授权码与附件密码后保存继续', button('保存并继续', w)),
            ])
            w.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # Web QR method
            w = open_method('org.folio.licaitong', '理财通网页演示', '网页扫码（开发验收）')
            web_consent_lbl = w.get_by_role('checkbox', name='我已核对本连接的数据访问范围', exact=True).locator('xpath=ancestor::label[1]')
            web_consent_lbl.scroll_into_view_if_needed()
            shot('method-web', '理财通网页扫码：核对访问域名、请求范围与会话说明', [
                ('审阅访问域名、请求列表与读取字段', lambda: above_box(w.locator('.connector-permissions, .browser-permissions').first, web_consent_lbl)),
                ('勾选确认本连接的数据访问范围', web_consent_lbl),
                ('保存并继续，在独立 Edge 窗口扫码', button('保存并继续', w)),
            ])
            w.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # Desktop US Stocks method
            w = open_method('org.folio.usmart', '盈立演示账户', '美股账户同步')
            desk_consent_lbl = w.get_by_role('checkbox', name='我已核对本连接的数据访问范围', exact=True).locator('xpath=ancestor::label[1]')
            desk_nav_lbl = w.get_by_role('checkbox', name=re.compile('我另外授权在上述目标软件中切换页面')).locator('xpath=ancestor::label[1]')
            desk_nav_lbl.scroll_into_view_if_needed()
            shot('method-desktop', '盈立 SG 美股桌面读取：兼容说明、访问范围与自动导航双确认', [
                ('核对客户端兼容版本、起始页与清仓行规则', lambda: above_box(w.locator('.connector-permissions'), desk_consent_lbl)),
                ('勾选数据访问范围确认', desk_consent_lbl),
                ('单独勾选桌面自动导航操作确认', desk_nav_lbl),
                ('登录客户端停在“我的”页后保存并继续', button('保存并继续', w)),
            ])
            w.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # Desktop USD Cash method
            w = open_method('org.folio.usmart', '盈立演示账户', '现金账户同步')
            cash_consent_lbl = w.get_by_role('checkbox', name='我已核对本连接的数据访问范围', exact=True).locator('xpath=ancestor::label[1]')
            cash_nav_lbl = w.get_by_role('checkbox', name=re.compile('我另外授权在上述目标软件中切换页面')).locator('xpath=ancestor::label[1]')
            cash_nav_lbl.scroll_into_view_if_needed()
            shot('method-desktop-cash', '盈立 SG 现金桌面读取：独立更新美元现金', [
                ('核对美元现金范围与“我的 → 交易 → 我的”路径', lambda: above_box(w.locator('.connector-permissions'), cash_consent_lbl)),
                ('完成数据范围与桌面导航双重勾选', [cash_consent_lbl, cash_nav_lbl]),
                ('保存并继续（不覆盖美股持仓）', button('保存并继续', w)),
            ])
            w.locator('.icon-button, button[aria-label="关闭"]').first.click()

            # ---------------- 04 SYNC ----------------
            nav(main_url, 'sync')
            page.evaluate('scrollTo(0, 0)')
            shot('sync-tasks', '账户与同步：任务概况、分组卡片与执行入口', [
                ('任务数、异常提醒与自动计划统计', page.locator('.page.is-current .hub')),
                ('配置新账户连接', page.locator('#sync-tasks').get_by_role('button', name='配置账户', exact=True)),
                ('按平台管理计划或立即同步', page.locator('#sync-tasks .task').first),
            ])

            # Market Settings & Quote Approval
            mkt = page.locator('#market-task')
            mkt.scroll_into_view_if_needed()
            mkt.get_by_role('button', name='设置', exact=True).click()
            mkt_dlg = page.get_by_role('dialog')
            expect(mkt_dlg).to_contain_text('行情与风险设置')
            shot('sync-market-settings', '行情与风险设置：更新频率、Yahoo 备用行情与波动率阈值', [
                ('设置行情自动更新频率（离线选仅手动）', mkt_dlg.locator('.am-grid2').nth(0)),
                ('开关参考估值与 Yahoo 股票公开行情', [mkt_dlg.locator('.am-confirm').nth(0), mkt_dlg.locator('.am-confirm').nth(1)]),
                ('调整年化波动率低/中/高风险分界', mkt_dlg.locator('.am-grid2').nth(1)),
                ('保存行情与风险设置', button('保存设置', mkt_dlg)),
            ])
            button('取消', mkt_dlg).click()

            page.route('**/api/market/approvals', lambda r: r.fulfill(json={
                'revision': 'demo-rev',
                'items': [
                    {'id': 'us_stock:MSFT', 'symbol': 'MSFT（美股）', 'account': '美股账户'},
                    {'id': 'us_stock:NVDA', 'symbol': 'NVDA（美股）', 'account': '美股账户'},
                ],
            }))
            mkt.get_by_role('button', name='行情授权', exact=True).click()
            qa_dlg = page.locator('dialog.quote-approval-modal')
            expect(qa_dlg).to_be_visible()
            shot('sync-quote-approval', '公开行情授权：仅发送标的代码查询价格与波动', [
                ('确认仅发送标的代码，不发送数量或账户信息', qa_dlg.locator('.modal-body p').first),
                ('勾选允许查询公开行情的标的', [qa_dlg.locator('.checkbox').nth(0), qa_dlg.locator('.checkbox').nth(1)]),
                ('授权所选并更新价格', qa_dlg.get_by_role('button', name='授权所选并更新价格', exact=True)),
            ])
            qa_dlg.get_by_role('button', name='取消', exact=True).click()
            page.unroute('**/api/market/approvals')

            # Sync Records
            rec_sec = page.locator('#sync-records')
            rec_sec.scroll_into_view_if_needed()
            shot('sync-records', '同步记录：按失败状态或任务排查原因', [
                ('切换查看全部或仅失败记录', rec_sec.locator('.seg')),
                ('按同步任务筛选记录', page.get_by_role('combobox', name='按任务筛选同步记录')),
                ('核对失败原因说明与发生时间', rec_sec.locator('.rec').first),
            ], scroll_to=rec_sec)

            # Import History
            imp_sec = page.locator('#sync-imports')
            imp_sec.scroll_into_view_if_needed()
            shot('sync-imports', '导入记录：区分当前采用快照与撤销回退', [
                ('按本地账户筛选导入历史', page.get_by_role('combobox', name='导入账户筛选')),
                ('查看当前采用状态或点击撤销回退上一版', imp_sec.locator('.imp').first),
            ], scroll_to=imp_sec)

            # Off-platform Cash
            cash_sec = page.locator('#sync-cash')
            cash_sec.scroll_into_view_if_needed()
            cash_sec.get_by_role('button', name='记录余额', exact=True).click()
            cash_dlg = page.get_by_role('dialog')
            cash_dlg.get_by_label('账户名称', exact=True).fill('日常备用银行卡')
            cash_dlg.get_by_label('当前余额', exact=True).fill('5000')
            shot('sync-cash', '场外现金：记录未被平台统计的独立现金余额', [
                ('填写账户名称、币种、当前余额与截至时间', [cash_dlg.locator('select, input, textarea').first, cash_dlg.locator('select, input, textarea').last]),
                ('保存场外现金余额', button('保存余额', cash_dlg)),
            ])
            button('取消', cash_dlg).click()

            # ---------------- 06 SETTINGS ----------------
            nav(main_url, 'settings')
            page.evaluate('scrollTo(0, 0)')
            page.get_by_label('设置备份密码', exact=True).fill('SYNTHETIC-DEMO-2026')
            page.get_by_label('再次输入密码', exact=True).fill('SYNTHETIC-DEMO-2026')
            shot('backup-export', '备份与恢复：设置密码导出加密备份或选择文件恢复', [
                ('输入两次一致的 12 位以上密码并导出备份', page.locator('.bk').first),
                ('拖入或选择已有 .folio 备份文件恢复', page.get_by_role('article', name='从备份恢复')),
            ])
            with page.expect_download() as download:
                button('导出备份').click()
            backup_path = scratch / 'v054-guide-demo.folio'
            download.value.save_as(str(backup_path))
            page.get_by_role('article', name='从备份恢复').locator('input[type=file]').set_input_files(str(backup_path))
            page.get_by_label('原备份密码', exact=True).fill('SYNTHETIC-DEMO-2026')
            shot('restore-password', '从备份恢复：输入原备份密码进行只读核对', [
                ('确认文件名并输入原备份密码', page.get_by_role('article', name='从备份恢复')),
                ('点击核对内容（不直接覆盖写入）', button('核对内容')),
            ])
            button('核对内容').click()
            expect(button('确认合并恢复')).to_be_visible()
            shot('restore-review', '从备份恢复：核对将新增与已有保留记录后确认合并', [
                ('逐项核对将新增与已有保留记录数量', page.locator('.rs-table')),
                ('确认无误后执行合并恢复', button('确认合并恢复')),
            ], scroll_to=button('确认合并恢复'))

            # Connection Settings: Shared Mailbox & Network Proxy
            conn_sec = page.locator('#settings-connections')
            conn_sec.scroll_into_view_if_needed()
            shot('settings-connections', '连接设置：共用投资邮箱、网络代理与登录自启', [
                ('管理共用投资资料邮箱', conn_sec.locator('.conn').nth(0)),
                ('配置 API 与行情网络代理路径', conn_sec.locator('.conn').nth(1)),
                ('开关登录 Windows 时后台启动', conn_sec.locator('.conn').nth(2)),
            ], scroll_to=conn_sec)

            # Network Modal (showing TUN compatibility option)
            conn_sec.get_by_role('button', name=re.compile('设置网络')).click()
            net_dlg = page.get_by_role('dialog')
            expect(net_dlg).to_contain_text('API 与行情网络连接')
            net_dlg.locator('select').select_option('tun')
            shot('settings-network', '网络与代理：支持本地代理与 TUN 兼容（HTTPS DNS）', [
                ('选择跟随系统代理、手动代理、TUN 兼容或直连', net_dlg.locator('label.field').first),
                ('阅读模式说明并保存网络设置', net_dlg.get_by_role('button', name='保存网络设置', exact=True)),
            ])
            net_dlg.get_by_role('button', name='关闭', exact=True).last.click()

            # Mailbox Modal (showing IMAP / Outlook OAuth entry)
            conn_sec.get_by_role('button', name=re.compile('管理共用邮箱')).click()
            mail_dlg = page.get_by_role('dialog')
            expect(mail_dlg).to_contain_text('投资资料邮箱')
            mail_dlg.get_by_label('投资收件邮箱', exact=True).fill('demo-invest@example.com')
            mail_dlg.get_by_role('button', name='保存共用邮箱', exact=True).click()
            expect(mail_dlg.get_by_role('button', name='修改已保存邮箱', exact=True)).to_be_visible()
            page.wait_for_timeout(200)
            shot('settings-mailbox', '投资资料邮箱：配置共用收件箱与登录授权', [
                ('保存专用收件邮箱与连接方式（支持 IMAP 或个人 Outlook）', mail_dlg.locator('.connection-form-section').nth(0)),
                ('独立加密保存共用邮箱登录授权', mail_dlg.locator('.connection-form-section').nth(1)),
            ])
            mail_dlg.get_by_role('button', name='关闭', exact=True).last.click()

            # Interface & Wave Settings (captured in a normal-motion context so wave & tide preview are live!)
            ctx_motion = browser.new_context(viewport={'width': WIDTH, 'height': HEIGHT}, reduced_motion='no-preference')
            ctx_motion.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
            mpage = ctx_motion.new_page()
            mpage.on('pageerror', lambda e: errors.append(str(e)))
            mpage.goto(main_url + '/?ui=new#settings')
            expect(mpage.locator('#settings-interface')).to_be_visible()
            mpage.evaluate('document.fonts.ready')
            mpage.wait_for_timeout(600)
            iface = mpage.locator('#settings-interface')
            iface.get_by_role('group', name='页面转场效果').get_by_role('button', name='海浪冲刷', exact=True).click()
            iface.get_by_role('group', name='持仓高亮风格').get_by_role('button', name='海浪冲刷', exact=True).click()
            iface.locator('div[aria-label="持仓高亮海浪冲刷二级设置"]').get_by_role('button', name=re.compile('微调参数')).click()
            iface.locator('.st-preview-tools input[type="checkbox"]').check()
            mpage.wait_for_timeout(500)
            iface.scroll_into_view_if_needed()
            shot('settings-interface', '界面与动效设置：切换经典界面、自定义页面转场与列表/卡片海浪高亮', [
                ('切换新界面与经典界面，或开关全局动态视觉', [iface.locator('.set-row').nth(0), iface.locator('.set-row').nth(1)]),
                ('页面转场效果（支持海浪冲刷微调与实时试播）', iface.locator('.set-row-expandable').nth(0)),
                ('持仓高亮风格（列表与卡片独立调节涨退潮并锁定预览）', iface.locator('.set-row-expandable').nth(1)),
            ], scroll_to=iface, target_page=mpage)
            ctx_motion.close()
            browser.close()

    assert not errors, errors
    config_payload = {
        'schema': 1,
        'date': '2026-12-03',
        'version': '0.5.4',
        'source': 'preview_abyss.py disposable synthetic vault; scheduler disabled; no live platforms',
        'images': records,
    }
    config_bytes = (json.dumps(config_payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    (OUT / 'annotations.json').write_bytes(config_bytes)

    inventory = {}
    for record in records:
        svg_name = Path(record['source']).stem + '.svg'
        svg_bytes = (annotated_dir / svg_name).read_bytes()
        inventory[svg_name] = {
            'sha256': sha(svg_bytes),
            'bytes': len(svg_bytes),
            'source_sha256': record['source_sha256'],
            'marks': len(record['marks']),
        }
    manifest_payload = {
        'schema': 1,
        'annotation': 'SVG overlay; original JPEG bytes unchanged',
        'config_sha256': sha(config_bytes),
        'files': inventory,
    }
    (annotated_dir / 'ANNOTATIONS.json').write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
        newline='\n',
    )
    print('DONE', len(records), flush=True)


if __name__ == '__main__':
    run()
