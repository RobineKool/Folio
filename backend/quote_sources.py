"""Host discovery of locally provisioned market definitions, outside account packages."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D
from functools import partial
from pathlib import Path
import re
from typing import get_args
from urllib.parse import urlsplit

from .adapters.package import canonical, digest, read_json
from .models import Category, Risk
from .quote_api import MarketError, PublicIO, Source, positive, quote
from market_extensions.codecs import resolve


ROOT = Path(__file__).resolve().parents[1] / 'market_extensions' / 'providers'
VALID_CATEGORIES = frozenset(get_args(Category)) - {'cash'}
VALID_RISKS = frozenset(get_args(Risk)) - {'unclassified'}
VALID_EXPOSURES = frozenset({'USD', 'CNY', 'HKD', 'SGD', 'gold', 'crypto', 'usd_linked', 'mixed', 'other', 'unknown'})
RESERVED_MARKET_IDS = frozenset({'none', 'cash', 'private', 'off'})
RESERVED_PREFIXES = frozenset({'none', 'cash', 'private'})


@dataclass(frozen=True)
class MarketSpec:
    id: str
    label: str
    kind: str
    currency: str
    key_prefix: str
    categories: tuple[str, ...]
    symbol_first: str
    symbol_alphabet: str
    min_length: int
    max_length: int
    holding_first: str
    holding_alphabet: str
    holding_max_length: int
    trading_days: int
    trading_weekdays: tuple[int, ...]
    stale_hours: int
    supports_history: bool
    risk_floor: str | None
    exposure: str
    require_quantity_for_approval: bool
    revision: str

    def accepts_symbol(self, symbol):
        if self.kind == 'fx':
            return symbol in ('daily', 'history')
        return (isinstance(symbol, str)
                and self.min_length <= len(symbol) <= self.max_length
                and symbol not in ('.', '..')
                and symbol.isascii()
                and symbol[0] in self.symbol_first
                and all(ch in self.symbol_alphabet for ch in symbol))

    def accepts_holding_symbol(self, symbol):
        if self.kind == 'fx':
            return False
        return (isinstance(symbol, str)
                and self.min_length <= len(symbol) <= self.holding_max_length
                and symbol not in ('.', '..')
                and symbol.isascii()
                and symbol[0] in self.holding_first
                and all(ch in self.holding_alphabet for ch in symbol))


def _builtin_spec(**fields):
    raw = {k: list(v) if isinstance(v, tuple) else v for k, v in fields.items()}
    return MarketSpec(**fields, revision=digest(canonical(raw)))


BUILTIN_MARKETS: dict[str, MarketSpec] = {
    'us_stock': _builtin_spec(
        id='us_stock', label='美股行情', kind='security', currency='USD', key_prefix='us',
        categories=('stock', 'etf'),
        symbol_first='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.^=-',
        symbol_alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.^=-',
        min_length=1, max_length=24,
        holding_first='ABCDEFGHIJKLMNOPQRSTUVWXYZ',
        holding_alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-',
        holding_max_length=15,
        trading_days=252, trading_weekdays=(0, 1, 2, 3, 4), stale_hours=96,
        supports_history=True, risk_floor='medium', exposure='USD',
        require_quantity_for_approval=False,
    ),
    'cn_fund': _builtin_spec(
        id='cn_fund', label='基金净值', kind='fund', currency='CNY', key_prefix='cnfund',
        categories=('money_fund', 'bond_fund', 'mixed_fund', 'equity_fund', 'commodity_fund'),
        symbol_first='0123456789', symbol_alphabet='0123456789',
        min_length=6, max_length=6,
        holding_first='0123456789', holding_alphabet='0123456789',
        holding_max_length=6,
        trading_days=252, trading_weekdays=(0, 1, 2, 3, 4), stale_hours=168,
        supports_history=True, risk_floor='medium', exposure='unknown',
        require_quantity_for_approval=False,
    ),
    'crypto': _builtin_spec(
        id='crypto', label='加密资产行情', kind='crypto', currency='USD', key_prefix='crypto',
        categories=('crypto', 'stablecoin'),
        symbol_first='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
        symbol_alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
        min_length=1, max_length=20,
        holding_first='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
        holding_alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789',
        holding_max_length=20,
        trading_days=365, trading_weekdays=(0, 1, 2, 3, 4, 5, 6), stale_hours=36,
        supports_history=True, risk_floor=None, exposure='crypto',
        require_quantity_for_approval=True,
    ),
    'fx': _builtin_spec(
        id='fx', label='参考汇率', kind='fx', currency='', key_prefix='fx',
        categories=(), symbol_first='', symbol_alphabet='',
        min_length=0, max_length=0, holding_first='', holding_alphabet='',
        holding_max_length=0,
        trading_days=0, trading_weekdays=(0, 1, 2, 3, 4), stale_hours=96,
        supports_history=True, risk_floor=None, exposure='other',
        require_quantity_for_approval=False,
    ),
}


def _document(path, expected=None):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise MarketError('缺少有效的行情定义。')
    raw = path.read_bytes()
    if expected is not None and digest(raw) != expected:
        raise MarketError('行情定义校验失败。')
    doc = read_json(raw)
    if not isinstance(doc, dict):
        raise MarketError('行情定义格式错误。')
    return doc


def _valid_charset(value):
    return (isinstance(value, str) and 1 <= len(value) <= 94
            and all(33 <= ord(ch) <= 126 and ch not in '/\\?' for ch in value))


def _parse_market_spec(directory, key, entry, existing_prefixes):
    if (not isinstance(key, str) or key in RESERVED_MARKET_IDS or key in BUILTIN_MARKETS
            or not re.fullmatch(r'[a-z][a-z0-9_]{0,29}', key)):
        raise MarketError('市场定义标识无效。')
    if isinstance(entry, str):
        if not re.fullmatch('[0-9a-f]{64}', entry):
            raise MarketError('市场定义摘要无效。')
        spec = _document(directory / (key + '.market.json'), entry)
        if spec.get('id') != key:
            raise MarketError('市场定义标识不匹配。')
        rev = entry
    elif isinstance(entry, dict):
        spec = entry
        if 'id' in spec and spec['id'] != key:
            raise MarketError('市场定义标识不匹配。')
        rev = digest(canonical(spec))
    else:
        raise MarketError('市场定义格式无效。')
    kind = spec.get('kind')
    if kind not in ('security', 'fund', 'crypto'):
        raise MarketError('市场类型无效。')
    label = spec.get('label')
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
        raise MarketError('市场名称无效。')
    currency = spec.get('currency')
    if not isinstance(currency, str) or not re.fullmatch(r'[A-Z]{3}', currency):
        raise MarketError('市场报价币种无效。')
    key_prefix = spec.get('key_prefix', key)
    if (not isinstance(key_prefix, str) or key_prefix in RESERVED_PREFIXES
            or key_prefix in existing_prefixes or not re.fullmatch(r'[a-z][a-z0-9_]{0,29}', key_prefix)):
        raise MarketError('市场缓存前缀无效或冲突。')
    categories = spec.get('categories')
    if (not isinstance(categories, list) or not 1 <= len(categories) <= 10
            or len(set(categories)) != len(categories)
            or any(c not in VALID_CATEGORIES for c in categories)):
        raise MarketError('市场支持的资产分类无效。')
    alphabet = spec.get('symbol_alphabet')
    first = spec.get('symbol_first', alphabet)
    if not _valid_charset(alphabet) or not _valid_charset(first) or not set(first) <= set(alphabet):
        raise MarketError('市场代码字符集无效。')
    min_length = spec.get('min_length', 1)
    max_length = spec.get('max_length', 24)
    if (type(min_length) is not int or type(max_length) is not int
            or not 1 <= min_length <= max_length <= 32):
        raise MarketError('市场代码长度范围无效。')
    holding_alphabet = spec.get('holding_alphabet', alphabet)
    holding_first = spec.get('holding_first', first)
    holding_max = spec.get('holding_max_length', max_length)
    if (not _valid_charset(holding_alphabet) or not _valid_charset(holding_first)
            or not set(holding_first) <= set(holding_alphabet)
            or type(holding_max) is not int or not min_length <= holding_max <= max_length):
        raise MarketError('市场持仓代码规则无效。')
    trading_days = spec.get('trading_days', 365 if kind == 'crypto' else 252)
    if type(trading_days) is not int or not 1 <= trading_days <= 366:
        raise MarketError('市场年化交易日数无效。')
    weekdays = spec.get('trading_weekdays', list(range(7)) if kind == 'crypto' else list(range(5)))
    if (not isinstance(weekdays, list) or not 1 <= len(weekdays) <= 7
            or len(set(weekdays)) != len(weekdays)
            or any(type(d) is not int or not 0 <= d <= 6 for d in weekdays)):
        raise MarketError('市场交易周无效。')
    stale_hours = spec.get('stale_hours', 36 if kind == 'crypto' else 96)
    if type(stale_hours) is not int or not 1 <= stale_hours <= 720:
        raise MarketError('市场报价过期时间无效。')
    supports_history = spec.get('supports_history', True)
    if type(supports_history) is not bool:
        raise MarketError('市场历史行情标记无效。')
    risk_floor = spec.get('risk_floor', 'medium' if kind in ('security', 'fund') else None)
    if risk_floor is not None and risk_floor not in VALID_RISKS:
        raise MarketError('市场风险下限无效。')
    exposure = spec.get('exposure', currency if currency in VALID_EXPOSURES else ('crypto' if kind == 'crypto' else 'other'))
    if exposure not in VALID_EXPOSURES:
        raise MarketError('市场敞口分类无效。')
    require_qty = spec.get('require_quantity_for_approval', kind == 'crypto')
    if type(require_qty) is not bool:
        raise MarketError('市场授权条件无效。')
    return MarketSpec(
        id=key, label=label.strip(), kind=kind, currency=currency, key_prefix=key_prefix,
        categories=tuple(categories), symbol_first=first, symbol_alphabet=alphabet,
        min_length=min_length, max_length=max_length, holding_first=holding_first,
        holding_alphabet=holding_alphabet, holding_max_length=holding_max,
        trading_days=trading_days, trading_weekdays=tuple(weekdays),
        stale_hours=stale_hours, supports_history=supports_history,
        risk_floor=risk_floor, exposure=exposure,
        require_quantity_for_approval=require_qty, revision=rev,
    )


def _source(directory, key, expected, markets):
    if (key == 'off' or not re.fullmatch('[a-z][a-z0-9_.-]{0,63}', key)
            or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected)):
        raise MarketError('行情扩展标识或摘要无效。')
    spec = _document(directory / (key + '.json'), expected)
    market_spec = markets.get(spec.get('market'))
    if (spec['id'] != key or market_spec is None or not isinstance(spec['name'], str)
            or not 1 <= len(spec['name'].strip()) <= 80 or not isinstance(spec.get('basis', ''), str)):
        raise MarketError('行情扩展定义无效。')
    for field in ('url', 'exchange', 'history'):
        if field != 'url' and field not in spec:
            continue
        url = spec[field]
        if not isinstance(url, str) or any(ord(c) <= 32 for c in url):
            raise MarketError('行情地址无效。')
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.port not in (443, None)
                or parsed.fragment or parsed.username is not None or not re.fullmatch(
                    r'[a-zA-Z0-9.-]+[.][a-zA-Z]{2,}', parsed.hostname)
                or chr(92) in url or re.search('[{}]', url.replace('{symbol}', ''))):
            raise MarketError('行情地址必须是固定域名的公共 HTTPS 地址。')
    reader, history = resolve(spec, market_spec=market_spec)
    return Source(spec['market'], spec['name'], partial(reader, spec=spec),
                  partial(history, spec=spec) if history else None, spec.get('basis', ''), expected)


def load_catalog(directory):
    """Register only valid markets and providers. Missing entries never trigger a substitute."""
    markets = dict(BUILTIN_MARKETS)
    defaults = dict.fromkeys(sorted(markets), 'off')
    sources = {}
    try:
        index = _document(directory / 'catalog.json')
        if (index['format'] != 1 or not isinstance(index['providers'], dict)
                or not isinstance(index['defaults'], dict)):
            raise MarketError('行情扩展目录格式不受支持。')
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        return sources, defaults, markets
    custom_markets = index.get('markets', {})
    if isinstance(custom_markets, dict):
        prefixes = {spec.key_prefix for spec in markets.values()}
        for key, entry in custom_markets.items():
            try:
                parsed = _parse_market_spec(directory, key, entry, prefixes)
                markets[key] = parsed
                prefixes.add(parsed.key_prefix)
            except (KeyError, OSError, TypeError, ValueError, RecursionError):
                continue
    defaults = dict.fromkeys(sorted(markets), 'off')
    for key, expected in index['providers'].items():
        try:
            sources[key] = _source(directory, key, expected, markets)
        except (KeyError, OSError, TypeError, ValueError, RecursionError):
            continue
    for market, key in index['defaults'].items():
        if market in markets and isinstance(key, str) and key in sources and sources[key].market == market:
            defaults[market] = key
    return sources, defaults, markets


def load_sources(directory):
    sources, defaults, _ = load_catalog(directory)
    return sources, defaults


SOURCES, DEFAULTS, MARKETS = load_catalog(ROOT)


def convert_cost(holding, snapshot, selected, convert, cached):
    """Match a retained settlement cost to its rate at valuation, with no network access."""
    currency, amount = holding['cost_currency'], holding['cost']
    if amount is None:
        return None
    direct = convert(amount, currency)
    if direct is not None:
        return direct
    # A quote can carry the exact settlement pair used for this valuation.
    # Only an independently dated quote of that settlement asset may substitute.
    pair = (selected or {}).get('conversion') or {}
    if (selected and pair.get('base') == currency and pair.get('quote') == selected.get('currency')
            and holding.get('price_as_of') == selected.get('as_of') and selected.get('as_of')
            and datetime.fromisoformat(selected['as_of']) >= datetime.fromisoformat(snapshot['as_of'])):
        return convert(D(amount) * positive(pair['rate']), pair['quote'])
    settlement = MARKETS.get(holding.get('settlement_market') or '')
    if currency == holding.get('currency') or not settlement or settlement.kind != 'crypto':
        return None
    price = cached(settlement.key_prefix + ':' + currency)
    if (price and datetime.fromisoformat(price['as_of']) >= datetime.fromisoformat(snapshot['as_of'])):
        return convert(D(amount) * positive(price['price']), price['currency'])
    return None


def catalog():
    return {market: [{'id': key, 'name': source.label} for key, source in SOURCES.items()
                     if source.market == market] for market in DEFAULTS}


def market_metadata():
    return {
        market: {
            'id': spec.id,
            'label': spec.label,
            'kind': spec.kind,
            'currency': spec.currency,
            'trading_days': spec.trading_days,
            'trading_weekdays': list(spec.trading_weekdays),
            'stale_hours': spec.stale_hours,
            'supports_history': spec.supports_history,
        }
        for market, spec in MARKETS.items() if market in DEFAULTS
    }
