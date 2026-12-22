"""Stage only explicit application resources and dependency license notices."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
import re
from pathlib import Path
import shutil
import subprocess
import sys


def retired_assets(names, current):
    """Constrain the installer cleanup list to exact, previously shipped asset names."""
    lines = []
    for name in names:
        if not re.fullmatch(r'[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8}\.(js|css|webp|svg)', name):
            raise ValueError('Invalid retired asset filename')
        if not (current / name).exists():
            lines.append(r'Type: files; Name: "{app}\_internal\frontend\dist\assets\%s"' % name)
    return '\n'.join(lines) + '\n'


def prepare(stage):
    root = Path(__file__).resolve().parents[1]
    from connector_release import license_files
    connector_notices = license_files(root)
    if stage.exists() and any(stage.iterdir()):
        raise RuntimeError('Use a new, empty staging directory.')
    stage.mkdir(parents=True, exist_ok=True)
    version = json.loads((root / 'frontend/package.json').read_text())['version']
    base, _, candidate = version.partition('-rc.')
    windows_version = base + '.' + (candidate or '0')
    names = subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode().split('\0')
    # The Microsoft setup screen serves this guide through the local API.
    sources = ['run.py', 'LICENSE', 'docs/outlook-setup.md', 'packaging/connector-release.json'] + [p for p in names if p.startswith(('backend/', 'market_extensions/')) and p.endswith('.py')]
    sources += [p for p in names if p.startswith(('backend/adapters/bundled/', 'market_extensions/providers/', 'market_extensions/reference/'))]
    def copy(source, relative):
        target = stage / relative
        assert target.resolve().is_relative_to(stage.resolve())
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    for name in sorted(set(sources)):
        assert not (root / name).is_symlink()
        copy(root / name, name)
    for name, content in connector_notices.items():
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    assets = root / 'frontend/dist'
    assert (assets / 'index.html').is_file(), 'Build the frontend first.'
    retired = (root / 'packaging/retired-assets.txt').read_text(encoding='ascii').splitlines()
    (stage / 'retired-assets.iss').write_text(retired_assets(retired, assets / 'assets'), encoding='ascii')
    for file in assets.rglob('*'):
        if file.is_file():
            assert file.suffix in {'.html', '.js', '.css', '.svg', '.webp', '.ttf', '.woff', '.woff2', '.ico'}
            copy(file, file.relative_to(root))
    copy(root / 'packaging/READ-ME.txt', 'READ-ME.txt')
    for name in ('THIRD_PARTY_NOTICES.md', 'frontend/src/assets/folio/OFL-BarlowCondensed.txt',
                 'frontend/src/assets/fonts/noto-sans-sc/OFL.txt',
                 'frontend/src/assets/icons/CC0-1.0.txt',
                 'frontend/src/assets/icons/stocks/NOTICE.md',
                 'frontend/src/assets/icons/stocks/manifest.json',
                 'frontend/src/assets/icons/stocks/universe.json',
                 'frontend/src/assets/icons/stocks/overrides.json',
                 'backend/adapters/official-src/THIRD_PARTY_LICENSES.txt'):
        copy(root / name, Path('licenses/project') / name)
    # Preserve full license files, not just SPDX labels or package authors.
    components = []
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata['Name'].lower()):
        name = dist.metadata['Name']
        if name.lower() == 'pip':
            continue
        count = 0
        for relative in dist.files or []:
            if any(token in relative.name.lower() for token in ('license', 'licence', 'copying', 'notice')):
                file = Path(dist.locate_file(relative))
                if file.is_file() and file.suffix not in {'.py', '.pyc', '.exe', '.dll'}:
                    copy(file, Path('licenses/python') / name / str(relative).replace('../', '__/'))
                    count += 1
        assert count, f'Missing license files: {name}'
        components.append({'name': name, 'version': dist.version, 'notice_files': count})
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    assert python_license.is_file()
    copy(python_license, 'licenses/Python-LICENSE.txt')
    tcl = Path(sys.base_prefix) / 'tcl'
    for file in tcl.rglob('*'):
        if file.is_file() and 'license' in file.name.lower():
            copy(file, Path('licenses/Tcl-Tk') / file.relative_to(tcl))
    lock = json.loads((root / 'frontend/package-lock.json').read_text())
    for relative, package in lock['packages'].items():
        if not relative:
            continue
        folder = root / 'frontend' / relative
        for file in folder.glob('*'):
            if file.is_file() and any(t in file.name.lower() for t in ('license', 'licence', 'copying', 'notice')):
                copy(file, Path('licenses/javascript') / relative / file.name)
    (stage / 'licenses/components.json').write_text(json.dumps({'python': sys.version.split()[0], 'packages': components,
        'javascript_lock': lock}, ensure_ascii=False, indent=2), encoding='utf-8')
    from PIL import Image, ImageDraw
    icon = Image.new('RGB', (256, 256), '#152b25')
    draw = ImageDraw.Draw(icon)
    draw.ellipse((40, 40, 216, 216), fill='#b8d5a5')
    draw.pieslice((40, 40, 216, 216), 270, 360, fill='#538c70')
    draw.ellipse((92, 92, 164, 164), fill='#152b25')
    icon.save(stage / 'folio.ico', sizes=[(16,16), (32,32), (48,48), (64,64), (256,256)])
    numbers = windows_version.replace('.', ',')
    info = f'''VSVersionInfo(ffi=FixedFileInfo(filevers=({numbers}), prodvers=({numbers}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0,0)), kids=[StringFileInfo([StringTable('040904b0', [StringStruct('CompanyName','Folio Contributors'), StringStruct('FileDescription','Folio local portfolio'), StringStruct('FileVersion','{windows_version}'), StringStruct('ProductName','Folio'), StringStruct('ProductVersion','{version}'), StringStruct('OriginalFilename','Folio.exe')])]), VarFileInfo([VarStruct('Translation',[1033,1200])])])'''
    (stage / 'version-info.txt').write_text(info, encoding='utf-8')
    inventory = {str(p.relative_to(stage)).replace('\\','/'): hashlib.sha256(p.read_bytes()).hexdigest() for p in stage.rglob('*') if p.is_file()}
    (stage.parent / 'staging-inventory.json').write_text(json.dumps(inventory,indent=2),encoding='utf-8')
    print(json.dumps({'version':version,'staged_files':len(inventory),'python':sys.version.split()[0]}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', type=Path, required=True)
    prepare(parser.parse_args().stage.resolve())
