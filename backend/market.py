"""Read-only market observations, independent of account/position snapshots.

Public responses are parsed as data (never executed). All URLs are fixed provider
endpoints; no portfolio quantities, account names, or credentials go to Yahoo/EM.
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone, date
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

import httpx
from pydantic import BaseModel, Field, model_validator
from .instruments import identify, apply_quote_approval
from .models import Schedule, now
from .network import resolve_proxy
from .risk import measure_risk
from .scheduler import next_run

D = Decimal
UTC = timezone.utc


class QuoteSchedule(Schedule):
    minutes: int = Field(default=5, ge=1, le=10080)


class MarketSettings(BaseModel):
    schedule: QuoteSchedule = Field(default_factory=lambda: QuoteSchedule(mode='interval'))
    include_estimates: bool = True
    allow_yahoo: bool = True
    low_volatility: float = Field(default=10, ge=1, le=50, allow_inf_nan=False)
    high_volatility: float = Field(default=25, ge=2, le=200, allow_inf_nan=False)

    @model_validator(mode='after')
    def thresholds(self):
        if self.high_volatility <= self.low_volatility + 4:
            raise ValueError('高波动阈值须比低波动阈值至少高 4 个百分点。')
        return self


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


def proxy_quote(fund, reference, fx_rows, symbol):
    official = fund['quote']
    anchor = official['nav_date']
    # Only recently anchored estimates; no silent carry across long NAV outages.
    if (datetime.now(UTC).date() - date.fromisoformat(anchor)).days > 14:
        raise MarketError('正式净值超过 14 天，暂停参考估值。')
    benchmark = {p['date']: positive(p['value']) for p in reference['history']}
    prices = {p['date']: positive(p['value']) for p in reference['prices']}
    if anchor not in benchmark or anchor not in fx_rows:
        raise MarketError('净值日的基准或汇率缺失，暂停参考估值。')
    if reference['quote']['currency'] != 'USD':
        raise MarketError('参考标的币种不匹配。')
    last_day = max(benchmark)
    if last_day <= anchor or last_day not in prices:
        raise MarketError('暂无晚于正式净值的基准行情。')
    # Adjusted index ratio includes distributions. Latest raw quote is scaled
    # relative to the raw close from that same last daily bar.
    ratio = benchmark[last_day] / benchmark[anchor] * positive(reference['quote']['price']) / prices[last_day]
    eligible_fx = sorted(d for d in fx_rows if anchor <= d <= last_day)
    if not eligible_fx:
        raise MarketError('汇率缺失。')
    fx_day = eligible_fx[-1]
    if (date.fromisoformat(last_day) - date.fromisoformat(fx_day)).days > 4:
        raise MarketError('参考汇率过旧，暂停估算。')
    ratio *= positive(fx_rows[fx_day]) / positive(fx_rows[anchor])
    if not D('.5') < ratio < D('1.5'):
        raise MarketError('参考涨跌幅异常，暂停估算。')
    return quote(positive(official['price']) * ratio, 'CNY', reference['quote']['as_of'],
                 f'{symbol} 复权回报 × ECB USD/CNY', 'estimate',
                 anchor_date=anchor, anchor_price=official['price'], benchmark=symbol, fx_date=fx_day,
                 note='100% 参考 ETF 敞口的粗略模型；未复刻基金仓位、费用与跟踪误差。使用每日参考汇率。')


class Providers:
    def __init__(self, vault, settings, client=None):
        self.vault, self.settings = vault, settings
        self.client = client or httpx.Client(proxy=resolve_proxy(vault.get('settings', 'binance_network', {})),
                                              timeout=12, trust_env=False, follow_redirects=False)
        self.cache, self.cache_lock = {}, threading.RLock()
        self.deadline = time.monotonic() + 180

    def close(self):
        self.client.close()

    def get(self, url, params=None, as_text=False):
        if time.monotonic() > self.deadline:
            raise MarketError('本轮行情更新超过 3 分钟，请稍后重试。')
        # Public price providers do not receive account connector credentials.
        with self.client.stream('GET', url, params=params, headers={'User-Agent': 'Mozilla/5.0'}) as response:
            response.raise_for_status()
            chunks, length = [], 0
            for block in response.iter_bytes():
                length += len(block)
                if length > 4 * 1024 * 1024:
                    raise MarketError('行情响应过大。')
                chunks.append(block)
            body = b''.join(chunks)
        if as_text:
            return body.decode('utf-8-sig')
        return json.loads(body)

    def cached(self, key, seconds, callback):
        # Serialize shared benchmark/cache misses, not arbitrary UI requests.
        with self.cache_lock:
            if key in self.cache:
                return self.cache[key]
            previous = self.vault.get('quote_cache', key)
            if previous and time.time() - previous['at'] < seconds:
                self.cache[key] = previous['data']
                return previous['data']
            value = callback()
            self.vault.put('quote_cache', key, {'at': time.time(), 'data': value})
            self.cache[key] = value
            return value

    def fund(self, symbol):
        return self.cached('fund:' + symbol, 6 * 3600, lambda: parse_fund(
            self.get(f'https://fund.eastmoney.com/pingzhongdata/{symbol}.js', as_text=True), symbol))

    def yahoo(self, symbol):
        if not self.settings.allow_yahoo:
            raise MarketError('Yahoo 备用行情已关闭。')
        if not re.fullmatch(r'[A-Z0-9.^=\-]{1,24}', symbol):
            raise MarketError('行情代码无效。')
        return self.cached('yahoo:' + symbol, 60, lambda: parse_yahoo(self.get(
            'https://query1.finance.yahoo.com/v8/finance/chart/' + symbol,
            params={'range': '1y', 'interval': '1d', 'events': 'div,splits'}), symbol))

    def fx_history(self):
        def fetch():
            xml = self.get('https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml', as_text=True)
            if '<!DOCTYPE' in xml.upper():
                raise MarketError('汇率格式无效。')
            root = ET.fromstring(xml)
            data, all_rates = {}, {}
            for row in root.iter():
                day = row.attrib.get('time')
                if day:
                    values = {n.attrib.get('currency'): n.attrib.get('rate') for n in row}
                    if values.get('CNY') and values.get('USD'):
                        if date.fromisoformat(day) > datetime.now(UTC).date():
                            raise MarketError('汇率日期无效。')
                        data[day] = str(positive(values['CNY']) / positive(values['USD']))
                        all_rates[day] = {c: str(positive(rate)) for c, rate in values.items() if c}
            if not data:
                raise MarketError('ECB 汇率数据缺失。')
            latest = max(all_rates)
            previous = self.vault.get('settings', 'fx', {})
            if all(c in all_rates[latest] for c in ('USD', 'CNY', 'HKD', 'SGD')) and latest >= (previous.get('as_of') or ''):
                self.vault.put('settings', 'fx', {'rates': all_rates[latest], 'as_of': latest, 'fetched_at': now(), 'source': 'ECB'})
            return data
        return self.cached('ecb:90days', 6 * 3600, fetch)

    def equity(self, symbol):
        # Account-bound source quotes are read by the signed connector after
        # position verification. Public enrichment remains independent of it.
        return self.yahoo(symbol)['quote']

    def crypto(self, symbol):
        def usdt_rate():
            result = self.get('https://api.coinbase.com/v2/prices/USDT-USD/spot')['data']
            if result['currency'] != 'USD':
                raise MarketError('稳定币汇率币种无效。')
            return str(positive(result['amount']))
        rate = positive(self.cached('usdt:usd', 60, usdt_rate))
        if symbol == 'USDT':
            price = rate
        else:
            data = self.get('https://api.binance.com/api/v3/ticker/price', {'symbol': symbol + 'USDT'})
            if data['symbol'] != symbol + 'USDT':
                raise MarketError('币安交易对不匹配。')
            price = positive(data['price']) * rate
        return quote(price, 'USD', now(), '币安现货 × Coinbase USDT/USD', 'quote', timestamp_kind='retrieved',
                     usdt_usd=str(rate), note='时间为抓取时间；稳定币按查询汇率换算，不固定为 1 美元。')

    def crypto_history(self, symbol):
        if symbol == 'USDT':
            return []
        return self.cached('kline:' + symbol, 24 * 3600, lambda: parse_crypto_history(self.get(
            'https://api.binance.com/api/v3/klines', {'symbol': symbol + 'USDT', 'interval': '1d', 'limit': 370})))


def refresh_instrument(vault, providers, meta):
    key = meta['id']
    prior = vault.get('market_data', key, {})
    result = {**prior, 'instrument_id': key, 'last_attempt': now(), 'error': '', 'estimate_error': ''}
    history, basis = [], ''
    market = meta['market']
    try:
        if market == 'cn_fund':
            if meta['category'] == 'money_fund':
                return None  # Never turn a fixed NAV into invented money-fund earnings.
            data = providers.fund(meta['symbol'])
            result['quote'] = data['quote']
            history, basis = data['history'], data['history_basis']
            result.pop('estimate', None)
            if meta.get('proxy') and providers.settings.include_estimates:
                try:
                    result['estimate'] = proxy_quote(data, providers.yahoo(meta['proxy']), providers.fx_history(), meta['proxy'])
                except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                    result['estimate_error'] = '参考估值暂不可用，沿用公布净值。'
        elif market == 'us_stock':
            result['quote'] = providers.equity(meta['symbol'])
            try:
                history_data = providers.yahoo(meta['symbol'])
                history, basis = history_data['closed_history'], history_data['history_basis']
            except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                result['history_error'] = '历史行情暂不可用，保留已有风险结果。'
        elif market == 'crypto':
            result['quote'] = providers.crypto(meta['symbol'])
            try:
                history = providers.crypto_history(meta['symbol'])
                basis = '币安 USDT 计价日线，不含 USDT/USD 历史变化'
            except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                result['history_error'] = '历史行情暂不可用，保留产品风险分类。'
        else:
            return None
        result['last_success'] = now()
        if history:
            measured = measure_risk(history, 365 if market == 'crypto' else 252,
                                    providers.settings.low_volatility, providers.settings.high_volatility, prior.get('risk'))
            result['risk'] = {**measured, 'basis': basis}
            result.pop('history_error', None)
            vault.put('price_history', key, {'instrument_id': key, 'rows': history[-367:], 'basis': basis})
    except Exception:
        # Never echo third-party error bodies, HTTP URLs containing parameters, or headers.
        result['error'] = '本次行情未更新，保留最后有效价格；请检查网络或稍后重试。'
        if market=='us_stock' and not providers.settings.allow_yahoo:
            result['error']='股票公开报价与历史行情尚未启用；请在“行情与风险设置”启用 Yahoo 后重试。已核对的来源数量与价格保留。'
        result.pop('estimate', None)
    vault.put('market_data', key, result)
    return not bool(result['error'])


class MarketEngine:
    def __init__(self, vault):
        self.vault, self.lock = vault, threading.Lock()
        self.running = False
        self.next_due = None
        self.stop = False

    def settings(self):
        return MarketSettings.model_validate(self.vault.get('settings', 'market', {}))

    def status(self):
        return {'settings': self.settings().model_dump(mode='json'), 'running': self.running,
                'state': self.vault.get('job', 'market', {}),
                'next_run': self.next_due.isoformat() if self.next_due else None}

    def configure(self, settings):
        with self.lock:
            self.vault.put('settings', 'market', settings.model_dump(mode='json'))
            self.next_due = next_run(settings.schedule, datetime.now(UTC))
            state = self.vault.get('job', 'market', {})
            state['next_run'] = self.next_due.isoformat() if self.next_due else None
            self.vault.put('job', 'market', state)

    def tick(self):
        if self.stop or self.running:
            return
        settings = self.settings()
        if settings.schedule.mode == 'off':
            self.next_due = None
            return
        if self.next_due is None:
            saved = self.vault.get('job', 'market', {}).get('next_run')
            self.next_due = datetime.fromisoformat(saved) if saved and settings.schedule.catch_up else next_run(settings.schedule, datetime.now(UTC))
        if self.next_due <= datetime.now(UTC):
            self.trigger()

    def trigger(self):
        with self.lock:
            if self.running:
                return False
            self.running = True
        threading.Thread(target=self.run, daemon=True).start()
        return True

    def run(self):
        from .portfolio import latest_snapshots
        from .market_approvals import needs_approval
        settings = self.settings()
        state = {'last_attempt': now(), 'message': '正在更新行情与历史数据…', 'status': 'running'}
        self.vault.put('job', 'market', state)
        provider = None
        try:
            instruments = {};pending=set()
            for snap in latest_snapshots(self.vault):
                for h in snap['holdings']:
                    approved=apply_quote_approval(self.vault,snap,h)
                    meta = identify(snap['source'],approved)
                    if needs_approval(snap, approved):
                        pending.add((snap.get('account_id'),h.get('market',''),h['symbol']))
                    if meta['market'] != 'none' and meta['category'] != 'money_fund':
                        instruments[meta['id']] = meta
            provider = Providers(self.vault, settings)
            fx_error = False
            try:
                provider.fx_history()
            except Exception:
                fx_error = True
            with ThreadPoolExecutor(max_workers=3) as pool:
                results = list(pool.map(lambda m: refresh_instrument(self.vault, provider, m), instruments.values()))
            good, failed = results.count(True), results.count(False)
            state.update(status='partial' if failed or fx_error else 'success', last_success=now() if good else None,
                         message=f'更新 {good} 个标的；{failed} 个暂不可用。' + (f'{len(pending)} 项尚未授权公开行情，可点“行情授权”审阅。' if pending else '') + ('汇率沿用旧值。' if fx_error else '') + '持仓份额未改变。', updated=good, failed=failed)
        except Exception:
            state.update(status='error', message='行情更新未完成，已保留已有数据。请检查本地代理与网络。')
        finally:
            if provider:
                provider.close()
            with self.lock:
                self.running = False
                self.next_due = next_run(self.settings().schedule, datetime.now(UTC))
                state['next_run'] = self.next_due.isoformat() if self.next_due else None
                self.vault.put('job', 'market', state)
