"""Read-only pre-protocol-3 compatibility. No connector dispatch or UI hooks.

Old native sources used separate names for wallets and overlapping inventory.
Only archived keys match here. New snapshots always use custom.<platform>.
"""
from datetime import datetime
from decimal import Decimal as D
import re

# Verified spot-account representations, not a blanket LD-prefix rule.
# Other wallets (including actual futures LDUSDT collateral) are outside this rule.
BINANCE_EARN_RECEIPTS = {'LDBTC': 'BTC', 'LDETH': 'ETH', 'LDUSDC': 'USDC',
                         'LDUSDT': 'USDT', 'LDUSD1': 'USD1'}


def historical_market(source):
    if source == 'licaitong':
        return 'cn_fund'
    if source in ('binance_spot', 'binance_earn', 'binance_funding'):
        return 'crypto'


def historical_receipt(source, symbol):
    # Only retired native ledgers lack a signed instrument namespace.
    return historical_market(source) == 'crypto' and symbol.startswith(('LD', 'EQ_'))


def historical_equity(source, symbol):
    return source == 'binance_funding' and re.fullmatch(r'EQ_[A-Z][A-Z0-9.\-]{0,14}', symbol)


def compose_snapshots(snapshots):
    from .usmart_desktop_data import compose_snapshots as archived
    return archived(snapshots)


def is_desktop(snap):
    from .usmart_desktop_data import is_desktop as archived
    return archived(snap)


def historical_adjustment(snapshot):
    # Only older, unmarked source statements used the implicit rounding row.
    source = snapshot.get('source')
    if source == 'usmart':
        return snapshot.get('method') in ('statement','pdf','mail') or bool(snapshot.get('summary', {}).get('migrated_coverage'))
    return (source == 'custom.org.folio.usmart' and snapshot.get('method') == 'connector'
            and snapshot.get('summary', {}).get('identity_namespace') == 'statement')


def historical_statement(source):
    return source == 'usmart'


def historical_web(source, method):
    return source == 'licaitong' and method == 'web'


def historical_returns_origin(source, method):
    if historical_web(source, method):
        return {'source': source, 'provider': '理财通'}


def has_source_value(snap):
    return is_desktop(snap) or historical_web(snap['source'], snap['method'])


def apply_valuation(snap, h):
    if historical_web(snap['source'], snap['method']):
        h.update(valuation_kind='web', price_source='理财通网页市值',
                 valuation_note='直接使用网页显示市值；份额、净值日期未知，不使用独立净值重估。时间为读取时间。',
                 reported_returns=snap.get('summary', {}).get('reported_returns', {}).get(h['symbol']),
                 reported_returns_source=historical_returns_origin(snap['source'], snap['method']))
    if is_desktop(snap):
        h.update(valuation_kind='desktop', price_source='盈立 SG 桌面市值',
                 valuation_note='沿用客户端当前交易时段的市值和盈亏；时间为读取时间，独立行情不重估此快照。',
                 reported_returns=snap.get('summary', {}).get('reported_returns', {}).get(h['symbol']))
        if h['category'] == 'cash':
            h.update(price_source='盈立 SG 桌面现金',
                     valuation_note='来自交易 → 美股资产的可用现金与冻结资金；时间为读取时间，不叠加可取现金或购买力。')


def _equity_scope(snap):
    return 'legacy-binance' if snap.get('legacy_identity') or not snap.get('account_id') else snap['account_id']


class Archive:
    def __init__(self, vault, original_snapshots):
        from .instruments import identify
        from .connector_v3.migration_binance_costs import applied_costs
        self.basis = applied_costs(vault, original_snapshots)
        self.earn = {(s['account'], s.get('summary', {}).get('connection_ref')): s for s in original_snapshots
                          if s['source'] == 'binance_earn' and s['method'] == 'api'
                          and isinstance(s.get('summary', {}).get('connection_ref'), str)}
        self.winners = {}
        for snap in original_snapshots:
            for h in snap['holdings']:
                if snap['source'] == 'binance_stocks' or (snap['source'] == 'binance_funding' and h['symbol'].startswith('EQ_')):
                    meta = identify(snap['source'], h)
                    if meta['market'] == 'us_stock':
                        rank = (datetime.fromisoformat(snap['as_of']), snap['source'] == 'binance_funding')
                        identity = (_equity_scope(snap), meta['id'])
                        if identity not in self.winners or rank > self.winners[identity][0]:
                            self.winners[identity] = (rank, snap['id'])

    def duplicate(self, snap, meta):
        if snap['source'] not in ('binance_funding', 'binance_stocks'):
            return False
        winner = self.winners.get((_equity_scope(snap), meta['id']))
        return bool(winner and winner[1] != snap['id'])

    def receipt(self, snap, holding):
        return match_earn_receipt(snap, holding, self.earn)


def match_earn_receipt(snap, holding, earn_snapshots):
    """Match only verified spot receipts against a recent, complete flexible snapshot.

    Quantities are different units: never require equality or infer an exchange rate.
    Legacy snapshots without partition/connection evidence stay unresolved until sync.
    """
    from .portfolio import holding_id
    asset = BINANCE_EARN_RECEIPTS.get(holding['symbol'])
    if snap['source'] != 'binance_spot' or snap['method'] != 'api' or not asset:
        return None
    connection = snap.get('summary', {}).get('connection_ref')
    if not isinstance(connection, str) or not connection or D(holding['quantity']) <= 0:
        return None
    earn = earn_snapshots.get((snap['account'], connection))
    if not earn or abs((datetime.fromisoformat(earn['as_of']) - datetime.fromisoformat(snap['as_of'])).total_seconds()) > 86400:
        return None
    underlying = next((h for h in earn['holdings'] if h['symbol'] == asset), None)
    try:
        amounts = earn.get('summary', {}).get('flexible_amounts', {})
        if not isinstance(amounts, dict):
            return None
        flexible = D(amounts.get(asset, '0'))
        if not underlying or not flexible.is_finite() or not 0 < flexible <= D(underlying['quantity']):
            return None
    except (ArithmeticError, TypeError, ValueError):
        return None
    return {'symbol': asset, 'holding_id': holding_id(earn, underlying), 'snapshot_id': earn['id'],
            'account': earn['account'], 'as_of': earn['as_of'], 'flexible_quantity': str(flexible),
            'total_quantity': underlying['quantity']}


def archived_costs(vault):
    # Native execution is retired even before a protocol-3 package is installed.
    # Keep the compatibility field for consumers of the read-only archive.
    native_available = False
    report = vault.get('cost_report', 'binance')
    if report:
        report = {**report, 'flow_count': len(report['flows'])}
        # No raw remote data, wallet addresses or transaction hashes are stored.
        report['stale'] = True
        report['rows'] = [{**r, 'applied': (b := vault.get('cost_binance_basis', report['connection'] + ':' + r['asset'], {})).get('snapshot_ids') == report['snapshot_ids'], 'applied_cost': b.get('cost')} for r in report['rows']]
    return {'archive': report, 'binance': report, 'binance_available': native_available}


def import_source(platform_id):
    return platform_id if platform_id in ('manual', 'usmart', 'licaitong') else 'custom.' + platform_id
