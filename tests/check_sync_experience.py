"""Interactive configuration acceptance; every API write is synthetic/in memory.

Start Vite on 127.0.0.1:5187. Uses real host capability summaries and UI components.
"""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectorService

OUT = ROOT / 'tmp/sync-experience'

def check_task_motion(track):
    """Seek the rendered CSS animations at impact and rebound, independent of frame rate."""
    track.evaluate("""el => {
      const card = el.querySelector('section'), badge = el.querySelector('i');
      const animations = el.getAnimations({subtree:true});
      const entry = animations.find(a => a.animationName === 'task-card-spring');
      const stamp = animations.find(a => a.animationName === 'task-check-stamp');
      const check = animations.find(a => a.animationName === 'milestone-check');
      const duration = entry.effect.getTiming().duration;
      if (stamp.effect.getTiming().delay < duration || check.effect.getTiming().delay < duration)
        throw Error('Check started before the spring landed');
      for (const a of animations) a.pause();
      function at(t) {
        for (const a of animations) a.currentTime = t;
        return new DOMMatrix(getComputedStyle(card).transform).m41;
      }
      if (at(0) < card.offsetWidth || at(duration*.52) >= 0 || at(duration*.73) <= 0)
        throw Error('Missing right-to-left entry or spring rebound');
      if (at(duration) !== 0 || getComputedStyle(badge).opacity !== '0')
        throw Error('Badge must start after the card rests');
      for (const a of animations) a.finish();
      if (getComputedStyle(badge).opacity !== '1' || parseFloat(getComputedStyle(badge.querySelector('path')).strokeDashoffset) !== 0)
        throw Error('Incomplete final check');
    }""")


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    catalog = {}
    for name in ('licaitong', 'binance'):
        m = Manifest.model_validate_json((ROOT / f'backend/connector_v3/packages/{name}/manifest.json').read_text(encoding='utf-8'))
        catalog[name] = {'id': m.id, 'active': 'synthetic-digest', 'permissions': 'synthetic-permissions', 'manifest': ConnectorService._ui_manifest(m)}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        for ui, width, height, motion in [('abyss', 1440, 900, 'no-preference'), ('abyss', 1024, 600, 'reduce'),
                                         ('abyss', 390, 844, 'no-preference'), ('abyss', 390, 844, 'reduce'),
                                         ('classic', 1365, 768, 'reduce')]:
            context = browser.new_context(viewport={'width': width, 'height': height}, reduced_motion=motion)
            page = context.new_page(); errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.route('**/synthetic-sync-catalog', lambda route: route.fulfill(json=catalog))
            page.goto(f'http://127.0.0.1:5187/tests/fixtures/syncExperience.html?ui={ui}')
            badges = page.get_by_test_id('task-summary').locator('.sync-capability')
            colors = {badges.filter(has_text=state).first.evaluate('e => getComputedStyle(e).color')
                      for state in ('有条件推算', '可读取', '不提供')}
            assert len(colors) == 3
            expect(badges.locator('svg[aria-hidden=true]')).to_have_count(4)
            page.get_by_label('下次读取失败').check()
            page.get_by_role('button', name='配置理财通', exact=True).click()
            dialog = page.locator('dialog[open]')

            def bounds():
                box = dialog.bounding_box()
                assert box and box['x'] >= -1 and box['y'] >= -1, box
                assert box['x'] + box['width'] <= width + 1 and box['y'] + box['height'] <= height + 1, box
                for button in dialog.locator(':scope > .modal-actions button').all():
                    b = button.bounding_box()
                    assert b['x'] >= box['x'] - 1 and b['x'] + b['width'] <= box['x'] + box['width'] + 1, b
                    assert b['y'] + b['height'] <= height + 1, b
                assert dialog.locator('.modal-body').evaluate('e => e.scrollWidth <= e.clientWidth + 2')

            def audit():return json.loads(page.get_by_test_id('audit').inner_text())
            page.get_by_label('账户名称（必填）').fill('合成扫码账户')
            dialog.get_by_role('button', name='下一步', exact=True).click()
            expect(dialog.get_by_role('status')).to_contain_text('已创建本地账户')
            expect(dialog.get_by_role('status')).to_contain_text('尚未创建同步连接或任务')
            expect(dialog.locator('.sync-data-summary')).to_contain_text('成本：不提供')
            expect(dialog.locator('.sync-data-summary')).to_contain_text('来源收益：可读取')
            assert len(audit()['connections']) == 0 and audit()['previews'] == 0
            bounds(); page.screenshot(path=str(OUT / f'{ui}-{width}-capabilities.png'))
            dialog.get_by_role('button', name='下一步', exact=True).click()
            for box in dialog.get_by_role('checkbox').all():box.check()
            dialog.get_by_role('button', name='保存并继续', exact=True).click()
            expect(dialog.locator('.wizard-setup-notice')).to_contain_text('已创建连接')
            expect(dialog.locator('.wizard-setup-notice')).to_contain_text('首次确认完整持仓后')
            expect(dialog).to_contain_text('右下角小窗会提示进度')
            assert len(audit()['connections']) == 1 and audit()['commits'] == 0 and audit()['previews'] == 0
            bounds()
            dialog.get_by_role('button', name='查询并预览', exact=True).click()
            expect(dialog.get_by_role('alert')).to_contain_text('合成读取失败')
            assert audit()['commits'] == 0 and not audit()['connections'][0]['verified']
            dialog.get_by_role('button', name='查询并预览', exact=True).click()
            expect(dialog.get_by_role('button', name='确认完整持仓并保存')).to_be_visible()
            assert audit()['commits'] == 0
            # Sample painted frames across the delayed connection reload, including the step change.
            dialog.evaluate("""el => {
              const stage = el.querySelector('.wizard-stage'), start = el.getBoundingClientRect();
              window.reviewFrames = [];
              function sample(){
                const rect = el.getBoundingClientRect();
                window.reviewFrames.push({
                  open: el.open && el.isConnected,
                  opacity: getComputedStyle(stage).opacity,
                  reviewReset: el.querySelector('.primary').textContent.includes('查询并预览'),
                  shift: Math.max(Math.abs(rect.y-start.y), Math.abs(rect.height-start.height))
                });
                window.reviewFrameId = requestAnimationFrame(sample);
              }
              sample();
            }""")
            dialog.get_by_role('button', name='确认完整持仓并保存').click()
            expect(dialog.locator('.wizard-setup-notice')).to_have_count(1)
            expect(dialog.locator('.wizard-setup-notice strong')).to_have_text('已创建同步任务')
            expect(dialog.locator('.wizard-setup-notice b')).to_contain_text('合成扫码账户')
            expect(dialog.locator('.wizard-milestone-icon svg')).to_have_count(2)
            animate_task = ui == 'abyss' and motion == 'no-preference'
            expected_card = 'task-card-spring' if animate_task else 'none'
            assert dialog.locator('.wizard-milestone').evaluate("e => getComputedStyle(e).animationName") == expected_card
            expected_check = 'milestone-check' if motion == 'no-preference' else 'none'
            assert dialog.locator('.wizard-milestone-icon i path').evaluate("e => getComputedStyle(e).animationName") == expected_check
            frames = dialog.evaluate("""async () => {
              await new Promise(requestAnimationFrame);
              cancelAnimationFrame(window.reviewFrameId);
              return window.reviewFrames;
            }""")
            assert all(f['open'] and f['opacity'] == '1' and not f['reviewReset'] for f in frames), frames
            if ui == 'abyss':
                assert max(f['shift'] for f in frames) <= 1, frames
            replay = dialog.get_by_role('button', name='重播动效', exact=True)
            track = dialog.locator('.wizard-task-track')
            if animate_task:
                before = audit()
                check_task_motion(track)
                replay.click()
                # The button stays mounted and focused throughout replay.
                expect(replay).to_be_focused()
                assert track.evaluate("e => e.getAnimations({subtree:true}).some(a => a.playState === 'running')")
                check_task_motion(track)
                assert audit() == before
            else:
                expect(replay).to_be_hidden()
            expect(dialog.locator('.wizard-setup-notice')).to_contain_text('本次持仓已保存；当前计划：仅手动')
            assert audit()['commits'] == 1
            bounds(); page.screenshot(path=str(OUT / f'{ui}-{width}-created.png'))
            dialog.get_by_role('button', name='完成配置', exact=True).click()
            expect(page.get_by_test_id('completion')).to_contain_text('已完成配置：合成扫码账户')
            expect(page.get_by_test_id('completion')).to_contain_text('仅手动')
            page.get_by_label('下次保存后加载计划失败').check()
            page.get_by_role('button', name='再次同步', exact=True).click()
            dialog.get_by_role('button', name='查询并预览', exact=True).click()
            dialog.get_by_role('button', name='确认完整持仓并保存').click()
            expect(dialog.locator('.wizard-setup-notice')).to_contain_text('已更新同步任务')
            if animate_task:
                check_task_motion(track)
            expect(dialog.get_by_role('alert')).to_contain_text('持仓已保存')
            dialog.get_by_role('button', name='重新加载同步计划').click()
            expect(dialog.get_by_role('button', name='完成配置')).to_be_enabled()
            assert len(audit()['connections']) == 1 and audit()['commits'] == 2
            dialog.get_by_role('button', name='上一步', exact=True).click()
            dialog.get_by_role('button', name='管理已有同步计划').click()
            expect(dialog.locator('.wizard-milestone strong')).to_have_text('同步任务已就绪')
            expect(dialog.locator('.wizard-milestone.is-fresh')).to_have_count(0)
            if animate_task:
                assert not track.evaluate("e => e.getAnimations({subtree:true}).length")
                before = audit()
                replay.click()
                check_task_motion(track)
                assert audit() == before
            dialog.get_by_role('button', name='完成配置', exact=True).click()
            assert not errors, errors
            context.close()
            print(f'PASS {ui} {width}x{height}: capability, lifecycle, retry, completion, update, bounds', flush=True)
        # A method/scope change must update the explanation before any acquisition.
        context = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = context.new_page()
        page.route('**/synthetic-sync-catalog', lambda route: route.fulfill(json=catalog))
        page.goto('http://127.0.0.1:5187/tests/fixtures/syncExperience.html?ui=abyss')
        page.get_by_role('button', name='查看币安能力').click()
        page.get_by_label('账户名称（必填）').fill('合成币安账户')
        page.get_by_role('button', name='下一步', exact=True).click()
        milestone = page.locator('.wizard-milestone')
        assert milestone.evaluate('e => getComputedStyle(e).animationName') == 'none'
        check = milestone.locator('.wizard-milestone-icon i path')
        assert check.evaluate('e => getComputedStyle(e).animationName') == 'milestone-check'
        milestone.evaluate('async e => {await Promise.all(e.getAnimations({subtree:true}).map(a => a.finished.catch(()=>{})))}')
        marker = milestone.element_handle()
        summary = page.locator('dialog .sync-data-summary')
        expect(summary).to_contain_text('来源收益：不提供')
        for label in page.locator('dialog label.checkbox').all():
            label.locator('input').uncheck()
        page.locator('dialog label.checkbox').filter(has_text='真实美股').locator('input').check()
        expect(summary.locator('li')).to_have_count(1)
        expect(summary).to_contain_text('真实美股')
        expect(summary).not_to_contain_text('Simple Earn')
        assert marker.evaluate('e => e === document.querySelector(".wizard-milestone")')
        page.evaluate("document.documentElement.classList.add('motion-paused')")
        assert check.evaluate('e => getComputedStyle(e).animationName') == 'none'
        print('PASS Binance selection: ordinary API cost/returns unavailable, selected scope only', flush=True)
        print('PASS themed milestone: one-shot animation, stable through scope edits, motion-off honored', flush=True)
        old = json.loads(json.dumps(catalog))
        for adapter in old.values():
            for method in adapter['manifest']['methods'].values():method.pop('sync_data')
        context = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = context.new_page()
        page.route('**/synthetic-sync-catalog', lambda route: route.fulfill(json=old))
        page.goto('http://127.0.0.1:5187/tests/fixtures/syncExperience.html?ui=abyss')
        page.get_by_role('button', name='查看币安能力').click()
        page.get_by_label('账户名称（必填）').fill('旧后台测试')
        page.get_by_role('button', name='下一步', exact=True).click()
        expect(page.locator('.sync-data-refresh')).to_contain_text('后台尚未加载能力信息')
        expect(page.locator('dialog .sync-data-summary')).not_to_contain_text('未明确')
        print('PASS older running backend: restart guidance replaces misleading unknown statuses', flush=True)
        browser.close()


if __name__ == '__main__':run()
