"""Signed declaration and consent checks; only synthetic browser sources."""
import copy
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from backend.adapters.package import build_package, canonical, read_json
from backend.connector_v3.browser_spec import BrowserDeclaration, selector
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.host import HostBroker
from backend.connector_v3.package import inspect_package, permission_digest
from backend.connector_v3.schema import Manifest, Operation


def declaration():
    return {'network':{'rules':{'page':{'purpose':'Synthetic read-only account page',
        'origin':'https://account.example.test','path':'/assets','resources':['document'],'mime_types':['text/html']}}},
        'pages':{'account':{'rule':'page','guards':[{'selector':'#logged-in','text':'已登录','error':'LOGIN_REQUIRED'}]}},
        'views':{'assets':{'page':'account','root':'#assets','rows':'.row','max_rows':10,
            'fields':{'name':{'selector':'.name'},'amount':{'selector':'.amount'},
                'optional':{'selector':'.optional','required':False}}}},
        'controls':{
            'next':{'page':'account','selector':'#next','tag':'button','label':'下一页','text':'下一页','actions':['invoke']},
            'list':{'page':'account','selector':'#scroll','tag':'div','label':'资产列表','actions':['scroll']}}}


def operation(capability, **spec):
    parameters = {'handle':{'label':'Control handle','required':True,'max_length':100}} if capability in ('browser.invoke','browser.scroll') else {}
    return Operation(capability=capability,purpose='Synthetic browser operation',spec=spec,parameters=parameters)


def manifest():
    value = read_json((Path(__file__).parents[1]/'backend/connector_v3/examples/statement/manifest.json').read_bytes())
    value['methods'] = {'file':value['methods']['file']}
    value['methods']['file'].update(kind='browser',proof=None,browser=declaration(),
        operations=['navigate','assets','select_next','click','select_list','scroll'])
    value['operations'] = {name:op.model_dump(mode='json') for name,op in {
        'navigate':operation('browser.navigate',page='account'),'assets':operation('browser.read',view='assets'),
        'select_next':operation('browser.controls',control='next'),'click':operation('browser.invoke',control='next'),
        'select_list':operation('browser.controls',control='list'),'scroll':operation('browser.scroll',control='list')}.items()}
    value['required_host_capabilities'] = ['workflow.v1','browser.v1',*[op['capability'] for op in value['operations'].values()]]
    value['required_host_capabilities'] = list(dict.fromkeys(value['required_host_capabilities']))
    return value


@pytest.mark.parametrize('value',['#assets','.assets > .row','div.assets span.amount',':scope','.row[data-kind="fund"]','button#next'])
def test_bounded_css_subset(value): assert selector(value)==value


@pytest.mark.parametrize('value',['*','body','html',':scope','[id="assets"]'])
def test_unanchored_roots_rejected(value):
    with pytest.raises(ValueError): selector(value,root=True)


@pytest.mark.parametrize('value',['xpath=//input','text=secret','css=#a >> text=secret','#a, #b',
    '#a + #b','#a ~ #b','#a:has(input)','#a:not(.x)','#a:nth-child(2)','#a\\31',
    '#a [onclick="run()"]','#a >','#a\n.password',' #a','#a;alert(1)'])
def test_selectors_cannot_add_engines_scripts_siblings_or_complex_expressions(value):
    with pytest.raises(ValueError): selector(value)


@pytest.mark.parametrize('attribute',['value','innerHTML','outerHTML','href','src','data-token','cookie','style'])
def test_sensitive_or_arbitrary_attributes_not_declared(attribute):
    p=declaration();p['views']['assets']['fields']['name']['attribute']=attribute
    with pytest.raises(ValidationError): BrowserDeclaration.model_validate(p)


def test_browser_permissions_bind_network_selectors_guards_actions_and_storage():
    first=Manifest.model_validate(manifest()); original=permission_digest(first)
    edits=[lambda p:p['network']['rules']['page'].update(path='/changed'),
        lambda p:p['views']['assets'].update(root='#changed'),
        lambda p:p['pages']['account']['guards'][0].update(text='Different'),
        lambda p:p['controls']['next'].update(text='Different')]
    for edit in edits:
        value=manifest();edit(value['methods']['file']['browser'])
        assert permission_digest(Manifest.model_validate(value))!=original


@pytest.mark.parametrize('edit',[
    lambda m:m['methods']['file'].update(kind='api'),
    lambda m:m['methods']['file'].pop('browser'),
    lambda m:m['required_host_capabilities'].remove('browser.v1'),
    lambda m:m['operations']['assets']['spec'].update(selector='input'),
    lambda m:m['operations']['assets']['spec'].update(view='undeclared'),
    lambda m:m['operations']['assets'].update(parameters={'selector':{'label':'Selector'}}),
    lambda m:m['operations']['click'].update(parameters={}),
    lambda m:m['operations']['scroll']['spec'].update(control='next'),
    lambda m:m['methods']['file']['browser']['pages']['account'].update(rule='missing'),
    lambda m:m['methods']['file']['browser']['views']['assets'].update(page='missing'),
])
def test_missing_authority_and_mutable_operation_parameters_rejected_at_manifest_parse(edit):
    value=manifest();edit(value)
    with pytest.raises(ValidationError): Manifest.model_validate(value)


def test_third_party_signed_browser_declaration_installs_only_on_supported_host():
    value=manifest();value['tests']=['tests/synthetic.json']
    raw=build_package({'manifest.json':canonical(value),'connector.wasm':b'\x00asm\x01\x00\x00\x00',
        'tests/synthetic.json':b'{}'},Ed25519PrivateKey.generate())
    package=inspect_package(raw);signed,_=package.contents()
    assert signed.methods['file'].browser==value['methods']['file']['browser']
    if os.name=='nt':
        assert inspect_package(raw,host_capabilities={'workflow.v1',*HostBroker.capabilities}).digest==package.digest
    else:
        with pytest.raises(ConnectorError,match='COMPATIBILITY'):
            inspect_package(raw,host_capabilities={'workflow.v1',*HostBroker.capabilities})


def test_existing_bybit_permissions_remain_unchanged_with_empty_browser_field():
    from tests.fixtures.legacy_archives import bybit_203_manifest
    value=Manifest.model_validate(bybit_203_manifest())
    assert permission_digest(value)=='49c471c7e0a3d8ee68e436ed25fb805d4016fa3ce717cbc2d3061c2f76fc07a1'


@pytest.mark.parametrize('milliseconds',[0,99,2001,10000])
def test_readiness_wait_has_no_unbounded_sleep_or_dynamic_parameters(milliseconds):
    from backend.connector_v3.browser_spec import validate_operation
    p=BrowserDeclaration.model_validate(declaration())
    with pytest.raises(ValueError):validate_operation(p,operation('browser.wait',page='account',milliseconds=milliseconds))


def test_parent_metadata_stays_limited_and_thousand_row_bound_matches_old_web_limit():
    value=declaration();value['views']['assets']['max_rows']=1000
    value['views']['assets']['fields']['section']={'selector':':scope','parent':True,'attribute':'id'}
    assert BrowserDeclaration.model_validate(value).views['assets'].max_rows==1000
    for change in ({'attribute':None},{'selector':'.name'},{'attribute':'title'}):
        broken=copy.deepcopy(value);broken['views']['assets']['fields']['section'].update(change)
        with pytest.raises(ValidationError):BrowserDeclaration.model_validate(broken)
