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


def test_custom_install_path_with_spaces_and_unicode(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.delenv('FOLIO_DATA_DIR', raising=False)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'profile'))
    custom_app = tmp_path / '我的软件' / 'Folio 持仓簿'
    exe = custom_app / 'Folio.exe'
    monkeypatch.setattr(sys, 'executable', str(exe))
    assert data_directory(custom_app / '_internal') == tmp_path / 'profile' / 'Folio' / 'data'
    assert worker_command('desktop-feedback') == [str(custom_app / 'Folio-worker.exe'), '--worker', 'desktop-feedback']
    assert startup_command(custom_app / '_internal') == f'"{exe}" --no-open'


def test_installer_script_enables_custom_install_directory():
    script = (Path(__file__).resolve().parents[1] / 'packaging' / 'installer.iss').read_text(encoding='utf-8')
    setup_section = script.split('[Setup]', 1)[1].split('\n[', 1)[0]
    directives = {
        line.split('=', 1)[0].strip(): line.split('=', 1)[1].strip()
        for line in setup_section.splitlines()
        if '=' in line and not line.lstrip().startswith(';')
    }
    assert directives['DefaultDirName'] == r'{localappdata}\Programs\Folio'
    assert directives['PrivilegesRequired'] == 'lowest'
    assert directives['DisableDirPage'] == 'no'
    assert directives['UsePreviousAppDir'] == 'yes'
    assert directives['AppendDefaultDirName'] == 'yes'
    for marker in (
        'chinesesimplified.DirDataNote=',
        'english.DirDataNote=',
        'chinesesimplified.DirRootError=',
        'english.DirRootError=',
        'chinesesimplified.DirDataConflictError=',
        'english.DirDataConflictError=',
        'chinesesimplified.DirNoWriteError=',
        'english.DirNoWriteError=',
        'chinesesimplified.DirMoveConfirm=',
        'english.DirMoveConfirm=',
        'function ValidateInstallDir(',
        'function NextButtonClick(',
        'function PrepareToInstall(',
        'procedure CurStepChanged(',
        'procedure CurUninstallStepChanged(',
    ):
        assert marker in script


def test_installer_cleanup_is_confined_to_retired_content_hashes(tmp_path):
    import runpy
    root = Path(__file__).resolve().parents[1] / 'packaging'
    generate = runpy.run_path(str(root / 'prepare.py'))['retired_assets']
    names = (root / 'retired-assets.txt').read_text(encoding='ascii').splitlines()
    assert names and len(names) == len(set(names))
    (tmp_path / names[0]).touch()
    directives = generate(names, tmp_path).splitlines()
    assert len(directives) == len(names) - 1
    assert all(line.startswith(r'Type: files; Name: "{app}\_internal\frontend\dist\assets' + chr(92))
               and names[0] not in line for line in directives)
    for bad in ('*', '../main-12345678.js', 'main.js', 'other-12345678.exe'):
        with pytest.raises(ValueError):
            generate([bad], tmp_path)
