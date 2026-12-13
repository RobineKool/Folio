"""Local UI documentation harness: synthetic data and transport only.

Never point this at an existing profile. No actual platform credentials are
accepted. API source acquisition is replaced with the existing normal fixtures;
signed package validation, Wasm, source proofs, previews and commits stay real.
This is UI evidence, not evidence of real network/platform compatibility.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SyntheticTransport:
    def __init__(self):
        from backend.adapters.bybit_accounts import policy, synthetic_responses
        from backend.connector_v3.packages.binance import generate
        self.bybit = synthetic_responses()
        self.bybit_operations = policy()['operations']
        self.binance = generate.synthetic()
        self.binance_manifest = generate.build()
        self.calls = []

    def response(self, url, **kwargs):
        from backend.adapters.package import canonical
        if kwargs.get('refresh_request'):
            material = kwargs['refresh_request']()
            url, headers = material['url'], material['headers']
        else:
            headers = kwargs.get('headers', {})
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc not in ('api.bybit.com', 'api.binance.com'):
            raise RuntimeError('Synthetic UI harness: external source unavailable')
        args = parse_qs(parsed.query)
        if parsed.netloc == 'api.bybit.com':
            public = parsed.path in ('/v5/market/instruments-info', '/v5/earn/product')
            if not public and headers.get('X-BAPI-API-KEY') != 'SYNTHETIC-KEY':
                raise RuntimeError('Use only SYNTHETIC-KEY / SYNTHETIC-SECRET in this harness')
            query = {k: v for k, v in args.items() if k != 'cursor'}
            matches = [name for name, op in self.bybit_operations.items()
                       if op['path'] == parsed.path and query == {
                           k: [str(v)] for k, v in op.get('constants', {}).items()}]
            if len(matches) != 1:
                raise RuntimeError('Synthetic UI harness: unknown Bybit fixture')
            name = matches[0]
            value = self.bybit[name]
        else:
            if parsed.path == '/api/v3/time':
                return 200, canonical({'serverTime': int(time.time() * 1000)})
            public = parsed.path == '/api/v3/exchangeInfo'
            if not public and headers.get('X-MBX-APIKEY') != 'SYNTHETIC-KEY':
                raise RuntimeError('Use only SYNTHETIC-KEY / SYNTHETIC-SECRET in this harness')
            args = {k: v for k, v in args.items() if k not in ('signature', 'timestamp')}
            matches = [name for name, op in self.binance_manifest.operations.items()
                       if op.capability == 'http.request' and op.spec['path'] == parsed.path]
            if parsed.path == '/api/v3/account':
                name = 'account'
                value = self.binance.get('account', self.binance['spot'])
            else:
                if len(matches) != 1:
                    raise RuntimeError('Synthetic UI harness: unknown Binance fixture')
                name = matches[0]
                value = self.binance[name]
        self.calls.append({'host': parsed.netloc, 'operation': name})
        value = value(args) if callable(value) else value
        return 200, value if isinstance(value, bytes) else canonical(value)

    def fetch(self, url, **kwargs):
        return self.response(url, **kwargs)[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8805)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    folder = args.output.resolve()
    if not folder.is_relative_to(ROOT / 'tmp') or args.port in (8765, 8794):
        raise RuntimeError('Use a new workspace tmp folder and independent local port')
    identity = {
        'kind': 'connector-candidate-ui-synthetic', 'personal_data': False,
        'external_transport': False, 'scheduler': False, 'port': args.port,
    }
    marker = folder / 'SYNTHETIC_UI.json'
    if args.resume:
        if json.loads(marker.read_text(encoding='utf-8')) != identity:
            raise RuntimeError('Not this synthetic UI profile')
    else:
        folder.mkdir(parents=False, exist_ok=False)
        marker.write_text(json.dumps(identity, indent=2), encoding='utf-8')
    from backend.app import create_app
    from backend.connector_v3.http import acquire
    from backend.connector_v3 import isolate
    from backend.vault import Vault
    from tests.test_connector_v3_usmart_statement import pdf
    from tests.test_finance import statement_text
    from tests.test_connector_v3_paged_evidence import certificate_pdf
    from tests.test_licaitong import certificate_pages
    import uvicorn

    (folder / 'synthetic-usmart.pdf').write_bytes(pdf(statement_text()))
    (folder / 'synthetic-licaitong.pdf').write_bytes(certificate_pdf(certificate_pages()))
    transport = SyntheticTransport()
    execute = isolate.execute

    def isolated(kind, payload, **limits):
        if kind == 'http' and payload['credentials'] not in ({}, {'api_key': 'SYNTHETIC-KEY', 'api_secret': 'SYNTHETIC-SECRET'}):
            raise RuntimeError('Synthetic credentials only')
        return acquire(**payload) if kind == 'http' else execute(kind, payload, **limits)

    def unavailable(*_args, **_kwargs):
        raise RuntimeError('Synthetic UI harness: this live source is unavailable')

    vault = Vault(folder / 'vault', test_key=b'U' * 32)
    vault.put('settings', 'market', {'schedule': {'mode': 'off'}})
    app = create_app(vault, run_scheduler=False, local_port=args.port,
                     instance_label='0.5 候选 · 全部合成 · 无真实平台网络')
    service = app.state.engine.connectors
    if not vault.get('connector_package', 'org.folio.bybit.accounts'):
        raw = (ROOT / 'packaging/optional/bybit-accounts-2.0.4.folio-adapter').read_bytes()
        preview = service.inspect(raw)
        service.install(preview['preview_id'], preview['digest'], preview['permission_hash'])
    try:
        with ExitStack() as stack:
            stack.enter_context(patch('backend.adapters.network.fetch', transport.fetch))
            stack.enter_context(patch('backend.adapters.network.fetch_response', transport.response))
            stack.enter_context(patch('backend.connector_v3.isolate.execute', isolated))
            stack.enter_context(patch('backend.connector_v3.browser.BrowserBroker.start', unavailable))
            stack.enter_context(patch('backend.connector_v3.desktop.DesktopBroker.execute', unavailable))
            stack.enter_context(patch('backend.connector_v3.mailbox.MailboxBroker.execute', unavailable))
            print(f'Synthetic UI only: http://127.0.0.1:{args.port}/', flush=True)
            uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False, log_level='warning')
    finally:
        (folder / 'synthetic-source-calls.json').write_text(json.dumps(transport.calls, indent=2), encoding='utf-8')
        service.close()
        vault.db.close()


if __name__ == '__main__':
    main()
