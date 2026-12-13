"""Historical protocol 2 gateway contracts in a local 0.4 fixture context.

Only the retired library is replayed; current HTTP write routes remain retired.
All keys, account data and network responses are synthetic.
"""
import base64
import copy
import hashlib
import hmac
from urllib.parse import urlsplit, parse_qs
from decimal import Decimal
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from backend.adapters.bybit_example import policy,example
from backend.adapters.package import canonical,digest,AdapterError,build_package,read_json
from backend.adapters.policy_schema import validate,Auth
from backend.adapters.auth import signed_request
from backend.adapters.gateway import acquire
from backend.adapters.schema import Manifest,ConnectionBody
from backend.adapters.registry import permission_hash
from backend.adapters.service import AdapterService
from backend.adapters.runtime import run_parser
from backend.vault import Vault


@pytest.fixture(autouse=True)
def historical_protocol_context(monkeypatch):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')


def manifest():return Manifest.model_validate(read_json(example()['manifest.json'])).model_dump()


def responses():
    return [{'retCode':0,'result':{'userID':123456,'readOnly':1,'apiKey':'must-never-reach-parser','secret':'private'}},
        {'retCode':0,'result':{'memberId':'123456','accountType':'FUND','balance':[
            {'coin':'BTC','walletBalance':'0.02','transferBalance':'0.01','bonus':'0'},
            {'coin':'SYNTHETIC','walletBalance':'3','bonus':''}]}}]


def mock_network(monkeypatch, values):
    calls=[]
    def fetch(url,**kwargs):
        calls.append((url,kwargs));return canonical(values.pop(0))
    monkeypatch.setattr('backend.adapters.network.fetch',fetch)
    return calls


def test_hmac_signs_exact_encoded_wire_bytes_and_json():
    auth=Auth(kind='bybit_v5_hmac')
    query,body,headers=signed_request(auth,{'api_key':'synthetic','api_secret':'test-secret'},
        {'z':'a+b /','accountType':'FUND'},'query',1700000000000)
    assert query=='accountType=FUND&z=a%2Bb+%2F' and body is None
    assert headers['X-BAPI-SIGN']==hmac.new(b'test-secret',b'1700000000000synthetic5000accountType=FUND&z=a%2Bb+%2F',hashlib.sha256).hexdigest()
    query,body,headers=signed_request(auth,{'api_key':'synthetic','api_secret':'test-secret'},{'accountType':'FUND'},'json',1700000000000)
    assert query=='' and body==b'{"accountType":"FUND"}'
    assert headers['X-BAPI-SIGN']==hmac.new(b'test-secret',b'1700000000000synthetic5000'+body,hashlib.sha256).hexdigest()


def test_gateway_preflight_redaction_unknown_assets_and_complete_proof(monkeypatch):
    calls=mock_network(monkeypatch,responses())
    acquired=acquire(policy(),manifest(),{'api_key':'test','api_secret':'test'},{})
    payload=canonical(acquired.payload())
    assert b'must-never' not in payload and b'private' not in payload and b'123456' not in payload
    assert b'transferBalance' not in payload and b'bonus' not in payload
    assert acquired.scopes['fund']['inventory']=={('crypto','BTC'):Decimal('.02'),('unmapped_bybit','SYNTHETIC'):Decimal(3)}
    assert parse_qs(urlsplit(calls[1][0]).query)=={'accountType':['FUND'],'withBonus':['0']}
    assert calls[1][1]['content'] is None and 'params' not in calls[1][1]


@pytest.mark.parametrize('change,code',[
    (lambda v:v[0]['result'].update(readOnly=0),'API_READ_ONLY'),
    (lambda v:v[0]['result'].update(readOnly=True),'API_READ_ONLY'),
    (lambda v:v[1].update(retCode=10005),'API_BUSINESS'),
    (lambda v:v[1]['result'].update(memberId='other'),'API_IDENTITY'),
    (lambda v:v[1]['result'].update(accountType='UNIFIED'),'API_BUSINESS'),
    (lambda v:v[1]['result']['balance'][0].update(walletBalance='-1'),'API_DECIMAL'),
    (lambda v:v[1]['result']['balance'][0].update(walletBalance=1),'API_DECIMAL'),
    (lambda v:v[1]['result']['balance'].append(v[1]['result']['balance'][0]),'API_ASSET')])
def test_gateway_rejects_invalid_response(monkeypatch,change,code):
    values=responses();change(values);mock_network(monkeypatch,values)
    with pytest.raises(AdapterError,match=code):acquire(policy(),manifest(),{'api_key':'test','api_secret':'test'},{})


@pytest.mark.parametrize('stage', ['identity', 'fund'])
@pytest.mark.parametrize('code,hint', [(10005,'权限'),(10002,'Windows 时间'),(10003,'所属环境'),
    (10004,'HMAC'),(10010,'IP 白名单'),(10006,'过于频繁'),(20001,'返回码')])
def test_business_error_has_safe_stage_code_and_action(monkeypatch,stage,code,hint):
    values=responses()
    failed=0 if stage=='identity' else 1
    values[failed]={'retCode':code,'retMsg':'PRIVATE_KEY_SECRET_UID_SIGNED_URL',
                    'result':{'private':'PRIVATE_ACCOUNT'}}
    calls=mock_network(monkeypatch,values)
    with pytest.raises(AdapterError) as error:
        acquire(policy(),manifest(),{'api_key':'test','api_secret':'test'},{})
    message=str(error.value)
    assert '密钥身份预检' in message if stage=='identity' else 'FUND 资金账户余额查询' in message
    assert f'retCode={code}' in message and hint in message and '原持仓保留' in message
    assert 'PRIVATE' not in message and len(calls)==failed+1
    if code==10005 and stage=='fund':
        assert '身份与只读校验已通过' in message and 'Wallet' in message and 'Read-Only' in message


@pytest.mark.parametrize('code',[False,'PRIVATE_KEY',{'code':'PRIVATE_KEY'},10**30])
def test_malformed_business_code_is_never_echoed_or_accepted(monkeypatch,code):
    calls=mock_network(monkeypatch,[{'retCode':code,'retMsg':'PRIVATE_REMOTE_MESSAGE'}])
    with pytest.raises(AdapterError,match='无效的业务状态码') as error:
        acquire(policy(),manifest(),{'api_key':'test','api_secret':'test'},{})
    assert 'PRIVATE' not in str(error.value) and len(calls)==1


def test_scope_mismatch_never_echoes_remote_account_field(monkeypatch):
    values=responses();values[1]['result']['accountType']='PRIVATE_ACCOUNT_FIELD'
    mock_network(monkeypatch,values)
    with pytest.raises(AdapterError,match='result.accountType') as error:
        acquire(policy(),manifest(),{'api_key':'test','api_secret':'test'},{})
    assert 'PRIVATE' not in str(error.value) and 'retCode=0' not in str(error.value)


def test_other_service_does_not_inherit_bybit_diagnostics(monkeypatch):
    raw=policy();raw['origin']='https://synthetic.example';raw['service']='synthetic.example'
    mock_network(monkeypatch,[{'retCode':10005,'retMsg':'PRIVATE'}])
    with pytest.raises(AdapterError,match='retCode 未通过核验') as error:
        acquire(raw,manifest(),{'api_key':'test','api_secret':'test'},{})
    assert 'Bybit' not in str(error.value) and 'PRIVATE' not in str(error.value)


def test_gateway_binds_all_pages_and_fails_cursor_loop(monkeypatch):
    raw=policy();raw['operations']['fund']['pagination']={'kind':'cursor','parameter':'cursor','next':'cursor','max_pages':3}
    values=responses();values[1]['cursor']='next';second=copy.deepcopy(values[1]);second['result']['balance']=[];second['cursor']=''
    calls=mock_network(monkeypatch,values+[second])
    result=acquire(raw,manifest(),{'api_key':'test','api_secret':'test'},{})
    assert result.responses['fund']['pages']==2 and 'cursor=next' in calls[2][0]
    values=responses();values[1]['cursor']='repeat';mock_network(monkeypatch,values+[copy.deepcopy(values[1])])
    with pytest.raises(AdapterError,match='API_PAGES'):acquire(raw,manifest(),{'api_key':'test','api_secret':'test'},{})


def signed(value,key,kind='policy'):
    return canonical({kind:value,'public_key':base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode(),
        'signature':base64.b64encode(key.sign(canonical(value))).decode()})


@pytest.fixture
def service(tmp_path,monkeypatch):
    key=Ed25519PrivateKey.generate()
    monkeypatch.setattr('backend.adapters.registry.official_key',lambda:digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)))
    monkeypatch.setattr('backend.adapters.archive_registry.official_key',lambda:digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)))
    # Tests trust only their own synthetic maintainer; omit production bundled files.
    monkeypatch.setattr('backend.adapters.registry.BUNDLED',tmp_path/'empty')
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED',tmp_path/'empty')
    vault=Vault(tmp_path/'vault',test_key=b'G'*32)
    yield AdapterService(vault),key
    vault.db.close()


def test_external_package_installs_policy_and_runs_without_source_edit(service,monkeypatch):
    service,key=service
    data=build_package(example(policy_document=signed(policy(),key)),Ed25519PrivateKey.generate())
    preview=service.registry.inspect(data)
    assert not service.vault.all('api_policy')
    service.registry.install(preview['preview_id'],preview['digest'],permission_hash(preview['manifest']))
    assert len(service.vault.all('api_policy'))==1
    account=service.create_account('dev.example.bybit','Synthetic')['id']
    conn=service.configure(ConnectionBody(adapter_id='dev.example.bybit',account_id=account,kind='api',partition_map={'fund':'holdings'}))
    service.vault.put('secret','adapter:'+conn['id'],{'api_key':'test','api_secret':'test'})
    mock_network(monkeypatch,responses())
    result=service.preview_api(conn['id'])
    assert result['snapshot']['holdings'][0]['value'] is None
    service.commit(result['preview_id'],approve_quotes=True)
    holdings=service.vault.all('current')[0]['holdings']
    assert holdings[0]['quote_approved'] and not holdings[1]['quote_approved']
    unchanged=responses();unchanged[1]['result']['balance'][0]['walletBalance']='0.0200'
    mock_network(monkeypatch,unchanged)
    assert service.preview_api(conn['id'])['diff']['changed']==0
    changed=responses();changed[1]['result']['balance'][0]['walletBalance']='0.03'
    mock_network(monkeypatch,changed)
    assert service.preview_api(conn['id'])['diff']['changed']==1
    mock_network(monkeypatch,responses())
    assert service.run(conn['id'])
    assert service.vault.get('adapter_job',conn['id'])['status']=='success'


@pytest.mark.parametrize('code',[10005,10002])
def test_business_failure_preserves_holdings_and_records_only_safe_diagnostics(service,monkeypatch,code):
    service,key=service
    package=build_package(example(policy_document=signed(policy(),key)),Ed25519PrivateKey.generate())
    checked=service.registry.inspect(package)
    service.registry.install(checked['preview_id'],checked['digest'],permission_hash(checked['manifest']))
    account=service.create_account('dev.example.bybit','Synthetic')['id']
    conn=service.configure(ConnectionBody(adapter_id='dev.example.bybit',account_id=account,kind='api',partition_map={'fund':'fund'}))
    service.vault.put('secret','adapter:'+conn['id'],{'api_key':'test','api_secret':'test'})
    mock_network(monkeypatch,responses());service.commit(service.preview_api(conn['id'])['preview_id'])
    current=service.vault.all('current');snapshots=service.vault.all('snapshot')
    for preview in (True,False):
        values=responses();values[0]['result']['permissions']={'Wallet':[]}
        values[1]={'retCode':code,'time':1792000000000,'retMsg':'PRIVATE_SECRET_SIGNED_URL','result':{}}
        if code==10002:values.append(copy.deepcopy(values[1]))
        mock_network(monkeypatch,values)
        if preview:
            with pytest.raises(AdapterError,match=f'retCode={code}'):service.preview_api(conn['id'])
        else:
            service.run(conn['id'])
        assert service.vault.all('current')==current and service.vault.all('snapshot')==snapshots
        assert not service.active
    job=service.vault.get('adapter_job',conn['id'])
    assert job['status']=='error' and f'retCode={code}' in job['message']
    assert b'PRIVATE' not in canonical(job) and b'PRIVATE' not in canonical(service.vault.all('import_run'))


def test_policy_tamper_immutable_revocation_and_preview_race(service):
    service,key=service;store=service.registry.policies
    data=signed(policy(),key);preview=store.inspect(data)
    store.install(preview['preview_id'],preview['digest'])
    changed=policy();changed['origin']='https://changed.example'
    with pytest.raises(AdapterError,match='IMMUTABLE'):store.inspect(signed(changed,key))
    with pytest.raises(AdapterError,match='SIGNATURE'):store.inspect(signed(policy(),Ed25519PrivateKey.generate()))
    package=build_package(example(policy_document=data),Ed25519PrivateKey.generate())
    pending=service.registry.inspect(package)
    revocation=store.inspect(signed({'digests':[preview['digest']],'reason':'Synthetic retirement'},key,'revocation'))
    store.install(revocation['preview_id'],revocation['digest'])
    with pytest.raises(AdapterError,match='REVOKED'):
        service.registry.install(pending['preview_id'],pending['digest'],permission_hash(pending['manifest']))
    assert service.vault.all('adapter')==[]


def test_upgrade_rollback_rotation_and_backup_keep_identity_history(service,monkeypatch,tmp_path):
    from backend.backup import export_backup,restore_backup
    from backend.portfolio import dashboard
    service,maintainer=service;developer=Ed25519PrivateKey.generate()
    def release(version):
        files=example(policy_document=signed(policy(),maintainer));m=read_json(files['manifest.json']);m['version']=version;files['manifest.json']=canonical(m)
        return build_package(files,developer)
    def install(preview):service.registry.install(preview['preview_id'],preview['digest'],permission_hash(preview['manifest']))
    original=service.registry.inspect(release('1.0.0'));install(original)
    account=service.create_account('dev.example.bybit','Synthetic')['id']
    conn=service.configure(ConnectionBody(adapter_id='dev.example.bybit',account_id=account,kind='api',partition_map={'fund':'fund'}))
    def credentials(key):service.vault.put('secret','adapter:'+conn['id'],{'api_key':key,'api_secret':'synthetic'})
    credentials('first-key');mock_network(monkeypatch,responses());service.commit(service.preview_api(conn['id'])['preview_id'],True)
    assert dashboard(service.vault)['sources'][0]['account']=='Synthetic'
    first=dashboard(service.vault)['holdings'];fingerprint=service.vault.get('account',account)['fingerprint']
    assert first[0]['value'] is None and first[0]['valuation_kind']=='quantity'
    credentials('replacement-key');mock_network(monkeypatch,responses());service.commit(service.preview_api(conn['id'])['preview_id'])
    assert service.vault.get('account',account)['fingerprint']==fingerprint
    newer=service.registry.inspect(release('1.1.0'))
    assert service.registry.load('dev.example.bybit')['digest']==original['digest'] # inspection is not authorization
    install(newer)
    mock_network(monkeypatch,responses());service.run(conn['id'])
    assert service.vault.all('import_run')[-1]['adapter']['policy']['version']=='1.0.0'
    record=service.vault.get('adapter','dev.example.bybit');rollback=service.registry.change(record['id'],'rollback',record['revision'],original['digest']);install(rollback)
    assert len(service.vault.all('snapshot'))==3 # rollback never removes posted history
    mock_network(monkeypatch,responses());service.run(conn['id'])
    assert {h['id'] for h in dashboard(service.vault)['holdings']}=={h['id'] for h in first}
    values=responses();values[0]['result']['userID']=999;values[1]['result']['memberId']='999';mock_network(monkeypatch,values)
    before=len(service.vault.all('snapshot'));service.run(conn['id'])
    assert service.vault.get('adapter_job',conn['id'])['status']=='error' and len(service.vault.all('snapshot'))==before
    other=Vault(tmp_path/'restored',test_key=b'R'*32)
    try:
        restore_backup(other,export_backup(service.vault,'synthetic password'),'synthetic password')
        assert other.all('secret')==[] and other.all('adapter_blob')==[]
        assert other.all('api_policy') and not other.all('adapter_connection')[0]['verified']
        assert dashboard(other)['holdings']
    finally:other.db.close()


def test_policy_v2_cannot_be_used_to_bypass_preflight_with_v1_package(service):
    service,key=service;store=service.registry.policies;checked=store.inspect(signed(policy(),key));store.install(checked['preview_id'],checked['digest'])
    from backend.adapters.cli import api_example
    files=api_example();m=read_json(files['manifest.json']);m.update(api_policy=policy()['id'],api_policy_hash=digest(canonical(policy())),operations=['identity']);files['manifest.json']=canonical(m)
    with pytest.raises(AdapterError,match='协议 2'):service.registry.inspect(build_package(files,Ed25519PrivateKey.generate()))


def test_policy_rejects_arbitrary_auth_and_cyclic_dependencies():
    for change in [lambda p:p['auth'].update(kind='custom_script'),lambda p:p.update(origin='https://public.example/path'),
        lambda p:p['operations']['fund'].update(parameters={'x':{'source':'response','operation':'fund','path':'account_type'}}),
        lambda p:p['operations']['identity'].update(fields={'api_key':'result.apiKey'}),
        lambda p:p['operations']['fund'].update(parameters={'coin':{'source':'config','key':'coin'}})]:
        raw=policy();change(raw)
        with pytest.raises(AdapterError,match='POLICY_SCHEMA'):validate(raw)


def test_empty_balances_need_reviewed_contract_and_nonempty_failure_never_clears(monkeypatch):
    values=responses();values[1]['result']['balance']=[];mock_network(monkeypatch,copy.deepcopy(values))
    assert acquire(policy(),manifest(),{'api_key':'test','api_secret':'test'},{}).scopes['fund']['empty_confirmed']
    raw=policy();raw['operations']['fund']['empty_is_complete']=False;mock_network(monkeypatch,values)
    with pytest.raises(AdapterError,match='API_EMPTY'):acquire(raw,manifest(),{'api_key':'test','api_secret':'test'},{})


def test_valued_scope_checks_amounts_in_host_not_only_parser(monkeypatch):
    raw=policy();op=raw['operations']['fund'];op['fields']['value']='usdValue';op['metadata']['total']='result.total'
    raw['scopes']['fund'].update(kind='valued',value='value',total='total')
    values=responses();values[1]['result']['total']='103';values[1]['result']['balance'][0]['usdValue']='100';values[1]['result']['balance'][1]['usdValue']='3'
    mock_network(monkeypatch,copy.deepcopy(values))
    assert acquire(raw,manifest(),{'api_key':'test','api_secret':'test'},{}).scopes['fund']['totals']=={'USD':Decimal('103')}
    values[1]['result']['total']='104';mock_network(monkeypatch,values)
    with pytest.raises(AdapterError,match='API_TOTALS'):acquire(raw,manifest(),{'api_key':'test','api_secret':'test'},{})


def test_changed_policy_requires_reauthorization_and_displays_old_target(service,monkeypatch):
    service,maintainer=service;developer=Ed25519PrivateKey.generate()
    files=example(policy_document=signed(policy(),maintainer))
    old=service.registry.inspect(build_package(files,developer))
    service.registry.install(old['preview_id'],old['digest'],permission_hash(old['manifest']))
    account=service.create_account('dev.example.bybit','Synthetic')['id']
    conn=service.configure(ConnectionBody(adapter_id='dev.example.bybit',account_id=account,kind='api',partition_map={'fund':'fund'}))
    service.vault.put('secret','adapter:'+conn['id'],{'api_key':'test','api_secret':'test'})
    mock_network(monkeypatch,responses());service.commit(service.preview_api(conn['id'])['preview_id'])
    conn=service.vault.get('adapter_connection',conn['id'])
    conn=service.configure(ConnectionBody(adapter_id=conn['adapter_id'],account_id=account,kind='api',partition_map={'fund':'fund'},expected_revision=conn['revision'],schedule={'mode':'interval'}),conn['id'])
    changed=policy();changed['version']='1.1.0';changed['origin']='https://synthetic.example'
    m=read_json(files['manifest.json']);m.update(version='1.1.0',api_policy_hash=digest(canonical(changed)))
    files.update({'manifest.json':canonical(m),'service.folio-policy':signed(changed,maintainer)})
    preview=service.registry.inspect(build_package(files,developer))
    assert preview['previous_policy']['policy']['origin']=='https://api.bybit.com'
    assert service.vault.get('adapter_connection',conn['id'])['schedule']['mode']=='interval'
    with pytest.raises(AdapterError):service.registry.install(preview['preview_id'],preview['digest'],permission_hash(old['manifest']))
    service.registry.install(preview['preview_id'],preview['digest'],permission_hash(preview['manifest']))
    updated=service.vault.get('adapter_connection',conn['id'])
    assert updated['schedule']['mode']=='off' and not updated['verified']


def test_retired_policy_routes_protect_writes_and_export_retained_signed_record(service):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    service,key=service
    # Prepare an old signed record directly, never through current write routes.
    store=service.registry.policies
    preview=store.inspect(signed(policy(),key))
    store.install(preview['preview_id'],preview['digest'])
    retained=service.vault.all('api_policy')
    with TestClient(create_app(service.vault,run_scheduler=False)) as client:
        token=client.get('/api/bootstrap').json()['token'];headers={'X-Folio-Token':token}
        assert client.post('/api/adapters/policies/install',json={'preview_id':'x','digest':'y'}).status_code==403
        response=client.post('/api/adapters/policies/inspect',files={'file':('test.folio-policy',signed(policy(),key))},headers=headers)
        assert response.status_code==410
        assert client.post('/api/adapters/policies/install',json={'preview_id':preview['preview_id'],'digest':preview['digest']},headers=headers).status_code==410
        assert service.vault.all('api_policy')==retained
        assert client.get('/api/adapters/policies/'+preview['digest']+'/export').json()['policy']==policy()
