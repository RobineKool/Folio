"""Wrap reviewed original screenshots with reproducible SVG annotations.

The original JPEG bytes are embedded unchanged. This authoring tool neither
captures a screen nor edits raster pixels, and is not bundled in the program.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = {
    'v0.5.4': ROOT / 'docs/screenshots/v0.5.4',
}
NS = 'http://www.w3.org/2000/svg'
ET.register_namespace('', NS)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def render(record, source_root=COLLECTIONS['v0.5.4']):
    name = record['source']
    assert Path(name).name == name and name.endswith('.jpg')
    source = source_root / name
    assert not source.is_symlink()
    original = source.read_bytes()
    assert sha(original) == record['source_sha256'], name
    with Image.open(source) as raster:
        width, height = raster.size
        assert raster.format == 'JPEG'
    assert [width, height] == record['dimensions']
    svg = ET.Element(f'{{{NS}}}svg', {'width': str(width), 'height': str(height),
        'viewBox': f'0 0 {width} {height}', 'role': 'img',
        'aria-labelledby': 'title description'})
    ET.SubElement(svg, f'{{{NS}}}title', {'id': 'title'}).text = record['title']
    ET.SubElement(svg, f'{{{NS}}}desc', {'id': 'description'}).text = (
        '合成演示原图，黄色框和编号为文档标注。' +
        '；'.join(f'{i}：{mark["label"]}' for i, mark in enumerate(record['marks'], 1)))
    ET.SubElement(svg, f'{{{NS}}}image', {'x': '0', 'y': '0', 'width': str(width),
        'height': str(height), 'preserveAspectRatio': 'xMinYMin meet',
        'href': 'data:image/jpeg;base64,' + base64.b64encode(original).decode('ascii')})
    radius = 10 if width < 500 else 14
    stroke = 2 if width < 500 else 3
    for number, mark in enumerate(record['marks'], 1):
        x, y, w, h = mark['rect']
        bx, by = mark['badge']
        assert min(x, y) >= 0 and w > 0 and h > 0
        assert x + w <= width and y + h <= height
        assert radius <= bx <= width - radius and radius <= by <= height - radius
        group = ET.SubElement(svg, f'{{{NS}}}g', {'aria-label': f'{number} {mark["label"]}'})
        ET.SubElement(group, f'{{{NS}}}rect', {'x': str(x), 'y': str(y),
            'width': str(w), 'height': str(h), 'rx': '4', 'fill': 'none',
            'stroke': '#ffdf4d', 'stroke-width': str(stroke)})
        ET.SubElement(group, f'{{{NS}}}circle', {'cx': str(bx), 'cy': str(by),
            'r': str(radius), 'fill': '#ffdf4d', 'stroke': '#12233f', 'stroke-width': '1.5'})
        ET.SubElement(group, f'{{{NS}}}text', {'x': str(bx), 'y': str(by),
            'text-anchor': 'middle', 'dominant-baseline': 'central',
            'font-family': 'Arial,sans-serif', 'font-size': str(radius + 4),
            'font-weight': '700', 'fill': '#12233f'}).text = str(number)
    data = ET.tostring(svg, encoding='utf-8', xml_declaration=True) + b'\n'
    parsed = ET.fromstring(data)
    images = parsed.findall(f'{{{NS}}}image')
    assert len(images) == 1
    assert base64.b64decode(images[0].attrib['href'].split(',', 1)[1], validate=True) == original
    assert not any(element.tag.split('}')[-1] in {'script', 'foreignObject', 'animate', 'set'}
                   for element in parsed.iter())
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--collection', choices=tuple(COLLECTIONS), default='v0.5.4')
    parser.add_argument('--check', action='store_true', help='Read-only byte comparison, no writes')
    args = parser.parse_args()
    source_root = COLLECTIONS[args.collection]
    config_path = source_root / 'annotations.json'
    target = args.output.resolve()
    assert target.is_relative_to(ROOT) and target != source_root
    config = json.loads(config_path.read_text(encoding='utf-8'))
    stems = [Path(record['source']).stem for record in config['images']]
    assert len(stems) == len(set(stems)) and len(stems) > 0
    if not args.check:
        if target.exists():
            raise ValueError('Use a new annotation directory; existing output is never overwritten.')
        target.mkdir(parents=True)
    else:
        assert target.is_dir()
    inventory = {}
    for record in config['images']:
        name = Path(record['source']).stem + '.svg'
        data = render(record, source_root)
        if args.check:
            assert (target / name).read_bytes() == data, name
        else:
            (target / name).write_bytes(data)
        inventory[name] = {'sha256': sha(data), 'bytes': len(data),
            'source_sha256': record['source_sha256'], 'marks': len(record['marks'])}
    expected = {'schema': 1, 'annotation': 'SVG overlay; original JPEG bytes unchanged',
                'config_sha256': sha(config_path.read_bytes()), 'files': inventory}
    path = target / 'ANNOTATIONS.json'
    if args.check:
        assert json.loads(path.read_text(encoding='utf-8')) == expected
        assert {p.name for p in target.iterdir()} == {*inventory, 'ANNOTATIONS.json'}
    else:
        path.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + '\n',
                        encoding='utf-8', newline='\n')
    print(json.dumps({'images': len(inventory), 'marks': sum(v['marks'] for v in inventory.values()),
                      'original_jpeg_bytes_unchanged': True, 'check_only': args.check}))


if __name__ == '__main__':
    main()
