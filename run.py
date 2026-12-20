"""Windows tray launcher. Closing the browser keeps scheduled sync running."""
import ctypes
import hashlib
import multiprocessing
import os
import sys
import threading
import webbrowser
from pathlib import Path


def main():
    import uvicorn
    import pystray
    from PIL import Image, ImageDraw
    from backend.app import create_app
    from backend.installation import frozen
    root = Path(__file__).resolve().parent
    os.chdir(root)
    identity = hashlib.sha256(str(root).encode()).hexdigest()[:16]
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, 'Local\\Folio-Installed' if frozen() else 'Local\\Folio-' + identity)
    if not mutex:
        raise ctypes.WinError()
    if kernel.GetLastError() == 183:
        if '--no-open' not in sys.argv:
            webbrowser.open('http://127.0.0.1:8765')
        return
    app = create_app(desktop_feedback=True)
    config = uvicorn.Config(app, host='127.0.0.1', port=8765, access_log=False, log_config=None, log_level='critical')
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    import time
    for _ in range(60):
        if server.started:
            break
        if not thread.is_alive():
            raise RuntimeError('无法启动本机服务。请检查端口 8765 是否被占用。')
        time.sleep(.1)
    if not server.started:
        raise RuntimeError('服务启动超时。')
    icon_image = Image.new('RGB', (64, 64), '#152b25')
    draw = ImageDraw.Draw(icon_image)
    draw.ellipse((10, 10, 54, 54), fill='#b8d5a5')
    draw.pieslice((10, 10, 54, 54), 270, 360, fill='#538c70')
    draw.ellipse((23, 23, 41, 41), fill='#152b25')

    def open_window(icon=None, item=None):
        webbrowser.open('http://127.0.0.1:8765')

    def quit_app(icon, item):
        app.state.engine.stop.set()
        server.should_exit = True
        icon.stop()

    icon = pystray.Icon('folio-local', icon_image, '持仓簿 · 本地运行', menu=pystray.Menu(pystray.MenuItem('打开资产面板', open_window, default=True), pystray.MenuItem('退出（停止自动同步）', quit_app)))
    app.state.engine.connectors.feedback.notify = icon.notify
    app.state.updates.notify = icon.notify
    threading.Thread(target=app.state.updates.schedule, args=(app.state.engine.stop,), daemon=True).start()
    if '--no-open' not in sys.argv:
        open_window()
    try:
        icon.run()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        kernel.CloseHandle(ctypes.c_void_p(mutex))
        if not thread.is_alive() and app.state.engine.stop.is_set():
            app.state.updates.finish()


if __name__ == '__main__':
    multiprocessing.freeze_support()
    # The console helper retains anonymous-pipe stdin/stdout for desktop notices.
    # Dispatch only these fixed workers, never arbitrary module or command input.
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        if sys.argv[2] == 'desktop-feedback':
            from backend.desktop_feedback import main as worker_main
        else:
            raise SystemExit(2)
        worker_main()
        raise SystemExit(0)
    if sys.argv[1:] == ['--self-test']:
        from backend.installation_check import main as check_installation
        check_installation()
        raise SystemExit(0)
    if sys.argv[1:] not in ([], ['--no-open']):
        raise SystemExit(2)
    try:
        main()
    except Exception as exc:
        from backend.installation import VaultStartupError
        detail = str(exc) if isinstance(exc, VaultStartupError) else '请检查依赖、端口与 Windows 用户密钥。\n\n' + type(exc).__name__
        ctypes.windll.user32.MessageBoxW(None, '持仓簿启动失败。\n\n' + detail, '持仓簿', 0x10)
