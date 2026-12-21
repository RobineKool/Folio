"""Synthetic PDF bytes through the real extractor, Wasm and transaction path."""
import base64
import copy
from dataclasses import replace
from decimal import Decimal
import io
import json

import pytest
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject,NameObject,DecodedStreamObject,ArrayObject,NumberObject

from backend.adapters.package import canonical,digest,build_package
from backend.backup import export_backup,restore_backup
from backend.connector_v3 import mailbox
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import verify
from backend.connector_v3.files import extract
from backend.connector_v3.schema import CostActivity
from backend.connector_v3.service import ConnectorService,ConnectionBody
from backend.connector_v3.text_evidence import reconstruct
from backend.portfolio import dashboard
from backend.adapters.legacy_statement_costs import parse_activity
from backend.vault import Vault
from tests.test_finance import statement_text
from tests.test_cost_automation import text_with_activity
from tests.test_connector_v3_usmart import ROOT,package,fast_wasm


def pdf(text,password=None):
    """UTF-16 CMap preserves synthetic Chinese labels without system fonts."""
    writer=PdfWriter()
    cmap=DecodedStreamObject()
    cmap.set_data(b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                  b"1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
                  b"1 beginbfrange\n<0000> <FFFF> <0000>\nendbfrange\nendcmap\nend\nend")
    cid=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/CIDFontType2'),
        NameObject('/BaseFont'):NameObject('/Synthetic'),NameObject('/DW'):NumberObject(1000)})
    font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type0'),
        NameObject('/BaseFont'):NameObject('/Synthetic'),NameObject('/Encoding'):NameObject('/Identity-H'),
        NameObject('/DescendantFonts'):ArrayObject([writer._add_object(cid)]),NameObject('/ToUnicode'):writer._add_object(cmap)})
    lines=text.splitlines()
    for start in range(0,len(lines),40):
        page=writer.add_blank_page(width=1200,height=900)
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        stream=DecodedStreamObject()
        stream.set_data(('BT /F1 10 Tf 12 TL 20 850 Td\n'+'\n'.join('<'+line.encode('utf-16-be').hex()+'> Tj T*' for line in lines[start:start+40])+'\nET').encode())
        page[NameObject('/Contents')]=writer._add_object(stream)
    if password:writer.encrypt(password)
    result=io.BytesIO();writer.write(result);return result.getvalue()


@pytest.fixture
def installed(tmp_path,package,fast_wasm):
    vault=Vault(tmp_path,test_key=b'p'*32);service=ConnectorService(vault,enabled=True)
    preview=service.inspect(package.raw)
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
    account=service.create_account('org.folio.usmart','合成结单账户')['id']
    record=service.catalog()['installed'][0]
    yield service,account,record
    service.close();vault.db.close()


def configure(installed,method):
    service,account,p=installed
    return service.configure(ConnectionBody(adapter_id=p['id'],account_id=account,method=method,scopes=['holdings'],
        accepted_digest=p['active'],accepted_permissions=p['permissions']))['id']


def mail_documents(monkeypatch,service,documents):
    service.vault.put('config','usmart_mail',{'username':'synthetic@example.test','host':'imap.163.com','mail_provider':'imap'})
    service.vault.put('secret','mail',{'auth_code':'SYNTHETIC-TEST'})
    original=mailbox.execute
    def transport(kind,payload,**limits):
        if kind!='mail':return original(kind,payload,**limits)
        assert payload['spec']['sender']=='statement@mailservice3.usmart.sg'
        return {'attachments':[{'data':base64.b64encode(data).decode(),'source_hash':digest(data)} for data in documents]}
    monkeypatch.setattr(mailbox,'execute',transport)


def test_chinese_pdf_extraction_and_password():
    text=statement_text()
    data=pdf(text,'synthetic-password')
    with pytest.raises(ConnectorError):extract(data,'pdf','wrong-password')
    assert extract(data,'pdf','synthetic-password')['text'].strip()==text.strip()


@pytest.mark.parametrize('replacement',['50.00','50.01'])
def test_pdf_wasm_preview_commit_and_unknown_cost_match_legacy(installed,replacement,tmp_path):
    service,account,_=installed;key=configure(installed,'file')
    source=statement_text().replace('50.00 60.00%',replacement+' 60.00%')
    data=pdf(source,'synthetic-password')
    p=service.preview(key,data=data,password='synthetic-password')
    assert not service.vault.all('snapshot')
    rows=p['snapshots'][0]['holdings']
    assert sum(Decimal(h['value']) for h in rows)==Decimal('150.01')
    assert all(h['cost'] is None for h in rows)
    assert p['snapshots'][0]['summary']['asset_table']['adjustments']==['ROUNDING.USD']
    assert next(h['value'] for h in rows if h['symbol']=='ROUNDING.USD')==('0.01' if replacement=='50.00' else '-0.01')
    service.commit(p['preview_id'])
    assert service.commit(service.preview(key,data=data,password='synthetic-password')['preview_id'])['saved'][0]['duplicate']
    assert len(service.vault.all('snapshot'))==1
    assert service.connection(key)['verified']
    restored=Vault(tmp_path/'restored-statement',test_key=b'R'*32)
    try:
        restore_backup(restored,export_backup(service.vault,'synthetic-backup-password'),'synthetic-backup-password')
        for vault in (service.vault,restored):
            posted=dashboard(vault)['holdings']
            assert [h['symbol'] for h in posted if h.get('row_kind')=='adjustment']==['ROUNDING.USD']
    finally:
        restored.db.close()
    assert all('synthetic-password' not in str(row) for row in service.vault.all('snapshot'))


def test_verified_activity_drives_generic_cost_and_survives_backup(installed,tmp_path):
    service,_,_=installed;key=configure(installed,'file')
    preview=service.preview(key,data=pdf(text_with_activity()));service.commit(preview['preview_id'])
    rows={h['symbol']:h for h in dashboard(service.vault)['holdings']}
    assert rows['BBB']['cost']=='50.80' and rows['BBB']['cost_source']=='statement_trades'
    assert rows['AAA']['cost'] is None
    assert service.vault.all('cost_statement')[0]['protocol']==3
    recovered=Vault(tmp_path/'recovered',test_key=b'r'*32)
    try:
        restore_backup(recovered,export_backup(service.vault,'synthetic-backup-password'),'synthetic-backup-password')
        assert {h['symbol']:h for h in dashboard(recovered)['holdings']}['BBB']['cost']=='50.80'
    finally:recovered.db.close()


@pytest.mark.parametrize('old,new',[
 ('买入股票费用 USD -0.80 2026-09-08 BBB 测试乙',''),
 ('总买入金额 50.00','总买入金额 60.00'),
 ('证券提存\n业务类型 账户类型 证券 数量 时间 备注\n暂无数据','证券提存\nBBB 转入 0.5'),
])
def test_incomplete_activity_keeps_holdings_but_never_invents_cost(installed,old,new):
    service,_,_=installed;key=configure(installed,'file')
    p=service.preview(key,data=pdf(text_with_activity().replace(old,new)))
    assert not p['snapshots'][0]['summary']['statement_activity']['complete']
    service.commit(p['preview_id'])
    assert all(h['cost'] is None for h in dashboard(service.vault)['holdings'])


def test_mail_retains_all_dates_deduplicates_bytes_and_does_not_roll_back_current(installed,monkeypatch):
    service,_,_=installed
    newer=pdf(text_with_activity().replace('2026-09-09','2026-09-10').replace('2026-09-08','2026-09-09'))
    older=pdf(text_with_activity())
    mail_documents(monkeypatch,service,[newer,older,older])
    key=configure(installed,'mail')
    p=service.preview(key)
    assert len(p['snapshots'])==2
    assert [s['as_of'][:10] for s in p['snapshots']]==['2026-09-08','2026-09-09']
    service.commit(p['preview_id'])
    assert len(service.vault.all('snapshot'))==2 and len(service.vault.all('current'))==1
    assert service.vault.all('current')[0]['as_of'].startswith('2026-09-09')
    service.commit(service.preview(key)['preview_id'])
    assert len(service.vault.all('snapshot'))==2


@pytest.mark.parametrize('change',['account','revision','unreadable'])
def test_mail_conflicts_or_unreadable_document_are_atomic(installed,monkeypatch,change):
    service,_,_=installed
    first=pdf(statement_text())
    second=pdf(statement_text().replace('12345678','12345679')) if change=='account' else (
        pdf(statement_text().replace('测试甲','另一名称')) if change=='revision' else b'not-pdf')
    mail_documents(monkeypatch,service,[first,second]);key=configure(installed,'mail')
    with pytest.raises(ConnectorError):service.preview(key)
    assert not service.vault.all('snapshot') and not service.connection(key)['verified']


def test_guest_cannot_omit_queried_history_or_invent_fees(installed,monkeypatch):
    import backend.connector_v3.service as module
    service,_,_=installed
    docs=[pdf(text_with_activity()),pdf(text_with_activity().replace('2026-09-08','2026-09-07'))]
    mail_documents(monkeypatch,service,docs);key=configure(installed,'mail')
    captured=[];original=module.run
    def capture(*args,**kwargs):
        result=original(*args,**kwargs);captured.append(result);return result
    monkeypatch.setattr(module,'run',capture)
    service.preview(key);output=captured[0];manifest=service.load('org.folio.usmart').contents()[0]
    altered=copy.deepcopy(output.result)
    altered['history']=[]
    altered['identity']['evidence']=altered['batches'][0]['evidence']
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,replace(output,result=altered))
    altered=copy.deepcopy(output.result);altered['batches'][0]['cost_activity']['trades'][0]['fee']='0'
    with pytest.raises(ConnectorError,match='EVIDENCE'):verify(manifest,replace(output,result=altered))


def test_activity_proof_matches_existing_parser_without_platform_dispatch():
    proof=json.loads((ROOT/'statement-proof.json').read_text(encoding='utf-8'))
    _,batch=reconstruct(proof,{'text':text_with_activity()},'r1')
    old=parse_activity(text_with_activity(),'2026-09-08')
    assert batch.cost_activity.complete==old['complete']
    assert [{k:v for k,v in t.model_dump().items() if k not in ('market','currency')} for t in batch.cost_activity.trades]==old['trades']
    text=text_with_activity()
    for a,b in [('股票交易明细','Trades'),('期权交易明细','Options'),('资金出入','Cash'),('证券提存','Transfers'),
                ('沽空融资利息','Interest'),('买入股票','Purchase'),('卖出股票','Sale'),('费用','Fee')]:
        text=text.replace(a,b);proof=json.loads(json.dumps(proof,ensure_ascii=False).replace(a,b))
    _,batch=reconstruct(proof,{'text':text},'r1')
    assert batch.cost_activity.complete and batch.cost_activity.trades[0].fee=='0.80'


def test_self_signed_third_party_uses_identical_file_and_cost_capabilities(installed):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    service,_,_=installed;manifest,files=service.load('org.folio.usmart').contents()
    document=json.loads(files['manifest.json']);document.update(id='dev.example.statement',name='合成独立平台',author='Synthetic Developer')
    files['manifest.json']=canonical(document)
    checked=service.inspect(build_package(files,Ed25519PrivateKey.generate()))
    service.install(checked['preview_id'],checked['digest'],checked['permission_hash'])
    account=service.create_account(document['id'],'独立测试账户')['id']
    record=next(p for p in service.catalog()['installed'] if p['id']==document['id'])
    key=configure((service,account,record),'file')
    service.commit(service.preview(key,data=pdf(text_with_activity()))['preview_id'])
    rows={h['symbol']:h for h in dashboard(service.vault)['holdings']}
    assert rows['BBB']['source']=='custom.dev.example.statement'
    assert rows['BBB']['cost']=='50.80'


@pytest.mark.parametrize('case',['future','duplicate','undeclared','retrieved'])
def test_history_cannot_expand_write_scope_or_override_the_latest_batch(case):
    from backend.connector_v3.schema import Result
    proof=json.loads((ROOT/'statement-proof.json').read_text(encoding='utf-8'))
    identity,batch=reconstruct(proof,{'text':statement_text()},'r1')
    value={'identity':identity.model_dump(mode='json'),'batches':[batch.model_dump(mode='json')]}
    old=batch.model_dump(mode='json');old['as_of']='2026-09-07T00:00:00+08:00';value['history']=[old]
    if case=='future':old['as_of']='2026-09-09T00:00:00+08:00'
    elif case=='duplicate':value['history'].append(copy.deepcopy(old))
    elif case=='undeclared':old['scope']='another_account_scope'
    else:old['timestamp_kind']='retrieved'
    with pytest.raises(ValueError):Result.model_validate(value)


def test_historical_preview_never_claims_older_file_will_clear_current_holdings(installed):
    service,_,_=installed;key=configure(installed,'file')
    newer=pdf(statement_text().replace('2026-09-08','2026-09-09'))
    service.commit(service.preview(key,data=newer)['preview_id'])
    preview=service.preview(key,data=pdf(statement_text()))
    assert preview['snapshots'][0]['historical']
    service.commit(preview['preview_id'])
    assert len(service.vault.all('snapshot'))==2
    assert service.vault.all('current')[0]['as_of'].startswith('2026-09-09')
