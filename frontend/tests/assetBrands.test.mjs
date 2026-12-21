import {after, before, test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'vite';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';

let server, AssetTile, AssetIcon, assetIconKey, stockLogo;
before(async () => {
  server = await createServer({server: {middlewareMode: true, watch: null, hmr: false, ws: false}, optimizeDeps: {noDiscovery: true, entries: []}, appType: 'custom'});
  ({AssetTile} = await server.ssrLoadModule('/src/abyss/ui/AssetTile.tsx'));
  ({AssetIcon} = await server.ssrLoadModule('/src/AssetIcon.tsx'));
  ({assetIconKey, stockLogo} = await server.ssrLoadModule('/src/assetBrands.ts'));
});
after(async () => { await server?.close(); });
const stock = (symbol, icon = '') => ({symbol, icon, name: '测试股票', category: 'stock'});
const render = (Component, asset) => renderToStaticMarkup(createElement(Component, {asset}));

test('both interfaces render identical local marks for known stocks and coins', () => {
  for (const symbol of ['ORCL', 'AMZN', 'TSM', 'MSFT', 'AAPL', 'USDC', 'USD1', 'BRK.A', 'BRK-B']) {
    const asset = stock(symbol, 'stock');
    const modern = render(AssetTile, asset).match(/<img[^>]*>|<svg[\s\S]*?<\/svg>/)?.[0];
    const classic = render(AssetIcon, asset).match(/<img[^>]*>|<svg[\s\S]*?<\/svg>/)?.[0];
    assert.ok(modern, symbol);
    assert.equal(modern, classic, symbol);
    assert.doesNotMatch(modern, /https?:|<image|<script/);
  }
});

test('the stock cache never overrides a crypto token, cash or fund with the same ticker', () => {
  assert.ok(stockLogo(stock('A')));
  for (const category of ['crypto', 'stablecoin', 'cash', 'equity_fund', 'other']) {
    assert.equal(stockLogo({...stock('A'), category}), undefined);
  }
});

test('every catalog entry is local, unchanged and renderable from either interface', () => {
  const directory = new URL('../src/assets/icons/stocks/', import.meta.url);
  const manifest = JSON.parse(readFileSync(new URL('manifest.json', directory)));
  for (const [symbol, entry] of Object.entries(manifest.entries)) {
    assert.match(entry.file, /^[A-Z0-9.\-]+\.(svg|webp)$/);
    const data = readFileSync(new URL(entry.file, directory));
    assert.equal(createHash('sha256').update(data).digest('hex'), entry.sha256, symbol);
    assert.ok(stockLogo(stock(symbol)), symbol);
    assert.match(render(AssetTile, stock(symbol)), /<img[^>]*class="stock-logo"/);
    assert.match(render(AssetIcon, stock(symbol)), /<img[^>]*class="stock-logo"/);
    assert.notEqual(entry.fallback, 'tile', symbol);
    if (entry.file.endsWith('.svg')) assert.doesNotMatch(data.toString(), /<(?:script|image|foreignObject)|\son\w+=|<!ENTITY/i);
  }
  assert.ok(Object.keys(manifest.entries).length >= 500);
  const universe = JSON.parse(readFileSync(new URL('universe.json', directory)));
  for (const symbol of manifest.text_symbols) {
    assert.equal(stockLogo(stock(symbol)), undefined, symbol);
    for (const component of [AssetTile, AssetIcon]) {
      const html = render(component, stock(symbol));
      assert.ok(html.includes('>' + symbol + '</span>'), symbol);
      assert.doesNotMatch(html, /<img|<svg|https?:/);
    }
  }
  assert.deepEqual([...Object.keys(manifest.entries), ...manifest.text_symbols].sort(), Object.keys(universe.entries).sort());
  assert.deepEqual(manifest.missing, {});
});

test('preserve provider-specific prefixes and resolve ordinary share-class variants', () => {
  for (const symbol of ['BRK.B', 'BRK-B', 'BRK/B', ' brk.b ']) {
    const asset = stock(symbol, 'unknown');
    assert.equal(assetIconKey(asset), 'brk.b');
    assert.equal(asset.symbol, symbol);
  }
  assert.equal(assetIconKey(stock('EQ_ORCL')), 'eq_orcl');
  assert.equal(stockLogo(stock(' eq_brk.b ')), undefined);
  assert.equal(stockLogo(stock('BF-B')), stockLogo(stock('BF.B')));
  assert.equal(stockLogo(stock('PBR/A')), stockLogo(stock('PBR.A')));
  assert.equal(stockLogo(stock('GOLD')), undefined, 'reused legacy ticker must not identify Barrick');
  assert.equal(assetIconKey(stock('UNKNOWN', 'BTC')), 'btc');
});

test('unknown stocks keep a useful ticker and imported icon URLs never cause requests', () => {
  const html = render(AssetTile, stock('XYZQ', 'https://untrusted.invalid/logo.svg'));
  assert.match(html, />XYZQ<\/span>/);
  assert.doesNotMatch(html, /https?:|<img|<svg/);
  for (const hint of ['constructor', '__proto__', 'toString']) {
    assert.match(render(AssetTile, stock('XYZQ', hint)), />XYZQ<\/span>/);
  }
});
