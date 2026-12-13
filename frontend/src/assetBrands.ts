import bitcoin from './assets/icons/bitcoin.svg?raw';
import ethereum from './assets/icons/ethereum.svg?raw';
import binance from './assets/icons/binance.svg?raw';
import tether from './assets/icons/tether.svg?raw';
import tesla from './assets/icons/tesla.svg?raw';
import nvidia from './assets/icons/nvidia.svg?raw';
import netflix from './assets/icons/netflix.svg?raw';
import meta from './assets/icons/meta.svg?raw';
import google from './assets/icons/google.svg?raw';
import broadcom from './assets/icons/broadcom.svg?raw';
import mcdonalds from './assets/icons/mcdonalds.svg?raw';
import apple from './assets/icons/apple.svg?raw';
import {stockLogos, stockLogoBackgrounds} from './stockLogos';


export const brands:Record<string,[string,string]>={btc:[bitcoin,'#eaa331'],eth:[ethereum,'#6577b2'],bnb:[binance,'#d6a217'],usdt:[tether,'#26997b'],tsla:[tesla,'#d94b53'],nvda:[nvidia,'#71a534'],nflx:[netflix,'#dd3e43'],meta:[meta,'#3185cf'],googl:[google,'#4e83d5'],goog:[google,'#4e83d5'],avgo:[broadcom,'#c63b52'],mcd:[mcdonalds,'#d9a022'],aapl:[apple,'#48524b']};

// Reviewed local artwork shared by both interfaces. Never use imported URLs as artwork.
export const brandPaths = Object.fromEntries(Object.entries(brands).map(([key, [svg]]) =>
  [key, Array.from(svg.matchAll(/<path\s[^>]*?d="([^"]+)"/g), match => match[1])]));

export type IconAsset = {icon?: string; symbol: string; name: string; issuer?: string; category: string};
const localMarks = new Set(['msft', 'orcl', 'amzn', 'usdc', 'usd1', 'tsm', 'brk.a', 'brk.b']);
const aliases: Record<string, string> = {'brk-a': 'brk.a', 'brk/a': 'brk.a', 'brk-b': 'brk.b', 'brk/b': 'brk.b', 'bf-b': 'bf.b', 'bf/b': 'bf.b', 'pbr-a': 'pbr.a', 'pbr/a': 'pbr.a', tsmc: 'tsm'};
const normalize = (value: string) => {
  const key = value.trim().replace(/^EQ_/i, '').toLowerCase();
  return Object.hasOwn(aliases, key) ? aliases[key] : key;
};
export function assetIconKey(asset: Pick<IconAsset, 'icon' | 'symbol'> & {category?: string}) {
  const icon = normalize(asset.icon || ''), symbol = normalize(asset.symbol);
  const known = (key: string) => Object.hasOwn(brands, key) || localMarks.has(key)
    || (asset.category === 'stock' && Object.hasOwn(stockLogos, key));
  // A generic or unrecognized backend icon hint must not hide a known ticker.
  if (known(icon)) return icon;
  if (known(symbol)) return symbol;
  return icon || symbol;
}
export function stockLogo(asset: IconAsset) {
  const key = assetIconKey(asset);
  return asset.category === 'stock' && Object.hasOwn(stockLogos, key) ? stockLogos[key] : undefined;
}
export function stockLogoBackground(asset: IconAsset) {
  const key = assetIconKey(asset);
  return Object.hasOwn(stockLogoBackgrounds, key) ? stockLogoBackgrounds[key] : undefined;
}
export function assetInitials(asset: IconAsset) {
  if (asset.category === 'stock') return asset.symbol.trim().replace(/^EQ_/i, '').toUpperCase().slice(0, 5) || '?';
  const issuer = asset.issuer?.trim();
  if (issuer) return [...issuer].slice(0, 1).join('');
  const han = [...asset.name].find(ch => /\p{Script=Han}/u.test(ch));
  return han || asset.symbol.trim().slice(0, 3).toUpperCase() || '?';
}
