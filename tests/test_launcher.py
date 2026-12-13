"""Tray startup with fully mocked OS, server, browser and tray surfaces.

These tests never launch a process, server, browser or native window, and never
open an actual vault or change the Windows registry.
"""
import sys
import runpy
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

import run as launcher


def test_retired_desktop_worker_is_not_dispatchable(monkeypatch):
    def no_worker():
        pytest.fail('The retired native worker must not be dispatched')
    monkeypatch.setitem(sys.modules, 'backend.usmart_desktop_reader', NS(main=no_worker))
    monkeypatch.setattr(launcher.multiprocessing, 'freeze_support', lambda: None)
    monkeypatch.setattr(sys, 'argv', ['run.py', '--worker', 'desktop-reader'])
    with pytest.raises(SystemExit) as error:
        runpy.run_path(str(Path(__file__).parents[1] / 'run.py'), run_name='__main__')
    assert error.value.code == 2


@pytest.mark.parametrize('open_browser', [False, True])
def test_tray_launcher_binds_current_notice_and_stops_cleanly(monkeypatch, open_browser):
    events, opened, icons = [], [], []
    stopped = NS(value=False)
    engine = NS(connectors=NS(feedback=NS(notify=None)), stop=NS(set=lambda: setattr(stopped, 'value', True)))
    app = NS(state=NS(engine=engine))
    server = NS(started=False, should_exit=False)

    def create_app(**options):
        assert options == {'desktop_feedback': True}
        return app

    def config(candidate, **options):
        assert candidate is app and options['host'] == '127.0.0.1' and options['port'] == 8765
        assert options['access_log'] is False
        return candidate

    def serve():
        server.started = True
        events.append('serve')

    server.run = serve
    monkeypatch.setitem(sys.modules, 'uvicorn', NS(Config=config, Server=lambda _: server))
    monkeypatch.setattr('backend.app.create_app', create_app)
    monkeypatch.setattr('backend.installation.frozen', lambda: False)
    monkeypatch.setattr(launcher.os, 'chdir', lambda _: None)
    monkeypatch.setattr(launcher.webbrowser, 'open', lambda url: opened.append(url))
    monkeypatch.setattr(sys, 'argv', ['run.py'] + ([] if open_browser else ['--no-open']))

    kernel = NS(CreateMutexW=lambda *args: 123, GetLastError=lambda: 0,
        CloseHandle=lambda handle: events.append(('close', handle.value)))
    monkeypatch.setattr(launcher.ctypes, 'windll', NS(kernel32=kernel), raising=False)

    class Thread:
        def __init__(self, target, *, daemon):
            assert daemon
            self.target = target

        def start(self):self.target()
        def is_alive(self):return True
        def join(self, *, timeout):events.append(('join', timeout))

    monkeypatch.setattr(launcher.threading, 'Thread', Thread)
    drawing = NS(ellipse=lambda *args, **kwargs: None, pieslice=lambda *args, **kwargs: None)
    monkeypatch.setitem(sys.modules, 'PIL', NS(Image=NS(new=lambda *args: object()),
        ImageDraw=NS(Draw=lambda _: drawing)))

    class Icon:
        def __init__(self, *args, menu):
            self.menu, self.stopped = menu, False
            icons.append(self)

        def notify(self, *args):pass

        def run(self):
            assert engine.connectors.feedback.notify == self.notify
            assert not hasattr(engine, 'usmart_desktop')
            events.append('tray')
            self.menu[-1].command(self, None)

        def stop(self):self.stopped = True

    monkeypatch.setitem(sys.modules, 'pystray', NS(Icon=Icon, Menu=lambda *items: items,
        MenuItem=lambda label, command, **kwargs: NS(label=label, command=command)))
    launcher.main()
    assert opened == (['http://127.0.0.1:8765'] if open_browser else [])
    assert icons[0].stopped and stopped.value and server.should_exit
    assert events == ['serve', 'tray', ('join', 5), ('close', 123)]
