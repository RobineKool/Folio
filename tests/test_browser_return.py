"""Browser return behavior with synthetic UIA controls; no real browser access."""
from contextlib import nullcontext
import io
import json
import sys
from types import SimpleNamespace as NS

import pytest

from backend import browser_return as returning
from backend import desktop_feedback as feedback


URL = 'http://127.0.0.1:8765/'


class Node:
    def __init__(self, kind='PaneControl', name='', children=()):
        self.ControlTypeName, self.Name = kind, name
        self.children = list(children)
        self.sibling = None
        for left, right in zip(self.children, self.children[1:]):
            left.sibling = right

    def GetFirstChildControl(self):
        return self.children[0] if self.children else None

    def GetNextSiblingControl(self):
        return self.sibling


class Tab(Node):
    def __init__(self, name=returning.TITLE, url=URL, identity=1):
        super().__init__('TabItemControl', name)
        self.url, self.identity = url, identity
        self.selections = 0

    def GetRuntimeId(self):
        return [42, self.identity]

    def GetSelectionItemPattern(self):
        return self

    @property
    def IsSelected(self):
        return self.window.active is self

    def Select(self, waitTime=0):
        self.selections += 1
        self.window.active = self
        return True


class Address(Node):
    IsPassword = False

    def __init__(self, window):
        super().__init__('EditControl')
        self.window = window

    def GetValuePattern(self):
        return NS(Value=self.window.active.url)


class Window(Node):
    ClassName = 'Chrome_WidgetWin_1'

    def __init__(self, tabs, handle=10):
        self.NativeWindowHandle, self.ProcessId = handle, handle + 100
        self.active, self.activations = tabs[0], 0
        self.minimized = False
        self.allow_activation = True
        for tab in tabs:
            tab.window = self
        self.document = Node('DocumentControl')
        self.document.GetFirstChildControl = lambda: pytest.fail('Must not inspect web page contents')
        super().__init__('WindowControl', children=[Node(children=tabs), Address(self), self.document])

    def SetActive(self, waitTime=0):
        self.activations += 1
        return self.allow_activation

    def IsMinimize(self):
        return self.minimized

    def Restore(self, waitTime=0):
        self.minimized = False

    def GetFirstChildControl(self):
        return None if self.minimized else super().GetFirstChildControl()


@pytest.fixture
def browsers(monkeypatch):
    windows, opened = [], []
    auto = NS(GetRootControl=lambda: NS(GetChildren=lambda: list(windows)),
              ControlFromHandle=lambda handle: next((w for w in windows if w.NativeWindowHandle == handle), None),
              UIAutomationInitializerInThread=nullcontext, Logger=NS(SetLogFile=lambda _: None))
    monkeypatch.setitem(sys.modules, 'uiautomation', auto)
    monkeypatch.setattr(returning, 'process_path', lambda _: 'chrome.exe')
    monkeypatch.setattr(returning, 'foreground_window', lambda: 10)
    monkeypatch.setattr(returning.webbrowser, 'open', lambda url: opened.append(url) or True)
    return windows, opened


def test_capture_is_passive_and_returns_exact_selected_tab(browsers):
    windows, opened = browsers
    first, selected = Tab(identity=1), Tab(identity=2)
    window = Window([first, selected])
    window.active = selected
    windows.append(window)
    assert returning.capture_return_target(URL, 10) == {'window': 10, 'process': 110, 'tab': [42, 2]}
    assert not opened and not first.selections and not selected.selections and not window.activations


@pytest.mark.parametrize('switch_tab', [False, True])
def test_return_reuses_original_tab_without_navigation(browsers, switch_tab):
    windows, opened = browsers
    portfolio, other = Tab(), Tab(name='Other', url='https://example.org', identity=2)
    window = Window([portfolio, other])
    windows.append(window)
    target = returning.capture_return_target(URL, 10)
    if switch_tab:
        window.active = other
    assert returning.return_to_portfolio(URL, target)
    assert window.active is portfolio and window.activations == 1
    assert portfolio.url == URL and opened == []


def test_prefers_original_window_and_tab_when_multiple_are_open(browsers):
    windows, opened = browsers
    duplicate = Window([Tab(identity=3)], handle=20)
    original = Window([Tab(identity=1), Tab(identity=2)])
    original.active = original.children[0].children[1]
    windows.extend([duplicate, original])
    target = returning.capture_return_target(URL, 10)
    original.active = original.children[0].children[0]
    assert returning.return_to_portfolio(URL, target)
    assert original.active.identity == 2 and duplicate.activations == 0 and not opened


def test_finds_tab_after_original_window_closes_or_tab_moves(browsers):
    windows, opened = browsers
    moved = Window([Tab(identity=2)], handle=30)
    windows.append(moved)
    assert returning.return_to_portfolio(URL, {'window': 10, 'process': 110, 'tab': [42, 2]})
    assert moved.activations == 1 and not opened


def test_original_tab_moved_to_another_window_wins_over_duplicate(browsers):
    windows, opened = browsers
    old = Window([Tab(identity=3)])
    moved = Window([Tab(identity=2)], handle=30)
    windows.extend([old, moved])
    assert returning.return_to_portfolio(URL, {'window': 10, 'process': 110, 'tab': [42, 2]})
    assert moved.activations == 1 and old.activations == 0 and not opened


def test_return_restores_minimized_origin_before_locating_its_tab(browsers):
    windows, opened = browsers
    window = Window([Tab()])
    windows.append(window)
    target = returning.capture_return_target(URL, 10)
    window.minimized = True
    assert returning.return_to_portfolio(URL, target)
    assert not window.minimized and window.activations == 1 and not opened


def test_open_fallback_only_when_page_has_closed(browsers):
    windows, opened = browsers
    windows.append(Window([Tab(name='Other', url='https://example.org')]))
    assert returning.return_to_portfolio(URL, {'window': 999})
    assert opened == [URL] and windows[0].activations == 0


def test_same_title_on_other_port_does_not_capture_or_reuse_wrong_page(browsers):
    windows, opened = browsers
    other = Tab(name='Other', url='https://example.org', identity=2)
    window = Window([other, Tab(url='http://localhost:8794/')])
    windows.append(window)
    assert 'tab' not in returning.capture_return_target(URL, 10)
    assert returning.return_to_portfolio(URL, {})
    assert opened == [URL] and window.active is other and window.activations == 0


def test_os_focus_denial_does_not_open_duplicate_tab(browsers, monkeypatch):
    windows, opened = browsers
    window = Window([Tab()])
    window.allow_activation = False
    windows.append(window)
    monkeypatch.setattr(returning, 'foreground_window', lambda: 999)
    assert not returning.return_to_portfolio(URL, {})
    assert opened == []


def test_accessibility_failure_does_not_open_duplicate_tab(browsers):
    windows, opened = browsers
    window = Window([Tab()])
    window.children[1].GetValuePattern = lambda: None
    windows.append(window)
    assert not returning.return_to_portfolio(URL, {})
    assert not opened


def test_capture_failure_cannot_stop_sync(browsers, monkeypatch):
    monkeypatch.setattr(returning, 'foreground_window', lambda: (_ for _ in ()).throw(OSError()))
    assert returning.capture_return_window() == 0
    assert returning.capture_return_target(URL, 0) == {}


def test_tab_capture_uses_origin_even_after_reader_takes_foreground(browsers, monkeypatch):
    windows, opened = browsers
    windows.append(Window([Tab()]))
    origin = returning.capture_return_window()
    monkeypatch.setattr(returning, 'foreground_window', lambda: 999)
    assert returning.capture_return_target(URL, origin)['tab'] == [42, 1]
    assert not opened and windows[0].activations == 0


@pytest.mark.parametrize('value,expected', [
    ('localhost:8765', (8765, '')), ('http://127.0.0.1:8765/#preview', (8765, '')),
    ('http://localhost:8794/', (8794, '')), ('https://example.org', None),
    ('http://localhost.evil.test:8765/', None), ('http://user@localhost:8765/', None),
])
def test_only_same_local_app_location_matches(value, expected):
    assert returning._local_page(value) == expected


def test_notice_captures_origin_before_starting_worker(browsers, monkeypatch):
    sequence = []
    pipe = io.BytesIO()
    monkeypatch.setattr(feedback, 'capture_return_window', lambda: sequence.append('capture') or 10)
    monkeypatch.setattr(feedback.subprocess, 'Popen', lambda *a, **k: sequence.append('worker') or NS(stdin=pipe, poll=lambda: None))
    monkeypatch.setattr(feedback.subprocess, 'CREATE_NO_WINDOW', 0, raising=False)
    feedback.DesktopNotice(URL, 'preview')
    assert sequence == ['capture', 'worker']
    assert json.loads(pipe.getvalue()) == {
        'url': URL, 'kind': 'preview', 'platform': '桌面读取', 'return_window': 10, 'source_kind': 'desktop',
    }
