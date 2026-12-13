"""Retired SG reader algorithms retained for synthetic history compatibility.

Application and worker entry points refuse execution. Historical unit fixtures
exercise the reader class only with explicit synthetic controls.
"""
from pathlib import Path
import re
import time
from contextlib import contextmanager

from .source_errors import SyncError
from .legacy_connectors import LegacyConnectorRetired
from .windows import foreground_window, process_path
from .adapters.legacy_desktop_data import GROUPS, HEADERS, OTHER_GROUPS, CASH_FIELDS, parse_cash


class DesktopWaiting(SyncError):
    """No client interaction was attempted after losing the foreground."""


def read_account(*, interactive=False, cancel=None, progress=None, scope='stocks'):
    raise LegacyConnectorRetired()


def unlocked():
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    desktop = user.OpenInputDesktop(0, False, 1)
    if not desktop:
        return False
    try:
        name, needed = ctypes.create_unicode_buffer(256), wintypes.DWORD()
        return bool(user.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name), ctypes.byref(needed))) and name.value.casefold() == 'default'
    finally:
        user.CloseDesktop(desktop)


@contextmanager
def exclusive_reader():
    """Separate app/test processes must not change the same client's group together."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, 'Local\\Folio-uSMART-SG-Reader')
    if not handle:
        raise SyncError('无法锁定桌面读取任务，请稍后重试。')
    owned = False
    try:
        owned = kernel.WaitForSingleObject(handle, 0) in (0, 128)
        if not owned:
            raise SyncError('另一个持仓簿正在读取盈立桌面，请等待其完成。')
        yield
    finally:
        if owned:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


class Reader:
    def __init__(self, auto, interactive, progress=None):
        self.auto, self.interactive = auto, interactive
        self.progress = progress or (lambda message: None)
        self.deadline = time.monotonic() + 65
        windows = [w for w in auto.GetRootControl().GetChildren()
            if w.Name == 'uSMART Trade' and Path(process_path(w.ProcessId)).name.lower() == 'usmart trade.exe']
        if len(windows) != 1:
            raise SyncError('请只打开一个盈立 SG 桌面窗口，并自行完成登录。')
        self.window = windows[0]
        if interactive and auto.IsIconic(self.window.NativeWindowHandle):
            self.window.Restore()
        if auto.IsIconic(self.window.NativeWindowHandle):
            raise SyncError('请先还原盈立客户端窗口；最小化时不读取持仓。')
        if interactive:
            self.window.SetActive()
            for attempt in range(50):
                if foreground_window() == self.window.NativeWindowHandle:
                    break
                if attempt == 10:
                    self.progress('Windows 尚未允许切换前台，请点击盈立窗口继续读取…')
                time.sleep(.1)
            if foreground_window() != self.window.NativeWindowHandle:
                raise DesktopWaiting('Windows 未允许显示盈立窗口。请先点击盈立的“我的”持仓页，再重新读取；原持仓保留。')
        self.require_foreground()

    def require_foreground(self):
        # The client's accessibility provider can activate its window on Invoke.
        # Checking before *every* action avoids reclaiming focus after the user leaves.
        if foreground_window() != self.window.NativeWindowHandle:
            raise DesktopWaiting('盈立未在前台，已停止读取，原持仓保留。请在方便时点击“显示盈立并同步”；自动计划会在下次执行时重试。')

    def nodes(self, root=None):
        nodes = []
        for control, _ in self.auto.WalkControl(root or self.window, includeTop=True, maxDepth=22):
            if time.monotonic() > self.deadline or len(nodes) > 12000:
                raise SyncError('桌面表格读取超时或过大。')
            nodes.append(control)
        return nodes

    def observe(self, page='personal'):
        from _ctypes import COMError
        for attempt in range(3):
            try:
                return self._observe(page)
            except COMError:
                if attempt == 2:
                    raise SyncError('客户端页面正在重建，请稍候重试；原持仓保留。') from None
                time.sleep(.3)

    def _observe(self, page='personal'):
        if not unlocked():
            raise SyncError('Windows 已锁屏，桌面同步暂停。')
        if self.auto.IsIconic(self.window.NativeWindowHandle):
            raise SyncError('盈立窗口已最小化，本次读取停止，原持仓保留。')
        nodes = self.nodes()
        names = [c.Name for c in nodes]
        if 'dialog' in names:
            raise SyncError('盈立客户端有弹窗，请先处理连接提示或关闭弹窗；原持仓保留。')
        if any('接入点不可用' in n or '网络连接失败' in n for n in names):
            raise SyncError('盈立客户端连接异常，请先恢复连接；原持仓保留。')
        documents = [c for c in nodes if c.ControlTypeName == 'DocumentControl']
        paths = []
        for doc in documents:
            pattern = doc.GetLegacyIAccessiblePattern()
            if pattern:
                paths.append(pattern.Value)
        if not any(str(p).replace('\\', '/').endswith('/renderer/sg.html#/' + page) for p in paths):
            raise SyncError('当前窗口不是已验证的盈立 SG 页面，请关闭弹窗并重试。')
        if '退出登录' not in names:
            raise SyncError('盈立尚未登录或登录失效，请在客户端自行登录。')
        if page == 'trade':
            # This view has no full account number. Capture brackets it with
            # identity checks on the personal page before returning any data.
            return nodes, names, None
        ids = [m.group(1) for name in names if (m := re.fullmatch(r'盈立号[:：]\s*(\d{5,20})', name))]
        if len(set(ids)) != 1:
            raise SyncError('无法核对当前盈立账户；请打开“我的”页面。')
        return nodes, names, ids[0]

    def action(self, selector, *, page='personal'):
        self.require_foreground()
        nodes, _, _ = self.observe(page)
        matches = [c for c in nodes if selector(c.Name) and not c.IsOffscreen]
        # Text is preferred over its surrounding group, which can repeat its name.
        texts = [c for c in matches if c.ControlTypeName in ('TextControl', 'HyperlinkControl')]
        if texts:
            matches = texts
        if len(matches) != 1:
            raise SyncError('持仓操作入口不唯一，请关闭弹窗并回到“我的”页面。')
        control = matches[0]
        name = control.Name
        allowed = (name in ('美股资产', '美股碎股资产', '资产总览') if page == 'trade' else
                   name == '刷新' or bool(re.fullmatch(r'(?:' + '|'.join(GROUPS) + r')\s*\(\d+\)', name)))
        if not allowed:
            raise SyncError('不支持此桌面操作。')
        self.invoke(control, name)

    def navigate(self, destination, *, page):
        """Match the sidebar link by BOTH label and local route, never the order tab."""
        self.require_foreground()
        nodes, _, _ = self.observe(page)
        name = {'trade': '交易', 'personal': '我的'}.get(destination)
        if name is None or destination == page:
            raise SyncError('不支持此页面导航。')
        matches = []
        for c in nodes:
            if c.ControlTypeName == 'HyperlinkControl' and c.Name == name and not c.IsOffscreen:
                legacy = c.GetLegacyIAccessiblePattern()
                if legacy and str(legacy.Value).replace('\\', '/').endswith('/renderer/sg.html#/' + destination):
                    matches.append(c)
        if len(matches) != 1:
            raise SyncError('客户端资产导航入口不唯一，已停止读取。')
        self.invoke(matches[0], name)
        time.sleep(.7)

    def invoke(self, control, name):
        pattern = control.GetPattern(self.auto.PatternId.InvokePattern)
        legacy = control.GetLegacyIAccessiblePattern()
        if not pattern and not (legacy and legacy.DefaultAction):
            parent = control.GetParentControl()
            # Chromium renders the label as text inside a clickable unnamed group.
            # Invoke the exact allowlisted parent, without coordinate clicks.
            for _ in range(2):
                if not parent or parent.ControlTypeName != 'GroupControl' or parent.Name:
                    break
                labels = [c.Name for c in self.nodes(parent) if c.ControlTypeName == 'TextControl' and c.Name]
                if labels != [name] and not (name == '资产总览' and labels == [name, '(美元)']):
                    break
                pattern = parent.GetPattern(self.auto.PatternId.InvokePattern)
                if pattern:
                    break
                parent = parent.GetParentControl()
        self.require_foreground()
        if pattern:
            pattern.Invoke(waitTime=.1)
        elif legacy and legacy.DefaultAction:
            legacy.DoDefaultAction(waitTime=.1)
        else:
            raise SyncError('客户端未提供可用的持仓操作控件，请还原窗口后重试。')
        time.sleep(.3)

    def cash_panel(self):
        nodes, names, _ = self.observe('trade')
        # Bound fields to the left asset overview, excluding order forms/tables.
        starts = [i for i, n in enumerate(names) if n == '美股资产']
        ends = [i for i, n in enumerate(names) if n == '证券交易']
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise SyncError('请关闭资产菜单，并切换到美股资产总览；原持仓保留。')
        texts = [c.Name for c in nodes[starts[0]:ends[0]] if c.ControlTypeName == 'TextControl']
        if texts[:3] != ['美股资产', '资产总览', '(美元)']:
            raise SyncError('资产总览币种或页面结构变化，原持仓保留。')
        fields = {}
        for field in CASH_FIELDS:
            indexes = [i for i, text in enumerate(texts) if text == field]
            if len(indexes) != 1 or indexes[0] + 1 >= len(texts):
                raise SyncError('美股资产的现金字段缺失或重复，原持仓保留。')
            fields[field] = texts[indexes[0] + 1]
        return {'panel': '美股资产', 'currency': 'USD', 'fields': fields, 'complete': True, 'stable': True}

    def cash(self, identity):
        if self.observe()[2] != identity:
            raise SyncError('读取期间账户发生变化，原持仓保留。')
        self.progress('正在读取交易 → 美股资产中的美元现金…')
        self.navigate('trade', page='personal')
        _, names, _ = self.observe('trade')
        if names.count('美股碎股资产') == 1 and '美股资产' not in names:
            self.action(lambda n: n == '美股碎股资产', page='trade')
            self.action(lambda n: n == '美股资产', page='trade')
        elif names.count('美股资产') != 1:
            raise SyncError('请将交易页的资产区域切换到“美股资产”，然后返回“我的”重试。')
        self.action(lambda n: n == '资产总览', page='trade')
        time.sleep(.7)
        first = self.cash_panel()
        time.sleep(.4)
        second = self.cash_panel()
        if parse_cash(first) != parse_cash(second):
            raise SyncError('读取期间美元现金发生变化，请重试；原持仓保留。')
        self.navigate('personal', page='trade')
        if self.observe()[2] != identity:
            raise SyncError('读取期间账户发生变化，原持仓保留。')
        return second

    def capture_cash(self):
        # Cash is independent of the selected holding group and its counters.
        # Authenticate the same account on both sides of the trade-page read.
        self.progress('正在核对盈立 SG 账户，准备读取美元现金…')
        _, names, identity = self.observe()
        versions = [n for n in names if re.fullmatch(r'V\d+\.\d+\.\d+', n)]
        cash = self.cash(identity)
        self.require_foreground()
        return {'region': 'sg', 'logged_in': True, 'identity': identity, 'refreshed': True,
                'version': versions[0] if len(versions) == 1 else '', 'cash': cash}

    def selected(self):
        _, names, identity = self.observe()
        matches = [(m.group(1), int(m.group(2))) for name in names
            if (m := re.fullmatch(r'(' + '|'.join(GROUPS) + r')\((\d+)\)', name))]
        if len(matches) != 1:
            raise SyncError('请将盈立停留在“我的”持仓页，暂不支持其他页面。')
        return matches[0][0], identity

    def menu(self):
        group, _ = self.selected()
        for attempt in range(10):
            _, names, _ = self.observe()
            counts = {}
            for name in names:
                match = re.fullmatch(r'(' + '|'.join(GROUPS + OTHER_GROUPS) + r') \((\d+)\)', name)
                if match:
                    counts[match[1]] = int(match[2])
            if len(counts) == 5:
                return counts
            if attempt == 0:
                self.action(lambda n: bool(re.fullmatch(re.escape(group) + r'\(\d+\)', n)))
            time.sleep(.2)
        raise SyncError('持仓分组菜单未完整展开。')

    def choose(self, group, menu_open=False):
        if not menu_open:
            self.menu()
        self.action(lambda n: bool(re.fullmatch(re.escape(group) + r' \(\d+\)', n)))
        for _ in range(20):
            if self.selected()[0] == group:
                return
            time.sleep(.1)
        raise SyncError('切换持仓分组未完成。')

    def table(self, group):
        from _ctypes import COMError
        for attempt in range(4):
            try:
                return self._table(group)
            except COMError:
                if attempt == 3:
                    raise SyncError('客户端正在刷新持仓，请稍候重试；原持仓保留。') from None
                time.sleep(.2)

    def _table(self, group):
        nodes, names, identity = self.observe()
        selected_counts = [int(m[1]) for n in names
            if (m := re.fullmatch(re.escape(group) + r'\((\d+)\)', n))]
        if len(selected_counts) != 1:
            raise SyncError('读取时持仓分组发生变化，请勿同时操作客户端。')
        reported_count = selected_counts[0]
        tables = [c for c in nodes if c.ControlTypeName == 'TableControl']
        if '暂无持仓' in names and not tables:
            return {'rows': [], 'empty_confirmed': True, 'identity': identity, 'reported_count': reported_count}
        if len(tables) != 4:
            raise SyncError('持仓表格未完整加载，或客户端结构变化。')
        def rows_of(table):
            return [c for c in self.nodes(table) if c.ControlTypeName == 'DataItemControl'
                    and c.GetChildren() and all(x.ControlTypeName == 'DataItemControl' for x in c.GetChildren())]
        matrices = [[[c.Name for c in row.GetChildren()] for row in rows_of(table)] for table in tables]
        if matrices[0] != [['操作', '股票名称']] or matrices[1] != [HEADERS]:
            raise SyncError('持仓表字段变化，已停止同步。')
        left, right = matrices[2:]
        if not left or len(left) != len(right) or any(len(r) != 2 for r in left) or any(len(r) != 9 for r in right):
            raise SyncError('股票名称与持仓明细行数不匹配。')
        rows = [{'name': a[1], 'cells': b} for a, b in zip(left, right)]
        # Every data row must exist in the accessibility tree, including scrolled rows.
        return {'headers': HEADERS, 'rows': rows, 'complete': True, 'identity': identity,
                'reported_count': reported_count}

    def capture(self):
        self.progress('正在核对客户端与持仓分组…')
        original, identity = self.selected()
        counts = self.menu()
        groups = {}
        try:
            for index, group in enumerate(GROUPS):
                self.progress(f'正在刷新并读取{group}（{index + 1}/2）…')
                self.choose(group, menu_open=index == 0)
                self.action(lambda n: n == '刷新')
                time.sleep(.7)
                first = self.table(group)
                time.sleep(.4)
                second = self.table(group)
                def stable_rows(table):
                    return [(r['name'], r['cells'][0], r['cells'][1], r['cells'][5], r['cells'][7]) for r in table['rows']]
                if (first['identity'] != identity or second['identity'] != identity
                        or first['reported_count'] != second['reported_count']
                        or stable_rows(first) != stable_rows(second)):
                    raise SyncError('读取期间账户或持仓发生变化，请重试。')
                groups[group] = second
            self.progress('正在核对持仓完整性并恢复原分组…')
            final_counts = self.menu()
            self.choose(original, menu_open=True)
            if final_counts != counts or self.selected()[1] != identity:
                raise SyncError('持仓分组数量或账户发生变化，请重试。')
        except Exception:
            # Avoid recovery clicks on an unexpected/login/changed-account screen.
            raise
        _, names, final_identity = self.observe()
        if final_identity != identity:
            raise SyncError('读取期间账户发生变化，原持仓保留。')
        self.require_foreground()
        versions = [n for n in names if re.fullmatch(r'V\d+\.\d+\.\d+', n)]
        return {'region': 'sg', 'logged_in': True, 'identity': identity, 'refreshed': True,
                'version': versions[0] if len(versions) == 1 else '', 'counts': counts, 'groups': groups}


def main():
    raise LegacyConnectorRetired()


if __name__ == '__main__':
    main()
