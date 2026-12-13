"""Installer isolation and worker launch paths; no real credentials or registry edits."""
from pathlib import Path
import sys

import pytest

from backend.installation import data_directory, worker_command
from backend.windows import startup_command


def test_source_paths_and_console_child(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    monkeypatch.delenv('FOLIO_DATA_DIR', raising=False)
    monkeypatch.setattr(sys, 'executable', str(tmp_path / '.venv/Scripts/pythonw.exe'))
    assert data_directory(tmp_path) == tmp_path / 'data'
    assert worker_command('desktop-feedback') == [str(tmp_path / '.venv/Scripts/python.exe'), '-m', 'backend.desktop_feedback']
    with pytest.raises(KeyError):worker_command('desktop-reader')
    assert 'run.py' in startup_command(tmp_path)


def test_installed_paths_do_not_store_data_inside_application(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.delenv('FOLIO_DATA_DIR', raising=False)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    exe = tmp_path / 'Programs/Folio/Folio.exe'
    monkeypatch.setattr(sys, 'executable', str(exe))
    assert data_directory(tmp_path / 'unwritable-app') == tmp_path / 'profile/Folio/data'
    assert worker_command('desktop-feedback') == [str(exe.with_name('Folio-worker.exe')), '--worker', 'desktop-feedback']
    assert startup_command(tmp_path) == f'"{exe}" --no-open'


def test_data_override_and_missing_user_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    monkeypatch.delenv('FOLIO_DATA_DIR', raising=False)
    with pytest.raises(RuntimeError):
        data_directory(tmp_path)
    monkeypatch.setenv('FOLIO_DATA_DIR', str(tmp_path / 'isolated-data'))
    assert data_directory(tmp_path) == (tmp_path / 'isolated-data').resolve()
    with pytest.raises(KeyError):
        worker_command('arbitrary-module')
