"""Synthetic UI acceptance: python -m tests.preview_licaitong, localhost:8792."""
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app import create_app
from backend.vault import Vault
from tests.test_licaitong_web import old_snapshot, reader


def main():
    import uvicorn
    with TemporaryDirectory(prefix='folio-licaitong-ui-') as directory:
        vault = Vault(Path(directory), test_key=b'Q' * 32)
        vault.put('settings', 'general', {'base': 'CNY'})
        old_snapshot(vault)
        app = create_app(vault, run_scheduler=False)
        app.state.engine.licaitong_web.reader = reader

        async def isolated(scope, receive, send):
            if scope['type'] == 'http':
                headers = dict(scope['headers'])
                if headers.get(b'host') != b'127.0.0.1:8792':
                    from starlette.responses import PlainTextResponse
                    return await PlainTextResponse('Local QA only', status_code=403)(scope, receive, send)
                if scope['method'] not in ('GET', 'HEAD') and not scope['path'].startswith((
                        '/api/licaitong-web', '/api/connections/licaitong_web', '/api/sync/licaitong_web')):
                    from starlette.responses import PlainTextResponse
                    return await PlainTextResponse('Synthetic LiCaiTong QA only', status_code=403)(scope, receive, send)
                headers[b'host'] = b'127.0.0.1:8765'
                if headers.get(b'origin') == b'http://127.0.0.1:8792':
                    headers[b'origin'] = b'http://127.0.0.1:8765'
                scope = {**scope, 'headers': list(headers.items())}
            await app(scope, receive, send)
        print('Synthetic LiCaiTong preview: http://127.0.0.1:8792/', flush=True)
        try:
            uvicorn.run(isolated, host='127.0.0.1', port=8792, log_level='warning')
        finally:
            vault.db.close()


if __name__ == '__main__':
    main()
