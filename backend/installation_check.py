"""Offline installation check: temporary synthetic data, never the user's vault."""
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile


def require(value, message):
    if not value:
        raise RuntimeError('Installation check failed: ' + message)


def main():
    import playwright as playwright_package
    from cryptography.hazmat.backends.openssl import backend
    from .installation import frozen
    from fastapi.testclient import TestClient
    from .app import create_app
    from .vault import Vault
    from .connector_v3.tooling import test_package
    import tkinter
    import uiautomation
    from playwright.sync_api import sync_playwright
    uiautomation.Logger.SetLogFile('')
    checks = []
    with tempfile.TemporaryDirectory(prefix='folio-install-check-') as folder:
        vault = Vault(Path(folder))
        try:
            app = create_app(vault, run_scheduler=False)
            with TestClient(app) as client:
                response = client.get('/')
                require(response.status_code == 200 and 'assets/index-' in response.text, 'frontend assets')
                token = client.get('/api/bootstrap').json()['token']
                require(client.get('/api/dashboard').json()['holdings'] == [], 'empty vault')
                from .instruments import FUNDS, STABLES, STOCK_NAMES
                require(bool(FUNDS and STABLES and STOCK_NAMES), 'Public instrument directory missing or invalid')
                from .quote_sources import ROOT, SOURCES, DEFAULTS
                index = json.loads((ROOT / 'catalog.json').read_bytes())
                require(set(index['providers']) == set(SOURCES) and index['defaults'] == DEFAULTS,
                        'market provider definitions and defaults')
                checks.append(f'{len(SOURCES)} market extensions independent of installed accounts')
                checks.append('frontend, API and new DPAPI vault')
                guide = client.get('/api/microsoft/guide')
                require(guide.status_code == 200 and 'Mail.Read' in guide.text and 'User.Read' in guide.text,
                        'bundled Microsoft setup guide')
                checks.append('bundled Microsoft setup guide')
                from .connector_v3.bundled import catalog_ids, RELEASE_FILE
                require(RELEASE_FILE.is_file(), 'connector catalog')
                adapters = catalog_ids()
                for adapter in sorted(adapters):
                    response = client.post('/api/adapters/official/' + adapter, json={}, headers={'X-Folio-Token': token})
                    require(response.status_code == 200, adapter + ' preview')
                    preview = response.json()
                    require(preview.get('protocol_version') == 3,
                            adapter + ' current protocol')
                    response = client.post('/api/adapters/install', json={
                        'preview_id': preview['preview_id'], 'digest': preview['digest'],
                        'permissions': preview['permission_hash']}, headers={'X-Folio-Token': token})
                    require(response.status_code == 200, adapter + ' install')
                    results = test_package(app.state.engine.connectors.load(adapter))
                    require(bool(results), adapter + ' offline samples')
                require(set(client.get('/api/dashboard').json()['installed_adapters']) == adapters, 'installed adapters')
                checks.append(f'{len(adapters)} signed protocol 3 adapters and isolated offline Wasm replay')
            # No website, browser profile or real brokerage client is opened.
            with sync_playwright() as playwright:
                require(playwright.chromium.name == 'chromium', 'Playwright driver')
            checks.append('bundled Playwright driver')
            require(tkinter.Tcl().eval('info patchlevel'), 'Tcl runtime')
            checks.append('Tcl/Tk and UI Automation components')
        finally:
            vault.db.close()
    driver = Path(playwright_package.__file__).parent / 'driver' / 'node.exe'
    versions = json.loads(subprocess.check_output([str(driver), '-p',
        'JSON.stringify({node:process.versions.node,openssl:process.versions.openssl})'], text=True))
    if frozen():
        require(sys.version_info[:2] == (3, 14) and sys.version_info[:3] >= (3, 14, 10), 'frozen CPython patch')
        node = tuple(map(int, versions['node'].split('.')))
        require(node[0] == 26 and node >= (26, 13, 1), 'Playwright Node security release')
    print(json.dumps({'ok': True, 'python': sys.version.split()[0], 'python_ssl': ssl.OPENSSL_VERSION,
        'playwright_driver': versions, 'cryptography_ssl': backend.openssl_version_text(), 'checks': checks}))
