"""Historical desktop capture parser for legacy library replay only."""
import hashlib
import re
from datetime import datetime
from decimal import Decimal,localcontext
from ..instruments import identify
from ..models import Holding,Snapshot,now
from ..usmart_desktop_data import (SOURCE,CASH_SOURCE,SOURCES,LEGACY_PARTITION,PARTITION,
    CASH_PARTITION,CASH_COVERAGE,is_desktop,compose_snapshots)

HEADERS = ['代码', '数量', '持仓盈亏', '持仓盈亏比例', '今日盈亏', '币种', '最新市值', '购买均价', '最新价']


GROUPS = ('美股持仓', '美股碎股持仓')


OTHER_GROUPS = ('新加坡股持仓', '港股持仓', '期权持仓')


CASH_FIELDS = ('净资产', '股票市值', '多头市值', '空头市值', '冻结资金', '可用现金', '可取现金')


def number(text, *, percent=False):
    from ..source_errors import SyncError
    if not isinstance(text, str):
        raise SyncError('桌面金额缺失，保留原持仓。')
    text = re.sub(r'^(盘前|盘后|夜盘|24h)', '', text.strip()).strip()
    if percent:
        if not text.endswith('%'):
            raise SyncError('桌面盈亏比例格式变化。')
        text = text[:-1]
    if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?', text) or len(text) > 35:
        raise SyncError('桌面金额格式变化，保留原持仓。')
    return Decimal(text.replace(',', ''))


def parse_capture(data, *, scope=None):
    from ..source_errors import SyncError
    if not data.get('logged_in') or data.get('region') != 'sg' or data.get('refreshed') is not True:
        raise SyncError('请登录盈立 SG 客户端，并打开“我的”持仓页面。')
    identity = data.get('identity', '')
    if not isinstance(identity, str) or not re.fullmatch(r'\d{5,20}', identity):
        raise SyncError('无法核对盈立账户，请重新读取。')
    if scope == 'cash':
        cash = parse_cash(data.get('cash'))
        amount = Decimal(cash['total'])
        return {'holdings': [Holding(symbol='CASH.USD', name='美元现金', currency='USD', category='cash',
                    quantity=amount, price=Decimal(1), value=amount,
                    note='盈立 SG 美股资产：可用现金与冻结资金合计；不叠加可取现金或购买力。')],
                'scope': 'cash', 'cash': cash, 'reported_returns': {}, 'stock_total': '0', 'total': str(amount),
                'identity_hint': '盈立号尾号 ' + identity[-4:],
                'identity_hash': hashlib.sha256(('usmart-sg-desktop:' + identity).encode()).hexdigest(),
                'version': data.get('version', '')}
    counts, groups = data.get('counts', {}), data.get('groups', {})
    if set(counts) != set(GROUPS + OTHER_GROUPS) or any(type(v) is not int or not 0 <= v <= 1000 for v in counts.values()):
        raise SyncError('持仓分组不完整，请刷新客户端后重试。')
    if any(counts[g] for g in OTHER_GROUPS):
        raise SyncError('第一版仅支持美股及美股碎股；检测到其他市场或期权，未更新账户。')
    if set(groups) != set(GROUPS):
        raise SyncError('需要同时核对美股与美股碎股列表。')
    holdings, returns, seen = [], {}, set()
    for group in GROUPS:
        table = groups[group]
        rows = table.get('rows')
        if not isinstance(rows, list) or len(rows) > 1000:
            raise SyncError('持仓行数无效。')
        if not rows:
            if table.get('empty_confirmed') is not True:
                raise SyncError('空白页面不能作为空仓依据。')
            continue
        if table.get('headers') != HEADERS or table.get('complete') is not True:
            raise SyncError('持仓表列或完整性校验失败。')
        for row in rows:
            cells, name = row.get('cells'), row.get('name')
            if not isinstance(cells, list) or len(cells) != 9 or not isinstance(name, str) or not 1 <= len(name) <= 150:
                raise SyncError('持仓行结构变化。')
            symbol, currency = cells[0], cells[5]
            if not re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,14}', symbol) or currency != 'USD' or symbol in seen:
                raise SyncError('股票代码重复、未知或币种不符；不会合并可能重叠的持仓。')
            seen.add(symbol)
            quantity, gain, rate, daily, value, unit_cost, price = [number(cells[i], percent=i == 3) for i in (1, 2, 3, 4, 6, 7, 8)]
            if quantity <= 0 or min(value, unit_cost, price) < 0:
                raise SyncError('持仓数量或价格无效；暂不支持空头。')
            # Values are displayed with rounding; never impose exact decimal equality.
            with localcontext() as ctx:
                ctx.prec = 72
                cost = quantity * unit_cost
                if abs(value - quantity * price) > Decimal('.02') + quantity * Decimal('.005'):
                    raise SyncError('数量、价格与市值不一致，页面可能仍在刷新。')
            holdings.append(Holding(symbol=symbol, name=name, currency=currency, category='stock',
                market='us_stock', quantity=quantity, price=price, value=value, cost=cost,
                note='盈立 SG 桌面美股持仓；购买均价按客户端显示精度记录。'))
            returns[symbol] = {'daily_label': '今日盈亏', 'daily': str(daily),
                'cumulative_label': '持仓盈亏', 'cumulative': str(gain), 'percent': str(rate),
                'provider': '盈立 SG', 'unit_cost': str(unit_cost)}
    regular, fractional = (len(groups[g]['rows']) for g in GROUPS)
    # The same SG version can show either a US total including fractional
    # positions or a count of regular positions only. Validate one coherent
    # schema using BOTH refreshed tables and the stable dropdown counts;
    # a version number is not evidence for either schema. In the inclusive
    # schema the fractional dropdown badge can stay zero; its refreshed table
    # header must still match every row. Never skip a group based on its badge.
    reported_counts = [groups[g].get('reported_count') for g in GROUPS]
    separate_counts = (reported_counts[0] == counts[GROUPS[0]] == regular
                       and counts[GROUPS[1]] == fractional)
    inclusive_counts = (reported_counts[0] == counts[GROUPS[0]] == regular + fractional
                        and counts[GROUPS[1]] in (0, fractional))
    if (any(type(n) is not int for n in reported_counts)
            or reported_counts[1] != fractional
            or not (separate_counts or inclusive_counts)):
        raise SyncError('普通美股与碎股的实际行数、标题和分组计数未能一致核对；可能尚未加载完整，请刷新后重试。原持仓保留。')
    if not holdings:
        raise SyncError('暂不自动清空全账户美股；请用完整结单确认空仓。')
    stock_total = sum((h.value for h in holdings), Decimal(0))
    cash = parse_cash(data['cash']) if 'cash' in data and scope != 'stocks' else None
    if cash is not None:
        amount = Decimal(cash['total'])
        holdings.append(Holding(symbol='CASH.USD', name='美元现金', currency='USD', category='cash',
            quantity=amount, price=Decimal(1), value=amount,
            note='盈立 SG 桌面美股资产：可用现金与冻结资金合计；不叠加可取现金或购买力。'))
    return {'holdings': holdings, 'reported_returns': returns,
        'identity_hint': '盈立号尾号 ' + identity[-4:],
        'identity_hash': hashlib.sha256(('usmart-sg-desktop:' + identity).encode()).hexdigest(),
        'version': data.get('version', ''), 'counts': counts, 'cash': cash, 'stock_total': str(stock_total),
        'total': str(sum((h.value for h in holdings), Decimal(0)))}


def parse_cash(data):
    from ..source_errors import SyncError
    if (not isinstance(data, dict) or data.get('panel') != '美股资产' or data.get('currency') != 'USD'
            or data.get('complete') is not True or data.get('stable') is not True
            or not isinstance(data.get('fields'), dict) or set(data['fields']) != set(CASH_FIELDS)):
        raise SyncError('美元现金区域未完整读取，请在“交易 → 美股资产 → 资产总览”核对后重试；原持仓保留。')
    values = {key: number(value) for key, value in data['fields'].items()}
    amount = values['可用现金'] + values['冻结资金']
    # Available cash is not buying power or withdrawable cash. Include frozen
    # cash only when the same panel independently reconciles it to net assets.
    if (min(values.values()) < 0 or values['空头市值'] != 0
            or abs(values['股票市值'] - values['多头市值']) > Decimal('.02')
            or abs(values['净资产'] - values['股票市值'] - amount) > Decimal('.03')):
        raise SyncError('美元现金与资产总览不一致，可能有融资、空头或在途资金；请用完整结单更新，原持仓保留。')
    return {'available': str(values['可用现金']), 'frozen': str(values['冻结资金']),
        'withdrawable': str(values['可取现金']), 'total': str(amount), 'currency': 'USD',
        'source': '交易 → 美股资产 → 资产总览（美元）'}


def snapshot(parsed, account, account_id, *, at=None):
    cash = parsed.get('cash')
    cash_only = parsed.get('scope') == 'cash'
    return Snapshot(source='usmart', platform_id='usmart', account=account, account_id=account_id,
        partition_id=CASH_PARTITION if cash_only else LEGACY_PARTITION if cash else PARTITION,
        connection_id=CASH_SOURCE if cash_only else SOURCE, method='desktop', as_of=at or now(),
        holdings=parsed['holdings'], summary={'coverage': 'usd_cash' if cash_only else CASH_COVERAGE if cash else 'us_stocks', 'identity_partition': 'holdings',
            'currency': 'USD', 'total': parsed['total'], 'reported_returns': parsed['reported_returns'],
            'stock_total': parsed.get('stock_total', parsed['total']), **({'cash': cash} if cash else {}),
            'desktop_version': parsed['version'], 'timestamp_kind': 'retrieved'}, warnings=[
            ('仅更新美元现金；美股持仓由美股任务或最近结单提供，其他币种现金和负债沿用结单。' if cash_only else
             '更新美股、碎股及美元现金；其他币种现金和负债继续使用最近结单的金额与日期。' if cash else
             '仅更新美股及美股碎股；美元现金由现金任务或最近结单提供，其他资产保留。'),
            '时间为桌面读取时间；市值及盈亏使用客户端当前交易时段口径。',
            '购买均价按客户端显示精度记录；手动盈亏或成本设置优先。'])
