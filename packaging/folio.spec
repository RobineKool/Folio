# Run against the sanitized staging tree created by prepare.py, not a live vault.
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

root = Path(os.environ['FOLIO_BUILD_STAGE']).resolve()
datas = [(str(root / name), name) for name in ('frontend/dist', 'backend/adapters/bundled', 'market_extensions/providers', 'market_extensions/reference', 'docs', 'licenses')]
datas.append((str(root / 'packaging/connector-release.json'), 'packaging'))
binaries, hidden = [], ['pystray._win32', 'backend.desktop_feedback', 'backend.installation_check']
for package in ('wasmtime', 'uiautomation'):
    d, b, h = collect_all(package)
    datas += d; binaries += b; hidden += h
hidden += collect_submodules('uvicorn')
for package in ('fastapi', 'uvicorn', 'anyio', 'pydantic', 'starlette'):
    datas += copy_metadata(package)
datas += [(str(root / name), '.') for name in ('LICENSE', 'READ-ME.txt')]
a = Analysis([str(root / 'run.py')], pathex=[str(root)], binaries=binaries, datas=datas,
             hiddenimports=hidden, excludes=['pytest', '_pytest', 'pip', 'setuptools', 'IPython'],
             noarchive=False, optimize=0)
pyz = PYZ(a.pure)
options = dict(exclude_binaries=True, debug=False, strip=False, upx=False,
               icon=str(root / 'folio.ico'), version=str(root / 'version-info.txt'))
exe = EXE(pyz, a.scripts, [], name='Folio', console=False, **options)
worker = EXE(pyz, a.scripts, [], name='Folio-worker', console=True, **options)
COLLECT(exe, worker, a.binaries, a.datas, strip=False, upx=False, name='Folio')
