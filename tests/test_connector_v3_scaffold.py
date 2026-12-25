"""Source scaffolding is bounded, offline, independent and never overwrites."""
import json
from pathlib import Path

import pytest

from backend.connector_v3.cli import main
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.sdk_errors import SdkError
from backend.connector_v3.scaffold import create_project, ROOT, TEMPLATES
from backend.connector_v3.schema import Manifest


def create(path, **changes):
    options = dict(template='statement', package_id='dev.independent.new',
        name='Independent synthetic project', author='Independent Publisher')
    options.update(changes)
    return create_project(path, **options)


@pytest.mark.parametrize('template', TEMPLATES)
def test_project_has_local_sdk_source_locked_dependencies_and_fixtures_only(tmp_path, template):
    project = tmp_path / 'new project'
    result = create_project(project, template=template, package_id='dev.independent.' + template,
        name='Independent synthetic project', author='Independent Publisher')
    m = Manifest.model_validate_json((project / 'manifest.json').read_bytes())
    assert result == dict(id=m.id, template=template, development_only=True)
    assert m.id == 'dev.independent.' + template and m.author == 'Independent Publisher'
    assert (project / 'connector.rs').read_bytes() == (ROOT / 'examples' / template / 'connector.rs').read_bytes()
    assert (project / '.folio-sdk/lib.rs').read_bytes() == (ROOT / 'sdk/lib.rs').read_bytes()
    assert 'path = ".folio-sdk"' in (project / 'Cargo.toml').read_text()
    assert b'folio-connector-example' in (project / 'Cargo.lock').read_bytes()
    assert all((project / test).is_file() for test in m.tests)
    assert not (project / 'connector.wasm').exists() and not (project / 'target').exists()
    assert not list(project.rglob('*.key')) and not list(project.rglob('*.py'))
    assert (project / 'source.html').exists() is (template == 'browser')
    assert 'MIT License' in (project / 'LICENSE').read_text()
    assert 'cannot write portfolio records' in (project / 'README.md').read_text()
    assert not list(tmp_path.glob('.folio-project-*'))


@pytest.mark.parametrize('package_id', ['org.folio.independent', 'invalid id', '../escape', ''])
def test_invalid_or_reserved_platform_never_creates_project(tmp_path, package_id):
    project = tmp_path / 'new'
    with pytest.raises((ConnectorError, ValueError)):
        create_project(project, template='statement', package_id=package_id, name='Synthetic', author='Publisher')
    assert not project.exists() and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('existing', ['empty', 'populated', 'file'])
def test_existing_target_is_never_replaced(tmp_path, existing):
    project = tmp_path / 'keep'
    if existing == 'file': project.write_text('KEEP')
    else:
        project.mkdir()
        if existing == 'populated': (project / 'keep.txt').write_text('KEEP')
    before = [(str(p.relative_to(tmp_path)), p.read_bytes()) for p in tmp_path.rglob('*') if p.is_file()]
    with pytest.raises(ConnectorError, match='PACKAGE'): create(project)
    assert [(str(p.relative_to(tmp_path)), p.read_bytes()) for p in tmp_path.rglob('*') if p.is_file()] == before
    assert not list(tmp_path.glob('.folio-project-*'))


def test_cli_creates_source_without_generating_signing_authority(tmp_path, capsys):
    project = tmp_path / 'cli'
    main(['init', str(project), '--id', 'dev.thirdparty.cli', '--name', '合成第三方项目'])
    assert json.loads(capsys.readouterr().out) == dict(id='dev.thirdparty.cli', template='statement', development_only=True)
    assert not list(project.rglob('*.key'))


def test_staging_failure_leaves_no_partial_project_or_temporary_directory(tmp_path, monkeypatch):
    project = tmp_path / 'new'
    write = Path.write_bytes
    def failing(path, data):
        if path.name == 'connector.rs': raise OSError('synthetic write failure')
        return write(path, data)
    monkeypatch.setattr(Path, 'write_bytes', failing)
    with pytest.raises(SdkError) as caught: create(project)
    assert caught.value.diagnostic == dict(stage='project_write',reason='io',created=False)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('template', TEMPLATES)
def test_every_template_packs_and_validates_with_compiled_example_wasm(tmp_path, template, capsys):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    project = tmp_path / f'proj-{template}'
    create_project(project, template=template, package_id='dev.independent.' + template,
        name='Synthetic ' + template, author='Independent Publisher')
    (project / 'connector.wasm').write_bytes((ROOT / 'examples' / template / 'connector.wasm').read_bytes())
    key = tmp_path / f'{template}.key'
    key.write_bytes(Ed25519PrivateKey.generate().private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))
    archive = tmp_path / f'{template}.folio-adapter'
    main(['pack', str(project), '--key', str(key), '--output', str(archive)])
    assert archive.is_file()
    capsys.readouterr()
    main(['validate', str(archive)])
    validated = json.loads(capsys.readouterr().out)
    assert validated['id'] == 'dev.independent.' + template and validated['development_only']
