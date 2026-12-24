"""Read-only market observations, independent of account/position snapshots.

Public responses are parsed as data (never executed). All URLs are fixed provider
endpoints. Providers never receive portfolio quantities, account names or credentials.
"""
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone, date
from decimal import Decimal
from typing import Literal

import httpx
from pydantic import BaseModel, Field, model_validator
from .instruments import identify, apply_quote_approval
from .models import Schedule, now
from .network import api_settings, resolve_proxy
from .risk import measure_risk
from .scheduler import next_run
from .quote_sources import BUILTIN_MARKETS, SOURCES, DEFAULTS, MARKETS, PublicIO, catalog, market_metadata, MarketError, positive, quote

D = Decimal
UTC = timezone.utc


class QuoteSchedule(Schedule):
    minutes: int = Field(default=5, ge=1, le=10080)


class MarketSettings(BaseModel):
    schedule: QuoteSchedule = Field(default_factory=lambda: QuoteSchedule(mode='interval'))
    include_estimates: bool = True
    include_source_quotes: bool = True
    sources: dict[str, str] = Field(default_factory=lambda: dict(DEFAULTS))
    revision: str | None = Field(default=None, exclude=True, max_length=64)

    @model_validator(mode='after')
    def source_selection(self):
        for market, key in self.sources.items():
            if market not in DEFAULTS or (key != 'off' and (key not in SOURCES or SOURCES[key].market != market)):
                raise ValueError('请选择已注册且支持该类资产的行情源。')
        return self

    def selected(self, market):
        return self.sources.get(market, 'off')

    def pinned(self):
        data = self.model_dump(mode='json')
        data['source_revisions'] = {market: SOURCES[key].revision
                                    for market, key in self.sources.items() if key != 'off'}
        data['market_revisions'] = {market: MARKETS[market].revision
                                    for market, key in self.sources.items() if key != 'off' and market in MARKETS}
        return data

    low_volatility: float = Field(default=10, ge=1, le=50, allow_inf_nan=False)
    high_volatility: float = Field(default=25, ge=2, le=200, allow_inf_nan=False)

    @model_validator(mode='after')
    def thresholds(self):
        if self.high_volatility <= self.low_volatility + 4:
            raise ValueError('高波动阈值须比低波动阈值至少高 4 个百分点。')
        return self


def settings_revision(saved):
    # Bind a save to the exact catalog and persisted selection the user saw.
    catalog_state = {key: (src.market, src.revision) for key, src in SOURCES.items()}
    market_state = {key: MARKETS[key].revision for key in DEFAULTS if key in MARKETS}
    data = json.dumps([saved, catalog_state, market_state], sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode()).hexdigest()


class SelectionConflict(ValueError):
    pass


def stored_settings(value):
    """Never substitute a provider or a changed market/provider definition for a pinned selection."""
    selected = {}
    revisions = value.get('source_revisions', {})
    market_revisions = value.get('market_revisions')
    for market in DEFAULTS:
        key = value.get('sources', {}).get(market, 'off')
        source = SOURCES.get(key)
        spec = MARKETS.get(market)
        if spec is None:
            market_ok = False
        elif market in BUILTIN_MARKETS and market_revisions is None:
            market_ok = True
        else:
            market_ok = isinstance(market_revisions, dict) and market_revisions.get(market) == spec.revision
        selected[market] = (key if source and source.market == market
                            and revisions.get(market) == source.revision
                            and market_ok else 'off')
    return MarketSettings.model_validate({**value, 'sources':selected})


def load_settings(vault):
    with vault.transaction():
        saved = vault.get('settings', 'market')
        if saved is None:
            saved = MarketSettings().pinned()
            vault.put('settings', 'market', saved)
        return stored_settings(saved)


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
                 f'{symbol} 复权回报 × USD/CNY', 'estimate',
                 anchor_date=anchor, anchor_price=official['price'], benchmark=symbol, fx_date=fx_day,
                 note='100% 参考 ETF 敞口的粗略模型；未复刻基金仓位、费用与跟踪误差。使用每日参考汇率。')


class Providers:
    def __init__(self, vault, settings, client=None):
        self.vault, self.settings = vault, settings
        self.client = client or httpx.Client(proxy=resolve_proxy(api_settings(vault)),
                                              timeout=12, trust_env=False, follow_redirects=False)
        self.cache, self.cache_lock = {}, threading.RLock()
        self.deadline = time.monotonic() + 180
        self.guard_settings = False

    def check_selection(self, market):
        if self.guard_settings and load_settings(self.vault).selected(market) != self.settings.selected(market):
            raise MarketError('行情源已切换，本次结果未采用。')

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

    def _reader(self, market, symbol):
        self.check_selection(market)
        key = self.settings.selected(market)
        if key == 'off':
            raise MarketError('已关闭这类资产的公开行情。')
        spec = MARKETS.get(market)
        if spec is None or not spec.accepts_symbol(symbol):
            raise MarketError('行情代码无效。')
        def cache(name, seconds, read):
            return self.cached('source:' + key + ':' + SOURCES[key].revision + ':' + spec.revision + ':' + name, seconds, read)
        return SOURCES[key], PublicIO(self.get, cache)

    def _read(self, market, symbol):
        source, io = self._reader(market, symbol)
        data = source.read(io, symbol)
        price = data['quote']
        spec = MARKETS.get(market)
        if spec and spec.currency and price['currency'] != spec.currency:
            raise MarketError('行情币种不匹配。')
        quote(price['price'], price['currency'], price['as_of'], price['source'], price['kind'])
        return data

    def read_market(self, market, symbol):
        _, io = self._reader(market, symbol)
        return io.cached('snapshot:' + market + ':' + symbol, 0, lambda: self._read(market, symbol))

    def market_history(self, market, symbol):
        source, io = self._reader(market, symbol)
        if source.history:
            return source.history(io, symbol)
        data = self.read_market(market, symbol)
        return data.get('closed_history', data.get('history', []))

    def fund(self, symbol):
        return self._read('cn_fund', symbol)

    def benchmark(self, symbol):
        # A quote and its optional history must come from the same observation.
        _, io = self._reader('us_stock', symbol)
        return io.cached('benchmark:' + symbol, 0, lambda: self._read('us_stock', symbol))

    def rates(self, mode):
        source, io = self._reader('fx', mode)
        rates = io.cached(mode, 6*3600 if mode=='history' else 0, lambda: source.read(io, mode))
        latest = max(rates)
        if not all(c in rates[latest] for c in ('USD', 'CNY', 'HKD', 'SGD')):
            raise MarketError('参考汇率不完整。')
        with self.vault.transaction():
            self.check_selection('fx')
            previous = self.vault.get('settings', 'fx', {})
            if latest >= (previous.get('as_of') or ''):
                self.vault.put('settings','fx',{'rates':rates[latest], 'as_of':latest,
                    'fetched_at':now(), 'source':source.label})
        return rates

    def fx_history(self):
        return {day:str(positive(row['CNY']) / positive(row['USD']))
                for day, row in self.rates('history').items() if 'USD' in row and 'CNY' in row}

    def equity(self, symbol):
        return self.benchmark(symbol)['quote']

    def crypto(self, symbol):
        _, io = self._reader('crypto', symbol)
        return io.cached('snapshot:' + symbol, 0, lambda: self._read('crypto', symbol))['quote']

    def crypto_history(self, symbol):
        source, io = self._reader('crypto', symbol)
        if source.history:
            return source.history(io, symbol)
        return io.cached('snapshot:' + symbol, 0, lambda: self._read('crypto', symbol)).get('history', [])


def refresh_instrument(vault, providers, meta):
    key = meta['id']
    prior = vault.get('market_data', key, {})
    result = {**prior, 'instrument_id': key, 'last_attempt': now(), 'error': '', 'estimate_error': ''}
    history, basis = [], ''
    market = meta['market']
    spec = MARKETS.get(market)
    if spec is None or spec.kind == 'fx':
        return None
    try:
        if market == 'cn_fund':
            if meta.get('category') == 'money_fund':
                return None  # Never turn a fixed NAV into invented money-fund earnings.
            data = providers.fund(meta['symbol'])
            result['quote'] = data['quote']
            history, basis = data.get('history', []), data.get('history_basis', '')
            result.pop('estimate', None)
            if meta.get('proxy') and providers.settings.include_estimates:
                try:
                    result['estimate'] = proxy_quote(data, providers.benchmark(meta['proxy']), providers.fx_history(), meta['proxy'])
                except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                    result['estimate_error'] = '参考估值暂不可用，沿用公布净值。'
        elif market == 'us_stock':
            result['quote'] = providers.equity(meta['symbol'])
            try:
                history_data = providers.benchmark(meta['symbol'])
                history, basis = history_data.get('closed_history', []), history_data.get('history_basis', '')
            except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                result['history_error'] = '历史行情暂不可用，保留已有风险结果。'
        elif market == 'crypto':
            result['quote'] = providers.crypto(meta['symbol'])
            try:
                history = providers.crypto_history(meta['symbol'])
                basis = SOURCES[providers.settings.selected(market)].basis
            except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                result['history_error'] = '历史行情暂不可用，保留产品风险分类。'
        else:
            if spec.kind == 'fund' and meta.get('category') == 'money_fund':
                return None
            data = providers.read_market(market, meta['symbol'])
            result['quote'] = data['quote']
            if spec.supports_history:
                try:
                    history = providers.market_history(market, meta['symbol'])
                    basis = data.get('history_basis') or SOURCES[providers.settings.selected(market)].basis
                except (httpx.HTTPError, ValueError, KeyError, TypeError, ArithmeticError):
                    result['history_error'] = '历史行情暂不可用，保留已有风险结果。'
        previous = prior.get('quote')
        if previous and datetime.fromisoformat(result['quote']['as_of']) < datetime.fromisoformat(previous['as_of']):
            raise MarketError('行情时间早于已保存报价。')
        result['last_success'] = now()
        if history and spec.supports_history:
            measured = measure_risk(history, spec.trading_days,
                                    providers.settings.low_volatility, providers.settings.high_volatility, prior.get('risk'))
            result['risk'] = {**measured, 'basis': basis}
            result.pop('history_error', None)
        with vault.transaction():
            if getattr(providers, 'guard_settings', False):
                providers.check_selection(market)
                if result.get('estimate'):
                    providers.check_selection('us_stock')
                    providers.check_selection('fx')
            # A concurrent refresh may already have committed a newer observation.
            if vault.get('market_data', key, {}) != prior:
                return False
            if history and spec.supports_history:
                vault.put('price_history', key, {'instrument_id': key, 'rows': history[-367:], 'basis': basis})
            vault.put('market_data', key, result)
        return True
    except Exception:
        # Never echo third-party error bodies, HTTP URLs containing parameters, or headers.
        result = {**prior, 'instrument_id':key, 'last_attempt':result['last_attempt']}
        result['error'] = '本次行情未更新，保留最后有效价格；请检查网络或稍后重试。'
        if market in DEFAULTS and providers.settings.selected(market) == 'off':
            result['error']='已关闭该类公开行情，保留上次有效记录。'
        result.pop('estimate', None)
        with vault.transaction():
            if vault.get('market_data', key, {}) == prior:
                vault.put('market_data', key, result)
        return False


class MarketEngine:
    def __init__(self, vault):
        self.vault, self.lock = vault, threading.Lock()
        self.running = False
        self.next_due = None
        self.stop = False

    def settings(self):
        return load_settings(self.vault)

    def status(self):
        with self.vault.transaction():
            settings = self.settings()
            saved = self.vault.get('settings', 'market', {})
        previous = saved.get('sources', {})
        paused = [m for m in DEFAULTS if previous.get(m, 'off') != 'off' and settings.selected(m) == 'off']
        return {'settings': {**settings.model_dump(mode='json'), 'revision':settings_revision(saved)}, 'running': self.running, 'paused_sources': paused,
                'markets': market_metadata(), 'sources': catalog(), 'selected': {market: settings.selected(market) for market in DEFAULTS},
                'state': self.vault.get('job', 'market', {}),
                'next_run': self.next_due.isoformat() if self.next_due else None}

    def configure(self, patch, *, from_ui=False):
        with self.lock, self.vault.transaction():
            current = self.settings()
            saved = self.vault.get('settings', 'market')
            updates = patch.model_dump(mode='json', exclude_unset=True)
            changes = updates.pop('sources', {})
            if patch.revision is not None and patch.revision != settings_revision(saved):
                raise SelectionConflict('行情设置或来源定义已变化。请重新打开设置，核对后保存。')
            merged = current.model_dump(mode='json')
            if 'schedule' in updates:
                updates['schedule'] = {**merged['schedule'], **updates['schedule']}
            merged.update(updates)
            ids = dict(saved.get('sources', {}))
            revisions = dict(saved.get('source_revisions', {}))
            market_revisions = dict(saved.get('market_revisions', {}))
            for market in DEFAULTS:
                if market not in market_revisions and current.selected(market) != 'off' and market in MARKETS:
                    market_revisions[market] = MARKETS[market].revision
            for market, key in changes.items():
                if key == current.selected(market):
                    continue  # Saving unrelated options must preserve a suspended pin.
                if from_ui and patch.revision is None:
                    raise SelectionConflict('请先读取当前行情来源，核对后保存。')
                ids[market] = key
                if key == 'off':
                    revisions.pop(market, None)
                    market_revisions.pop(market, None)
                else:
                    revisions[market] = SOURCES[key].revision
                    if market in MARKETS:
                        market_revisions[market] = MARKETS[market].revision
            record = {**merged, 'sources': ids, 'source_revisions': revisions, 'market_revisions': market_revisions}
            settings = stored_settings(record)
            self.vault.put('settings', 'market', record)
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
                    if (meta['market'] in DEFAULTS and settings.selected(meta['market']) != 'off'
                            and meta['category'] != 'money_fund'):
                        instruments[meta['id']] = meta
            provider = Providers(self.vault, settings)
            provider.guard_settings = hasattr(provider, 'check_selection')
            fx_error = False
            try:
                if settings.selected('fx') != 'off':provider.fx_history()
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
