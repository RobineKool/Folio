"""Production-build stock logo and bookmark checks against the synthetic preview only."""
import json
import re
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
URL = 'http://127.0.0.1:8799'
OUT = ROOT / 'tmp/stock-icons/browser'


def run():
    with urlopen(URL + '/api/bootstrap') as response:
        assert json.load(response)['instance_label'] == '新界面预览 · 合成数据'
    universe = json.loads((ROOT / 'frontend/src/assets/icons/stocks/universe.json').read_text(encoding='utf-8'))
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
        context.add_init_script(f"if (location.origin === '{URL}') localStorage.setItem('folio-ui-welcome', 'seen')")
        external, errors = [], []
        def local_only(route):
            if not route.request.url.startswith(URL + '/'):
                external.append(route.request.url)
                route.abort()
            else:
                route.continue_()
        context.route('**/*', local_only)
        page = context.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        # Management buttons have a larger click area; holding rows use a compact tag.
        measurements = []
        for width in [1440, 1024, 390, 320]:
            page.set_viewport_size({'width': width, 'height': 1000})
            page.goto('about:blank')
            page.goto(URL + '/?ui=new#collection')
            bookmark = page.locator('.gp-tag .bm').first
            expect(bookmark).to_be_visible(timeout=15000)
            page.evaluate('document.fonts.ready')
            label = bookmark.inner_text().splitlines()[-1]
            dims = bookmark.evaluate('e => [parseFloat(getComputedStyle(e).width), parseFloat(getComputedStyle(e).height)]')
            bookmark.click()
            holding = page.locator('#holdings .bm').filter(has_text=label).first
            expect(holding).to_be_visible()
            other = holding.evaluate('e => [parseFloat(getComputedStyle(e).width), parseFloat(getComputedStyle(e).height)]')
            assert dims[1] >= 44 and abs(other[1] - 20) <= 1, (width, dims, other)
            assert 0 < dims[0] <= 180 and 0 < other[0] <= 180, (width, dims, other)
            measurements.append({'viewport': width, 'management': dims, 'holding': other})
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.goto('about:blank')
        page.goto(URL + '/?ui=new#collection')
        expect(page.locator('.grp-pane')).to_be_visible()
        page.locator('.grp-pane').screenshot(path=str(OUT / 'collection.png'))

        def stocks(route):
            response = route.fetch()
            data = response.json()
            seed = next(h for h in data['holdings'] if h['category'] == 'stock')
            data['holdings'] = [{**seed, 'id': 'logo-test-' + symbol, 'instrument_id': 'us:' + symbol,
                'symbol': symbol, 'icon': 'stock', 'name': e['name'], 'custom_tags': [],
                'excluded': False, 'hidden_by_default': False} for symbol, e in universe['entries'].items()]
            route.fulfill(response=response, json=data)
        page.route('**/api/dashboard*', stocks)
        page.goto('about:blank')
        page.goto(URL + '/?ui=new')
        icons = page.locator('#holdings .row .asset-tile .stock-logo')
        manifest = json.loads((ROOT / 'frontend/src/assets/icons/stocks/manifest.json').read_text(encoding='utf-8'))
        expect(icons).to_have_count(len(manifest['entries']), timeout=30000)
        for symbol in manifest['text_symbols']:
            row = page.locator('#holdings .row').filter(has=page.locator('.nm small', has_text=re.compile('^' + re.escape(symbol) + r' ·')))
            expect(row.locator('.asset-tile.ticker')).to_have_text(symbol)
        assert page.evaluate("async () => {const images=Array.from(document.querySelectorAll('#holdings .row .asset-tile .stock-logo')); await Promise.all(images.map(i=>i.decode())); return images.every(i=>i.naturalWidth>0)}")
        images = icons.evaluate_all('es => es.map(e => ({src:e.src, background:getComputedStyle(e).backgroundColor, symbol:e.closest(".row").querySelector(".nm small").textContent.split(" · ")[0]}))')
        assert all(i['src'].startswith(URL + '/assets/') for i in images)
        # Browser-rendered contact sheets exercise the actual built URLs, never source paths.
        gallery = context.new_page()
        gallery.route(URL + '/__logo-review', lambda route: route.fulfill(content_type='text/html', body='<html><body></body></html>'))
        gallery.goto(URL + '/__logo-review')
        batches = [images[start:start+100] for start in range(0, len(images), 100)]
        batches.append([i for i in images if i['symbol'] in {'SHEL', 'AZN', 'RHHBY', 'RELX', 'ITUB', 'HMC', 'SCCO', 'APTV', 'VYLR', 'NTES', 'BRK.A', 'TSM', 'ORCL', 'AMZN'}])
        for number, batch in enumerate(batches, 1):
            gallery.set_content('<style>body{display:grid;grid-template-columns:repeat(10,1fr);gap:4px;background:#eaf0fc;font:12px Arial}div{height:86px;background:white;display:grid;place-items:center}img{width:64px;height:52px;object-fit:contain}</style>')
            gallery.evaluate('items => items.forEach(x => {const d=document.createElement("div"),i=new Image();i.src=x.src;i.style.background=x.background;d.append(i,document.createTextNode(x.symbol));document.body.append(d)})', batch)
            failed = gallery.evaluate('async () => (await Promise.all(Array.from(document.images).map(async i=>{try{await i.decode();return null}catch{return i.src}}))).filter(Boolean)')
            assert not failed, failed
            gallery.screenshot(path=str(OUT / f'logos-{number}.png'), full_page=True)
        # Corrupt/unavailable local images must degrade to a visible ticker, not a broken-image box.
        bad = images[0]['src']
        page.route(bad, lambda route: route.abort())
        page.reload()
        expect(page.locator('#holdings .row .asset-tile .stock-logo-fallback')).to_have_count(1, timeout=30000)
        assert page.locator('#holdings .row .asset-tile .stock-logo-fallback').inner_text().strip()
        assert not external, external
        assert not errors, errors
        (OUT / 'results.json').write_text(json.dumps({'logos': len(images), 'bookmark_sizes': measurements,
            'external_requests': external, 'page_errors': errors, 'broken_image_fallback': 'passed'}, indent=2), encoding='utf-8')
        browser.close()
    print('PASS: bookmark sizes at 4 widths, local logos, ticker labels and broken-image fallback.')


if __name__ == '__main__':
    run()
