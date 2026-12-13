"""Record README GIFs from real UI actions in the disposable synthetic preview.

Starts a disposable preview_abyss.py instance automatically if 8819 is offline.
No platform data is queried. PNG captures are encoded as GIF frames, with no
compositing or UI replacement.
"""
from contextlib import nullcontext
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from urllib.request import urlopen

from PIL import Image
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.capture_new_ui_guide import preview_server  # noqa: E402

DEFAULT_URL = 'http://127.0.0.1:8819'
OUT = ROOT / 'docs/screenshots/demos'
FRAMES = ROOT / 'tmp/readme-demo-frames'


def resolve_server():
    try:
        with urlopen(DEFAULT_URL + '/api/bootstrap', timeout=1) as response:
            if json.load(response).get('instance_label') == '新界面预览 · 合成数据':
                return nullcontext(DEFAULT_URL)
    except Exception:
        pass
    return preview_server()


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    FRAMES.mkdir(parents=True, exist_ok=True)
    inventory = []
    errors = []
    with resolve_server() as url:
        with urlopen(url + '/api/bootstrap') as response:
            assert json.load(response)['instance_label'] == '新界面预览 · 合成数据'
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            ctx = browser.new_context(viewport={'width': 1200, 'height': 850}, reduced_motion='reduce')
            ctx.add_init_script("localStorage.setItem('folio-ui-welcome','seen')")
            page = ctx.new_page()
            page.on('pageerror', lambda e: errors.append(str(e)))
            frames, steps = [], []

            def frame(label, duration=1500):
                page.evaluate('document.fonts.ready')
                if page.locator('.menu .mi.is-active').filter(has_text='OVERVIEW').count():
                    heading = page.locator('#holdings h2').bounding_box()
                    if heading and -100 < heading['y'] < 25:
                        page.evaluate('scrollBy(0, -60)')
                page.wait_for_timeout(250)
                data = page.screenshot(type='png')
                (FRAMES / f'{len(inventory)}-{len(frames):02}.png').write_bytes(data)
                frames.append((Image.open(io.BytesIO(data)).copy(), duration))
                steps.append({'action': label, 'duration_ms': duration,
                              'capture_sha256': hashlib.sha256(data).hexdigest()})

            def save(name):
                output = OUT / name
                frames[0][0].save(output, format='GIF', save_all=True,
                    append_images=[image for image, _ in frames[1:]],
                    duration=[duration for _, duration in frames], loop=0, optimize=True, disposal=1)
                with Image.open(output) as gif:
                    assert gif.is_animated and gif.n_frames == len(frames)
                    assert gif.size == (1200, 850)
                inventory.append({'file': name, 'sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
                    'bytes': output.stat().st_size, 'dimensions': [1200, 850], 'steps': list(steps)})
                print('RECORDED', name, len(frames), output.stat().st_size, flush=True)
                frames.clear()
                steps.clear()

            page.goto(url + '/?ui=new')
            expect(page.locator('#holdings')).to_be_visible()
            frame('资产总览与配置分布', 2000)
            page.get_by_role('button', name=re.compile(r'^筛选 加密资产')).click()
            expect(page.locator('.item-list > li')).to_have_count(3)
            page.locator('#holdings').scroll_into_view_if_needed()
            frame('点击资产配置图筛选加密资产')
            page.get_by_role('tab', name=re.compile('ALL')).click()
            search = page.get_by_role('textbox', name='搜索标的', exact=True)
            search.fill('MSFT')
            expect(page.locator('.item-list > li')).to_have_count(1)
            frame('按代码搜索微软持仓')
            page.locator('.row').filter(has_text='MSFT').click()
            frame('核对数量、来源、成本和盈亏', 2200)
            search.fill('')
            page.get_by_role('button', name='卡片显示', exact=True).click()
            expect(page.locator('.card').first).to_be_visible()
            page.locator('#holdings').scroll_into_view_if_needed()
            frame('切换卡片浏览完整持仓', 2200)
            save('holdings-workflow.gif')

            page.locator('.menu .mi').filter(has_text='COLLECTION').click()
            expect(page.locator('.grp-pane')).to_be_visible()
            frame('按用途和核对节奏整理标签', 1800)
            page.get_by_role('button', name='添加标签', exact=True).click()
            dialog = page.get_by_role('dialog')
            dialog.get_by_role('textbox').fill('季度复盘')
            frame('给当前分类添加“季度复盘”标签')
            dialog.get_by_role('button', name='保存', exact=True).click()
            expect(page.locator('.gp-tag').filter(has_text='季度复盘')).to_be_visible()
            frame('标签已保存，可在持仓详情中分配')
            page.locator('.gp-tag .bm').filter(has_text='长期储备').click()
            expect(page.locator('#holdings')).to_be_visible()
            frame('点击已有标签，查看长期储备持仓', 2200)
            page.locator('.menu .mi').filter(has_text='ANALYSIS').click()
            expect(page.locator('#analysis-holdings')).to_be_visible()
            frame('继续核对持仓盈亏与成本覆盖', 2200)
            save('organize-review.gif')
            browser.close()
    assert not errors, errors
    (OUT / 'manifest.json').write_text(json.dumps({'date': '2026-12-03', 'version': '0.5.4',
        'source': 'Current v0.5.4 frontend, preview_abyss.py disposable synthetic vault; scheduler off; no platform reads',
        'encoding': 'Unmodified browser PNG captures encoded as looping GIF; no drawn UI or added overlays',
        'files': inventory}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    run()
