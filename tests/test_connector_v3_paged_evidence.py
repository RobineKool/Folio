"""Synthetic paginated documents against the unchanged certificate baseline."""
import copy
import base64
import io
import json
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pypdf import PdfWriter

from backend.adapters.package import build_package,canonical,read_json
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import statement,verify
from backend.connector_v3.files import FileSpec,extract
from backend.connector_v3 import mailbox
from backend.connector_v3.mailbox import MailboxBroker
from backend.connector_v3.host import HostBroker
from backend.connector_v3.package import inspect_package
from backend.connector_v3.paged_evidence import CAPABILITY,PagedPortfolioProof,reconstruct
from backend.connector_v3.runtime import RunOutput
from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectionBody,ConnectorService
from tests.reference.certificate import parse_pages
from backend.vault import Vault
from tests.test_connector_v3 import scripted
from tests.test_connector_v3_usmart_statement import pdf
from tests.reference.data import certificate_pages

ROOT=Path(__file__).parents[1]/'backend/connector_v3'


@pytest.fixture
def proof():return read_json((ROOT/'packages/licaitong/certificate-proof.json').read_bytes())


def observation(pages):return {'pages':pages,'text':'\n'.join(pages)}


def certificate_pdf(pages,password=None):
    writer=PdfWriter()
    for page in pages:writer.append(io.BytesIO(pdf(page)))
    if password:writer.encrypt(password)
    result=io.BytesIO();writer.write(result);return result.getvalue()


def baseline_result(pages):
    old=parse_pages(pages,'synthetic')
    return {'identity':{'kind':'stable','value':'123456789012345678','evidence':['r1']},
        'batches':[{'scope':'holdings','kind':'quantity_value','as_of':old.as_of.isoformat(),
            'timestamp_kind':'source','valuation':'source','evidence':['r1'],'warnings':old.warnings,
            'totals':{'CNY':old.summary['total']},'holdings':[
                {'symbol':h.symbol,'name':h.name,'currency':h.currency,'market':'cn_fund','category':h.category,
                    'risk':h.risk,'quantity':str(h.quantity),'value':str(h.value),'note':h.note} for h in old.holdings]}]}


def manifest(proof):
    value=read_json((ROOT/'examples/statement/manifest.json').read_bytes())
    value.update(id='dev.example.certificate',name='合成分页资产证明',tests=['tests/synthetic.json'])
    value['scopes']['holdings']['kind']='quantity_value'
    value['required_host_capabilities']+=['mail.attachments',CAPABILITY]
    for key in ('statement','attachment'):
        value['operations'][key]['spec']={'format':'pdf','proof':proof}
    value['operations']['mailbox']['spec']['suffix']='.pdf'
    return Manifest.model_validate(value)


def test_precise_source_time_shares_values_categories_and_unknowns_match_legacy(proof):
    pages=certificate_pages();old=parse_pages(pages,'synthetic')
    identity,batch=reconstruct(proof,observation(pages),'r1')
    assert identity.value=='123456789012345678' and identity.kind=='stable'
    assert batch.as_of==old.as_of and batch.as_of.isoformat()=='2026-09-01T10:02:03+08:00'
    assert batch.timestamp_kind=='source' and batch.valuation=='source'
    assert Decimal(batch.totals['CNY'])==sum(h.value for h in old.holdings)
    for new,previous in zip(batch.holdings,old.holdings,strict=True):
        assert (new.symbol,new.name,new.currency,new.category)==(previous.symbol,previous.name,previous.currency,previous.category)
        assert Decimal(new.quantity)==previous.quantity and Decimal(new.value)==previous.value
        assert new.price is None and new.price_as_of is None and new.cost is None and new.settled is None
    for private in ('测试姓名','000000190001010000','123456789012345678','202609010000000001'):
        assert private not in batch.model_dump_json()


@pytest.mark.parametrize('old,new',[
    ('1,334.56元','1,334.55元'),('02 测试货币A','03 测试货币A'),('000002 100.00','000001 100.00'),
    ('100.00 100.00','0.00 100.00'),('100.00 100.00','100.00 -100.00'),('100.00 100.00','100.00 NaN'),
    ('1,234.56\n','12,34.56\n'),('1,234.56\n','1,234.560\n'),
    ('000002 100.00 100.00','000002 100.00'),('02 测试货币A 000002 100.00 100.00',''),
    ('注意事项','其他标题'),('查询市值(元)','查询市值(美元)'),('09月01日','02月31日'),
    ('2026年09月01日','2099年09月01日'),('1 /\n2','1 /\n3'),('1 /\n2','2 /\n2'),
    ('202609010000000001','202609010000000009'),('序号\n','序号\n无法识别的一行\n'),
    ('10时02分03秒','10时02分'),('100.00 100.00','100.0 100.00'),
    ('100.00 100.00','100.123456789 100.00'),('1,334.56元','1,334.560元'),
])
def test_legacy_partial_malformed_or_unreconciled_inputs_still_fail(proof,old,new):
    pages=certificate_pages();pages[0]=pages[0].replace(old,new)
    with pytest.raises(ConnectorError):reconstruct(proof,observation(pages),'r1')


@pytest.mark.parametrize('change',['missing','order','duplicate','document_missing','document_duplicate','identity_duplicate','envelope'])
def test_page_identity_and_observation_envelope_cannot_be_spliced(proof,change):
    pages=certificate_pages();source=observation(pages)
    if change=='missing':pages.pop()
    elif change=='order':pages.reverse()
    elif change=='duplicate':pages[1]=pages[0]
    elif change=='document_missing':pages[1]=pages[1].replace('编号(NO.): 202609010000000001','')
    elif change=='document_duplicate':pages[1]+='\n编号(NO.): 202609010000000001'
    elif change=='identity_duplicate':pages[1]+='\n腾讯理财通账户 (账号:123456789012345678)'
    elif change=='envelope':source['text']+='\nUNACQUIRED'
    if change!='envelope':source=observation(pages)
    with pytest.raises(ConnectorError):reconstruct(proof,source,'r1')


def test_cross_page_wrapped_rows_and_eight_decimal_shares_preserve_original_amounts(proof):
    pages=certificate_pages();split=pages[0].index('02 测试')
    first,rest=pages[0][:split],pages[0][split:]
    pages[0]=first.replace('测试指数ETF联接A','测试指数ETF\n联接A').replace('2.50','2.12345678')+'编号(NO.): 202609010000000001\n1 / 2'
    pages[1]=rest.replace('1 /\n2','2 / 2')+'\n腾安基金销售（深圳）有限公司'
    _,batch=reconstruct(proof,observation(pages),'r1');old=parse_pages(pages,'synthetic')
    assert batch.holdings[0].name==old.holdings[0].name=='测试指数ETF联接A'
    assert Decimal(batch.holdings[0].quantity)==old.holdings[0].quantity==Decimal('2.12345678')


def test_repeated_table_headers_and_case_insensitive_document_label_match_baseline(proof):
    pages=certificate_pages();split=pages[0].index('02 测试')
    first,rest=pages[0][:split],pages[0][split:]
    pages[0]=first+'编号(no.): 202609010000000001\n1 / 2'
    pages[1]='序号\nNO.\n基金名称\nFund name\n'+rest.replace('1 /\n2','2 / 2')+'\n腾安基金销售（深圳）有限公司'
    old=parse_pages(pages,'synthetic');_,batch=reconstruct(proof,observation(pages),'r1')
    assert [h.symbol for h in batch.holdings]==[h.symbol for h in old.holdings]
    strict=copy.deepcopy(proof);strict['positions_match']='unique'
    with pytest.raises(ConnectorError):reconstruct(strict,observation(pages),'r1')


@pytest.mark.parametrize('patch',[
    {'quantity_precision':{'minimum':9,'maximum':8}}, {'value_precision':{'minimum':-1,'maximum':2}},
    {'max_pages':31},{'max_rows':1001},{'positions':{'start':'same','end':'same'}},
    {'required':['']},{'headers':['same','same']},{'timezone_minutes':841},{'script':'untrusted'},
])
def test_invalid_declaration_is_rejected_before_execution(proof,patch):
    proof.update(patch)
    with pytest.raises(ValueError):PagedPortfolioProof.model_validate(proof)


def test_patterns_stay_in_bounded_worker_and_cancellation_has_no_partial_result(proof):
    source=observation(certificate_pages())
    assert statement(proof,source,'r1')==reconstruct(proof,source,'r1')
    cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):statement(proof,source,'r1',cancel=cancel)
    proof['identity']['pattern']=r'(?P<value>(a+)+)$'
    pages=certificate_pages();pages[-1]+='\n'+'a'*4000+'!'
    before=time.monotonic()
    with pytest.raises(ConnectorError,match='TIMEOUT'):
        statement(proof,observation(pages),'r1',deadline=time.monotonic()+1)
    assert time.monotonic()-before<6


def test_source_labels_are_package_data_and_not_a_platform_dispatch(proof):
    text=json.dumps(proof,ensure_ascii=False);pages=certificate_pages()
    translations={'腾讯理财通账户':'Account','腾讯理财通':'Example Publisher','编号':'Document',
        '基金资产持有明细':'Asset certificate','基金资产合计人民币':'Total CNY','腾安基金销售':'Example Custodian',
        '截止':'As of','查询份额':'Shares','查询市值':'Value','注意事项':'Disclosures','序号':'Sequence'}
    for old,new in translations.items():
        text=text.replace(old,new);pages=[p.replace(old,new) for p in pages]
    translated=json.loads(text)
    _,batch=reconstruct(translated,observation(pages),'r1')
    assert batch.totals=={'CNY':'1334.56'} and len(batch.holdings)==2


def test_capability_and_pdf_only_contract_are_checked_at_installation(proof):
    m=manifest(proof)
    assert CAPABILITY in HostBroker.capabilities
    files={'manifest.json':canonical(m.model_dump(mode='json')),'connector.wasm':scripted({'error':{'code':'INCOMPLETE'}}),'tests/synthetic.json':b'{}'}
    raw=build_package(files,Ed25519PrivateKey.generate())
    assert inspect_package(raw,host_capabilities={'workflow.v1',*HostBroker.capabilities})
    with pytest.raises(ConnectorError,match='COMPATIBILITY'):
        inspect_package(raw,host_capabilities={'workflow.v1',*(HostBroker.capabilities-{CAPABILITY})})
    value=m.model_dump(mode='json');value['required_host_capabilities'].remove(CAPABILITY)
    with pytest.raises(ValueError):Manifest.model_validate(value)
    with pytest.raises(ValueError):FileSpec(format='text',proof=proof)


def test_real_encrypted_pdf_signed_wasm_preview_atomic_commit_and_failure_preserve_holdings(proof,tmp_path):
    pages=certificate_pages();result=baseline_result(pages);m=manifest(proof)
    module=scripted({'request':{'operation':'statement'}},{'result':result})
    raw=build_package({'manifest.json':canonical(m.model_dump(mode='json')),'connector.wasm':module,'tests/synthetic.json':b'{}'},Ed25519PrivateKey.generate())
    vault=Vault(tmp_path,test_key=b'P'*32);service=ConnectorService(vault,enabled=True)
    try:
        p=service.inspect(raw);service.install(p['preview_id'],p['digest'],p['permission_hash'])
        account=service.create_account(m.id,'合成证明账户')['id']
        key=service.configure(ConnectionBody(adapter_id=m.id,account_id=account,method='file',scopes=['holdings'],
            accepted_digest=p['digest'],accepted_permissions=p['permission_hash']))['id']
        data=certificate_pdf(pages,'synthetic-password')
        p=service.preview(key,data=data,password='synthetic-password')
        assert not vault.all('snapshot') and p['snapshots'][0]['as_of']=='2026-09-01T10:02:03+08:00'
        assert all(row['price'] is None and row['cost'] is None for row in p['snapshots'][0]['holdings'])
        service.commit(p['preview_id'])
        service.commit(service.preview(key,data=data,password='synthetic-password')['preview_id'])
        saved=copy.deepcopy(vault.all('snapshot'));assert len(saved)==1
        for document,password in ((data,'wrong-password'),(certificate_pdf(pages[:1]),'')):
            with pytest.raises(ConnectorError):service.preview(key,data=document,password=password)
            assert vault.all('snapshot')==saved
        for private in ('synthetic-password','测试姓名','000000190001010000','123456789012345678','202609010000000001'):
            assert private not in json.dumps([vault.all('snapshot'),vault.all('import_run')],ensure_ascii=False)
    finally:service.close();vault.db.close()


def test_guest_cannot_replace_verified_identity_time_amount_or_unknown_unit_price(proof):
    pages=certificate_pages();m=manifest(proof);source=extract(certificate_pdf(pages),'pdf')
    result=baseline_result(pages);receipts={'r1':{'operation':'statement','data':source,'complete':True,'empty':False}}
    def check(value):return verify(m,RunOutput('run','package','grant',value,receipts,False))
    assert check(result).batches[0].holdings[0].price is None
    for change in ('identity','time','amount','price'):
        bad=copy.deepcopy(result)
        if change=='identity':bad['identity']['value']='DIFFERENT-ACCOUNT'
        elif change=='time':bad['batches'][0]['as_of']='2026-09-01T00:00:00+08:00'
        elif change=='amount':
            bad['batches'][0]['holdings'][0]['value']='1234.55';bad['batches'][0]['totals']['CNY']='1334.55'
        else:bad['batches'][0]['holdings'][0]['price']='493.824'
        with pytest.raises(ConnectorError,match='EVIDENCE'):check(bad)


def test_mail_attachment_reuses_the_same_pdf_proof_and_cannot_skip_another_attachment(proof,tmp_path,monkeypatch):
    vault=Vault(tmp_path,test_key=b'M'*32);m=manifest(proof);pages=certificate_pages()
    data=certificate_pdf(pages,'synthetic-password')
    vault.put('config','mail_connection',{'username':'synthetic@example.test','host':'imap.163.com','mail_provider':'imap'})
    vault.put('secret','mail',{'auth_code':'SYNTHETIC-MAIL-AUTH'})
    original=mailbox.execute
    def transport(kind,payload,**limits):
        if kind!='mail':return original(kind,payload,**limits)
        from backend.adapters.package import digest
        assert payload['spec']['suffix']=='.pdf'
        return {'attachments':[{'data':base64.b64encode(data).decode(),'source_hash':digest(data)}]}
    monkeypatch.setattr(mailbox,'execute',transport)
    broker=MailboxBroker(vault,password='synthetic-password')
    try:
        limits={'deadline':time.monotonic()+30,'cancel':threading.Event()}
        query=broker.execute(m.operations['mailbox'],{},**limits)
        handle=query.data['items'][0]['handle']
        attachment=broker.execute(m.operations['attachment'],{'handle':handle},**limits)
        assert attachment.complete and len(attachment.data['pages'])==2
        assert 'AUTH' not in str(query.data) and 'password' not in str(query.data)
        receipts={'q1':{'operation':'mailbox','data':query.data,'complete':True,'empty':False},
            'r1':{'operation':'attachment','data':attachment.data,'complete':True,'empty':False}}
        result=baseline_result(pages)
        output=RunOutput('run','package','grant',result,receipts,False,method='mail')
        assert verify(m,output).batches[0].totals=={'CNY':'1334.56'}
        query.data['items'].append({'handle':'unread','source_hash':'a'*64})
        with pytest.raises(ConnectorError,match='EVIDENCE'):verify(m,output)
    finally:broker.close();vault.db.close()
