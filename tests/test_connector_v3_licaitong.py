"""Actual LCT Wasm and the frozen certificate baseline; synthetic documents only."""
import base64
import copy
import json
import importlib.util
import time
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat

from backend.adapters.package import build_package,canonical,digest,read_json
from backend.connector_v3 import mailbox,runtime
from backend.connector_v3.authorization import Authorization
from backend.connector_v3.broker import Simulator
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import verify
from backend.connector_v3.package import inspect_package,permission_digest
from backend.connector_v3.runtime import RunContext,run
from backend.connector_v3.schema import Step
from backend.connector_v3.service import ConnectionBody,ConnectorService
from backend.connector_v3.tooling import load_files,test_package as replay_package
from backend.licaitong import parse_pages
from backend.models import Schedule
from backend.vault import Vault
from tests.test_connector_v3_paged_evidence import certificate_pdf
from tests.test_licaitong import certificate_pages

ROOT=Path(__file__).parents[1]/'backend/connector_v3/packages/licaitong'


@pytest.fixture
def package(monkeypatch,tmp_path):
    key=Ed25519PrivateKey.generate()
    public=digest(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))
    monkeypatch.setattr('backend.connector_v3.package.official_key',lambda:public)
    monkeypatch.setattr('backend.adapters.registry.BUNDLED',tmp_path/'no-production-bundles')
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED',tmp_path/'no-production-bundles')
    return inspect_package(build_package(load_files(ROOT),key))


@pytest.fixture(scope='module')
def compiled():
    config=wasmtime.Config();config.consume_fuel=True;config.wasm_threads=False
    engine=wasmtime.Engine(config);module=wasmtime.Module(engine,(ROOT/'connector.wasm').read_bytes())
    assert not module.imports
    return engine,module


@pytest.fixture
def fast_wasm(monkeypatch,compiled):
    engine,module=compiled
    def step(_bytes,payload,*,fuel,deadline,cancel):
        assert not cancel.is_set() and time.monotonic()<deadline
        store=wasmtime.Store(engine);store.set_fuel(fuel);store.set_limits(memory_size=128*1024*1024)
        instance=wasmtime.Instance(store,module,[]);exports=instance.exports(store);memory=exports['memory']
        raw=canonical(payload);pointer=exports['alloc'](store,len(raw));memory.write(store,raw,pointer)
        packed=exports['step'](store,pointer,len(raw))&((1<<64)-1);start,length=packed>>32,packed&0xffffffff
        return Step.model_validate(read_json(bytes(memory.read(store,start,start+length)))),store.get_fuel()
    monkeypatch.setattr(runtime,'execute_step',step)


def execute(package,pages):
    manifest,_=package.contents()
    context=RunContext(connection_id='synthetic-link',account_id='synthetic-account',method='file',scopes=['holdings'])
    grant=Authorization.accept(package,accepted_digest=package.digest,accepted_permissions=permission_digest(manifest),
        connection_id=context.connection_id,account_id=context.account_id,method='file',scopes=['holdings'])
    op=manifest.operations['certificate']
    broker=Simulator([{'request':{'capability':op.capability,'spec':op.spec,'arguments':{}},
        'response':{'data':{'text':'\n'.join(pages),'pages':pages,'source_hash':'a'*64},'complete':True}}],
        frozenset(manifest.required_host_capabilities))
    output=run(package,grant,context,broker)
    return output


def compare(output,pages,package):
    old=parse_pages(pages,'synthetic');batch=output.result['batches'][0]
    assert batch['as_of']==old.as_of.isoformat() and batch['timestamp_kind']=='source' and batch['valuation']=='source'
    assert Decimal(batch['totals']['CNY'])==Decimal(old.summary['total'])
    assert output.result['identity']['value']=='123456789012345678'
    for new,previous in zip(batch['holdings'],old.holdings,strict=True):
        assert (new['symbol'],new['name'],new['currency'],new['category'],new['risk'])==(previous.symbol,previous.name,previous.currency,previous.category,previous.risk)
        assert Decimal(new['quantity'])==previous.quantity and Decimal(new['value'])==previous.value
        assert all(new[field] is None for field in ('price','price_as_of','cost','settled'))
    manifest,_=package.contents()
    assert verify(manifest,replace(output,simulation=False)).batches[0].as_of==old.as_of


def test_all_signed_replays_use_the_actual_isolated_wasm(package):
    result=replay_package(package)
    assert len(result)==14 and sum(r['outcome']=='passed' for r in result.values())==4


def test_generated_manifest_and_replays_are_current_and_match_the_proof(tmp_path):
    spec=importlib.util.spec_from_file_location('synthetic_lct_generator',ROOT/'generate.py')
    generator=importlib.util.module_from_spec(spec);spec.loader.exec_module(generator)
    generator.ROOT=tmp_path
    (tmp_path/'certificate-proof.json').write_bytes((ROOT/'certificate-proof.json').read_bytes())
    for name in ('web-layout.json','web-proof.json','web-network.json'):(tmp_path/name).write_bytes((ROOT/name).read_bytes())
    generator.generate()
    manifest=read_json((ROOT/'manifest.json').read_bytes())
    for name in ('manifest.json',*manifest['tests']):assert (ROOT/name).read_bytes()==(tmp_path/name).read_bytes()
    proof=read_json((ROOT/'certificate-proof.json').read_bytes())
    for operation in ('certificate','attachment'):assert manifest['operations'][operation]['spec']['proof']==proof


def test_compiled_artifact_omits_local_paths_and_distributed_notices_match_lock():
    import re,tomllib
    binary=(ROOT/'connector.wasm').read_bytes()
    for location in (str(ROOT.parents[3]),str(Path.home())):
        for path in (location,location.replace('\\','/')):assert path.encode() not in binary
    lock=tomllib.loads((ROOT/'Cargo.lock').read_text(encoding='utf-8'))
    notices=(ROOT/'THIRD_PARTY_LICENSES.txt').read_text(encoding='utf-8')
    # Cargo.lock also records six unselected optional derive dependencies.
    # The release audit compares the actual normal/build Cargo tree; here every
    # distributed notice must match the pinned archive, including direct deps.
    locked={(p['name'],p['version']):p for p in lock['package'] if p.get('source','').startswith('registry+')}
    included=re.findall(r'^([a-z0-9_-]+) ([0-9]+\.[0-9]+\.[0-9]+)$',notices,re.M)
    assert included and len(included)==len(set(included))
    for dependency in included:assert locked[dependency]['checksum'] in notices
    direct=set()
    for config in (ROOT/'Cargo.toml',ROOT/'../../sdk/Cargo.toml'):
        for name,spec in tomllib.loads(config.read_text(encoding='utf-8'))['dependencies'].items():
            if not isinstance(spec,dict) or 'path' not in spec:direct.add(name)
    assert direct<={name for name,_ in included}


@pytest.mark.parametrize('variant',['normal','wrapped','headers','precision'])
def test_package_financials_and_unknowns_match_unchanged_legacy(package,fast_wasm,variant):
    pages=certificate_pages()
    if variant=='wrapped':pages[0]=pages[0].replace('测试指数ETF联接A','测试指数ETF\n联接A')
    if variant=='precision':pages[0]=pages[0].replace('2.50','2.12345678')
    if variant=='headers':
        split=pages[0].index('02 测试');first,rest=pages[0][:split],pages[0][split:]
        pages[0]=first+'编号(no.): 202609010000000001\n1 / 2'
        pages[1]='序号\nNO.\n基金名称\nFund name\n'+rest.replace('1 /\n2','2 / 2')+'\n腾安基金销售（深圳）有限公司'
    compare(execute(package,pages),pages,package)


@pytest.mark.parametrize('old,new',[
    ('1,334.56元','1,334.55元'),('02 测试货币A','03 测试货币A'),('000002 100.00','000001 100.00'),
    ('100.00 100.00','0.00 100.00'),('100.00 100.00','100.00 -100.00'),('100.00 100.00','100.00 NaN'),
    ('1,234.56\n','12,34.56\n'),('1,234.56\n','1,234.560\n'),('000002 100.00 100.00','000002 100.00'),
    ('02 测试货币A 000002 100.00 100.00',''),('注意事项','其他标题'),('查询市值(元)','查询市值(美元)'),
    ('09月01日','02月31日'),('1 /\n2','1 /\n3'),('1 /\n2','2 /\n2'),
    ('202609010000000001','202609010000000009'),('序号\n','序号\n无法识别的一行\n'),
    ('10时02分03秒','10时02分'),('100.00 100.00','100.0 100.00'),('100.00 100.00','100.123456789 100.00'),
])
def test_package_rejects_partial_or_malformed_source_before_result(package,fast_wasm,old,new):
    pages=certificate_pages();pages[0]=pages[0].replace(old,new)
    with pytest.raises(ConnectorError,match='INCOMPLETE'):execute(package,pages)


def bulk_pages():
    base=certificate_pages()[0];header=base[:base.index('01 测试')].replace('1,334.56','1,000.00')
    pages=[]
    for page in range(20):
        top=header if page==0 else '序号\nNO.\n基金名称\nFund name\n'
        rows='\n'.join(f'{i} 合成测试基金{i} {i:06} 1.00 1.00' for i in range(page*50+1,page*50+51))
        end='\n注意事项\n腾安基金销售（深圳）有限公司' if page==19 else ''
        pages.append(top+rows+end+f'\n编号(NO.): 202609010000000001\n{page+1} / 20')
    return pages


def test_thousand_rows_preserve_the_existing_budget_in_the_real_bounded_runtime(package,monkeypatch):
    fuel=[];original=runtime.execute_step
    def measured(*args,**kwargs):
        result=original(*args,**kwargs);fuel.append(result[1]);return result
    monkeypatch.setattr(runtime,'execute_step',measured)
    pages=bulk_pages();output=execute(package,pages);compare(output,pages,package)
    assert len(output.result['batches'][0]['holdings'])==1000 and fuel[-1]>0
    print({'synthetic_rows':1000,'fuel_remaining':fuel[-1]})


@pytest.fixture
def installed(tmp_path,package):
    vault=Vault(tmp_path,test_key=b'L'*32);service=ConnectorService(vault,enabled=True)
    p=service.inspect(package.raw);service.install(p['preview_id'],p['digest'],p['permission_hash'])
    account=service.create_account('org.folio.licaitong','合成理财通账户')['id']
    yield service,account,p
    service.close();vault.db.close()


def configure(installed,method):
    service,account,p=installed
    return service.configure(ConnectionBody(adapter_id='org.folio.licaitong',account_id=account,method=method,scopes=['holdings'],
        accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']


def documents(monkeypatch,service,items):
    service.vault.put('config','usmart_mail',{'username':'synthetic@example.test','host':'imap.163.com','mail_provider':'imap'})
    service.vault.put('secret','mail',{'auth_code':'SYNTHETIC-TEST-AUTH'})
    original=mailbox.execute
    def transport(kind,payload,**limits):
        if kind!='mail':return original(kind,payload,**limits)
        assert payload['spec']['sender']=='Licaitong_kf@tencent.com'
        assert payload['spec']['subject']=='腾讯理财通持有明细证明' and payload['spec']['suffix']=='.pdf'
        return {'attachments':[{'data':base64.b64encode(data).decode(),'source_hash':digest(data)} for data in items]}
    monkeypatch.setattr(mailbox,'execute',transport)


def test_actual_package_encrypted_file_preview_commit_duplicate_and_historical_import(installed):
    service,_,_=installed;key=configure(installed,'file')
    pages=certificate_pages();newer=[p.replace('09月01日','09月02日') for p in pages]
    data=certificate_pdf(newer,'synthetic-password')
    p=service.preview(key,data=data,password='synthetic-password')
    assert not service.vault.all('snapshot') and len(p['snapshots'][0]['holdings'])==2
    assert p['snapshots'][0]['summary']['cost_carry']=='confirmed_equal_quantity.v1'
    service.commit(p['preview_id'])
    service.commit(service.preview(key,data=data,password='synthetic-password')['preview_id'])
    p=service.preview(key,data=certificate_pdf(pages));assert p['snapshots'][0]['historical']
    service.commit(p['preview_id'])
    assert len(service.vault.all('snapshot'))==2 and service.vault.all('current')[0]['as_of'].startswith('2026-09-02')
    rows=service.vault.all('snapshot')[0]['holdings'];assert all(h['price'] is None and h['cost'] is None for h in rows)
    raw=json.dumps([service.vault.all('snapshot'),service.vault.all('import_run')],ensure_ascii=False)
    assert all(private not in raw for private in ('synthetic-password','测试姓名','123456789012345678','202609010000000001'))


def test_actual_mail_preserves_all_history_and_confirmed_plan_reuses_only_saved_password(installed,monkeypatch):
    service,_,_=installed;pages=certificate_pages()
    newer=certificate_pdf([p.replace('09月01日','09月02日') for p in pages],'synthetic-password')
    older=certificate_pdf(pages,'synthetic-password')
    documents(monkeypatch,service,[newer,older,older]);key=configure(installed,'mail')
    service.credentials(key,{'pdf_password':'synthetic-password'})
    p=service.preview(key);assert len(p['snapshots'])==2 and not service.vault.all('snapshot')
    service.commit(p['preview_id']);assert len(service.vault.all('snapshot'))==2
    c=service.connection(key);service.schedule(key,Schedule(mode='interval',minutes=30),c['revision'])
    service.scheduled_run(key)
    assert service.vault.get('connector_job',key)['status']=='success' and len(service.vault.all('snapshot'))==2
    assert service.vault.all('current')[0]['as_of'].startswith('2026-09-02')


@pytest.mark.parametrize('case',['account','revision','unreadable','missing-page','password'])
def test_mail_failure_is_atomic_and_preserves_previous_holdings(installed,monkeypatch,case):
    service,_,_=installed;file=configure(installed,'file');pages=certificate_pages()
    service.commit(service.preview(file,data=certificate_pdf(pages))['preview_id'])
    saved=copy.deepcopy(service.vault.all('snapshot'))
    bad=copy.deepcopy(pages)
    if case=='account':bad=[p.replace('123456789012345678','123456789012345679') for p in bad]
    elif case=='revision':bad[0]=bad[0].replace('测试货币A','不同基金名称')
    elif case=='missing-page':bad=bad[:1]
    item=b'not-pdf' if case=='unreadable' else certificate_pdf(bad,'SYNTHETIC-WRONG-PASSWORD' if case=='password' else None)
    documents(monkeypatch,service,[certificate_pdf(pages),item])
    key=configure(installed,'mail')
    code={'account':'IDENTITY','revision':'SOURCE_CHANGED','unreadable':'INPUT','missing-page':'EVIDENCE','password':'INPUT'}[case]
    with pytest.raises(ConnectorError,match='CONNECTOR_'+code):service.preview(key)
    assert service.vault.all('snapshot')==saved and not service.connection(key)['verified']


def test_guest_cannot_drop_queried_history_or_add_a_unit_price(installed,monkeypatch):
    from backend.connector_v3 import service as module
    service,_,_=installed;pages=certificate_pages()
    documents(monkeypatch,service,[certificate_pdf(pages),certificate_pdf([p.replace('09月01日','08月31日') for p in pages])])
    key=configure(installed,'mail');captured=[];original=module.run
    def capture(*args,**kwargs):
        result=original(*args,**kwargs);captured.append(result);return result
    monkeypatch.setattr(module,'run',capture)
    service.preview(key);output=captured[0];manifest=service.load('org.folio.licaitong').contents()[0]
    bad=copy.deepcopy(output.result);bad['history']=[];bad['identity']['evidence']=bad['batches'][0]['evidence']
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,replace(output,result=bad))
    bad=copy.deepcopy(output.result);bad['batches'][0]['holdings'][0]['price']='493.824'
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,replace(output,result=bad))


def test_independent_publisher_uses_the_same_wasm_file_path_without_official_exception(tmp_path):
    files=load_files(ROOT);value=read_json(files['manifest.json'])
    value.update(id='dev.example.paged-certificate',name='合成独立平台',author='Synthetic Developer')
    files['manifest.json']=canonical(value)
    vault=Vault(tmp_path,test_key=b'T'*32);service=ConnectorService(vault,enabled=True)
    try:
        p=service.inspect(build_package(files,Ed25519PrivateKey.generate()))
        service.install(p['preview_id'],p['digest'],p['permission_hash'])
        account=service.create_account(value['id'],'独立证明账户')['id']
        key=service.configure(ConnectionBody(adapter_id=value['id'],account_id=account,method='file',scopes=['holdings'],
            accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
        service.commit(service.preview(key,data=certificate_pdf(certificate_pages()))['preview_id'])
        assert len(vault.all('snapshot'))==1
        assert vault.all('snapshot')[0]['platform_id']==value['id']
        assert vault.all('snapshot')[0]['summary']['cost_carry']=='confirmed_equal_quantity.v1'
    finally:service.close();vault.db.close()


def test_same_quantity_cost_requires_confirmation_across_file_mail_and_account_rename(installed,fast_wasm,monkeypatch):
    from backend.cost_review import CarryBody,carry_candidates,confirm_carry,CostConflict
    from backend.portfolio import dashboard
    service,account,_=installed;key=configure(installed,'file');pages=certificate_pages()
    service.commit(service.preview(key,data=certificate_pdf(pages))['preview_id'])
    first=next(h for h in dashboard(service.vault)['holdings'] if h['symbol']=='000001')
    service.vault.put('override',first['id'],{'snapshot_id':first['snapshot_id'],'cost':'1000'})
    newer=[p.replace('09月01日','09月02日') for p in pages]
    documents(monkeypatch,service,[certificate_pdf(newer)]);mail=configure(installed,'mail')
    service.commit(service.preview(mail)['preview_id'])
    record=service.vault.get('account',account);record['name']='重命名后的本地账户';service.vault.put('account',account,record)
    rows=dashboard(service.vault)['holdings'];candidate=carry_candidates(service.vault,rows)[0]
    assert candidate['holding_id']==first['id'] and candidate['cost']=='1000'
    assert candidate['provider']=='理财通' and candidate['account']=='重命名后的本地账户'
    assert next(h for h in rows if h['id']==first['id'])['cost'] is None
    body=CarryBody(**candidate,confirmed_no_activity=True);confirm_carry(service.vault,body)
    row=next(h for h in dashboard(service.vault)['holdings'] if h['id']==first['id'])
    assert row['cost']=='1000' and row['cost_source']=='confirmed_carry'
    with pytest.raises(CostConflict):confirm_carry(service.vault,body)
