"""Developer comparison never discloses manifest values or grants authority."""
from copy import deepcopy
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3.cli import main
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import inspect_package,permission_digest
from backend.connector_v3.sdk_compare import compare_packages
from tests.test_connector_v3 import scripted

ROOT=Path(__file__).parents[1]/'backend/connector_v3'
PRIVATE='SYNTHETIC-PRIVATE-CONTENT-NEVER-PRINT'


@pytest.fixture
def packages():
    key=Ed25519PrivateKey.generate();m=read_json((ROOT/'examples/statement/manifest.json').read_bytes())
    m['id']='dev.independent.compare';m['tests']=['tests/synthetic.json']
    wasm=scripted({'error':{'code':'INCOMPLETE'}})
    def signed(*,edit=None,publisher=key,binary=wasm):
        raw=deepcopy(m)
        if edit:edit(raw)
        return inspect_package(build_package({'manifest.json':canonical(raw),'connector.wasm':binary,'tests/synthetic.json':b'{}'},publisher))
    return signed


def test_identical_archive_has_no_authorization_or_version_change(packages):
    p=packages();result=compare_packages(p,p)
    assert result['same_platform'] and not result['publisher_changed'] and not result['permissions_changed']
    assert result['changed_sections']==[] and not result['binary_changed'] and not result['same_version_conflict']
    assert result['version_change']=='same' and result['version_compatible']


def test_binary_only_upgrade_keeps_permissions_but_binds_new_digest(packages):
    old=packages();new=packages(edit=lambda m:m.update(version='0.2.0',changes=PRIVATE),binary=scripted({'error':{'code':'SOURCE_CHANGED'}}))
    result=compare_packages(old,new)
    assert result['version_change']=='upgrade' and result['binary_changed'] and result['changed_sections']==[]
    assert not result['permissions_changed'] and result['previous']['digest']!=result['candidate']['digest']
    assert PRIVATE not in canonical(result).decode()


@pytest.mark.parametrize('section',['operations','methods','scopes','name','author'])
def test_authorization_changes_report_only_section_names_not_values(packages,section):
    def edit(m):
        m['version']='0.2.0'
        if section=='operations':m['operations']['statement']['purpose']=PRIVATE
        elif section=='methods':m['methods']['file']['label']=PRIVATE
        elif section=='scopes':m['scopes']['holdings']['description']=PRIVATE
        else:m[section]=PRIVATE
    result=compare_packages(packages(),packages(edit=edit))
    assert result['permissions_changed'] and result['changed_sections']==[section]
    assert PRIVATE not in canonical(result).decode()


def test_publisher_rotation_is_separate_from_permission_changes(packages):
    result=compare_packages(packages(),packages(publisher=Ed25519PrivateKey.generate()))
    assert result['publisher_changed'] and not result['permissions_changed'] and result['same_version_conflict']


def test_platform_difference_is_not_reported_as_an_in_place_version_conflict(packages):
    result=compare_packages(packages(),packages(edit=lambda m:m.update(id='dev.another.platform')))
    assert not result['same_platform'] and not result['same_version_conflict'] and result['changed_sections']==['id']


def test_capability_and_minimum_version_changes_do_not_claim_available_drivers(packages):
    def edit(m):m['required_host_capabilities'].append('future.capability.v1');m['min_app']='0.6.0';m['version']='0.2.0'
    # Model a package that requires a newer host, independent of the current build.
    result=compare_packages(packages(),packages(edit=edit),host_version='0.5.4')
    assert result['capability_changes']==dict(added=1,removed=0) and not result['version_compatible']
    assert result['changed_sections']==['min_app','required_host_capabilities']
    assert 'compatible' not in result


def test_version_rollback_is_visible_and_still_has_the_candidate_requirements(packages):
    old=packages(edit=lambda m:m.update(version='0.2.0'));new=packages()
    result=compare_packages(old,new)
    assert result['version_change']=='downgrade' and result['candidate']['version']=='0.1.0'


def test_cli_compares_two_signed_files_without_reading_a_vault(tmp_path,packages,capsys):
    before=tmp_path/'old.folio-adapter';after=tmp_path/'new.folio-adapter'
    before.write_bytes(packages().raw);after.write_bytes(packages(edit=lambda m:m.update(version='0.2.0')).raw)
    main(['diff',str(before),str(after)])
    result=json.loads(capsys.readouterr().out)
    assert result['version_change']=='upgrade' and result['development_only']
    assert set(tmp_path.iterdir())=={before,after}
    after.write_bytes(b'not a signed archive')
    with pytest.raises(ConnectorError,match='PACKAGE'):main(['diff',str(before),str(after)])


def test_shared_descriptor_keeps_frozen_bybit_authorization_digest():
    from backend.connector_v3.schema import Manifest
    from tests.fixtures.legacy_archives import bybit_203_manifest
    m=Manifest.model_validate(bybit_203_manifest())
    assert permission_digest(m)=='49c471c7e0a3d8ee68e436ed25fb805d4016fa3ce717cbc2d3061c2f76fc07a1'
