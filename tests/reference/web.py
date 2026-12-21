"""LiCaiTong value snapshots, preview binding, encrypted session lifecycle."""
import hashlib
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit

from backend.source_errors import SyncError
from backend.models import Holding, Snapshot, Schedule, now
SOURCE = 'licaitong_web'
NUMBER = re.compile(r'^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}$')


def money(text, *, optional=False):
    if optional and text in (None, '', '计算中', '--', '—'):
        return None
    if not isinstance(text, str) or len(text) > 40 or not NUMBER.fullmatch(text):
        raise SyncError('网页金额格式变化或收益仍在计算，已停止覆盖持仓。')
    return Decimal(text.replace(',', ''))


def parse_page(data):
    url = urlsplit(data.get('url', ''))
    if (url.scheme, url.hostname, url.path) != ('https', 'www.tencentwm.com', '/web/v3/account/account.shtml'):
        raise SyncError('当前页面不是理财通官方资产页。')
    if url.port not in (None, 443) or url.username or url.password:
        raise SyncError('当前页面不是理财通官方资产页。')
    if data.get('logged_in') is not True:
        raise LoginRequired('理财通登录已失效，请重新扫码。')
    if data.get('visible') is not True:
        raise SyncError('资产区尚未完整加载，已停止覆盖持仓。')
    identity = data.get('identity', '')
    if not isinstance(identity, str) or not 1 <= len(identity) <= 100:
        raise SyncError('无法核对网页账户显示信息，请重新登录。')
    total = money(data.get('total'))
    if total < 0:
        raise SyncError('资产总额无效。')
    rows = data.get('rows')
    # Zero rows must never clear a portfolio: this page has no verified empty-state
    # contract yet. A deliberate zero balance can still be imported manually.
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise SyncError('网页未返回可核对的基金明细，空白或空仓页面不会清空原持仓。')
    holdings, returns = [], {}
    for row in rows:
        section, lines = row.get('section'), row.get('lines')
        if section not in ('coin_fund_list', 'etf_fund_list'):
            raise SyncError('发现尚未支持的保险或其他理财产品，已停止整体同步。')
        if not isinstance(lines, list) or len(lines) != 7 or any(not isinstance(x, str) for x in lines):
            raise SyncError('基金行结构变化或包含额外信息，已停止同步。')
        match = re.fullmatch(r'(.{1,150}?)\s+(\d{6})', lines[0])
        labels = ('持有资产(元)', '昨日收益(元)', '累计收益(元)') if section == 'coin_fund_list' else (
            '资产市值(元)', '昨日浮动盈亏(元)', '累计浮动盈亏(元)')
        if not match or tuple(lines[i].replace('（', '(').replace('）', ')') for i in (1, 3, 5)) != labels:
            raise SyncError('基金代码或收益标签变化，已停止同步。')
        name, code = match.groups()
        if code in returns:
            raise SyncError('基金代码重复，已停止同步，避免重复计入。')
        value, daily, cumulative = money(lines[2]), money(lines[4], optional=True), money(lines[6], optional=True)
        if value < 0:
            raise SyncError('基金市值不能为负。')
        holdings.append(Holding(symbol=code, name=name, currency='CNY', quantity=None,
            value=value, market='cn_fund', quote_approved=False,
            category='money_fund' if section == 'coin_fund_list' else 'other',
            note='理财通网页市值；份额、单位净值、净值日期和成本未知。'))
        returns[code] = {'daily_label': labels[1], 'daily': str(daily) if daily is not None else None,
                         'cumulative_label': labels[2], 'cumulative': str(cumulative) if cumulative is not None else None}
    if sum((h.value for h in holdings), Decimal(0)) != total:
        raise SyncError('基金明细与网页总资产不一致，可能仍在加载或包含其他产品。已保留原持仓。')
    return {'holdings': holdings, 'total': str(total), 'reported_returns': returns,
            'page_yesterday': str(v) if (v := money(data.get('yesterday'), optional=True)) is not None else None,
            'page_cumulative': str(v) if (v := money(data.get('cumulative'), optional=True)) is not None else None,
            'identity_hint': identity,
            'identity_hash': hashlib.sha256(('licaitong-web-display:' + identity).encode()).hexdigest()}



def snapshot(parsed, account, account_id=None, *, at=None):
    platform = 'dev.example.web'
    rows=[row.model_copy(update={'market':'cn_fund'}) for row in parsed['holdings']]
    return Snapshot(source='custom.'+platform,platform_id=platform,account=account,account_id=account_id,
        method='connector',adapter={'protocol':3,'id':platform},as_of=at or now(),holdings=rows,
        summary={'valuation':'source','kind':'value','timestamp_kind':'retrieved','provider':'合成来源',
                 'reported_returns':{'cn_fund:'+k:v for k,v in parsed['reported_returns'].items()}})
