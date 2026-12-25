"""No trust or credential shortcut for signed API packages, including official IDs."""
import copy
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3.credentials import load
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import permission_digest
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.vault import Vault
from tests.fixtures.synthetic_http_portfolio import synthetic_http_manifest_dict
from tests.test_connector_v3 import scripted


@pytest.fixture
def setup(tmp_path):
    manifest=synthetic_http_manifest_dict();manifest.update(id='dev.independent.api',version='1.0.0')
    files={'manifest.json':canonical(manifest),'connector.wasm':scripted({'error':{'code':'INCOMPLETE'}}),'tests/synthetic.json':b'{}'}
    key=Ed25519PrivateKey.generate();vault=Vault(tmp_path,test_key=b'h'*32)
    service=ConnectorService(vault,enabled=True)
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account(manifest['id'],'合成 API 账户')['id']
    c=service.configure(ConnectionBody(adapter_id=manifest['id'],account_id=account,method='api',scopes=['fund'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
    yield service,c,key,files
    service.close();vault.db.close()


def test_self_signed_api_installs_without_maintainer_policy_and_credentials_are_private(setup):
    service,c,_,_=setup
    service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    package=service.load('dev.independent.api');manifest,_=package.contents()
    assert load(service.vault,package,manifest,service.connection(c))=={'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}
    public=canonical([service.catalog(),service.connections()])
    assert b'SYNTHETIC' not in public and service.connections()[0]['credentials']['api'] is True
    assert service.vault.all('api_policy')==[]


@pytest.mark.parametrize('change',['connection','account','publisher','target','auth','constants','parameters'])
def test_credential_envelope_cannot_be_reused_for_another_purpose(setup,change):
    service,c,_,_=setup
    service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    package=service.load('dev.independent.api');manifest,_=package.contents();connection=copy.deepcopy(service.connection(c))
    if change=='connection':
        connection['id']='ANOTHER';service.vault.put('secret','connector:ANOTHER',service.vault.get('secret','connector:'+c))
    elif change=='account':connection['account_id']='ANOTHER'
    elif change=='publisher':
        from dataclasses import replace
        package=replace(package,publisher='c'*64)
    elif change=='target':manifest.operations['fund'].spec['origin']='https://other.example'
    elif change=='auth':manifest.operations['fund'].spec['auth']['parts'][2]['value']='30000'
    elif change=='constants':manifest.operations['fund'].spec['constants']['accountType']='OTHER'
    elif change=='parameters':manifest.operations['fund'].spec['parameters']['coin']='coin'
    with pytest.raises(ConnectorError,match='CREDENTIALS'):load(service.vault,package,manifest,connection)


def test_parser_only_update_can_reuse_same_purpose_but_requires_reauthorization(setup):
    service,c,key,files=setup
    service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    manifest=read_json(files['manifest.json']);manifest['version']='1.0.1';files['manifest.json']=canonical(manifest)
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    package=service.load('dev.independent.api');parsed,_=package.contents()
    assert load(service.vault,package,parsed,service.connection(c))['api_key']=='SYNTHETIC-KEY'
    assert not service.connection(c)['grant'] and not service.connection(c)['verified']


def test_destination_change_makes_public_credential_readiness_false(setup):
    service,c,key,files=setup
    service.credentials(c,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
    m=read_json(files['manifest.json']);m['version']='1.0.1';m['operations']['fund']['spec']['origin']='https://other.example'
    files['manifest.json']=canonical(m)
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    assert service.connections()[0]['credentials']['api'] is False


@pytest.mark.parametrize('api',[{}, {'api_key':'ONLY-ONE'}, {'api_key':'KEY','api_secret':'SECRET','extra':'NO'},
    {'api_key':'KEY\r\nINJECT','api_secret':'SECRET'}])
def test_incomplete_unknown_or_header_injected_credentials_rejected(setup,api):
    service,c,_,_=setup
    with pytest.raises(ConnectorError):service.credentials(c,{'api':api})
    assert not service.vault.get('secret','connector:'+c)


def test_adding_unused_credentials_or_omitting_capability_version_rejected(setup):
    service,_,key,files=setup
    manifest=read_json(files['manifest.json']);manifest['version']='1.0.1'
    manifest['credentials']['unused']={'label':'未授权凭证'};files['manifest.json']=canonical(manifest)
    with pytest.raises(ConnectorError,match='OPERATION'):service.inspect(build_package(files,key))
    manifest['credentials'].pop('unused');manifest['required_host_capabilities'].remove('auth.hmac_sha256.v1');files['manifest.json']=canonical(manifest)
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):service.inspect(build_package(files,key))


def test_old_permission_hash_does_not_change_with_empty_new_credential_field():
    from backend.adapters.package import digest
    raw=read_json((Path(__file__).parents[1]/'backend/connector_v3/examples/statement/manifest.json').read_bytes())
    m=Manifest.model_validate(raw)
    old=m.model_dump(mode='json',exclude={'version','changes','tests','entry','source_url','update_url','credentials'})
    for method in old['methods'].values():
        if not method['start_page']:method.pop('start_page')
        if not method['default_scopes']:method.pop('default_scopes')
        if method['browser'] is None:method.pop('browser')
    assert permission_digest(m)==digest(canonical(old))


@pytest.mark.parametrize('field',['api_key','api_secret'])
def test_opaque_credential_generation_changes_only_when_values_or_purpose_change(setup,field):
    service,c,_,_=setup;values={'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}
    service.credentials(c,{'api':values})
    first=service.vault.get('secret','connector:'+c)['api']['generation']
    service.credentials(c,{'api':dict(values)})
    assert service.vault.get('secret','connector:'+c)['api']['generation']==first
    values[field]='SYNTHETIC-ROTATED';service.credentials(c,{'api':values})
    assert service.vault.get('secret','connector:'+c)['api']['generation']!=first
    assert first.encode() not in canonical(service.connections())


def test_credentials_missing_generation_need_explicit_reentry(setup):
    from backend.connector_v3.credentials import generation
    service,c,_,_=setup;values={'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}
    service.credentials(c,{'api':values});stored=service.vault.get('secret','connector:'+c)
    stored['api'].pop('generation');service.vault.put('secret','connector:'+c,stored)
    package=service.load('dev.independent.api');manifest,_=package.contents();connection=service.connection(c)
    with pytest.raises(ConnectorError, match='CREDENTIALS'):
        generation(service.vault,package,manifest,connection)
    assert service.vault.get('secret','connector:'+c)==stored
    service.credentials(c,{'api':values})
    assert len(generation(service.vault,package,manifest,connection))==64
    assert load(service.vault,package,manifest,connection)==values
