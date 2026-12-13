"""Split Noto Sans SC into unicode-range slices for the new interface.

The whole font ships with the app, but a page only downloads the slices whose characters it shows.
Slices follow character frequency so ordinary text touches few files:
  1. characters used by the frontend and backend messages (plus Latin and punctuation),
  2. the rest of GB2312 level 1 (the 3,755 most common characters),
  3. GB2312 level 2,
  4. everything else in the font, in code point order.

Usage (needs fontTools: pip install fonttools):
  python frontend/scripts/build_cjk_font.py path/to/NotoSansSC-VF.ttf

Source font: Noto Sans SC variable font 2.004 (Google Fonts), SIL Open Font License 1.1.
Writes frontend/src/assets/fonts/noto-sans-sc/*.woff and frontend/src/abyss/styles/fonts.css.
"""
from __future__ import annotations

import argparse
import io
import re
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

FRONTEND = Path(__file__).resolve().parents[1]
ROOT = FRONTEND.parent
OUT = FRONTEND / 'src/assets/fonts/noto-sans-sc'
CSS = FRONTEND / 'src/abyss/styles/fonts.css'
FAMILY = 'Folio Sans SC'
CHUNKS = {'common': 760, 'rest': 1100}
# Latin, punctuation and symbols that UI text mixes with Chinese.
BASE_RANGES = [(0x20, 0x7E), (0xA0, 0xFF), (0x2000, 0x206F), (0x2190, 0x21FF), (0x2200, 0x22FF),
               (0x2460, 0x24FF), (0x25A0, 0x25FF), (0x3000, 0x303F), (0xFF00, 0xFFEF)]


def is_han(code: int) -> bool:
    return 0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF


def source_characters() -> set[int]:
    """Characters in UI copy and backend messages, which every page is likely to show."""
    found: set[int] = set()
    roots = [(FRONTEND / 'src', {'.ts', '.tsx', '.css'}), (ROOT / 'backend', {'.py'})]
    for folder, suffixes in roots:
        for path in folder.rglob('*'):
            if path.suffix in suffixes and 'node_modules' not in path.parts:
                found.update(ord(ch) for ch in path.read_text(encoding='utf-8', errors='ignore') if ord(ch) > 0x7F)
    return found


def gb2312(level: int) -> list[int]:
    rows = range(16, 56) if level == 1 else range(56, 88)
    chars = []
    for row in rows:
        for col in range(1, 95):
            try:
                chars.append(ord(bytes([0xA0 + row, 0xA0 + col]).decode('gb2312')))
            except UnicodeDecodeError:
                pass
    return chars


def chunk(codes: list[int], size: int) -> list[list[int]]:
    if not codes:
        return []
    parts = max(1, round(len(codes) / size))
    step = -(-len(codes) // parts)
    return [codes[i:i + step] for i in range(0, len(codes), step)]


def plan(cmap: set[int]) -> list[list[int]]:
    used: set[int] = set()

    def take(codes) -> list[int]:
        picked = [c for c in dict.fromkeys(codes) if c in cmap and c not in used]
        used.update(picked)
        return picked

    base = [c for lo, hi in BASE_RANGES for c in range(lo, hi + 1)]
    slices = [sorted(take(base + sorted(source_characters())))]
    slices += [sorted(part) for part in chunk(take(gb2312(1)), CHUNKS['common'])]
    slices += [sorted(part) for part in chunk(take(gb2312(2)), CHUNKS['common'])]
    slices += chunk(take(sorted(c for c in cmap if is_han(c))), CHUNKS['rest'])
    slices += chunk(take(sorted(cmap)), CHUNKS['rest'])
    return [s for s in slices if s]


def ranges(codes: list[int]) -> str:
    out, start, prev = [], None, None
    for code in sorted(codes) + [None]:
        if start is not None and (code is None or code != prev + 1):
            out.append(f'U+{start:X}' if start == prev else f'U+{start:X}-{prev:X}')
            start = None
        if code is not None and start is None:
            start = code
        prev = code
    return ','.join(out)


def build(source: Path) -> None:
    data = source.read_bytes()
    font = TTFont(io.BytesIO(data), lazy=True)
    version = font['name'].getDebugName(5) or ''
    cmap = set(font.getBestCmap())
    font.close()
    slices = plan(cmap)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob('*.woff'):
        old.unlink()
    rules = []
    for index, codes in enumerate(slices):
        options = subset.Options()
        options.layout_features = ['*']
        options.name_IDs = ['*']
        options.name_languages = ['*']
        options.notdef_outline = True
        options.flavor = 'woff'
        part = TTFont(io.BytesIO(data))
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=codes)
        subsetter.subset(part)
        name = f'noto-sans-sc-{index:02d}.woff'
        part.flavor = 'woff'
        part.save(OUT / name)
        part.close()
        # The first slice holds the interface's own text: hide it briefly rather than flash a fallback.
        display = 'block' if index == 0 else 'swap'
        rules.append(f"@font-face{{font-family:'{FAMILY}';font-style:normal;font-weight:100 900;font-display:{display};"
                     f"src:url('../../assets/fonts/noto-sans-sc/{name}') format('woff');unicode-range:{ranges(codes)}}}")
        print(f'{name}: {len(codes)} characters, {(OUT / name).stat().st_size // 1024} KB')
    match = re.search(r'Version ([\d.]+)', version)
    header = (f"/* Generated by frontend/scripts/build_cjk_font.py from Noto Sans SC {match.group(1) if match else ''}"
              " (SIL OFL 1.1, see assets/fonts/noto-sans-sc/OFL.txt). Do not edit by hand. */")
    CSS.parent.mkdir(parents=True, exist_ok=True)
    CSS.write_text(header + '\n' + '\n'.join(rules) + '\n', encoding='utf-8')
    total = sum(p.stat().st_size for p in OUT.glob('*.woff'))
    print(f'{len(slices)} slices, {total // 1024} KB in total; {CSS.stat().st_size // 1024} KB of CSS')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('source', type=Path, help='NotoSansSC-VF.ttf')
    build(parser.parse_args().source)
