"""A recorded external digest detects host, manifest and runtime changes."""
import json
from pathlib import Path

import pytest

from tests.fixtures.connector_lab import freeze_host
from tests.fixtures.connector_lab.freeze_host import MANIFEST,digest,sha,verify


@pytest.fixture
def frozen(tmp_path):
    root=tmp_path/'host';root.mkdir();source=root/'backend/app.py';source.parent.mkdir();source.write_bytes(b'# synthetic host\n')
    runtime=tmp_path/'runtime';runtime.mkdir();dependency=runtime/'dependency.py';dependency.write_bytes(b'# dependency\n')
    binary=tmp_path/'python.exe';binary.write_bytes(b'SYNTHETIC-EXECUTABLE-NOT-RUN')
    runner=tmp_path/'runner.py';runner.write_bytes(b'# runner\n')
    files={'backend/app.py':sha(source)};deps={'site/dependency.py':sha(dependency)}
    value=dict(kind='source-development-build',git_commit='synthetic',host_files=files,host_digest=digest(files),
        runtime_roots={'site':str(runtime)},runtime_files=deps,runtime_digest=digest(deps),binaries={str(binary):sha(binary)},
        runner=str(runner),runner_sha256=sha(runner),verifier_sha256=sha(Path(freeze_host.__file__)),capabilities=['workflow.v1'])
    (root/MANIFEST).write_text(json.dumps(value),encoding='utf-8')
    return root,sha(root/MANIFEST),runtime,binary,runner


def test_original_host_and_runtime_verify_against_external_registration(frozen):
    root,recorded,*_=frozen
    result=verify(root,expected_manifest=recorded)
    assert result['verified'] and result['host_files']==1 and result['runtime_files']==1


@pytest.mark.parametrize('change',['host','extra','runtime','binary','runner','manifest'])
def test_actual_byte_or_manifest_changes_are_rejected(frozen,change):
    root,recorded,runtime,binary,runner=frozen
    if change=='host':(root/'backend/app.py').write_bytes(b'changed')
    elif change=='extra':(root/'backend/FROZEN_HOST.json').write_text('{}')
    elif change=='runtime':(runtime/'dependency.py').write_bytes(b'changed')
    elif change=='binary':binary.write_bytes(b'changed')
    elif change=='runner':runner.write_bytes(b'changed')
    else:
        value=json.loads((root/MANIFEST).read_text());value['git_commit']='other'
        (root/MANIFEST).write_text(json.dumps(value))
    with pytest.raises(ValueError,match='changed'):verify(root,expected_manifest=recorded)


def test_runtime_file_addition_cannot_hide_behind_an_unchanged_version(frozen):
    root,recorded,runtime,*_=frozen
    (runtime/'injected.py').write_bytes(b'# additional executable input\n')
    with pytest.raises(ValueError,match='runtime_files'):verify(root,expected_manifest=recorded)


def test_verifier_is_part_of_the_registered_experiment_inputs(frozen):
    root,*_=frozen;value=json.loads((root/MANIFEST).read_text());value['verifier_sha256']='0'*64
    (root/MANIFEST).write_text(json.dumps(value))
    with pytest.raises(ValueError,match='verifier'):verify(root,expected_manifest=sha(root/MANIFEST))
