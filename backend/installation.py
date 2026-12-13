"""Paths and child commands shared by source and frozen Windows distributions."""
import os
from pathlib import Path
import sys


class VaultStartupError(RuntimeError):
    """A vault recovery instruction that is safe to show in the launcher."""


def frozen():
    return bool(getattr(sys, 'frozen', False))


def data_directory(root: Path):
    override = os.environ.get('FOLIO_DATA_DIR')
    if override:
        return Path(override).expanduser().resolve()
    if frozen():
        local = os.environ.get('LOCALAPPDATA')
        if not local or not Path(local).is_absolute():
            raise RuntimeError('无法确定当前 Windows 用户的数据目录。')
        return Path(local) / 'Folio' / 'data'
    return root / 'data'


WORKERS = {
    'desktop-feedback': 'backend.desktop_feedback',
}


def worker_command(kind):
    module = WORKERS[kind]
    executable = Path(sys.executable)
    if frozen():
        return [str(executable.with_name('Folio-worker.exe')), '--worker', kind]
    if executable.name.lower() == 'pythonw.exe':
        executable = executable.with_name('python.exe')
    return [str(executable), '-m', module]
