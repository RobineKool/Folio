from datetime import date, datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
import json
import re
import xml.etree.ElementTree as ET

from backend.models import now
from backend.quote_api import MarketError, stamp, positive, quote

D = Decimal
UTC = timezone.utc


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



def nav(io, symbol, spec):
    return io.cached('nav:' + symbol, 6 * 3600, lambda: parse_fund(
        io.get(spec['url'].replace('{symbol}',symbol), as_text=True), symbol))


def chart(io, symbol, spec):
    return io.cached('chart:' + symbol, 60, lambda: parse_yahoo(
        io.get(spec['url'].replace('{symbol}',symbol), params=spec['params']), symbol))


def cross_price(io, symbol, spec):
    def exchange():
        row = io.get(spec['exchange'])['data']
        if row['currency'] != 'USD' or row.get('base') != spec['settlement']:
            raise MarketError('汇率币种不匹配。')
        return str(positive(row['amount']))
    rate = positive(io.cached('rate', 60, exchange))
    if symbol == spec['settlement']:
        price = rate
    else:
        pair = symbol + spec['settlement']
        data = io.get(spec['url'], {'symbol': pair})
        if data['symbol'] != pair:
            raise MarketError('交易对不匹配。')
        price = positive(data['price']) * rate
    return {'quote': quote(price, 'USD', now(), spec['name'], 'quote', timestamp_kind='retrieved',
                 conversion={'base': spec['settlement'], 'quote': 'USD', 'rate': str(rate)},
                 note='时间为抓取时间，按同期交叉汇率换算。')}


def candles(io, symbol, spec):
    if symbol == spec['settlement']:
        return []
    return io.cached('kline:' + symbol, 24 * 3600, lambda: parse_crypto_history(io.get(
        spec['history'], {'symbol':symbol + spec['settlement'], 'interval':'1d', 'limit':370})))


def json_price(io, symbol, spec):
    data = io.get(spec['url'].replace('{symbol}', symbol))
    def field(name):
        value = data
        for key in spec['fields'][name]:
            value = value[key]
        return value
    if field('symbol') != symbol or field('currency') != spec['currency']:
        raise MarketError('返回的代码或币种不匹配。')
    timed = 'timestamp' in spec['fields']
    at = stamp(field('timestamp')) if timed else now()
    return {'quote': quote(field('price'), spec['currency'], at, spec['name'], 'quote',
                           timestamp_kind='market' if timed else 'retrieved')}


def fx_table(io, mode, spec):
    xml = io.get(spec['history' if mode=='history' else 'url'], as_text=True)
    if '<!DOCTYPE' in xml.upper():
        raise MarketError('汇率格式无效。')
    rates = {}
    for row in ET.fromstring(xml).iter():
        day = row.attrib.get('time')
        if not day:
            continue
        if day in rates or date.fromisoformat(day) > datetime.now(UTC).date():
            raise MarketError('汇率日期无效。')
        rates[day] = {n.attrib['currency']:str(positive(n.attrib['rate'])) for n in row}
    if not rates:
        raise MarketError('汇率数据缺失。')
    return rates


# A data document selects a codec, never a Python module or a callable.
CODECS = {'nav-series.v1': (nav, None), 'chart.v1': (chart, None),
          'cross-candles.v1': (cross_price, candles), 'json-price.v1': (json_price, None),
          'fx-table.v1': (fx_table, None)}


def resolve(spec):
    """Validate each trusted decoder's data requirements before registration."""
    key, market = spec['codec'], spec['market']
    reader = CODECS[key]
    if key == 'json-price.v1':
        expected = {'us_stock': 'USD', 'crypto': 'USD', 'cn_fund': 'CNY'}[market]
        fields = spec['fields']
        if (spec['currency'] != expected or not isinstance(fields, dict)
                or not {'symbol', 'currency', 'price'} <= set(fields) <= {'symbol', 'currency', 'price', 'timestamp'}
                or any(not isinstance(path, list) or not 1 <= len(path) <= 12
                       or any(not isinstance(part, str) or not part for part in path) for path in fields.values())):
            raise MarketError('行情字段或币种无效。')
    elif key == 'chart.v1':
        if market != 'us_stock' or not isinstance(spec['params'], dict):
            raise MarketError('日线行情参数无效。')
    elif key == 'nav-series.v1':
        if market != 'cn_fund':
            raise MarketError('净值行情类型无效。')
    elif key == 'cross-candles.v1':
        if market != 'crypto' or not {'history', 'exchange'} <= spec.keys() or not re.fullmatch('[A-Z]{3,8}', spec['settlement']) or spec['settlement']=='USD':
            raise MarketError('交叉报价配置无效。')
    elif key == 'fx-table.v1':
        if market != 'fx' or 'history' not in spec:
            raise MarketError('汇率表配置无效。')
    return reader
