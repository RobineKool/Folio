"""Local-only import of the verified LiCaiTong fund holding certificate.

Keep reported shares/value, not an inferred NAV. Reject incomplete documents and
unreconciled rows. Personal names, ID numbers and account numbers are not saved.
"""
import hashlib
import io
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from .models import Holding, Snapshot
from .source_errors import CertificateError


MAX_BYTES = 12 * 1024 * 1024
PAGE_NUMBER = re.compile(r'^\s*(\d+)[ \t]*/\s*(\d+)[ \t]*$', re.M)
DOCUMENT_NUMBER = re.compile(r'编号\s*\(NO\.\)\s*:\s*(\d+)', re.I)
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2,8}'
ROW = re.compile(r'(\d{1,4})\s+(.+?)\s+(\d{6})\s+(' + NUMBER + r')\s+(' + NUMBER + r')', re.S)
HEADERS = {
    '序号', 'NO.', '基金名称', 'Fund name', '基金代码', 'Fund code',
    '查询份额', 'Fund shares', '查询市值(元)', 'Market value(CNY)',
}


def _worker(connection, data, password, account):
    try:
        snap = parse_certificate(data, password, account)
        connection.send({'snapshot': snap.model_dump(mode='json')})
    except Exception as exc:
        connection.send({'error': str(exc) if isinstance(exc, CertificateError) else '资产证明解析失败，请检查文件格式。'})
    finally:
        connection.close()


def parse_certificate_isolated(data: bytes, password='', account='微信理财通') -> Snapshot:
    import multiprocessing
    if len(data) > MAX_BYTES:
        raise CertificateError('PDF 不得超过 12 MB。')
    ctx = multiprocessing.get_context('spawn')
    parent, child = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_worker, args=(child, data, password, account), daemon=True)
    process.start()
    child.close()
    try:
        if not parent.poll(25):
            raise CertificateError('资产证明解析超过 25 秒，已停止，请检查 PDF。')
        result = parent.recv()
        if 'error' in result:
            raise CertificateError(result['error'])
        return Snapshot.model_validate(result['snapshot'])
    except EOFError:
        raise CertificateError('资产证明解析进程提前退出。') from None
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
        process.join(timeout=3)


def parse_certificate(data: bytes, password='', account='微信理财通') -> Snapshot:
    if len(data) > MAX_BYTES or not data.startswith(b'%PDF'):
        raise CertificateError('请选择不超过 12 MB 的理财通资产证明 PDF。')
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(password):
            raise CertificateError('PDF 密码不正确，请填写这份资产证明的查看密码。')
        if not 1 <= len(reader.pages) <= 30:
            raise CertificateError('资产证明页数超出支持范围（1–30 页）。')
        pages = [p.extract_text() or '' for p in reader.pages]
        if sum(map(len, pages)) > 1_000_000:
            raise CertificateError('资产证明文本过大，已停止解析。')
    except CertificateError:
        raise
    except Exception:
        raise CertificateError('无法读取资产证明，请检查文件完整性和密码。') from None
    return parse_pages(pages, hashlib.sha256(data).hexdigest(), account)


def parse_pages(pages: list[str], digest: str, account='微信理财通') -> Snapshot:
    account = account.strip()
    if not 1 <= len(account) <= 100:
        raise CertificateError('请填写 1–100 字的账户名称，并与已有理财通账户保持一致。')
    pages = [unicodedata.normalize('NFKC', p).replace('\r', '') for p in pages]
    if not 1 <= len(pages) <= 30 or not any(p.strip() for p in pages):
        raise CertificateError('没有可读取的文字，请使用理财通导出的原始 PDF，扫描件暂不支持。')
    serials = []
    for index, page in enumerate(pages, 1):
        numbers = PAGE_NUMBER.findall(page)
        if numbers != [(str(index), str(len(pages)))]:
            raise CertificateError('证明页码不完整或顺序异常，请导入完整的原始 PDF（包含说明页）。')
        serial = DOCUMENT_NUMBER.findall(page)
        if len(serial) != 1:
            raise CertificateError('无法核对证明编号，请使用完整的原始 PDF。')
        serials.extend(serial)
    if len(set(serials)) != 1:
        raise CertificateError('各页证明编号不一致，不能合并不同的资产证明。')
    text = '\n'.join(DOCUMENT_NUMBER.sub('', PAGE_NUMBER.sub('', p)) for p in pages)
    if not all(x in text for x in ('腾讯理财通', '基金资产持有明细', '腾安基金销售', '查询份额', '查询市值(元)')):
        raise CertificateError('未识别为已支持的腾讯理财通「基金资产持有明细」，请使用手动或 CSV 导入。')
    dates = re.findall(r'截止\s*(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2})时\s*(\d{1,2})分\s*(\d{1,2})秒', text)
    totals = re.findall(r'基金资产合计人民币\s*(' + NUMBER + r')\s*元', text)
    accounts = re.findall(r'腾讯理财通账户\s*\(\s*账号\s*:\s*(\d+)\s*\)', text)
    if len(dates) != 1 or len(totals) != 1 or len(accounts) != 1:
        raise CertificateError('无法唯一识别截止时间、人民币合计或账户，请检查证明格式。')
    try:
        stamp = datetime(*map(int, dates[0]), tzinfo=ZoneInfo('Asia/Shanghai'))
    except ValueError:
        raise CertificateError('证明中的截止时间无效。') from None
    if stamp > datetime.now(timezone.utc):
        raise CertificateError('证明截止时间晚于现在，请先检查本机时间或证明文件。')
    start = text.find('序号')
    end = text.find('注意事项', start)
    if start < 0 or end < 0:
        raise CertificateError('持仓表或注意事项缺失，请导入完整的原始 PDF。')
    body = '\n'.join(line.strip() for line in text[start:end].splitlines() if line.strip() not in HEADERS).strip()
    starts = list(re.finditer(r'(?m)^[ \t]*\d{1,4}[ \t]+(?=\S)', body))
    if not starts or starts[0].start() != 0 or len(starts) > 1000:
        raise CertificateError('未完整识别基金持仓行，空表或其他格式请使用手动导入。')
    holdings = []
    for i, match in enumerate(starts):
        block = body[match.start():starts[i + 1].start() if i + 1 < len(starts) else len(body)].strip()
        row = ROW.fullmatch(block)
        if not row or int(row[1]) != i + 1:
            raise CertificateError('持仓行未完整识别或序号不连续，已停止导入，避免遗漏资产。')
        name = re.sub(r'\s+', '', row[2])
        # Do not let a malformed row become part of the preceding fund's name.
        if len(name) > 150 or re.search(r'\d{6}|\d+\.\d+|查询|Fund|Market', name):
            raise CertificateError('基金名称或行结构异常，请核对原始证明。')
        qty, value = (Decimal(row[n].replace(',', '')) for n in (4, 5))
        if value.as_tuple().exponent < -2 or (qty == 0 and value != 0):
            raise CertificateError('份额与市值格式异常，已停止导入。')
        holdings.append(Holding(
            symbol=row[3], name=name, currency='CNY', quantity=qty, value=value,
            category='money_fund' if '货币' in name else 'other', risk='unclassified',
            note='资产证明查询市值；未提供单位净值、净值日期、成本和风险等级。',
        ))
    if len({h.symbol for h in holdings}) != len(holdings):
        raise CertificateError('同一基金代码出现多次，请核对证明后手动合并导入。')
    total = Decimal(totals[0].replace(',', ''))
    if sum((h.value for h in holdings), Decimal(0)) != total:
        raise CertificateError('基金明细合计与证明总额不一致，已停止导入，避免漏算或重复计算。')
    return Snapshot(
        source='licaitong', account=account, as_of=stamp, holdings=holdings,
        source_hash=digest, method='certificate',
        warnings=[
            '仅反映证明截止时已确认的基金份额及查询市值；不包含未确认的在途交易，也不代表全部微信资产。',
            '市值直接采用证明金额，不是实时估值；证明未提供单位净值、净值日期和持仓成本，相关字段保持空缺。',
            '风险全部待分类；仅名称明确含“货币”的归入货币基金，其余类型请核对后调整。ETF 联接不作为场内 ETF 自动分类。',
        ],
        summary={'currency': 'CNY', 'total': str(total), 'fund_count': len(holdings),
                 'account_fingerprint': hashlib.sha256(('licaitong:' + accounts[0]).encode()).hexdigest()},
    )
