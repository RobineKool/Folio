"""Synthetic browser acceptance on localhost:8794; no client or real vault access."""
from pathlib import Path
from tempfile import TemporaryDirectory

from starlette.responses import PlainTextResponse

from backend.app import create_app
from backend.vault import Vault
from tests.clean_licaitong import CleanEnvironment
from tests.test_usmart_desktop import baseline, capture


def main():
    import uvicorn
    with TemporaryDirectory(prefix='folio-desktop-qa-') as directory:
        vault = Vault(Path(directory), test_key=b'Q' * 32)
        baseline(vault)
        app = create_app(vault, run_scheduler=False, desktop_feedback=True, desktop_url='http://localhost:8794/')
        def synthetic_reader(**kwargs):
            import time
            for message in ('正在刷新并读取美股持仓（1/2）…', '正在刷新并读取美股碎股持仓（2/2）…'):
                kwargs['progress'](message)
                if kwargs['cancel'].wait(1):
                    from backend.connectors import SyncError
                    raise SyncError('桌面读取已取消。')
            return capture()
        app.state.engine.usmart_desktop.reader = synthetic_reader
        isolated = CleanEnvironment(app, 8794)

        async def limited(scope, receive, send):
            if scope['type'] == 'http' and scope['method'] not in ('GET', 'HEAD'):
                if not scope['path'].startswith(('/api/usmart-desktop', '/api/connections/usmart_desktop', '/api/sync/usmart_desktop')):
                    return await PlainTextResponse('Synthetic desktop QA only', status_code=403)(scope, receive, send)
            await isolated(scope, receive, send)

        print('Synthetic desktop sync: http://localhost:8794/ (SYNTH fixture, no real data)', flush=True)
        try:
            uvicorn.run(limited, host='127.0.0.1', port=8794, log_level='warning', access_log=False)
        finally:
            vault.db.close()


if __name__ == '__main__':
    main()
