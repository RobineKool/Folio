"""Bounded JSON shape evidence; all endpoints and credentials are synthetic."""
import copy
import json
import time
from urllib.parse import quote

import httpx
import pytest
from pydantic import ValidationError

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3.credentials import validate_manifest
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import validate_method_proofs
from backend.connector_v3.host import HostBroker
from backend.connector_v3.http import HttpSpec,acquire,project
from backend.connector_v3 import http as http_driver
from backend.connector_v3.schema import Manifest
from backend.connector_v3.package import inspect_package
from backend.connector_v3.tooling import test_package as replay_package
from tests.test_connector_v3_http import SECRETS,hmac_auth,mock_http,spec
from tests.test_connector_v3_bybit import ROOT,api,configure,fast_wasm,install,installed


def array_spec():
    return spec(fields={'count':{'path':'$','kind':'length'}},rows={
        'items':{'path':'$','fields':{'symbol':{'path':'asset'},'quantity':{'path':'free'}}}})


def test_root_array_is_acquired_directly_and_unselected_values_stay_private(monkeypatch):
    source=[{'asset':'BTC','free':'0.125','private':'DROP'},{'asset':'USDT','free':'10','private':'DROP'}]
    mock_http(monkeypatch,lambda request:httpx.Response(200,json=source))
    value=acquire(array_spec().model_dump(),{}, {},{'mode':'direct'},time.monotonic()+5)
    assert value['data']['response']=={'count':2,'items':[{'symbol':'BTC','quantity':'0.125'},{'symbol':'USDT','quantity':'10'}]}
    assert len(value['data']['response_hash'])==64 and 'DROP' not in json.dumps(value)
    assert project([],array_spec())=={'count':0,'items':[]}


def test_nested_and_row_object_names_have_canonical_order_and_no_values():
    declaration=spec(fields={'shape':{'path':'permissions','kind':'keys'}},rows={
        'items':{'path':'rows','fields':{'shape':{'path':'$','kind':'keys'}}}})
    source={'permissions':{'write':False,'read':True},'rows':[{'private':'DO-NOT-EXPORT','asset':'BTC'}]}
    assert project(source,declaration)=={'shape':'["read","write"]','items':[{'shape':'["asset","private"]'}]}
    source['permissions']=dict(reversed(list(source['permissions'].items())))
    assert project(source,declaration)['shape']=='["read","write"]'


@pytest.mark.parametrize('path',['$.a','$..a','*','a.*','a..b','[0]','../a',''])
def test_root_support_does_not_add_expression_or_wildcard_paths(path):
    with pytest.raises(ValidationError):spec(fields={'shape':{'path':path,'kind':'keys'}},rows={})
    with pytest.raises(ValidationError):spec(fields={},rows={'items':{'path':path,'fields':{'x':{'path':'x'}}}})


@pytest.mark.parametrize('source,code',[
    ([], 'EVIDENCE'),(None,'EVIDENCE'),({'x':None},None),
    ({str(i):False for i in range(61)},'LIMIT'),({'x'*201:False},'LIMIT'),
    ({'x'*100+str(i):False for i in range(30)},'LIMIT'),({1:False},'LIMIT'),
])
def test_object_metadata_has_bounded_shape_and_size(source,code):
    declaration=spec(fields={'shape':{'path':'$','kind':'keys'}},rows={})
    if code:
        with pytest.raises(ConnectorError,match=code):project(source,declaration)
    else:assert project(source,declaration)=={'shape':'["x"]'}


def test_root_scalar_cannot_export_a_whole_object_or_bypass_row_limits():
    with pytest.raises(ConnectorError,match='LIMIT'):project({'private':'DROP'},spec(fields={'value':{'path':'$'}},rows={}))
    declaration=array_spec();declaration.rows['items'].max_rows=1
    with pytest.raises(ConnectorError,match='LIMIT'):project([{'asset':'A','free':'1'},{'asset':'B','free':'2'}],declaration)
    with pytest.raises(ConnectorError,match='EVIDENCE'):project({},array_spec())


def test_projection_budget_stops_expansion_before_reading_all_rows(monkeypatch):
    declaration=spec(fields={},rows={'items':{'path':'$','fields':{
        'first':{'path':'$','kind':'keys'},'second':{'path':'$','kind':'keys'}}}},max_bytes=100)
    calls=[];original=http_driver.select
    def counted(*args):calls.append(1);return original(*args)
    monkeypatch.setattr(http_driver,'select',counted)
    source=[{'a':False,'b':True} for _ in range(100)]
    with pytest.raises(ConnectorError,match='LIMIT'):project(source,declaration)
    assert len(calls)<len(source)


@pytest.mark.parametrize('echo',['SYNTHETIC-"QUOTE','SYNTHETIC-\\SLASH','SYNTHETIC-SECRET'])
@pytest.mark.parametrize('encoded',[False,True,'all_lower'])
def test_reflected_credential_names_are_checked_before_host_json_escaping(monkeypatch,echo,encoded):
    credentials={**SECRETS,'api_secret':echo}
    name=''.join('%'+format(byte,'02x') for byte in echo.encode()) if encoded=='all_lower' else quote(echo,safe='') if encoded else echo
    mock_http(monkeypatch,lambda request:httpx.Response(200,json={name:False}))
    declaration=spec(auth=hmac_auth(),fields={'shape':{'path':'$','kind':'keys'}},rows={})
    with pytest.raises(ConnectorError,match='EVIDENCE') as caught:
        acquire(declaration.model_dump(),{},credentials,{'mode':'direct'},time.monotonic()+5)
    assert echo not in str(caught.value)


def test_ordinary_scalar_reflection_also_rejects_lowercase_fully_encoded_credentials(monkeypatch):
    encoded=''.join('%'+format(byte,'02x') for byte in SECRETS['api_secret'].encode())
    mock_http(monkeypatch,lambda request:httpx.Response(200,json={'code':0,'result':{'account':encoded,'rows':[]}}))
    with pytest.raises(ConnectorError,match='EVIDENCE'):
        acquire(spec(auth=hmac_auth()).model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)


def test_unused_private_values_are_not_exposed_by_the_name_list(monkeypatch):
    source={'safe_name':{'private':SECRETS['api_secret']}}
    mock_http(monkeypatch,lambda request:httpx.Response(200,json=source))
    declaration=spec(auth=hmac_auth(),fields={'shape':{'path':'$','kind':'keys'}},rows={})
    result=acquire(declaration.model_dump(),{},SECRETS,{'mode':'direct'},time.monotonic()+5)
    assert result['data']['response']=={'shape':'["safe_name"]'}
    assert all(secret not in json.dumps(result) for secret in SECRETS.values())


@pytest.mark.parametrize('sensitive',['private\ncontrol','private"quote','私人测试值'])
def test_raw_decoded_key_check_also_covers_unicode_and_control_characters(sensitive):
    declaration=spec(fields={'shape':{'path':'$','kind':'keys'}},rows={})
    with pytest.raises(ConnectorError,match='EVIDENCE'):project({sensitive:False},declaration,sensitive=[sensitive])


@pytest.mark.parametrize('change',['field_root','row_root','field_keys','row_field_root','row_field_keys'])
def test_every_structure_location_requires_the_explicit_host_capability(change):
    raw=read_json((ROOT/'manifest.json').read_bytes())
    if change=='field_root':raw['operations']['identity']['spec']['fields']['shape']={'path':'$','kind':'length'}
    elif change=='row_root':raw['operations']['fund']['spec']['rows']['items']['path']='$'
    elif change=='field_keys':raw['operations']['identity']['spec']['fields']['shape']={'path':'result','kind':'keys'}
    else:raw['operations']['fund']['spec']['rows']['items']['fields']['shape']={'path':'$','kind':'keys' if change=='row_field_keys' else 'scalar'}
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):validate_manifest(Manifest.model_validate(raw))
    raw['required_host_capabilities'].append('http.structure.v1')
    validate_manifest(Manifest.model_validate(raw))
    assert 'http.structure.v1' in HostBroker.capabilities


def test_sdk_exports_the_http_leaf_schema_with_explicit_root_and_name_metadata(tmp_path):
    from backend.connector_v3.cli import main
    main(['schemas',str(tmp_path)])
    schema=read_json((tmp_path/'http.schema.json').read_bytes())
    field=schema['$defs']['HttpField']
    assert 'keys' in field['properties']['kind']['enum']
    assert schema['$defs']['HttpRows']['properties']['path']['pattern']==field['properties']['path']['pattern']
    assert {'manifest.schema.json','step.schema.json','context.schema.json','http.schema.json','http-portfolio.schema.json','position-baseline.schema.json'}=={p.name for p in tmp_path.iterdir()}


def test_object_key_sets_cannot_be_exempted_from_independent_repeat_checks():
    raw=read_json((ROOT/'manifest.json').read_bytes());raw['required_host_capabilities'].append('http.structure.v1')
    for name in ('f6','f7'):raw['operations']['unified']['spec']['fields'][name]={'path':'result','kind':'keys'}
    with pytest.raises(ConnectorError):validate_method_proofs(Manifest.model_validate(raw))


@pytest.mark.parametrize('when',['opening','closing'])
def test_signed_wasm_success_cannot_hide_an_unknown_permission_object_field(installed,api,when):
    service,key,files,_=installed;raw=read_json(files['manifest.json'])
    names=canonical(sorted(api[0]['identity']['result'])).decode()
    raw['required_host_capabilities'].append('http.structure.v1')
    identity=raw['operations']['identity']['spec']
    identity['fields']['shape']={'path':'result','kind':'keys'}
    raw['methods']['api']['proof']['identity_checks'].append({'field':'shape','kind':'one_of','values':[names]})
    files['manifest.json']=canonical(raw)
    # Keep the signed replay declarations consistent with the extended operation.
    for filename in raw['tests']:
        fixture=read_json(files[filename])
        for record in fixture['transcript']:
            if record['request']['spec'].get('path')==identity['path']:
                record['request']['spec']=copy.deepcopy(identity)
                record['response']['data']['response']['shape']=names
        files[filename]=canonical(fixture)
    archive=build_package(files,key)
    assert len(replay_package(inspect_package(archive)))==len(raw['tests'])
    install(service,archive);connection=configure(service,['fund'])
    preview=service.preview(connection)
    assert service.vault.all('snapshot')==[]
    service.commit(preview['preview_id'])
    before=copy.deepcopy(service.vault.all('snapshot'))
    # The existing Wasm ignores the new field and still proposes the same valid
    # quantity. Independent identity/permission evidence must stop that result.
    if when=='opening':api[0]['identity']['result']['unrecognizedEnabledPermission']=True
    else:
        initial=copy.deepcopy(api[0]['identity']);calls=[]
        def identity_response(arguments):
            calls.append(1);response=copy.deepcopy(initial)
            if len(calls)==2:response['result']['unrecognizedEnabledPermission']=True
            return response
        api[0]['identity']=identity_response
    with pytest.raises(ConnectorError,match='EVIDENCE'):service.preview(connection)
    assert service.vault.all('snapshot')==before
