"""Exercise the real source scripts in fresh PowerShell processes with offline tool doubles."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest


ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = shutil.which('powershell.exe')
PWSH = shutil.which('pwsh.exe') or shutil.which('pwsh')
pytestmark = pytest.mark.skipif(os.name != 'nt' or not POWERSHELL, reason='Windows source launcher')


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "Folio source's space"
    (root / 'scripts').mkdir(parents=True)
    (root / 'frontend/src').mkdir(parents=True)
    for name in ('启动持仓簿.cmd', 'start.ps1', 'setup.ps1', 'scripts/source-environment.ps1'):
        shutil.copyfile(ROOT / name, root / name)
    (tmp_path / 'launcher-harness.ps1').write_text(HARNESS, encoding='utf-8-sig')
    (root / 'requirements.lock.txt').write_text('synthetic==1\n')
    (root / 'frontend/package.json').write_text('{}')
    (root / 'frontend/package-lock.json').write_text('{}')
    (root / 'frontend/src/main.tsx').write_text('synthetic source')
    # Only the temporary test venv's "python -m pip" sees this offline module.
    (root / 'pip.py').write_text("""import os, sys
from pathlib import Path
with Path('calls.txt').open('a') as log:
    print('pip ' + ('install' if 'install' in sys.argv else 'check'), file=log)
sys.exit(int(os.environ['FOLIO_TEST_FAIL_PIP']))
""")
    return root


HARNESS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Get-Command {
    param($Name, $ErrorAction)
    if ($Name -eq $env:FOLIO_TEST_MISSING) { return $null }
    if ($Name -eq 'custom-python') { return @{ Source = 'Test-Python' } }
    Microsoft.PowerShell.Core\Get-Command $Name -ErrorAction SilentlyContinue
}
function Test-Python {
    if ($args[0] -eq '-m') { & $env:FOLIO_TEST_PYTHON -m venv --without-pip .venv }
    else { $global:LASTEXITCODE = 0 }
}
function node { $global:LASTEXITCODE = 0 }
function npm.cmd {
    Add-Content ../calls.txt ('npm ' + ($args -join ' '))
    if ($args[0] -eq 'ci') {
        $null = New-Item node_modules/.bin -Force -ItemType Directory
        foreach ($name in 'vite.cmd','tsc.cmd') { Set-Content "node_modules/.bin/$name" 'test' }
    } else {
        if ($env:FOLIO_TEST_FAIL_BUILD -eq '1') { $global:LASTEXITCODE = 1; return }
        $null = New-Item dist -Force -ItemType Directory
        Set-Content dist/index.html '<html>synthetic</html>'
    }
    $global:LASTEXITCODE = 0
}
function Start-Process {
    param($FilePath, $ArgumentList, $WorkingDirectory, $WindowStyle)
    @{ file = $FilePath; arguments = $ArgumentList; directory = $WorkingDirectory; style = $WindowStyle } |
        ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $WorkingDirectory 'launch.json')
}
$global:LASTEXITCODE = 0
& (Join-Path $env:FOLIO_TEST_ROOT $env:FOLIO_TEST_SCRIPT) -Python 'custom-python'
exit $LASTEXITCODE
"""


def launch(root, *, fail_pip=False, fail_build=False, missing='', host=POWERSHELL, script='start.ps1'):
    harness = root.parent / 'launcher-harness.ps1'
    env = dict(os.environ, FOLIO_TEST_ROOT=str(root), FOLIO_TEST_PYTHON=sys.executable,
               FOLIO_TEST_FAIL_PIP=str(int(fail_pip)), FOLIO_TEST_FAIL_BUILD=str(int(fail_build)),
               FOLIO_TEST_MISSING=missing, FOLIO_TEST_SCRIPT=script)
    return subprocess.run([host, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(harness)],
                          cwd=root.parent, env=env, capture_output=True, encoding='utf-8', errors='replace', timeout=45)


def successful(root, **kwargs):
    result = launch(root, **kwargs)
    assert result.returncode == 0, result.stdout + result.stderr


def calls(root):
    return (root / 'calls.txt').read_text().splitlines()


PIP = ['pip install', 'pip check']
NPM = ['npm ci --no-fund', 'npm run build']


def test_fresh_clone_prepares_once_then_starts_offline_with_quoted_paths(project):
    successful(project)
    assert calls(project) == PIP + NPM
    called = json.loads((project / 'launch.json').read_text(encoding='utf-8-sig'))
    assert called == {'file': str(project / '.venv/Scripts/pythonw.exe'),
                      'arguments': '"' + str(project / 'run.py') + '"',
                      'directory': str(project), 'style': 'Hidden'}
    successful(project, fail_pip=True, missing='node')
    assert calls(project) == PIP + NPM


@pytest.mark.parametrize(('changed', 'extra'), [
    ('requirements.lock.txt', PIP), ('frontend/package-lock.json', NPM),
    ('frontend/package.json', NPM), ('frontend/src/main.tsx', NPM[1:]), ('frontend/vite.config.ts', NPM[1:]),
])
def test_changes_only_refresh_affected_steps(project, changed, extra):
    successful(project)
    (project / changed).write_text('changed input')
    successful(project)
    assert calls(project) == PIP + NPM + extra
    successful(project, fail_pip=True, missing='node')
    assert calls(project) == PIP + NPM + extra


@pytest.mark.parametrize(('missing', 'extra'), [
    ('.venv/Scripts/python.exe', PIP), ('.venv/Scripts/pythonw.exe', PIP),
    ('frontend/dist/index.html', NPM[1:]), ('.venv/folio-source-ready.json', PIP + NPM),
])
def test_incomplete_setup_is_repaired(project, missing, extra):
    successful(project)
    (project / missing).unlink()
    successful(project)
    assert calls(project) == PIP + NPM + extra


def test_dependency_tools_only_needed_for_build_and_manual_setup_is_full(project):
    successful(project)
    shutil.rmtree(project / 'frontend/node_modules')
    successful(project, missing='node')
    assert calls(project) == PIP + NPM
    (project / 'frontend/dist/index.html').unlink()
    successful(project)
    assert calls(project) == PIP + NPM + NPM
    successful(project, script='setup.ps1')
    assert calls(project) == PIP + NPM + NPM + PIP + NPM


@pytest.mark.parametrize('failure', ['fail_pip', 'fail_build'])
def test_failed_setup_never_launches_and_can_be_retried(project, failure):
    result = launch(project, **{failure: True})
    assert result.returncode == 1 and 'Folio could not start:' in result.stdout
    assert 'CategoryInfo' not in result.stdout + result.stderr
    assert not (project / 'launch.json').exists()
    assert not (project / '.venv/folio-source-ready.json').exists()
    successful(project)


@pytest.mark.parametrize('marker', ['{incomplete', '{"schema":1,"fingerprint":"stale"}'])
def test_invalid_ready_marker_requires_repair(project, marker):
    successful(project)
    (project / '.venv/folio-source-ready.json').write_text(marker)
    successful(project)
    assert calls(project) == (PIP + NPM) * 2


@pytest.mark.parametrize('missing', ['custom-python', 'node'])
def test_missing_prerequisite_is_explained_without_launching(project, missing):
    result = launch(project, missing=missing)
    assert result.returncode == 1
    assert ('Python 3.12+' if missing == 'custom-python' else 'Node.js 22.18+') in result.stdout
    assert not (project / 'launch.json').exists()


def test_matching_windows_powershell_legacy_receipt_migrates_offline(project):
    successful(project)
    # Windows PowerShell 5.1 sorts package.json before package-lock.json.
    names = ['frontend/package.json', 'frontend/package-lock.json', 'frontend/src/main.tsx', 'requirements.lock.txt']
    lines = ['/' + n + ':' + hashlib.sha256((project / n).read_bytes()).hexdigest().upper() for n in names]
    legacy = hashlib.sha256('\n'.join(lines).encode()).hexdigest().upper()
    marker = project / '.venv/folio-source-ready.json'
    marker.write_text(json.dumps({'schema': 1, 'fingerprint': legacy}))
    successful(project, missing='node', fail_pip=True)
    assert json.loads(marker.read_text())['schema'] == 2
    assert calls(project) == PIP + NPM


@pytest.mark.skipif(not PWSH, reason='PowerShell 7 unavailable')
@pytest.mark.parametrize('hosts', [(POWERSHELL, PWSH), (PWSH, POWERSHELL)])
def test_switching_powershell_hosts_reuses_prepared_environment(project, hosts):
    successful(project, host=hosts[0])
    successful(project, host=hosts[1], missing='node', fail_pip=True)
    assert calls(project) == PIP + NPM


def test_simultaneous_launchers_prepare_once(project):
    # Exercise only setup so the test's launch.json writer cannot race.
    (project / 'prepare.ps1').write_text(
        "param($Python)\n& (Join-Path $PSScriptRoot 'setup.ps1') -Python $Python -IfNeeded\n")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: launch(project, script='prepare.ps1'), range(2)))
    assert all(r.returncode == 0 for r in results), [(r.stdout, r.stderr) for r in results]
    assert calls(project) == PIP + NPM


def test_batch_entry_runs_prepared_project_without_node_or_system_python(project):
    successful(project)
    (project / 'run.py').write_text("from pathlib import Path\nPath('started.txt').write_text('started')\n")
    system = Path(os.environ['SystemRoot']) / 'System32'
    env = dict(os.environ, PATH=os.pathsep.join(map(str, (system, system / 'WindowsPowerShell/v1.0'))))
    result = subprocess.run([str(project / '启动持仓簿.cmd')], cwd=project.parent, env=env, input=b'\n',
                            capture_output=True, timeout=20)
    assert b'Folio is starting' in result.stdout and result.returncode == 0, result.stdout + result.stderr
    for _ in range(100):
        if (project / 'started.txt').exists():
            break
        time.sleep(.05)
    assert (project / 'started.txt').read_text() == 'started'
    assert calls(project) == PIP + NPM
