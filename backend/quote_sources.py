"""Trusted public-price extensions. Account packages cannot register code here.

A reader receives an approved symbol and bounded public transport only. The host
owns scheduling, account consent, caches, validation and persistence.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
from typing import Callable
from zoneinfo import ZoneInfo

from .models import now

D = Decimal
UTC = timezone.utc


@dataclass(frozen=True)
class PublicIO:
    get: Callable
    cached: Callable


@dataclass(frozen=True)
class Source:
    market: str
    label: str
    read: Callable[[PublicIO, str], dict]
    history: Callable[[PublicIO, str], list] | None = None
    basis: str = ''


class MarketError(ValueError):
    pass


def positive(value):
    number = D(str(value))
    if not number.is_finite() or number <= 0 or number > D('1e20'):
        raise MarketError('行情数值无效。')
    return number


def stamp(value):
    dt = datetime.fromtimestamp(float(value), UTC)
    if dt > datetime.now(UTC) + timedelta(minutes=10) or dt.year < 1990:
        raise MarketError('行情日期无效。')
    return dt.isoformat()


def quote(price, currency, as_of, source, kind, **extras):
    parsed = datetime.fromisoformat(as_of)
    if parsed.tzinfo is None or parsed > datetime.now(UTC) + timedelta(minutes=10):
        raise MarketError('行情时间无效。')
    if not re.fullmatch('[A-Z]{3,8}', currency):
        raise MarketError('行情币种无效。')
    return {'price': str(positive(price)), 'currency': currency, 'as_of': as_of,
            'fetched_at': now(), 'source': source, 'kind': kind, **extras}


def convert_cost(holding, snapshot, selected, convert, cached):
    """Match a retained settlement cost to its rate at valuation, with no network access."""
    currency, amount = holding['cost_currency'], holding['cost']
    if currency != 'USDT' or amount is None:
        return convert(amount, currency)
    rate = snapshot.get('summary', {}).get('usdt_usd')
    quote = cached('crypto:USDT')
    if (quote and quote.get('currency') == 'USD' and
            datetime.fromisoformat(quote['as_of']) >= datetime.fromisoformat(snapshot['as_of'])):
        rate = quote['price']
    if selected and selected.get('usdt_usd') and holding['price_as_of'] == selected['as_of']:
        rate = selected['usdt_usd']
    return convert(D(amount) * D(rate), 'USD') if rate is not None else None


def json_variable(text, name):
    match = re.search(r'\bvar\s+' + re.escape(name) + r'\s*=\s*', text)
    if not match:
        raise MarketError('基金数据字段缺失。')
    try:
        return json.JSONDecoder().raw_decode(text[match.end():])[0]
    except (ValueError, TypeError):
        raise MarketError('基金数据格式变化。') from None


def parse_fund(text, code):
    if str(json_variable(text, 'fS_code')) != code:
        raise MarketError('返回的基金代码不匹配。')
    name = json_variable(text, 'fS_name')
    raw = json_variable(text, 'Data_netWorthTrend')
    if not isinstance(raw, list) or not raw or not isinstance(raw[-1], dict):
        raise MarketError('此产品没有可用的单位净值；货币基金请沿用已确认余额。')
    records, history = [], []
    chain = D(100)
    last_day = None
    for row in raw[-420:]:
        at = datetime.fromisoformat(stamp(float(row['x']) / 1000)).astimezone(ZoneInfo('Asia/Shanghai'))
        day = at.date().isoformat()
        if last_day and day <= last_day:
            raise MarketError('基金净值日期重复或倒序。')
        last_day = day
        nav = positive(row['y'])
        # EM supplies daily percentage growth alongside NAV, avoiding raw NAV
        # ex-dividend jumps in the risk series. Explicitly label this source basis.
        growth = row.get('equityReturn')
        if growth is not None and str(growth) != '':
            change = D(str(growth))
            if not change.is_finite() or change <= -100 or change > 1000:
                raise MarketError('基金增长率无效。')
            chain *= 1 + change / 100
            history.append({'date': day, 'value': str(chain)})
        records.append({'date': day, 'value': str(nav), 'event': str(row.get('unitMoney', ''))[:200]})
    last = records[-1]
    # Date-only NAV: midnight is a storage sentinel, NOT a claimed publication time.
    observed = last['date'] + 'T00:00:00+08:00'
    return {'quote': quote(last['value'], 'CNY', observed, '天天基金 · 公布单位净值', 'nav', nav_date=last['date'], date_only=True),
            'history': history, 'nav_history': records, 'name': str(name)[:150],
            'history_basis': '天天基金公布日增长率，口径以来源为准'}


def parse_yahoo(payload, symbol):
    result = payload['chart']['result']
    if not result:
        raise MarketError('此标的暂时没有行情。')
    data = result[0]
    meta = data['meta']
    if meta['symbol'].upper() != symbol.upper():
        raise MarketError('返回的行情代码不匹配。')
    currency = meta.get('currency', '')
    tz = ZoneInfo(meta.get('exchangeTimezoneName', 'UTC'))
    ts = data.get('timestamp', [])
    indicators = data['indicators']
    closes = indicators['quote'][0]['close']
    adjusted = (indicators.get('adjclose') or [{}])[0].get('adjclose')
    history, prices = [], []
    today = datetime.now(tz).date().isoformat()
    for i, timestamp in enumerate(ts):
        day = datetime.fromisoformat(stamp(timestamp)).astimezone(tz).date().isoformat()
        if i < len(closes) and closes[i] is not None:
            prices.append({'date': day, 'value': str(positive(closes[i]))})
        if adjusted is not None and i < len(adjusted) and adjusted[i] is not None:
            history.append({'date': day, 'value': str(positive(adjusted[i]))})
    current = quote(meta['regularMarketPrice'], currency, stamp(meta['regularMarketTime']),
                    'Yahoo Finance · 常规时段报价', 'quote',
                    note='免费参考行情，实时性以源时间为准；不包含盘前盘后成交。')
    return {'quote': current, 'history': history, 'closed_history': [p for p in history if p['date'] < today],
            'prices': prices, 'history_basis': 'Yahoo 复权日线（分红与拆股调整）'}


def parse_crypto_history(rows):
    result = []
    today = datetime.now(UTC).date().isoformat()
    for row in rows:
        day = datetime.fromisoformat(stamp(row[0] / 1000)).date().isoformat()
        if day < today:
            result.append({'date': day, 'value': str(positive(row[4]))})
    return result


def fund(io, symbol):
    if not re.fullmatch(r'[0-9]{6}', symbol):
        raise MarketError('基金代码无效。')
    return io.cached('fund:' + symbol, 6 * 3600, lambda: parse_fund(
        io.get(f'https://fund.eastmoney.com/pingzhongdata/{symbol}.js', as_text=True), symbol))

def yahoo(io, symbol):
    if not re.fullmatch(r'[A-Z0-9.^=\-]{1,24}', symbol):
        raise MarketError('行情代码无效。')
    return io.cached('yahoo:' + symbol, 60, lambda: parse_yahoo(io.get(
        'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol,
        params={'range': '1y', 'interval': '1d', 'events': 'div,splits'}), symbol))

def crypto(io, symbol):
    def usdt_rate():
        result = io.get('https://api.coinbase.com/v2/prices/USDT-USD/spot')['data']
        if result['currency'] != 'USD':
            raise MarketError('稳定币汇率币种无效。')
        return str(positive(result['amount']))
    rate = positive(io.cached('usdt:usd', 60, usdt_rate))
    if symbol == 'USDT':
        price = rate
    else:
        data = io.get('https://api.binance.com/api/v3/ticker/price', {'symbol': symbol + 'USDT'})
        if data['symbol'] != symbol + 'USDT':
            raise MarketError('币安交易对不匹配。')
        price = positive(data['price']) * rate
    return {'quote': quote(price, 'USD', now(), '币安现货 × Coinbase USDT/USD', 'quote', timestamp_kind='retrieved',
                 usdt_usd=str(rate), note='时间为抓取时间；稳定币按查询汇率换算，不固定为 1 美元。')}

def crypto_history(io, symbol):
    if symbol == 'USDT':
        return []
    return io.cached('kline:' + symbol, 24 * 3600, lambda: parse_crypto_history(io.get(
        'https://api.binance.com/api/v3/klines', {'symbol': symbol + 'USDT', 'interval': '1d', 'limit': 370})))


def usd_spot(io, symbol):
    data = io.get(f'https://api.coinbase.com/v2/prices/{symbol}-USD/spot')['data']
    if data.get('base') != symbol or data.get('currency') != 'USD':
        raise MarketError('行情标的或币种不匹配。')
    return {'quote': quote(data['amount'], 'USD', now(), 'Coinbase · USD 现货', 'quote',
                           timestamp_kind='retrieved', note='仅更新现价，沿用已有的历史风险记录。')}


SOURCES = {
    'eastmoney': Source('cn_fund', '天天基金 · 公布净值', fund),
    'yahoo': Source('us_stock', 'Yahoo Finance · 股价与日线', yahoo),
    'cross': Source('crypto', '币安现货 × Coinbase 汇率', crypto, crypto_history,
                    '币安 USDT 计价日线，不含 USDT/USD 历史变化'),
    'coinbase': Source('crypto', 'Coinbase · USD 现货（仅现价）', usd_spot),
}
DEFAULTS = {'cn_fund': 'eastmoney', 'us_stock': 'yahoo', 'crypto': 'cross'}


def catalog():
    return {market: [{'id': key, 'name': source.label} for key, source in SOURCES.items()
                     if source.market == market] for market in DEFAULTS}
