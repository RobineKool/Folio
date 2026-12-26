"""Local instrument identities and conservative classification defaults."""
import re
from pathlib import Path
from typing import get_args
from .models import Category, Risk
from .row_kinds import is_reconciliation

EXPOSURES = {'USD': '美元相关', 'CNY': '人民币相关', 'HKD': '港元相关', 'SGD': '新元相关',
             'gold': '黄金', 'crypto': '加密资产', 'usd_linked': '美元挂钩稳定币',
             'mixed': '混合敞口', 'other': '其他', 'unknown': '待确认'}
LIQUIDITY = {'cash': '现金', 'cash_equivalent': '现金等价物', 'investment': '投资资产', 'unknown': '待确认'}
MARKET_RISK_FLOOR_CATEGORIES = {'stock', 'etf', 'equity_fund', 'commodity_fund'}
def load_reference(path):
    """Optional local display and classification data. It grants no authority."""
    from .adapters.package import read_json
    try:
        if path.is_symlink() or path.stat().st_size > 2_000_000:
            raise ValueError()
        data = read_json(path.read_bytes())
        if not isinstance(data, dict) or data['version'] != 1:
            raise ValueError()
        funds = {}
        for code, item in data['funds'].items():
            issuer, exposure, category, proxy = (item[k] for k in ('issuer','exposure','category','proxy'))
            if (not re.fullmatch(r'[0-9]{6}', code) or not isinstance(issuer, str) or len(issuer)>100
                    or exposure not in EXPOSURES or category not in get_args(Category) or not category.endswith('_fund')
                    or (proxy is not None and not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}', proxy))):
                raise ValueError()
            funds[code] = issuer, exposure, category, proxy
        coins, names = data['stablecoins'], data['stock_names']
        if (not isinstance(coins, list) or not isinstance(names, dict)
                or not all(re.fullmatch(r'[A-Z0-9]{1,20}', s) for s in coins)
                or not all(re.fullmatch(r'[A-Z][A-Z0-9.-]{0,14}', s) and isinstance(n,str)
                           and 1 <= len(n) <= 150 for s,n in names.items())):
            raise ValueError()
        return funds, frozenset(coins), names
    except (OSError, AttributeError, TypeError, ValueError, KeyError, RecursionError):
        return {}, frozenset(), {}


REFERENCE = Path(__file__).resolve().parents[1] / 'market_extensions' / 'reference' / 'instruments.json'
FUNDS, STABLES, STOCK_NAMES = load_reference(REFERENCE)


def apply_quote_approval(vault, snapshot, holding):
    from .identities import stable
    if not holding.get('quote_approved', True) and snapshot.get('account_id'):
        if vault.get('quote_approval', stable('quote', snapshot['account_id'], holding.get('market', ''), holding['symbol'])):
            return {**holding, 'quote_approved': True}
    return holding


def identify(source, holding, category_override=None):
    from . import quote_sources
    meta = _identify(source, holding, category_override)
    # Product identity is local. Public quote consent only controls external lookups.
    spec = quote_sources.MARKETS.get(meta['market'])
    if spec and spec.risk_floor:
        applies = (
            meta['category'] in MARKET_RISK_FLOOR_CATEGORIES
            if spec.id in quote_sources.BUILTIN_MARKETS
            else (meta['category'] in spec.categories and meta['category'] != 'money_fund')
        )
        if applies:
            meta['risk_floor'] = spec.risk_floor
    if not holding.get('quote_approved', True):
        return {**meta, 'market': 'none', 'proxy': None, 'note': '此导入标的尚未确认行情查询，保留来源市值。'}
    return meta


def _identify(source, holding, category_override=None):
    from . import quote_sources
    symbol = holding['symbol'].upper()
    category = holding.get('category', 'other')
    currency = holding['currency']
    # Only a recognized public market can create a public key. Private
    # symbols preserve case and their full source namespace, even if that
    # namespace happens to spell a public cache prefix.
    from .adapters.package import canonical, digest
    namespace = holding.get('market', '')
    private = 'private:' + digest(canonical([source, namespace, holding['symbol'], currency]))
    meta = dict(id=private, symbol=holding['symbol'], market='none', category=category,
                quote_currency=currency, exposure='unknown', liquidity='investment',
                 icon='asset', issuer='', proxy=None, note='')
    market = holding.get('market', '')
    if market and market != 'cash' and market not in quote_sources.MARKETS:
        return meta
    if holding.get('row_kind') == 'adjustment':
        return {**meta, 'row_kind': 'adjustment', 'icon': 'adjustment', 'liquidity': 'unknown', 'note': '结单舍入差额，仅用于对账。'}
    if category == 'cash':
        return {**meta, 'id': 'cash:' + currency, 'exposure': currency if currency in EXPOSURES else 'other',
                'liquidity': 'cash', 'icon': 'cash'}
    if category in ('stock', 'etf') and currency == 'USD' and market in ('', 'us_stock'):
        ticker = symbol
        if re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,14}', ticker):
            return {**meta, 'id': 'us:' + ticker, 'symbol': ticker, 'market': 'us_stock',
                    'category': category, 'quote_currency': 'USD',
                    'exposure': 'USD', 'icon': ticker.lower(), 'display_name': STOCK_NAMES.get(ticker, holding['name']),
                    'note': ''}
    if (category.endswith('_fund') or market == 'cn_fund') and market in ('', 'cn_fund') and re.fullmatch(r'\d{6}', symbol):
        issuer, exposure, inferred, proxy = FUNDS.get(symbol, ('', 'unknown', category, None))
        if category_override is not None:
            inferred = category_override
        return {**meta, 'id': 'cnfund:' + symbol, 'symbol': symbol, 'market': 'cn_fund', 'quote_currency': 'CNY',
                'category': inferred, 'exposure': exposure, 'issuer': issuer, 'proxy': proxy,
                'liquidity': 'cash_equivalent' if inferred == 'money_fund' else 'investment',
                'icon': 'money-fund' if inferred == 'money_fund' else 'gold-fund' if exposure == 'gold' else 'fund'}
    if category in ('crypto', 'stablecoin') and market in ('', 'crypto'):
        if re.fullmatch(r'[A-Z0-9]{1,20}', symbol):
            stable = category == 'stablecoin' or (category_override is None and symbol in STABLES)
            return {**meta, 'id': 'crypto:' + symbol, 'market': 'crypto', 'quote_currency': 'USD',
                    'category': 'stablecoin' if stable else 'crypto', 'exposure': 'usd_linked' if stable else 'crypto',
                    'icon': symbol.lower()}
    spec = quote_sources.MARKETS.get(market)
    if spec and spec.kind != 'fx' and market not in ('us_stock', 'cn_fund', 'crypto'):
        category_ok = category in spec.categories or (spec.kind == 'fund' and category.endswith('_fund'))
        currency_ok = spec.kind == 'crypto' or currency == spec.currency
        if category_ok and currency_ok and spec.accepts_holding_symbol(symbol):
            return {**meta, 'id': f'{spec.key_prefix}:{symbol}', 'symbol': symbol, 'market': spec.id,
                    'category': category, 'quote_currency': spec.currency,
                    'exposure': spec.exposure if spec.exposure in EXPOSURES else 'other',
                    'liquidity': 'cash_equivalent' if category == 'money_fund' else 'investment',
                    'icon': 'money-fund' if category == 'money_fund' else 'fund' if spec.kind == 'fund' else 'asset'}
    if category == 'money_fund':
        meta.update(liquidity='cash_equivalent', exposure=currency if currency in EXPOSURES else 'other', icon='money-fund')
    return meta


RISK_ORDER = {'low': 1, 'medium': 2, 'high': 3}
RISK_LABELS = {'low': '低风险', 'medium': '中风险', 'high': '高风险'}


def effective_risk_floor(meta):
    floor = meta.get('risk_floor') if meta.get('risk_floor') in RISK_ORDER else None
    if meta.get('category') in MARKET_RISK_FLOOR_CATEGORIES and (floor is None or RISK_ORDER[floor] < RISK_ORDER['medium']):
        floor = 'medium'
    return floor


def apply_risk_floor(meta, level, reason):
    """Apply the market/product risk floor to any classified automatic risk level."""
    if level not in RISK_ORDER or is_reconciliation(meta):
        return level, reason
    floor = effective_risk_floor(meta)
    if floor and RISK_ORDER[level] < RISK_ORDER[floor]:
        return floor, f'按市场风险下限调整为{RISK_LABELS[floor]}（{reason}）'
    return level, reason


def default_risk(meta, measured=None):
    category = meta['category']
    if is_reconciliation(meta):
        return 'unclassified', meta['note']
    if category == 'cash':
        return 'low', '现金产品规则；外币汇率、存放机构风险另行考虑。'
    if category == 'money_fund':
        return 'low', '货币基金产品规则；低波动不代表保本，收益与份额需定期核对。'
    if category in ('crypto', 'stablecoin'):
        return 'high', '加密资产产品规则；含脱锚、信用、托管和流动性风险。'
    if measured and measured.get('level') in RISK_ORDER:
        level = measured['level']
        floor = effective_risk_floor(meta)
        if floor and RISK_ORDER[level] < RISK_ORDER[floor]:
            level = floor
        if floor == 'high':
            return level, '历史波动等级结合市场风险下限（最低高风险）。'
        return level, '历史波动等级结合产品类型；股票与商品类最低中风险。'
    return 'unclassified', '有效历史不足，暂不自动分级。'
