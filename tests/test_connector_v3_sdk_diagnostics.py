"""Offline errors identify a phase/ordinal without printing developer source data."""
from contextlib import contextmanager
from copy import deepcopy
import errno
import json
from pathlib import Path
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

from backend.adapters.package import build_package, canonical, read_json
from backend.connector_v3 import scaffold, tooling
from backend.connector_v3.cli import main, report_error
from backend.connector_v3.package import inspect_package
from backend.connector_v3.sdk_errors import SdkError
from tests.test_connector_v3 import scripted

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / 'backend/connector_v3/examples/statement'
PRIVATE = 'SYNTHETIC-PRIVATE-DATA-NEVER-PRINT'


def package(fixture, *, wasm=None, tests=None):
    m = read_json((EXAMPLE / 'manifest.json').read_bytes()); m['id'] = 'dev.independent.diagnostics'
    tests = tests or {'tests/' + PRIVATE + '.json':fixture}
    m['tests'] = list(tests)
    files = {'manifest.json':canonical(m), 'connector.wasm':wasm or (EXAMPLE / 'connector.wasm').read_bytes(),
        **{name:canonical(value) for name, value in tests.items()}}
    return inspect_package(build_package(files, Ed25519PrivateKey.generate()))


def normal(): return read_json((EXAMPLE / 'tests/statement.json').read_bytes())


def printed(exc, capsys):
    report_error(exc); result = capsys.readouterr()
    assert not result.out and PRIVATE not in result.err
    lines = result.err.splitlines(); assert len(lines) == 2
    return json.loads(lines[0])['diagnostic'], lines[1]


@pytest.mark.parametrize('change', ['not_object','missing_context','missing_transcript','both_outcomes','bad_boolean','extra_key'])
def test_invalid_fixture_reports_ordinal_without_echoing_its_values(change, capsys):
    f = normal()
    if change == 'not_object': f = [PRIVATE]
    elif change == 'missing_context': f['context'] = PRIVATE
    elif change == 'missing_transcript': f.pop('transcript')
    elif change == 'both_outcomes': f['error'] = PRIVATE
    elif change == 'bad_boolean': f['browser_actions'] = PRIVATE
    else: f[PRIVATE] = PRIVATE
    with pytest.raises(SdkError) as caught: tooling.test_package(package(f))
    diagnostic, message = printed(caught.value, capsys)
    assert diagnostic == dict(stage='replay_fixture', reason='fixture', test_index=1, completed_operations=0)
    assert message.startswith('CONNECTOR_TEST')


def test_runtime_error_reports_actual_public_code_and_second_test_not_filename(capsys):
    f = dict(context=normal()['context'], transcript=[], error='INCOMPLETE')
    bad = deepcopy(f); bad['error'] = PRIVATE
    p = package(f, wasm=scripted({'error':{'code':'INCOMPLETE'}}),
        tests={'tests/normal.json':f, 'tests/' + PRIVATE + '.json':bad})
    with pytest.raises(SdkError) as caught: tooling.test_package(p)
    diagnostic, _ = printed(caught.value, capsys)
    assert diagnostic == dict(stage='replay_run', reason='runtime', test_index=2,
        completed_operations=0, runtime_code='INCOMPLETE')


@pytest.mark.parametrize('change,stage,reason', [('shape','replay_expected','shape'),
    ('result','replay_compare','result'), ('trailing','replay_compare','transcript'),
    ('expected_error','replay_compare','expected_error'), ('request','replay_run','runtime')])
def test_mismatches_report_completed_operations_without_source_or_expected_values(change, stage, reason, capsys):
    f = normal(); text = json.loads(f['transcript'][0]['response']['data']['text'])
    text['account'] = PRIVATE; text['private_note'] = PRIVATE
    f['transcript'][0]['response']['data']['text'] = json.dumps(text)
    f['expected']['identity']['value'] = PRIVATE
    if change == 'shape': f['expected'] = PRIVATE
    elif change == 'result':
        f['expected']['batches'][0]['holdings'][0]['value'] = '124.45'
        f['expected']['batches'][0]['totals']['CNY'] = '124.45'
    elif change == 'trailing': f['transcript'].append(deepcopy(f['transcript'][0]))
    elif change == 'expected_error': f.pop('expected'); f['error'] = 'INCOMPLETE'
    else: f['transcript'][0]['request']['spec']['format'] = PRIVATE
    with pytest.raises(SdkError) as caught: tooling.test_package(package(f))
    diagnostic, _ = printed(caught.value, capsys)
    assert diagnostic['stage'] == stage and diagnostic['reason'] == reason
    assert diagnostic['test_index'] == 1 and diagnostic['completed_operations'] == (0 if change == 'request' else 1)


def create(path):
    return scaffold.create_project(path, template='statement', package_id='dev.independent.diagnostics',
        name='Synthetic project', author='Independent Publisher')


@pytest.mark.parametrize('phase', ['assets','write','publish','cleanup'])
def test_project_io_diagnostic_is_sanitized_and_distinguishes_already_created_target(tmp_path, monkeypatch, capsys, phase):
    target = tmp_path / PRIVATE
    if phase == 'assets':
        read = Path.read_bytes
        def failed_read(path):
            if path.name == 'Cargo.lock': raise FileNotFoundError(errno.ENOENT, PRIVATE)
            return read(path)
        monkeypatch.setattr(Path, 'read_bytes', failed_read)
    elif phase == 'write':
        write = Path.write_bytes
        def failed_write(path, data):
            if path.name == 'connector.rs': raise PermissionError(errno.EACCES, PRIVATE)
            return write(path, data)
        monkeypatch.setattr(Path, 'write_bytes', failed_write)
    elif phase == 'publish':
        def failed_rename(*args):
            error = PermissionError(errno.EACCES, PRIVATE); error.winerror = 32
            raise error
        monkeypatch.setattr(Path, 'rename', failed_rename)
    else:
        @contextmanager
        def failed_cleanup(*, prefix, dir):
            own = Path(dir) / '.folio-project-synthetic'; own.mkdir()
            yield str(own)
            own.rmdir()  # Only this test's now-empty staging directory.
            raise PermissionError(errno.EACCES, PRIVATE)
        monkeypatch.setattr(scaffold, 'TemporaryDirectory', failed_cleanup)
    with pytest.raises(SdkError) as caught: create(target)
    diagnostic, _ = printed(caught.value, capsys)
    assert diagnostic['stage'] == 'project_' + phase and diagnostic['reason'] == 'io'
    assert diagnostic['errno'] == (errno.ENOENT if phase == 'assets' else errno.EACCES)
    assert diagnostic['created'] is (phase == 'cleanup')
    assert target.exists() is (phase == 'cleanup')
    if phase == 'cleanup': assert (target / 'manifest.json').is_file()
    if phase == 'publish': assert diagnostic['winerror'] == 32
    assert not list(tmp_path.glob('.folio-project-*'))


def test_metadata_fields_cannot_carry_unbounded_or_untrusted_values(capsys):
    exc = SdkError('TEST',stage=PRIVATE,reason={PRIVATE:PRIVATE},test_index=-1,completed_operations=1001,
        runtime_code={PRIVATE:PRIVATE},errno=True,winerror=65536,created=PRIVATE)
    diagnostic, _ = printed(exc.at_test(2), capsys)
    assert diagnostic == {'test_index':2}


def test_failed_pack_does_not_write_archive_or_print_key_paths(tmp_path, capsys):
    project = tmp_path / 'project'; project.mkdir(); f = normal(); f['expected'] = PRIVATE
    p = package(f); _, files = p.contents()
    for name, data in files.items():
        path = project / name; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(data)
    key = tmp_path / (PRIVATE + '.key')
    key.write_bytes(Ed25519PrivateKey.generate().private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption()))
    output = tmp_path / 'failed.folio-adapter'
    with pytest.raises(SdkError) as caught: main(['pack',str(project),'--key',str(key),'--output',str(output)])
    diagnostic, _ = printed(caught.value, capsys)
    assert diagnostic['stage'] == 'replay_expected' and diagnostic['test_index'] == 1
    assert not output.exists()


def test_real_module_cli_reports_existing_target_without_replacing_or_echoing_it(tmp_path):
    target = tmp_path / PRIVATE; target.mkdir(); sentinel = target / 'keep.txt'; sentinel.write_text('KEEP')
    result = subprocess.run([sys.executable,'-m','backend.connector_v3.cli','init',str(target),
        '--id','dev.independent.cli','--name','Synthetic'],cwd=ROOT,capture_output=True,encoding='utf-8',check=False)
    assert result.returncode == 1 and not result.stdout and PRIVATE not in result.stderr
    diagnostic = json.loads(result.stderr.splitlines()[0])['diagnostic']
    assert diagnostic == dict(stage='project_target',reason='target_exists',created=False)
    assert sentinel.read_text() == 'KEEP'


@pytest.mark.parametrize('winerror', [5,32,33])
def test_transient_windows_publish_denial_retries_without_rewriting_staged_assets(tmp_path, monkeypatch, winerror):
    target=tmp_path/'project'; original=Path.rename; sleep=scaffold.time.sleep; calls=[]; waits=[]
    def denied_twice(path, destination):
        calls.append(path)
        if len(calls)<=2:
            error=PermissionError(errno.EACCES,PRIVATE);error.winerror=winerror;raise error
        return original(path,destination)
    def wait(delay):
        waits.append(delay)
        sleep(delay)
    monkeypatch.setattr(Path,'rename',denied_twice);monkeypatch.setattr(scaffold.time,'sleep',wait)
    assert create(target)['development_only']
    # The real filesystem may add transient sharing denials after our two
    # injected failures. Preserve the retry bound, backoff and single stage.
    assert 3<=len(calls)<=6 and len(set(calls))==1
    assert waits==list(scaffold.PUBLISH_DELAYS[:len(calls)-1])
    assert (target/'manifest.json').exists() and not list(tmp_path.glob('.folio-project-*'))


def test_permanent_publish_denial_is_bounded_and_cleans_its_own_stage(tmp_path,monkeypatch,capsys):
    calls=[];waits=[]
    def denied(*args):
        calls.append(args);error=PermissionError(errno.EACCES,PRIVATE);error.winerror=5;raise error
    monkeypatch.setattr(Path,'rename',denied);monkeypatch.setattr(scaffold.time,'sleep',waits.append)
    with pytest.raises(SdkError) as caught:create(tmp_path/'project')
    diagnostic,_=printed(caught.value,capsys)
    assert diagnostic==dict(stage='project_publish',reason='io',errno=errno.EACCES,winerror=5,created=False,publish_attempts=6)
    assert len(calls)==6 and waits==list(scaffold.PUBLISH_DELAYS) and list(tmp_path.iterdir())==[]


def test_target_created_during_retry_is_preserved_without_another_rename(tmp_path,monkeypatch):
    target=tmp_path/'project';calls=[]
    def denied(*args):
        calls.append(args);error=PermissionError(errno.EACCES,PRIVATE);error.winerror=5;raise error
    def other_writer(delay):
        target.mkdir();(target/'keep.txt').write_text('KEEP')
    monkeypatch.setattr(Path,'rename',denied);monkeypatch.setattr(scaffold.time,'sleep',other_writer)
    with pytest.raises(SdkError) as caught:create(target)
    assert caught.value.code=='PACKAGE' and caught.value.diagnostic['reason']=='target_exists'
    assert len(calls)==1 and (target/'keep.txt').read_text()=='KEEP'
    assert list(target.iterdir())==[target/'keep.txt'] and not list(tmp_path.glob('.folio-project-*'))


@pytest.mark.parametrize('winerror',[None,112])
def test_unrelated_publish_error_is_reported_without_retry(tmp_path,monkeypatch,winerror):
    calls=[];waits=[]
    def denied(*args):
        calls.append(args);error=OSError(errno.ENOSPC,PRIVATE)
        if winerror is not None:error.winerror=winerror
        raise error
    monkeypatch.setattr(Path,'rename',denied);monkeypatch.setattr(scaffold.time,'sleep',waits.append)
    with pytest.raises(SdkError) as caught:create(tmp_path/'project')
    assert len(calls)==1 and not waits and caught.value.diagnostic['publish_attempts']==1
    assert list(tmp_path.iterdir())==[]
