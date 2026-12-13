"""Empty local environment for manual acceptance with real WeChat login.

Uses Windows DPAPI, no seeded data, no mocks, and a distinct browser cookie.
The supplied directory must be inside this repository's ignored tmp/.
New by default; --resume explicitly reopens an existing encrypted test database.
"""
import argparse
from pathlib import Path

from starlette.responses import HTMLResponse, PlainTextResponse

from backend.app import create_app
from backend.vault import Vault

ROOT = Path(__file__).resolve().parents[1]
COOKIE = b'folio_clean_session'


class CleanEnvironment:
    def __init__(self, app, port):
        self.app = app
        self.host = f'localhost:{port}'.encode()
        self.origin = b'http://' + self.host
        self.port = port

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = dict(scope['headers'])
        if headers.get(b'host') != self.host or headers.get(b'origin', self.origin) != self.origin:
            return await PlainTextResponse('Isolated localhost only', status_code=403)(scope, receive, send)
        if scope['path'] == '/api/settings/autostart' and scope['method'] != 'GET':
            from starlette.responses import JSONResponse
            return await JSONResponse({'detail': '测试环境不修改 Windows 登录启动设置。'}, status_code=400)(scope, receive, send)
        # Preserve the production middleware and CSRF checks; only this exact
        # local origin is mapped. Never accept the production session cookie.
        headers[b'host'] = b'localhost:8765'
        if b'origin' in headers:
            headers[b'origin'] = b'http://localhost:8765'
        cookies = []
        for item in headers.get(b'cookie', b'').split(b';'):
            name, sep, value = item.strip().partition(b'=')
            if name == COOKIE and sep:
                cookies.append(b'folio_session=' + value)
        headers[b'cookie'] = b'; '.join(cookies)
        scope = {**scope, 'headers': list(headers.items())}

        async def isolated_send(message):
            if message['type'] == 'http.response.start':
                response_headers = []
                for key, value in message.get('headers', []):
                    if key == b'set-cookie' and value.startswith(b'folio_session='):
                        value = COOKIE + value[len(b'folio_session'):]
                    response_headers.append((key, value))
                message = {**message, 'headers': response_headers}
            await send(message)

        if scope['path'] == '/' and scope['method'] in ('GET', 'HEAD'):
            # Test-only shell: the same built frontend, visibly labeled.
            html = (ROOT / 'frontend/dist/index.html').read_text(encoding='utf-8')
            html = html.replace('<title>持仓簿</title>', '<title>持仓簿 · 全新用户测试</title>')
            banner = (f'<aside role="status" style="position:sticky;top:0;z-index:120;'
                      f'padding:10px 18px;background:#f7df84;color:#182333;font:600 14px sans-serif;'
                      f'text-align:center">全新用户测试环境 · localhost:{self.port} · '
                      f'独立加密数据，不影响正式持仓簿</aside>')
            html = html.replace('<body>', '<body>' + banner)
            return await HTMLResponse(html, headers={
                'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
                'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            })(scope, receive, isolated_send)
        await self.app(scope, receive, isolated_send)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8793)
    parser.add_argument('--resume', action='store_true', help='Reopen this test database without clearing it')
    args = parser.parse_args()
    directory = args.directory.resolve()
    if not directory.is_relative_to((ROOT / 'tmp').resolve()) or directory == (ROOT / 'tmp').resolve():
        parser.error('The data directory must be a new subdirectory of tmp/.')
    if args.resume and not all((directory / name).is_file() for name in ('key.dpapi', 'portfolio.sqlite3')):
        parser.error('Resume requires an existing encrypted test database and its DPAPI key.')
    if directory.exists() and not args.resume:
        parser.error('The data directory must not exist; no existing data will be reused or erased.')
    if not 1024 <= args.port <= 65535 or args.port == 8765:
        parser.error('Use a separate unprivileged test port.')
    vault = Vault(directory)  # Real DPAPI-protected random key, never a test_key.
    app = create_app(vault)
    import uvicorn
    try:
        uvicorn.run(CleanEnvironment(app, args.port), host='127.0.0.1', port=args.port,
                    access_log=False, log_level='warning')
    finally:
        vault.db.close()


if __name__ == '__main__':
    main()
