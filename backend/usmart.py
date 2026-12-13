"""Conservative parser for the supplied uSMART SG daily statement layout.

PDFs are read in memory. Unknown non-empty product sections stop automatic import.
Identity fields are reduced to a hash; addresses/names are never returned or saved.
"""
import hashlib
import io
import re
import unicodedata
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from pypdf import PdfReader
from .models import Holding, Snapshot
from .adapters.legacy_statement_costs import parse_activity
from .source_errors import StatementError


def _parse_worker(connection, data, password):
    try:
        connection.send({'snapshot': parse_statement(data, password).model_dump(mode='json')})
    except Exception as exc:
        connection.send({'error': str(exc) if isinstance(exc, StatementError) else '结单解析失败。'})
    finally:
        connection.close()


def parse_statement_isolated(data: bytes, password: str) -> Snapshot:
    import multiprocessing
    if len(data) > 12 * 1024 * 1024:
        raise StatementError('PDF 不得超过 12 MB。')
    ctx = multiprocessing.get_context('spawn')
    parent, child = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_parse_worker, args=(child, data, password), daemon=True)
    process.start()
    child.close()
    try:
        if not parent.poll(25):
            raise StatementError('结单解析超过 25 秒，已停止，请检查 PDF。')
        result = parent.recv()
        if 'error' in result:
            raise StatementError(result['error'])
        return Snapshot.model_validate(result['snapshot'])
    except EOFError:
        raise StatementError('结单解析进程提前退出。') from None
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
        process.join(timeout=3)


NUMBER = r'(-?[\d,]+\.\d+)'


def parse_statement(data: bytes, password: str) -> Snapshot:
    if len(data) > 12 * 1024 * 1024 or not data.startswith(b'%PDF'):
        raise StatementError('需要不超过 12 MB 的 PDF 结单。')
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(password):
            raise StatementError('PDF 密码不正确。')
        if not 1 <= len(reader.pages) <= 30:
            raise StatementError('结单页数超出支持范围（1–30 页）。')
        text = '\n'.join(page.extract_text() or '' for page in reader.pages)
    except StatementError:
        raise
    except Exception:
        raise StatementError('无法读取结单，请检查文件完整性和密码。') from None
    return parse_text(text, hashlib.sha256(data).hexdigest())


def parse_text(text: str, digest: str) -> Snapshot:
    text = unicodedata.normalize('NFKC', text).replace('戶', '户').replace('⻨', '麦').replace('⻜', '飞').replace('⻢', '马')
    date = re.search(r'结单日期\s+(\d{4}-\d{2}-\d{2})', text)
    acct = re.search(r'账户号码\s+(\d+)', text)
    if not date or not acct or '碎股持仓明细' not in text:
        raise StatementError('未识别为受支持的盈立新加坡结单，请使用手动导入并核对完整资产。')
    markets = re.findall(r'市场/币种[ \t]+[^\s/]+/([A-Z]{3})', text)
    if markets != ['USD']:
        raise StatementError('初版自动导入只支持已验证的单一美元账户结单。')
    # The first version supports this validated stock/cash USD statement layout.
    # Non-empty derivatives/fund/structured sections would otherwise be silently omitted.
    sections = ['期权做多持仓记录', '期权做空持仓记录', '沽空持仓明细', '结构性产品持仓明细', '基金持仓明细', '其他金融资产持仓明细']
    for title in sections:
        if title in text:
            block = text.split(title, 1)[1][:240]
            if '暂无数据' not in block:
                raise StatementError(f'检测到尚未支持的「{title}」，已停止导入，避免少算资产。')

    start = text.index('股票持仓明细')
    end = text.find('期权做多持仓记录', start)
    if end < 0:
        raise StatementError('持仓段落不完整，无法安全导入。')
    # Columns: quantity, settled, close, value, collateral percent, collateral value.
    # Horizontal whitespace is essential: page numbers must not consume the next symbol.
    pattern = r'^([A-Z][A-Z0-9.\-]*)[ \t]+(.+?)[ \t]+(?:美国股票|香港股票|新加坡股票)[ \t]+([A-Z]{3})[ \t]+' + r'[ \t]+'.join([NUMBER] * 5) + r'%[ \t]+' + NUMBER + r'[ \t]*$'
    holdings = []
    stamp = datetime.fromisoformat(date[1]).replace(tzinfo=ZoneInfo('Asia/Singapore'))
    for match in re.finditer(pattern, text[start:end], re.M):
        symbol, name, currency, qty, settled, price, value, _, _ = match.groups()
        if currency != 'USD':
            raise StatementError('初版自动解析仅验证了美元账户结单；其他币种请用手动导入。')
        holdings.append(Holding(symbol=symbol, name=name, currency=currency, quantity=qty.replace(',', ''), settled=settled.replace(',', ''), price=price.replace(',', ''), value=value.replace(',', ''), category='stock', risk='high', price_as_of=stamp.isoformat(), note='结单收市价；成本未提供；风险为内部默认分类'))
    if len({h.symbol for h in holdings}) != len(holdings):
        raise StatementError('同一标的出现多个持仓行，需要人工核对后导入。')

    def amount(label):
        found = re.findall(re.escape(label) + r'\s+' + NUMBER, text)
        if len(found) != 1:
            raise StatementError(f'「{label}」不唯一或缺失，初版仅支持单币种结单。')
        return Decimal(found[0].replace(',', ''))

    stocks = amount('期末股票市值')
    cash = amount('期末账户结余')
    net = amount('期末净资产')
    debt = amount('期末负债总额')
    pending = re.search(r'期末待交收金额\s+' + NUMBER, text)
    if cash < 0 or debt < 0:
        raise StatementError('该结单包含负现金或复杂负债，请人工核对后导入。')
    total = sum((h.value for h in holdings), Decimal(0))
    exact = sum((h.quantity * h.price for h in holdings), Decimal(0)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    difference = stocks - total
    if abs(difference) > Decimal('.01') or abs(stocks - exact) > Decimal('.02'):
        raise StatementError('明细与结单股票市值不一致，可能存在未识别持仓，已停止导入。')
    if abs(stocks + cash - debt - net) > Decimal('.02'):
        raise StatementError('净资产与股票、现金、负债未对平，已停止导入。')
    warnings = ['结单收市估值，不是实时行情；未提供的持仓成本保持空缺。']
    if difference:
        # Keep statement row values intact; record the small reconciliation explicitly.
        holdings.append(Holding(symbol='ROUNDING.USD', name='结单舍入差额', category='other', risk='unclassified', currency='USD', quantity=1, value=difference, note='账户汇总与逐行四舍五入合计的差额'))
        warnings.append(f'逐行市值与账户汇总相差 {difference} USD，单列为舍入差额。')
    holdings.append(Holding(symbol='CASH.USD', name='美元现金', category='cash', risk='low', currency='USD', quantity=cash, price=1, value=cash, price_as_of=stamp.isoformat()))
    if any(h.settled is not None and h.settled != h.quantity for h in holdings):
        warnings.append('存在未交收持仓，按持有数量计入；待交收款不重复扣减净资产。')
    activity = parse_activity(text, date[1])
    warnings.append('成本核对：' + activity['reason'])
    return Snapshot(source='usmart', account='盈立 SG · ' + hashlib.sha256(acct[1].encode()).hexdigest()[:8], as_of=stamp, holdings=holdings, liabilities={'USD': debt}, warnings=warnings, source_hash=digest, method='statement', summary={'currency': 'USD', 'securities': str(stocks), 'cash': str(cash), 'net': str(net), 'pending': pending[1] if pending else None, 'rounding': str(difference), 'cost_activity': activity})
