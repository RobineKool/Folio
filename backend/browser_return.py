"""Return to a local Folio tab without navigating or reloading its preview.

Only browser chrome is inspected, never document contents. Window/tab identities
stay in the feedback worker's anonymous pipe and are not persisted or logged.
"""
from pathlib import Path
import time
from urllib.parse import urlsplit
import webbrowser

from .windows import foreground_window, process_path


TITLE = '持仓簿 · FOLIO RELOAD'
BROWSERS = {'msedge.exe', 'chrome.exe', 'firefox.exe', 'brave.exe', 'vivaldi.exe', 'opera.exe'}


def _local_page(value):
    # Chromium's address bar can omit the http:// prefix.
    value = value.strip()
    if '://' not in value:
        value = 'http://' + value
    parsed = urlsplit(value)
    if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1') or parsed.username or parsed.password:
        return None
    return parsed.port or 80, parsed.path.rstrip('/')


def _browser(window):
    return (window.ClassName in ('Chrome_WidgetWin_1', 'MozillaWindowClass')
            and Path(process_path(window.ProcessId)).name.lower() in BROWSERS)


def _chrome(window, deadline):
    """Bound traversal; do not enter web pages, tab contents or password fields."""
    pending, visited = [(window, 0)], 0
    while pending:
        if visited >= 600 or time.monotonic() >= deadline:
            raise TimeoutError('Browser chrome inspection incomplete')
        node, depth = pending.pop()
        visited += 1
        kind = node.ControlTypeName
        if kind == 'DocumentControl':
            continue
        yield node
        if kind == 'TabItemControl':
            continue
        child = node.GetFirstChildControl()
        children = []
        while child:
            if depth >= 14 or visited + len(pending) + len(children) >= 600 or time.monotonic() >= deadline:
                raise TimeoutError('Browser chrome inspection incomplete')
            children.append((child, depth + 1))
            child = child.GetNextSiblingControl()
        pending.extend(reversed(children))


def _inspect(window, deadline):
    tabs, addresses = [], []
    for node in _chrome(window, deadline):
        if node.ControlTypeName == 'TabItemControl':
            tabs.append(node)
        elif node.ControlTypeName == 'EditControl' and not node.IsPassword:
            addresses.append(node)
    return tabs, addresses


def _same_page(addresses, url):
    target = _local_page(url)
    readable = False
    for address in addresses:
        pattern = address.GetValuePattern()
        if pattern:
            value = pattern.Value
            readable = readable or bool(value.strip())
            try:
                if target is not None and _local_page(value) == target:
                    return True
            except ValueError:
                continue
    if not readable:
        raise RuntimeError('Browser location unavailable')
    return False


def _folio_tab(tab):
    name = tab.Name
    return name == TITLE or name.startswith((TITLE + ' ', TITLE + '\n'))


def capture_return_window():
    """Remember the initiating window before reading the target software."""
    try:
        return foreground_window() or 0
    except Exception:
        return 0


def capture_return_target(url, handle):
    """Resolve its selected tab inside the feedback worker, without taking focus."""
    try:
        if not handle:
            return {}
        import uiautomation as auto
        auto.Logger.SetLogFile('')
        with auto.UIAutomationInitializerInThread():
            window = auto.ControlFromHandle(handle)
            if not window or not _browser(window):
                return {}
            target = {'window': handle, 'process': window.ProcessId}
            tabs, addresses = _inspect(window, time.monotonic() + 1)
            if _same_page(addresses, url):
                for tab in tabs:
                    if _folio_tab(tab) and tab.GetSelectionItemPattern().IsSelected:
                        target['tab'] = list(tab.GetRuntimeId())
                        break
            return target
    except Exception:
        return {}  # A browser accessibility failure must not stop a sync.


def _find_and_activate(auto, url, target):
    deadline = time.monotonic() + 4
    windows = auto.GetRootControl().GetChildren()
    windows.sort(key=lambda w: w.NativeWindowHandle != target.get('window'))
    candidates = []
    for window in windows:
        if time.monotonic() >= deadline:
            raise TimeoutError('Browser lookup incomplete')
        if not _browser(window):
            continue
        original = window.NativeWindowHandle == target.get('window') and window.ProcessId == target.get('process')
        # Minimized browsers may not expose their tab strip until restored.
        if window.IsMinimize() and (original or TITLE in window.Name):
            window.Restore(waitTime=.1)
        tabs, addresses = _inspect(window, deadline)
        candidates.extend((window, tab, tabs, addresses) for tab in tabs if _folio_tab(tab))
    # Prefer the original tab even after it moves to a different browser window.
    candidates.sort(key=lambda item: list(item[1].GetRuntimeId()) != target.get('tab'))
    for window, tab, tabs, addresses in candidates:
        previous = next((tab for tab in tabs if tab.GetSelectionItemPattern().IsSelected), None)
        selection = tab.GetSelectionItemPattern()
        changed = not selection.IsSelected
        matched = False
        try:
            if changed and not selection.Select(waitTime=.1):
                raise RuntimeError('Tab selection failed')
            # UIA address values may lag slightly behind tab selection.
            until = min(deadline, time.monotonic() + .5)
            while True:
                matched = _same_page(addresses, url)
                if matched or time.monotonic() >= until:
                    break
                time.sleep(.05)
            if matched:
                # Only called in response to the user's Return button click.
                return bool(window.SetActive(waitTime=.1) or foreground_window() == window.NativeWindowHandle)
        finally:
            if changed and not matched and previous is not None:
                previous.GetSelectionItemPattern().Select(waitTime=0)
    return None  # No matching existing page: opening one is now appropriate.


def return_to_portfolio(url, target):
    """False means focus/lookup failed, not that another tab should be opened."""
    try:
        if _local_page(url) is None:
            return False
        import uiautomation as auto
        auto.Logger.SetLogFile('')
        with auto.UIAutomationInitializerInThread():
            activated = _find_and_activate(auto, url, target)
        if activated is not None:
            return activated
        return bool(webbrowser.open(url))
    except Exception:
        return False
