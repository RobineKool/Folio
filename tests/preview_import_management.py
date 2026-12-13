"""Synthetic removal acceptance at localhost:8796; temporary vault, no live clients."""
from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory

from starlette.responses import PlainTextResponse

from backend.app import create_app
from backend.models import Snapshot, Holding
from backend.portfolio import save_snapshot
from backend.vault import Vault
from tests.clean_licaitong import CleanEnvironment
from tests.test_usmart_desktop import baseline, capture, ready


def seed_connections(app, vault):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from backend.adapters.cli import load_files
    from backend.adapters.package import build_package
    from backend.adapters.registry import permission_hash
    from backend.adapters.schema import ConnectionBody
    from backend.licaitong_web import parse_page
    from tests.test_licaitong_web import page, ready as web_ready

    def snapshot(source, method='api', account='币安合成账户'):
        save_snapshot(vault, Snapshot(source=source, method=method, account=account, as_of='2026-01-01T00:00:00Z',
            holdings=[Holding(symbol='SYNTH', name='合成资产', quantity='100', currency='USD', value='100')]))

    for source in ('binance_spot', 'binance_earn', 'binance_funding'):
        snapshot(source)
    vault.put('secret', 'binance', {'api_key': 'SYNTHETIC-KEY', 'api_secret': 'SYNTHETIC-SECRET'})
    snapshot('licaitong', method='certificate', account='微信理财通')
    web = app.state.engine.licaitong_web
    data = page()
    web.reader = lambda **_: (data, {'cookies': [], 'origins': []}, parse_page(data))
    web.confirm(web_ready(web, web.accounts()[0]['id']))

    service = app.state.engine.adapters
    files = load_files(Path(__file__).resolve().parents[1] / 'backend/adapters/examples/bybit-accounts')
    package = service.registry.inspect(build_package(files, Ed25519PrivateKey.generate()))
    service.registry.install(package['preview_id'], package['digest'], permission_hash(package['manifest']))
    account = service.create_account(package['manifest']['id'], 'Bybit 合成账户')
    account = vault.get('account', account['id'])
    mapping = {s: s for s in package['manifest']['scopes']}
    connection = service.configure(ConnectionBody(adapter_id=package['manifest']['id'], account_id=account['id'],
                                                 kind='api', partition_map=mapping))
    vault.put('secret', 'adapter:' + connection['id'], {'api_key': 'SYNTHETIC-KEY', 'api_secret': 'SYNTHETIC-SECRET'})
    for scope in mapping:
        save_snapshot(vault, Snapshot(source='custom.' + package['manifest']['id'], platform_id=account['platform_id'],
            account_id=account['id'], account=account['id'], partition_id=scope, connection_id=connection['id'],
            method='adapter', as_of='2026-01-01T00:00:00Z',
            holdings=[Holding(symbol='USDT', name='合成资产', quantity='100', currency='USD', value='100')]))


def main():
    import uvicorn
    with TemporaryDirectory(prefix='folio-removal-qa-') as directory:
        vault = Vault(Path(directory), test_key=b'Q' * 32)
        with closing(vault.db):
            baseline(vault)
            app = create_app(vault, run_scheduler=False)
            desktop = app.state.engine.usmart_desktop
            desktop.reader = lambda **_: capture()
            desktop.confirm(ready(desktop, desktop.accounts()[0]['id']))
            desktop.sync()
            seed_connections(app, vault)
            isolated = CleanEnvironment(app, 8796)

            async def limited(scope, receive, send):
                if scope['type'] == 'http' and scope['method'] not in ('GET', 'HEAD'):
                    if not scope['path'].startswith(('/api/imports/', '/api/usmart-desktop', '/api/assets/visibility')):
                        return await PlainTextResponse('Synthetic import management QA only', status_code=403)(scope, receive, send)
                await isolated(scope, receive, send)

            print('Synthetic import management: http://localhost:8796/', flush=True)
            uvicorn.run(limited, host='127.0.0.1', port=8796, log_level='warning', access_log=False)


if __name__ == '__main__':
    main()
