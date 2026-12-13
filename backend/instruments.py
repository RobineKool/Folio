"""Local instrument identities and conservative classification defaults."""
import re
from .models import Category, Risk

EXPOSURES = {'USD': '美元相关', 'CNY': '人民币相关', 'HKD': '港元相关', 'SGD': '新元相关',
             'gold': '黄金', 'crypto': '加密资产', 'usd_linked': '美元挂钩稳定币',
             'mixed': '混合敞口', 'other': '其他', 'unknown': '待确认'}
LIQUIDITY = {'cash': '现金', 'cash_equivalent': '现金等价物', 'investment': '投资资产', 'unknown': '待确认'}
MARKET_RISK_FLOOR_CATEGORIES = {'stock', 'etf', 'equity_fund', 'commodity_fund'}
# Exact share-class codes from the imported certificate, not fuzzy fund-name matches.
FUNDS = {
    '000216': ('华安', 'gold', 'commodity_fund', None),
    '007466': ('华泰柏瑞', 'CNY', 'equity_fund', None),
    '011319': ('国泰', 'CNY', 'equity_fund', None),
    '013308': ('易方达', 'HKD', 'equity_fund', None),
    '016452': ('南方', 'USD', 'equity_fund', 'QQQ'),
    '017171': ('长城', 'CNY', 'money_fund', None),
    '017641': ('摩根', 'USD', 'equity_fund', 'SPY'),
    '018064': ('华夏', 'USD', 'equity_fund', 'SPY'),
    '040003': ('华安', 'CNY', 'money_fund', None),
}
STABLES = {'USDT', 'USDC', 'FDUSD', 'DAI', 'TUSD', 'USDP', 'USD1'}
# Verified spot-account representations, not a blanket LD-prefix rule.
# Other wallets (including actual futures LDUSDT collateral) are outside this rule.
BINANCE_EARN_RECEIPTS = {'LDBTC': 'BTC', 'LDETH': 'ETH', 'LDUSDC': 'USDC',
                         'LDUSDT': 'USDT', 'LDUSD1': 'USD1'}
STOCK_NAMES = {'MSFT': '微软', 'ORCL': '甲骨文', 'TSLA': '特斯拉', 'NVDA': '英伟达',
               'NFLX': '奈飞', 'AMZN': '亚马逊', 'META': 'Meta', 'GOOGL': 'Alphabet',
               'GOOG': 'Alphabet', 'AVGO': '博通', 'MCD': '麦当劳', 'AAPL': '苹果'}


def apply_quote_approval(vault, snapshot, holding):
    from .identities import stable
    if not holding.get('quote_approved', True) and snapshot.get('account_id'):
        if vault.get('quote_approval', stable('quote', snapshot['account_id'], holding.get('market', ''), holding['symbol'])):
            return {**holding, 'quote_approved': True}
    return holding


def identify(source, holding, category_override=None):
    meta = _identify(source, holding, category_override)
    # Product identity is local. Public quote consent only controls external lookups.
    if meta['market'] in ('us_stock', 'cn_fund') and meta['category'] in MARKET_RISK_FLOOR_CATEGORIES:
        meta['risk_floor'] = 'medium'
    if not holding.get('quote_approved', True):
        return {**meta, 'market': 'none', 'proxy': None, 'note': '此导入标的尚未确认行情查询，保留来源市值。'}
    return meta


def _identify(source, holding, category_override=None):
    symbol = holding['symbol'].upper()
    category = holding.get('category', 'other')
    currency = holding['currency']
    namespace = holding.get('market') or source
    meta = dict(id=f'{namespace}:{symbol}', symbol=symbol, market='none', category=category,
                quote_currency=currency, exposure='unknown', liquidity='investment',
                 icon='asset', issuer='', proxy=None, note='')
    market = holding.get('market', '')
    if market and market not in ('us_stock', 'cn_fund', 'crypto', 'cash'):
        return meta
    if symbol.startswith('ROUNDING.'):
        return {**meta, 'icon': 'adjustment', 'liquidity': 'unknown', 'note': '结单舍入差额，仅用于对账。'}
    if category == 'cash':
        return {**meta, 'id': 'cash:' + currency, 'exposure': currency if currency in EXPOSURES else 'other',
                'liquidity': 'cash', 'icon': 'cash'}
    # Binance documents EQ_ as its internal real-equity asset code. It is not a crypto token.
    equity_code = source == 'binance_funding' and re.fullmatch(r'EQ_[A-Z][A-Z0-9.\-]{0,14}', symbol)
    if equity_code or (category in ('stock', 'etf') and currency == 'USD' and market in ('', 'us_stock')):
        ticker = symbol[3:] if equity_code else symbol
        if re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,14}', ticker):
            return {**meta, 'id': 'us:' + ticker, 'symbol': ticker, 'market': 'us_stock',
                    'category': 'stock' if equity_code else category, 'quote_currency': 'USD',
                    'exposure': 'USD', 'icon': ticker.lower(), 'display_name': STOCK_NAMES.get(ticker, holding['name']),
                    'note': '币安真实股票内部代码映射。' if equity_code else ''}
    if (source == 'licaitong' or category.endswith('_fund') or market == 'cn_fund') and market in ('', 'cn_fund') and re.fullmatch(r'\d{6}', symbol):
        issuer, exposure, inferred, proxy = FUNDS.get(symbol, ('', 'unknown', category, None))
        if category_override is not None:
            inferred = category_override
        return {**meta, 'id': 'cnfund:' + symbol, 'market': 'cn_fund', 'quote_currency': 'CNY',
                'category': inferred, 'exposure': exposure, 'issuer': issuer, 'proxy': proxy,
                'liquidity': 'cash_equivalent' if inferred == 'money_fund' else 'investment',
                'icon': 'money-fund' if inferred == 'money_fund' else 'gold-fund' if exposure == 'gold' else 'fund'}
    if category in ('crypto', 'stablecoin') or source in ('binance_spot', 'binance_earn', 'binance_funding'):
        if symbol.startswith(('LD', 'EQ_')):
            return {**meta, 'icon': 'receipt', 'category': 'other', 'note': '特殊记账代码尚未独立估值，避免与对应持仓重复计算。'}
        if re.fullmatch(r'[A-Z0-9]{1,20}', symbol):
            stable = symbol in STABLES or category == 'stablecoin'
            return {**meta, 'id': 'crypto:' + symbol, 'market': 'crypto', 'quote_currency': 'USD',
                    'category': 'stablecoin' if stable else 'crypto', 'exposure': 'usd_linked' if stable else 'crypto',
                    'icon': symbol.lower()}
    if category == 'money_fund':
        meta.update(liquidity='cash_equivalent', exposure=currency if currency in EXPOSURES else 'other', icon='money-fund')
    return meta


def default_risk(meta, measured=None):
    category = meta['category']
    if meta['icon'] in ('receipt', 'adjustment'):
        return 'unclassified', meta['note']
    if category == 'cash':
        return 'low', '现金产品规则；外币汇率、存放机构风险另行考虑。'
    if category == 'money_fund':
        return 'low', '货币基金产品规则；低波动不代表保本，收益与份额需定期核对。'
    if category in ('crypto', 'stablecoin'):
        return 'high', '加密资产产品规则；含脱锚、信用、托管和流动性风险。'
    if measured and measured.get('level') in ('low', 'medium', 'high'):
        level = measured['level']
        if category in MARKET_RISK_FLOOR_CATEGORIES and level == 'low':
            level = 'medium'
        return level, '历史波动等级结合产品类型；股票与商品类最低中风险。'
    return 'unclassified', '有效历史不足，暂不自动分级。'
