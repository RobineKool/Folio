"""Host discovery of locally provisioned market definitions, outside account packages."""
import re
from functools import partial
from decimal import Decimal as D
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .adapters.package import digest, read_json
from .quote_api import MarketError, PublicIO, Source, positive, quote
from market_extensions.codecs import resolve


ROOT = Path(__file__).resolve().parents[1] / 'market_extensions' / 'providers'
MARKETS = {'us_stock', 'crypto', 'cn_fund', 'fx'}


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


def _source(directory, key, expected):
    if (key == 'off' or not re.fullmatch('[a-z][a-z0-9_.-]{0,63}', key)
            or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected)):
        raise MarketError('行情扩展标识或摘要无效。')
    spec = _document(directory / (key + '.json'), expected)
    if (spec['id'] != key or spec['market'] not in MARKETS or not isinstance(spec['name'], str)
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
    reader, history = resolve(spec)
    return Source(spec['market'], spec['name'], partial(reader, spec=spec),
                  partial(history, spec=spec) if history else None, spec.get('basis', ''), expected)


def load_sources(directory):
    """Register only valid entries. Missing entries never trigger a substitute."""
    defaults = dict.fromkeys(sorted(MARKETS), 'off')
    sources = {}
    try:
        index = _document(directory / 'catalog.json')
        if (index['format'] != 1 or not isinstance(index['providers'], dict)
                or not isinstance(index['defaults'], dict)):
            raise MarketError('行情扩展目录格式不受支持。')
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        return sources, defaults
    for key, expected in index['providers'].items():
        try:
            sources[key] = _source(directory, key, expected)
        except (KeyError, OSError, TypeError, ValueError, RecursionError):
            continue
    for market, key in index['defaults'].items():
        if market in MARKETS and isinstance(key, str) and key in sources and sources[key].market == market:
            defaults[market] = key
    return sources, defaults


SOURCES, DEFAULTS = load_sources(ROOT)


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
    if currency == holding.get('currency') or holding.get('settlement_market') != 'crypto':
        return None
    price = cached('crypto:' + currency)
    if (price and datetime.fromisoformat(price['as_of']) >= datetime.fromisoformat(snapshot['as_of'])):
        return convert(D(amount) * positive(price['price']), price['currency'])
    return None


def catalog():
    return {market: [{'id': key, 'name': source.label} for key, source in SOURCES.items()
                     if source.market == market] for market in DEFAULTS}
