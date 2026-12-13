import os
from pathlib import Path
import sys
from .installation import frozen

RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
VALUE_NAME = 'FolioLocalPortfolio'


def foreground_window():
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL('user32')
    user.GetForegroundWindow.restype = wintypes.HWND
    return user.GetForegroundWindow()


def process_path(pid):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ''
    try:
        path, length = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        return path.value if kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)) else ''
    finally:
        kernel.CloseHandle(handle)


def startup_command(root: Path):
    if frozen():
        return f'"{Path(sys.executable).with_name("Folio.exe")}" --no-open'
    return f'"{root / ".venv/Scripts/pythonw.exe"}" "{root / "run.py"}" --no-open'


def autostart_enabled(root: Path):
    if os.name != 'nt':
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, VALUE_NAME)[0] == startup_command(root)
    except OSError:
        return False


def set_autostart(root: Path, enabled: bool):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, startup_command(root))
        else:
            try:
                if winreg.QueryValueEx(key, VALUE_NAME)[0] == startup_command(root):
                    winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
