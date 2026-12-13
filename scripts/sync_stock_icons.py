"""Maintain Folio's finite, offline stock-logo cache (never called by the app).

Requires Pillow from the development environment. Run with --refresh-universe to
snapshot index membership, then normally to resume/download missing artwork.
--proxy accepts a local HTTP proxy; no machine-specific proxy is stored in the repo.
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import hashlib
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / 'frontend/src/assets/icons/stocks'
CACHE = ROOT / 'tmp/stock-icons/downloads'
UNIVERSE = DEST / 'universe.json'
MANIFEST = DEST / 'manifest.json'
SOURCES = {
    'sp500': 'https://en.wikipedia.org/wiki/List_of_S%26P_500_companies',
    'nasdaq100': 'https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies',
}
# Common US-listed ADRs, large financials and growth stocks beyond the two indices.
# Membership is deduplicated against the index snapshots; this is not a market-cap ranking.
EXTRA = '''TSM BRK.A BABA NVO SAP HSBC TM SONY TTE BP RIO BHP VALE PBR PBR.A
BUD UL DEO BTI NVS SNY GSK HDB IBN MUFG SMFG MFG UBS SAN BBVA ING DB BCS TD RY
BMO BNS CM ENB CNQ SU EQNR E TRP NTR CP CNI TCOM NTES PDD BIDU JD LI XPEV NIO
SE GRAB NU MELI SHOP SPOT RBLX HOOD COIN SNOW NET CRWV ARM RDDT FIG FERG CRH
SLF MFC WPM B AEM FNV BAM BN GFL KKR APO BX DELL VRT PLTR TCEHY NSRGY LVMUY
RACE STLA STM NOK ERIC ZTO BEKE UMC ASX GDS FUTU TIGR SOFI RKLB ASTS IREN NBIS
SHEL AZN RHHBY RELX ITUB HMC SCCO'''.split()


class Constituents(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.rows, self.row, self.cell = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == 'table' and dict(attrs).get('id') == 'constituents':
            self.active = True
        if self.active and tag == 'tr':
            self.row = []
        if self.active and tag in ('td', 'th'):
            self.cell = ''

    def handle_data(self, value):
        if self.cell is not None:
            self.cell += value

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(self.cell.split()))
            self.cell = None
        if tag == 'tr' and self.active:
            self.rows.append(self.row)
        if tag == 'table':
            self.active = False


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fetch(url, proxy):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({'https': proxy} if proxy else None))
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={'User-Agent': 'Folio-asset-maintenance/1.0'})
            with opener.open(request, timeout=30) as response:
                data = response.read(3_000_001)
                if len(data) > 3_000_000:
                    raise ValueError('asset exceeds 3 MB')
                return data, dict(response.headers)
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise
        time.sleep(1 + attempt)


def refresh_universe(proxy, date):
    entries, sources = {}, {}
    for index, url in SOURCES.items():
        raw, _ = fetch(url, proxy)
        html = raw.decode('utf-8')
        parser = Constituents()
        parser.feed(html)
        rows = parser.rows[1:]
        low, high = (490, 510) if index == 'sp500' else (95, 110)
        if not low <= len(rows) <= high:
            raise ValueError(f'Unexpected {index} constituent count: {len(rows)}')
        revision = re.search(r'"wgRevisionId"\s*:\s*(\d+)', html)
        sources[index] = {'url': url, 'retrieved': date, 'revision': revision[1] if revision else None,
                          'sha256': digest(raw), 'count': len(rows)}
        for row in rows:
            symbol, name = row[:2]
            if not re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,9}', symbol):
                raise ValueError(f'Invalid ticker {symbol!r}')
            entry = entries.setdefault(symbol, {'name': name, 'groups': []})
            entry['groups'].append(index)
    for symbol in EXTRA:
        if symbol not in entries:
            entries[symbol] = {'name': symbol, 'groups': ['additional']}
    universe = {'date': date, 'sources': sources, 'entries': dict(sorted(entries.items()))}
    return universe


def validate_svg(data):
    # Preserve original geometry/colors. Images are rendered as <img>, never inline HTML.
    # Refuse active content, external references and XML entities before bundling.
    text = data.decode('utf-8-sig')
    if '<!ENTITY' in text.upper():
        raise ValueError('SVG contains entities')
    text = re.sub(r'<!DOCTYPE[^>]*>', '', text, flags=re.I)
    root = ET.fromstring(text)
    if root.tag.split('}')[-1] != 'svg':
        raise ValueError('not an SVG')
    if root.find('.//{*}text') is not None:
        raise ValueError('text-based SVG needs manual review (possible placeholder/font dependency)')
    for element in root.iter():
        tag = element.tag.split('}')[-1]
        if tag.lower() in {'script', 'foreignobject', 'iframe', 'object', 'embed', 'image', 'animate', 'animatetransform', 'animatemotion', 'set', 'discard'}:
            raise ValueError(f'disallowed SVG element: {tag}')
        for attr, value in element.attrib.items():
            key = attr.split('}')[-1].lower()
            if key.startswith('on') or (key == 'href' and not value.startswith('#')):
                raise ValueError(f'external/active SVG attribute: {key}')
        css = ' '.join(element.attrib.values()) + ' ' + (element.text or '')
        if re.search(r'@import|@font-face|expression\s*\(|javascript:', css, re.I):
            raise ValueError('active SVG CSS')
        for reference in re.findall(r'url\((.*?)\)', css, re.I):
            if not reference.strip(' \"\'').startswith('#'):
                raise ValueError('external SVG reference')
    if not any(e.tag.split('}')[-1] in {'path', 'rect', 'circle', 'polygon', 'ellipse', 'use'} for e in root.iter()):
        raise ValueError('SVG contains no visible geometry')
    # XML serialization drops comments/processing instructions, including remote stylesheets.
    ET.register_namespace('', 'http://www.w3.org/2000/svg')
    return '\n'.join(line.rstrip() for line in ET.tostring(root, encoding='unicode').splitlines()).encode('utf-8')


def source_asset(symbol, proxy, date, favicon=False, override=None, refresh=False):
    url = override['source'] if override else 'https://logoapi.sh/ticker/' + urllib.parse.quote(symbol) + ('' if favicon else '.svg')
    cache_name = symbol + ('-override-' + digest(url.encode())[:10] if override else '-favicon' if favicon else '')
    cache_meta = CACHE / (cache_name + '.json')
    if cache_meta.exists() and not refresh:
        meta = json.loads(cache_meta.read_text(encoding='utf-8'))
        raw = (CACHE / (cache_name + '.bin')).read_bytes()
        if digest(raw) != meta['source_sha256']:
            raise ValueError('download cache hash mismatch')
    else:
        raw, headers = fetch(url, proxy)
        headers = {key.lower(): value for key, value in headers.items()}
        meta = {'source': url, 'retrieved': date, 'source_sha256': digest(raw),
                'fallback': headers.get('x-logo-fallback'), 'content_type': headers.get('content-type')}
        (CACHE / (cache_name + '.bin')).write_bytes(raw)
        cache_meta.write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
    return raw, {**meta, **({k: v for k, v in override.items() if k != 'source'} if override else {})}


def download(symbol, proxy, date, override=None, refresh=False):
    raw, meta = source_asset(symbol, proxy, date, override=override, refresh=refresh)
    if meta['fallback'] == 'tile':
        if override:
            raise ValueError('override returned a text placeholder')
        raw, meta = source_asset(symbol, proxy, date, favicon=True, refresh=refresh)
    fallback = meta['fallback']
    if fallback and fallback not in ('wordmark', 'favicon'):
        raise ValueError(f'not a company logo: {fallback}')
    embedded = False
    if 'svg' in (meta['content_type'] or '') and b'<image ' in raw:
        root = ET.fromstring(raw)
        images = list(root.iter('{http://www.w3.org/2000/svg}image'))
        allowed = {'svg', 'image', 'style', 'title', 'desc', 'defs', 'use'}
        if len(images) != 1 or any(e.tag.split('}')[-1] not in allowed for e in root.iter()):
            raise ValueError('complex SVG with embedded image needs review')
        uri = images[0].get('href') or images[0].get('{http://www.w3.org/1999/xlink}href', '')
        if not re.match(r'^data:image/(png|jpeg|webp);(?:charset=utf-8;)?base64,', uri):
            raise ValueError('SVG image is not an embedded raster')
        raw = base64.b64decode(uri.split(',', 1)[1], validate=True)
        embedded = True
    if 'svg' in (meta['content_type'] or '') and not embedded:
        data, ext = validate_svg(raw), 'svg'
        kind = 'wordmark' if fallback == 'wordmark' else 'vector'
        dimensions = None
    else:
        with Image.open(BytesIO(raw)) as image:
            image.load()
            if image.width > 4096 or image.height > 4096:
                raise ValueError('oversized image')
            image = image.convert('RGBA')
            if meta.get('crop'):
                # Reviewed issuer sprite coordinates, recorded in overrides/manifest.
                left, top, right, bottom = meta['crop']
                if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
                    raise ValueError('crop outside source image')
                image = image.crop((left, top, right, bottom))
            if not image.getbbox() or min(image.size) < 8 or len(image.getcolors(4096) or [0, 1]) < 2:
                raise ValueError('empty, uniform or tracking-pixel image')
            dimensions = [image.width, image.height]
            image.thumbnail((128, 128), Image.Resampling.LANCZOS)
            buf = BytesIO()
            image.save(buf, format='WEBP', lossless=True)
            data, ext = buf.getvalue(), 'webp'
            kind = 'favicon' if fallback == 'favicon' else 'raster'
    file = symbol + '.' + ext
    return {**meta, 'file': file, 'kind': kind, 'original_dimensions': dimensions,
            'sha256': digest(data), 'bytes': len(data)}, data


def write_catalog(universe, records, missing, text_symbols):
    manifest = {'date': universe['date'], 'provider': 'https://logoapi.sh',
                'terms': 'https://logoapi.sh/terms', 'entries': dict(sorted(records.items())),
                'missing': dict(sorted(missing.items())), 'text_symbols': sorted(text_symbols)}
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = ['// Generated by scripts/sync_stock_icons.py; only local, validated files.']
    keys = sorted(records)
    for i, key in enumerate(keys):
        lines.append(f"import logo{i} from './assets/icons/stocks/{records[key]['file']}?no-inline';")
    lines.append('export const stockLogos: Readonly<Record<string, string>> = {')
    lines += [f'  {json.dumps(key.lower())}: logo{i},' for i, key in enumerate(keys)]
    lines += ['};', '']
    lines.append('export const stockLogoBackgrounds: Readonly<Record<string, string>> = {')
    lines += [f'  {json.dumps(key.lower())}: {json.dumps(records[key]["background"])},' for key in keys if records[key].get('background')]
    lines += ['};', '']
    lines.append('export const stockTextSymbols: ReadonlySet<string> = new Set('
                 + json.dumps(sorted(s.lower() for s in text_symbols)) + ');')
    (ROOT / 'frontend/src/stockLogos.ts').write_text('\n'.join(lines), encoding='utf-8')
    for group in ['sp500', 'nasdaq100', 'additional']:
        symbols = [s for s, e in universe['entries'].items() if group in e['groups']]
        print(group, sum(s in records for s in symbols), '/', len(symbols), flush=True)
    print('Missing:', json.dumps(missing, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--proxy')
    parser.add_argument('--refresh-universe', action='store_true')
    parser.add_argument('--refresh-artwork', action='store_true', help='Re-fetch artwork instead of using the maintenance download cache.')
    parser.add_argument('--check', action='store_true', help='Offline coverage, file-integrity and SVG safety audit; no downloads.')
    args = parser.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    date = datetime.now(ZoneInfo('Asia/Hong_Kong')).date().isoformat()
    if args.check:
        universe = json.loads(UNIVERSE.read_text(encoding='utf-8'))
        manifest = json.loads(MANIFEST.read_text(encoding='utf-8'))
        assert not manifest['missing'], manifest['missing']
        entries = set(manifest['entries'])
        text_symbols = set(manifest['text_symbols'])
        overrides = json.loads((DEST / 'overrides.json').read_text(encoding='utf-8'))
        assert text_symbols == {s for s, row in overrides.items() if row.get('text_only')} & set(universe['entries'])
        assert not entries & text_symbols and entries | text_symbols == set(universe['entries']), 'coverage differs from universe'
        assert {p.name for p in DEST.iterdir() if p.suffix in {'.svg', '.webp'}} == {e['file'] for e in manifest['entries'].values()}
        for symbol, entry in manifest['entries'].items():
            assert re.fullmatch(r'[A-Z0-9.\-]+\.(svg|webp)', entry['file'])
            data = (DEST / entry['file']).read_bytes()
            assert digest(data) == entry['sha256'], symbol
            assert len(data) == entry['bytes'], symbol
            assert entry['fallback'] != 'tile', symbol
            if entry['file'].endswith('.svg'):
                validate_svg(data)
            else:
                with Image.open(BytesIO(data)) as image:
                    image.load()
                    assert image.getbbox() and max(image.size) <= 128, symbol
        print(f"PASS: {len(entries)} local logos, {len(text_symbols)} ticker labels; complete snapshot and valid hashes.")
        return
    universe = refresh_universe(args.proxy, date) if args.refresh_universe else json.loads(UNIVERSE.read_text(encoding='utf-8'))
    overrides = json.loads((DEST / 'overrides.json').read_text(encoding='utf-8')) if (DEST / 'overrides.json').exists() else {}
    text_symbols = {s for s in universe['entries'] if overrides.get(s, {}).get('text_only')}
    records, artwork, missing = {}, {}, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(download, s, args.proxy, date, overrides.get(s), args.refresh_artwork): s
                   for s in universe['entries'] if s not in text_symbols}
        for i, future in enumerate(as_completed(futures), 1):
            symbol = futures[future]
            try:
                records[symbol], artwork[symbol] = future.result()
            except Exception as error:
                missing[symbol] = str(error)
            if i % 50 == 0:
                print(f'{i}/{len(futures)} checked; {len(missing)} unresolved', flush=True)
    if missing:
        raise SystemExit('Catalog unchanged: unresolved logos: ' + json.dumps(missing, ensure_ascii=False))
    for symbol, data in artwork.items():
        (DEST / records[symbol]['file']).write_bytes(data)
    UNIVERSE.write_text(json.dumps(universe, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    write_catalog(universe, records, missing, text_symbols)
    # Remove only obsolete artwork in this dedicated generated directory, never notices.
    keep = {entry['file'] for entry in records.values()}
    for file in DEST.iterdir():
        if file.suffix in {'.svg', '.webp'} and file.name not in keep:
            assert file.resolve().parent == DEST.resolve()
            file.unlink()


if __name__ == '__main__':
    main()
