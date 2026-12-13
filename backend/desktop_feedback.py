"""Local, non-activating status panel; no holdings or account identifiers enter it."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from .installation import worker_command
from .browser_return import capture_return_window, capture_return_target, return_to_portfolio


class SilentNotice:
    def update(self, message):
        pass

    def finish(self, state, message):
        pass

    def close(self):
        pass


class DesktopNotice(SilentNotice):
    def __init__(self, url, kind, notify=None, *, platform='桌面读取', source_kind='desktop'):
        self.notify = notify
        self.platform = str(platform).replace('\n',' ').replace('\r',' ')[:100]
        return_window = capture_return_window()
        self.process = subprocess.Popen(worker_command('desktop-feedback'),
            cwd=Path(__file__).resolve().parents[1], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self._send({'url': url, 'kind': kind, 'platform': self.platform, 'return_window': return_window,
                    'source_kind': 'browser' if source_kind == 'browser' else 'desktop'})

    def _send(self, event):
        try:
            if self.process.poll() is None and not self.process.stdin.closed:
                self.process.stdin.write((json.dumps(event, ensure_ascii=False) + '\n').encode('utf-8'))
                self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # A dismissed panel must never change the outcome of a sync.

    def update(self, message):
        self._send({'state': 'running', 'message': message})

    def finish(self, state, message):
        self._send({'state': state, 'message': message})
        try:
            self.process.stdin.close()
            if self.notify:
                self.notify(message, self.platform + ' · ' + {'success': '同步完成', 'ready': '预览就绪',
                    'waiting': '读取已停止', 'cancelled': '已取消'}.get(state, '同步未完成'))
        except Exception:
            pass

    def close(self):
        try:
            self._send({'state': 'close'})
            self.process.stdin.close()
            self.process.wait(timeout=1)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()


class NoticeFactory:
    def __init__(self, url='http://127.0.0.1:8765/', notify=None):
        self.url, self.notify = url, notify
        self.current = SilentNotice()
        self.lock = threading.Lock()

    def __call__(self, kind, *, platform=None, source_kind='desktop'):
        with self.lock:
            self.current.close()
            try:
                kwargs={'platform':platform} if platform is not None else {}
                if source_kind == 'browser':kwargs['source_kind']='browser'
                self.current = DesktopNotice(self.url, kind, self.notify, **kwargs) if os.name == 'nt' else SilentNotice()
            except Exception:
                self.current = SilentNotice()
            return self.current

    def close(self):
        with self.lock:
            self.current.close()


def configure_dpi(user):
    """Fix the coordinate space before Tk, monitor queries or UIA imports.

    uiautomation sets process DPI awareness on import. Loading it in the tab
    lookup thread used to race GetMonitorInfo/Tk, mixing virtual and physical
    coordinates. A frozen launcher may already have a manifest DPI default;
    in that case configure the window-owning thread instead.
    """
    import ctypes
    from ctypes import wintypes
    try:
        user.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user.SetProcessDpiAwarenessContext(-4):  # PER_MONITOR_AWARE_V2
            return
    except AttributeError:
        pass
    try:
        user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        for context in (-4, -3):  # Windows 10 before Creators Update: V1
            if user.SetThreadDpiAwarenessContext(context):
                return
    except AttributeError:
        pass
    user.SetProcessDPIAware()  # Older Windows; also prevents UIA changing it later.


def notice_position(work, width, height, margin):
    """Work-area coordinates include monitor origin and exclude the taskbar."""
    return (max(work.left, work.right - width - margin),
            max(work.top, work.bottom - height - margin))


def main():
    import ctypes
    from ctypes import wintypes
    import queue
    import time
    import tkinter as tk
    from tkinter import ttk
    from urllib.parse import urlsplit

    header = json.loads(sys.stdin.buffer.readline(8192))
    platform = str(header.get('platform','桌面读取')).replace('\n',' ').replace('\r',' ')[:100]
    browser_read = header.get('source_kind') == 'browser'
    url = header.get('url', '')
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1') or parsed.username or parsed.password:
        return
    user = ctypes.WinDLL('user32', use_last_error=True)
    configure_dpi(user)
    events = queue.Queue()
    return_target = {'window': header.get('return_window', 0)}
    def remember_tab():
        # Keep browser accessibility calls outside the sync process and Tk loop.
        events.put({'state': 'origin', 'target': capture_return_target(url, header.get('return_window', 0))})
    threading.Thread(target=remember_tab, daemon=True).start()
    def receive():
        try:
            for line in sys.stdin.buffer:
                events.put(json.loads(line))
        finally:
            events.put({'state': 'eof'})
    threading.Thread(target=receive, daemon=True).start()

    # The launcher may itself run inside another desktop app; use our own taskbar identity.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Folio.DesktopSync')
    user.GetParent.argtypes, user.GetParent.restype = [wintypes.HWND], wintypes.HWND
    user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user.GetForegroundWindow.restype = wintypes.HWND
    user.MonitorFromWindow.argtypes, user.MonitorFromWindow.restype = [wintypes.HWND, wintypes.DWORD], wintypes.HANDLE
    class MonitorInfo(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT), ('work', wintypes.RECT), ('flags', wintypes.DWORD)]
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    monitor_handle = user.MonitorFromWindow(user.GetForegroundWindow(), 2)
    monitor = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    if not user.GetMonitorInfoW(monitor_handle, ctypes.byref(monitor)):
        return  # Do not display a misplaced panel if the work area is unavailable.

    root = tk.Tk()
    root.withdraw()
    root.title('持仓簿 · ' + platform + '同步状态')
    root.overrideredirect(True)
    dpi = root.winfo_fpixels('1i')
    try:
        shcore = ctypes.WinDLL('shcore')
        shcore.GetDpiForMonitor.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
        dx, dy = wintypes.UINT(), wintypes.UINT()
        if shcore.GetDpiForMonitor(monitor_handle, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
            dpi = dx.value
    except (AttributeError, OSError):
        pass
    root.tk.call('tk', 'scaling', dpi / 72)
    def px(value):
        return round(value * dpi / 96)
    width, height, margin = px(420), px(310), px(20)
    root.geometry(f'{width}x{height}')
    root.resizable(False, False)
    root.configure(bg='#43d6e9', padx=px(2), pady=px(2))
    frame = tk.Frame(root, bg='#131c50', padx=px(20), pady=px(16))
    frame.pack(fill='both', expand=True)
    title = tk.Label(frame, text=platform+' · 正在读取', bg='#131c50', fg='#ffffff', font=('Microsoft YaHei UI', 12, 'bold'), anchor='w', wraplength=px(360), height=2)
    title.pack(fill='x')
    message = tk.Label(frame, text='正在准备独立登录窗口…' if browser_read else '正在准备客户端…', wraplength=px(360), height=4, justify='left', anchor='w', bg='#131c50', fg='#c3d2ef', font=('Microsoft YaHei UI', 10))
    message.pack(fill='x', pady=(px(10), px(8)))
    bar = ttk.Progressbar(frame, mode='indeterminate')
    bar.pack(fill='x', pady=(0, px(8)))
    bar.start(30)
    running_hint = '请完成扫码或登录，读取期间暂勿关闭登录窗口。' if browser_read else '读取时请保持目标软件在前台。切换应用将停止本次读取。'
    detail = tk.Label(frame, text=running_hint, wraplength=px(360),
        justify='left', bg='#131c50', fg='#9cabcd', font=('Microsoft YaHei UI', 9))
    detail.pack(fill='x')
    buttons = tk.Frame(frame, bg='#131c50')
    buttons.pack(fill='x', pady=(px(12), 0))
    def return_to_app():
        back.configure(state='disabled')
        detail.configure(text='正在返回已打开的持仓簿…')
        def activate():
            events.put({'state': 'return', 'ok': return_to_portfolio(url, dict(return_target))})
        threading.Thread(target=activate, daemon=True).start()
    back = tk.Button(buttons, text='返回持仓簿查看', command=return_to_app, state='disabled',
        bg='#43d6e9', fg='#122049', relief='flat', padx=px(12), pady=px(5))
    back.pack(side='left')
    tk.Button(buttons, text='隐藏提示', command=root.destroy, bg='#243267', fg='#dfeafa', relief='flat', padx=px(12), pady=px(5)).pack(side='right')
    root.update_idletasks()
    hwnd = user.GetParent(root.winfo_id()) or root.winfo_id()
    style = user.GetWindowLongW(hwnd, -20)
    user.SetWindowLongW(hwnd, -20, (style | 0x08000000 | 0x40000) & ~0x80)  # NOACTIVATE / APPWINDOW
    def anchor():
        if not user.GetMonitorInfoW(monitor_handle, ctypes.byref(monitor)):
            return
        x, y = notice_position(monitor.work, width, height, margin)
        rect = wintypes.RECT()
        user.GetWindowRect(hwnd, ctypes.byref(rect))
        if (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top) != (x, y, width, height):
            user.SetWindowPos(hwnd, -1, x, y, width, height, 0x10 | 0x40)  # NOACTIVATE / SHOWWINDOW
    # Map Tk's content only after NOACTIVATE is installed on its native wrapper.
    root.deiconify()
    root.update_idletasks()
    # Never call focus_set(), lift() or restore another app's focus on completion.
    anchor()
    completed, started = False, time.monotonic()

    def finish(state, text):
        nonlocal completed
        completed = True
        bar.stop()
        bar.pack_forget()
        title.configure(text=platform+' · ' + {'success': '同步完成', 'ready': '预览就绪 · 尚未保存',
            'waiting': '读取已停止', 'cancelled': '已取消'}.get(state, '同步未完成'),
            fg='#67e3bc' if state in ('success', 'ready') else '#ffca86')
        message.configure(text=text)
        detail.configure(text='请返回持仓簿查看结果；此提示可手动关闭。' if browser_read else '结果保留在持仓簿中；此提示将在 30 秒后关闭。')
        back.configure(state='normal')
        if not browser_read:root.after(30000, root.destroy)

    def poll():
        anchor()  # Keep the corner after Tk relayout or taskbar/work-area changes.
        while not events.empty():
            event = events.get_nowait()
            state = event.get('state')
            if state == 'origin':
                return_target.update(event['target'])
                continue
            if state == 'return':
                if event['ok']:
                    root.destroy()
                    return
                back.configure(state='normal')
                detail.configure(text='暂时无法切换，请在浏览器中选择持仓簿标签页，或点击重试。')
                continue
            if state == 'close':
                root.destroy()
                return
            if state == 'eof':
                if not completed:
                    finish('error', '连接已中断，请回到持仓簿核对本次结果。')
            elif state == 'running' and not completed:
                message.configure(text=event['message'])
            elif state not in ('running', 'eof') and not completed:
                finish(state, event.get('message', '请返回持仓簿查看结果。'))
        if not completed:
            elapsed = int(time.monotonic() - started)
            detail.configure(text=running_hint + f'\n已用时 {elapsed//60}:{elapsed%60:02d}')
            # Only a host terminal event or broken IPC can declare the outcome.
            # A slow acquisition is not itself proof that reading has stopped.
        root.after(100, poll)
    root.after(100, poll)
    root.mainloop()


if __name__ == '__main__':
    main()
