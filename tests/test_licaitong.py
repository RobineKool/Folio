"""Synthetic certificates only: no user PDFs, identity or credentials in fixtures."""
import io
from pathlib import Path
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from backend.app import create_app
from backend.licaitong import CertificateError, MAX_BYTES, parse_certificate, parse_pages
from backend.portfolio import save_snapshot, dashboard
from backend.vault import Vault


def certificate_pages():
    return [
        '''腾讯理财通
基金资产持有明细
LiCaiTong Details of fund assets holding
截止2026年09月01日10时02分03秒，测试姓名(证件号码: 000000190001010000)
其通过腾讯理财通账户 (账号:123456789012345678), 在本公司开立的基金交易账户中记录
的基金资产合计人民币1,334.56元, 查询持有明细如下:
序号
NO.
基金名称
Fund name
基金代码
Fund code
查询份额
Fund shares
查询市值(元)
Market value(CNY)
01 测试指数ETF联接A 000001 2.50 1,234.56
02 测试货币A 000002 100.00 100.00
注意事项
查询份额是已确认份额。
编号(NO.): 202609010000000001
1 /
2''',
        '''腾安基金销售（深圳）有限公司
未确认在途交易可能影响实际资产数额。
编号(NO.): 202609010000000001
2 / 2''',
    ]


def test_shares_reported_values_leading_zero_and_no_invented_nav_or_cost():
    snap = parse_pages(certificate_pages(), 'synthetic')
    assert snap.source == 'licaitong'
    assert snap.account == '微信理财通'
    assert snap.method == 'certificate'
    assert snap.as_of.isoformat() == '2026-09-01T10:02:03+08:00'
    assert [h.symbol for h in snap.holdings] == ['000001', '000002']
    assert snap.holdings[0].quantity == Decimal('2.50')
    assert snap.holdings[0].value == Decimal('1234.56')
    assert snap.holdings[0].category == 'other'  # ETF feeder is not a listed ETF.
    assert snap.holdings[1].category == 'money_fund'
    assert snap.summary['total'] == '1334.56'
    assert all(h.cost is None and h.price is None and h.price_as_of is None for h in snap.holdings)
    assert all(h.risk == 'unclassified' for h in snap.holdings)
    for private in ('测试姓名', '000000190001010000', '123456789012345678', '202609010000000001'):
        assert private not in snap.model_dump_json()


@pytest.mark.parametrize('old,new', [
    ('1,334.56元', '1,334.55元'),
    ('02 测试货币A', '03 测试货币A'),
    ('000002 100.00', '000001 100.00'),
    ('100.00 100.00', '0.00 100.00'),
    ('100.00 100.00', '100.00 -100.00'),
    ('100.00 100.00', '100.00 NaN'),
    ('1,234.56\n', '12,34.56\n'),
    ('1,234.56\n', '1,234.560\n'),
    ('000002 100.00 100.00', '000002 100.00'),
    ('02 测试货币A 000002 100.00 100.00', ''),
    ('注意事项', '其他标题'),
    ('查询市值(元)', '查询市值(美元)'),
    ('09月01日', '02月31日'),
    ('2026年09月01日', '2099年09月01日'),
    ('1 /\n2', '1 /\n3'),
    ('1 /\n2', '2 /\n2'),
    ('202609010000000001', '202609010000000009'),
    ('序号\n', '序号\n无法识别的一行\n'),
])
def test_malformed_partial_or_unreconciled_proof_rejected(old, new):
    pages = certificate_pages()
    pages[0] = pages[0].replace(old, new)
    with pytest.raises(CertificateError):
        parse_pages(pages, 'synthetic')


def test_missing_disclosure_page_rejected_even_when_table_totals_match():
    with pytest.raises(CertificateError, match='页码'):
        parse_pages(certificate_pages()[:1], 'synthetic')


def test_wrapped_fund_name_and_cross_page_table():
    pages = certificate_pages()
    split = pages[0].index('02 测试')
    first, rest = pages[0][:split], pages[0][split:]
    pages[0] = first.replace('测试指数ETF联接A', '测试指数ETF\n联接A') + '编号(NO.): 202609010000000001\n1 / 2'
    pages[1] = rest.replace('1 /\n2', '2 / 2') + '\n腾安基金销售（深圳）有限公司'
    snap = parse_pages(pages, 'synthetic')
    assert len(snap.holdings) == 2
    assert snap.holdings[0].name == '测试指数ETF联接A'


def test_non_pdf_and_size_limits():
    for data in (b'not a pdf', b'%PDF' + b' ' * MAX_BYTES):
        with pytest.raises(CertificateError):
            parse_certificate(data)


def test_password_and_blank_pdf_are_actionable():
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt('synthetic-password')
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(CertificateError, match='密码不正确'):
        parse_certificate(buf.getvalue(), 'wrong')
    with pytest.raises(CertificateError, match='文字'):
        parse_certificate(buf.getvalue(), 'synthetic-password')


@pytest.fixture
def api(tmp_path):
    from backend.connector_v3.service import ConnectionBody
    vault = Vault(tmp_path, test_key=b'L' * 32)
    pages = certificate_pages()
    app=create_app(vault, run_scheduler=False)
    service=app.state.engine.connectors
    inspected=service.inspect((Path(__file__).parents[1]/'backend/adapters/bundled/org.folio.licaitong.folio-adapter').read_bytes())
    service.install(inspected['preview_id'],inspected['digest'],inspected['permission_hash'])
    links={}
    def link(name):
        if name not in links:
            account=service.create_account('org.folio.licaitong',name)['id']
            connection=service.configure(ConnectionBody(adapter_id='org.folio.licaitong',account_id=account,
                method='file',scopes=['holdings'],accepted_digest=inspected['digest'],accepted_permissions=inspected['permission_hash']))['id']
            links[name]={'account':account,'connection':connection}
        return links[name]
    link('微信理财通')
    with TestClient(app) as client:
        headers = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        yield client, vault, headers, pages, link
    vault.db.close()


def upload(api, account='微信理财通', data=b'proof1', headers=None):
    from tests.test_connector_v3_paged_evidence import certificate_pdf
    client, _, token, pages, link = api
    writer=PdfWriter(clone_from=io.BytesIO(certificate_pdf(pages)))
    writer.add_metadata({'/Subject':data.decode('ascii')})
    body=io.BytesIO();writer.write(body)
    return client.post('/api/connectors/connections/'+link(account)['connection']+'/preview-file',
        files={'file': ('proof.pdf', body.getvalue(), 'application/pdf')}, headers=token if headers is None else headers)


def commit(client, headers, preview):
    return client.post('/api/connectors/commit',json={'preview_id':preview['preview_id']},headers=headers)


def test_preview_is_not_saved_commit_and_duplicate_do_not_double_count(api):
    client, vault, headers, _, _ = api
    result = upload(api)
    assert result.status_code == 200, result.text
    assert not vault.all('snapshot')
    assert commit(client,headers,result.json()).status_code == 200
    assert dashboard(vault, 'CNY')['gross'] == '1334.56'
    duplicate = upload(api)
    saved = commit(client,headers,duplicate.json())
    assert saved.json()['saved'][0]['duplicate'] is True
    assert len(vault.all('snapshot')) == 1
    assert dashboard(vault, 'CNY')['pnl']['unrealized'] is None


def test_update_is_full_snapshot_and_older_proof_does_not_replace(api):
    client, vault, headers, pages, _ = api
    first = upload(api).json()
    assert commit(client,headers,first).status_code==200
    pages[0] = pages[0].replace('09月01日', '09月02日').replace('1,334.56元', '1,234.56元').replace('02 测试货币A 000002 100.00 100.00', '')
    newer = upload(api, data=b'proof2').json()
    assert commit(client,headers,newer).status_code==200
    assert dashboard(vault, 'CNY')['gross'] == '1234.56'
    assert len(dashboard(vault, 'CNY')['holdings']) == 1
    pages[:] = certificate_pages()
    older = upload(api, data=b'proof3').json()
    assert commit(client,headers,older).status_code==200
    assert dashboard(vault, 'CNY')['gross'] == '1234.56'
    # The final file is byte-distinct but financially identical to the first.
    assert len(vault.all('snapshot')) == 2


def test_existing_manual_account_reused_and_types_persist(api):
    client, vault, headers, _, link = api
    snap = parse_pages(certificate_pages(), 'old-manual')
    snap.method = 'manual'
    snap.source='custom.org.folio.licaitong'
    snap.platform_id='org.folio.licaitong'
    snap.account_id=link('微信理财通')['account']
    for holding in snap.holdings:holding.market='cn_fund'
    snap.summary = {}
    snap.as_of = snap.as_of.replace(day=1, hour=1)
    manual=client.post('/api/import/manual',json=snap.model_dump(mode='json'),headers=headers)
    assert manual.status_code==200,manual.text
    assert client.post('/api/import/commit/'+manual.json()['preview_id'],json={},headers=headers).status_code==200
    holding = dashboard(vault, 'CNY')['holdings'][0]
    vault.put('override', holding['id'], {'snapshot_id': holding['snapshot_id'], 'category': 'equity_fund', 'risk': 'high', 'cost': '1000'})
    imported = upload(api).json()
    assert commit(client,headers,imported).status_code==200
    state = dashboard(vault, 'CNY')
    assert len(state['sources']) == 1
    assert len(state['holdings']) == 2
    assert state['holdings'][0]['risk'] == 'high'
    assert state['holdings'][0]['category'] == 'equity_fund'
    assert state['holdings'][0]['cost'] is None


def test_different_identity_same_name_and_same_identity_different_name_blocked(api):
    client, _, headers, pages, _ = api
    first = upload(api).json()
    assert commit(client,headers,first).status_code==200
    assert upload(api, account='重复账户').status_code == 400
    pages[0] = pages[0].replace('123456789012345678', '123456789012345679')
    assert upload(api).status_code == 400
    assert upload(api, account='第二个账户').status_code == 200


def test_pending_previews_cannot_overwrite_different_identity(api):
    client, vault, headers, pages, _ = api
    first = upload(api).json()
    pages[0] = pages[0].replace('123456789012345678', '123456789012345679')
    second = upload(api, data=b'proof2').json()
    assert commit(client,headers,first).status_code == 200
    before=vault.all('snapshot')
    result=commit(client,headers,second)
    assert result.status_code == 400 and 'CONNECTOR_CONFLICT' in result.text
    assert vault.all('snapshot')==before


def test_endpoint_csrf_and_private_parse_errors(api):
    assert upload(api, headers={}).status_code == 403
    _, vault, _, pages, _ = api
    pages[0]=pages[0].replace('1,334.56元','1,334.57元')
    response = upload(api)
    assert response.status_code == 400
    assert 'CONNECTOR_' in response.json()['detail']
    assert '123456789012345678' not in response.text
    assert not vault.all('snapshot')
