"""Create synthetic installation acceptance documents; never read a user vault.

Authoring dependencies: reportlab and pypdf. These are development tools, not
new application dependencies. Pass an embeddable TrueType font with CJK glyphs.
"""
import argparse
import ast
import csv
import hashlib
import io
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DEMO_PASSWORD = 'folio-demo-2026'


def literal_fixture(relative, function):
    tree = ast.parse((ROOT / relative).read_text(encoding='utf-8-sig'))
    definitions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function]
    assert len(definitions) == 1
    body = definitions[0].body
    assert len(body) == 1 and isinstance(body[0], ast.Return)
    return ast.literal_eval(body[0].value)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pdf_document(pages, font):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import A4
    if 'AcceptanceCJK' not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont('AcceptanceCJK', str(font), subfontIndex=0))
    stream = io.BytesIO()
    document = canvas.Canvas(stream, pagesize=A4, invariant=1)
    document.setTitle('Folio synthetic acceptance sample')
    document.setAuthor('Folio synthetic QA')
    document.setSubject('Synthetic fixtures only; not a real account statement')
    width, height = A4
    for index, page in enumerate(pages, 1):
        document.setFillColorRGB(0.13, 0.25, 0.38)
        document.setFont('AcceptanceCJK', 12)
        document.drawString(42, height - 35, 'SYNTHETIC ACCEPTANCE SAMPLE')
        document.setStrokeColorRGB(0.65, 0.72, 0.79)
        document.line(42, height - 46, width - 42, height - 46)
        document.setFillColorRGB(0.08, 0.1, 0.13)
        y = height - 72
        for line in page.splitlines():
            assert y >= 60, 'Fixture does not fit one physical page'
            size = 10
            measured = pdfmetrics.stringWidth(line, 'AcceptanceCJK', size)
            if measured > width - 84:
                size *= (width - 84) / measured
            assert size >= 8, 'Fixture line would be unreadable'
            document.setFont('AcceptanceCJK', size)
            document.drawString(42, y, line)
            y -= 17
        document.setFillColorRGB(0.35, 0.4, 0.45)
        document.setFont('AcceptanceCJK', 9)
        document.drawString(42, 32, f'Synthetic sample - not a real account | Page {index} of {len(pages)}')
        document.showPage()
    document.save()
    return stream.getvalue()


def prepare(output, font):
    from pypdf import PdfReader, PdfWriter
    import reportlab
    import pypdf
    if output.exists():
        raise ValueError('Use a new output directory; existing material is never overwritten.')
    if not font.is_file():
        raise ValueError('Pass an existing embeddable CJK TrueType font with --font.')
    source = (ROOT / 'docs/user-guide.md').read_text(encoding='utf-8-sig')
    blocks = re.findall(r'```csv\s*\n(.*?)```', source, re.S)
    assert len(blocks) == 1
    csv_text = blocks[0].rstrip() + '\n'
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 2 and rows[0]['value'] == '250' and rows[1]['value'] == '50'
    assert rows[0]['cost'] == '200' and rows[1]['cost'] == ''
    sources = {'tests/test_finance.py': 'statement_text', 'tests/reference/data.py': 'certificate_pages'}
    usmart, licaitong = (literal_fixture(name, function) for name, function in sources.items())
    assert isinstance(usmart, str) and len(licaitong) == 2
    plain = pdf_document([usmart], font)
    certificate = pdf_document(licaitong, font)
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(plain)))
    writer.encrypt(DEMO_PASSWORD, algorithm='AES-256')
    encrypted = io.BytesIO()
    writer.write(encrypted)
    expected = {
        'synthetic_only': True,
        'csv': {'file': 'folio-demo.csv', 'holdings': 2, 'total_usd': '300',
                'asset_quantity': '2.5', 'asset_value_usd': '250', 'asset_cost_usd': '200',
                'cash_usd': '50', 'cash_cost': None},
        'usmart': {'files': ['usmart-synthetic.pdf', 'usmart-synthetic-encrypted.pdf'],
            'date': '2026-09-08', 'total_usd': '150.01', 'all_costs_unknown': True,
            'quantities': {'AAA': '0.5', 'BBB': '0.5', 'CASH.USD': '50'},
            'values_usd': {'AAA': '50.00', 'BBB': '50.00', 'ROUNDING.USD': '0.01', 'CASH.USD': '50.00'},
            'demo_pdf_password': DEMO_PASSWORD},
        'licaitong': {'file': 'licaitong-synthetic-two-pages.pdf', 'pages': 2,
            'as_of': '2026-09-01T10:02:03+08:00', 'total_cny': '1334.56',
            'quantities': {'000001': '2.50', '000002': '100.00'},
            'values_cny': {'000001': '1234.56', '000002': '100.00'}, 'all_costs_and_prices_unknown': True},
        'real_source_or_installation_acceptance': False,
    }
    output.mkdir(parents=True)
    (output / 'folio-demo.csv').write_text(csv_text, encoding='utf-8')
    (output / 'usmart-synthetic.pdf').write_bytes(plain)
    (output / 'usmart-synthetic-encrypted.pdf').write_bytes(encrypted.getvalue())
    (output / 'licaitong-synthetic-two-pages.pdf').write_bytes(certificate)
    (output / 'EXPECTED.json').write_text(json.dumps(expected, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    release = json.loads((ROOT / 'packaging/connector-release.json').read_bytes())
    versions = {row['id']: row['version'] for row in release['packages'] if row['channel'] == 'bundled'}
    (output / 'README.md').write_text(f'''# 持仓簿安装验收合成材料

仅供隔离测试，PDF 中的姓名、编号、资产和金额均为合成数据。每页带有 SYNTHETIC 标识。它们不是实际来源或真实账户的验收证据。不要导入日常使用的库。

先按仓库 docs/maintenance/installer-acceptance.md 核对候选安装器及 SHA256SUMS，在独立 Windows 测试环境安装。遇到系统防护拦截时停止并反馈，不关闭防护。先关闭自动行情/汇率及账户计划，再使用以下材料。

| 测什么 | 怎么测 | 验收标准 |
| --- | --- | --- |
| CSV 预览与确认 | 导入 folio-demo.csv，选择其他平台、新建 CSV 演练账户，持仓时间选测试时点之前；先查看再确认 | 2 项、总额 300 USD；资产 2.5 份/250 USD、总成本 200 USD，现金 50 USD、成本未知；确认前不入账 |
| 盈立文件 | 安装随附盈立 {versions['org.folio.usmart']}，为独立合成账户选择文件方式和完整范围，导入 usmart-synthetic.pdf | 日期 2026-09-08；AAA、BBB 各 0.5 股和 50 USD，现金 50 USD，ROUNDING.USD 为 0.01 USD；总额 150.01 USD，成本未知 |
| PDF 密码 | 同一盈立连接选择 usmart-synthetic-encrypted.pdf，使用演练密码 folio-demo-2026 | 能正确预览；取消保留已有持仓；密码不回显或存入持仓 |
| 理财通完整分页 | 安装随附理财通 {versions['org.folio.licaitong']}，另建合成账户、选择文件方式，完整导入 licaitong-synthetic-two-pages.pdf | 两页完整；时点 2026-09-01 10:02:03 +08:00；000001 为 2.50 份/1234.56 CNY，000002 为 100 份/100 CNY；合计 1334.56 CNY，成本和单价未知 |
| 重复、取消和记录 | 对同一连接重复查询同一文件；分别取消一次、确认一次，查看当前持仓及导入记录 | 取消不改持仓；重复确认不叠加数量；记录包含账户、方式、包版本与结果；文件任务仅手动 |
| 缺包与备份恢复 | 按安装验收清单，用上述合成库导出加密备份，在另一空测试库恢复，再重新安装对应随附包 | 历史和人工设置连续；未安装包时历史可看；凭证、授权和自动计划不随备份恢复运行 |

EXPECTED.json 给出逐项预期。不要只按跨币种仪表盘总额判断 PDF 结果，应逐账户、逐原币种核对。

如需反馈，请提供安装器摘要、Windows 版本/缩放、通过项、失败步骤/错误码及未测范围；不要发送密钥、真实附件或私人库。这套材料不需要 API、邮箱登录、券商客户端或官网扫码，不构造攻击样本。
''', encoding='utf-8')
    names = ['folio-demo.csv', 'usmart-synthetic.pdf', 'usmart-synthetic-encrypted.pdf',
             'licaitong-synthetic-two-pages.pdf', 'EXPECTED.json', 'README.md']
    manifest = {'schema': 1, 'synthetic_only': True, 'script_sha256': sha(Path(__file__)),
        'reportlab': reportlab.Version, 'pypdf': pypdf.__version__,
        'fixture_sources': {name: sha(ROOT / name) for name in sources},
        'files': {name: {'bytes': (output / name).stat().st_size, 'sha256': sha(output / name)} for name in names}}
    (output / 'MATERIALS.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'output': str(output), 'pdfs': 3, 'csvs': 1, 'synthetic_only': True}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--font', type=Path, default=Path('C:/Windows/Fonts/msyh.ttc'))
    args = parser.parse_args()
    prepare(args.output.resolve(), args.font.resolve())
