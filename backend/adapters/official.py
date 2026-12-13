"""Historical conversion helpers; current execution uses protocol 3 packages."""
from ..models import Snapshot
from decimal import Decimal
from ..portfolio import save_snapshot
from .package import digest, AdapterError
from .runtime import run_parser
from .registry import OFFICIAL


def crypto_snapshot(package, data, prices, connection_ref):
    if package is None:
        from ..legacy_connectors import LegacyConnectorRetired
        raise LegacyConnectorRetired()
    batch = run_parser(package, {'responses': data})
    if batch.valuation != 'host_quotes':
        raise AdapterError('币安持仓协议不匹配。')
    quotes, usdt_usd = prices
    for holding in batch.holdings:
        asset = holding.symbol
        quote = Decimal(1) if asset == 'USDT' else quotes.get(asset + 'USDT')
        holding.price = quote * usdt_usd if quote is not None and usdt_usd is not None else None
        holding.value = holding.quantity * holding.price if holding.price is not None else None
        holding.price_as_of = data['as_of'] if holding.price is not None else None
        holding.category = 'stablecoin' if asset in ('USDT', 'USDC', 'FDUSD', 'DAI', 'TUSD', 'USDP') else 'crypto'
        holding.note = '币安 USDT 行情 × Coinbase USDT/USD；缺少行情时不估价。'
    summary = {'connection_ref': connection_ref, 'usdt_usd': str(usdt_usd) if usdt_usd is not None else None}
    if data['service'] == 'earn':
        summary['flexible_amounts'] = {a: str(q) for a, q in batch.flexible_amounts.items()}
        summary['flexible_reward_meters'] = {a: {p: str(v) for p, v in m.items()} for a, m in batch.flexible_reward_meters.items()}
    return Snapshot(source='binance_' + data['service'], account='币安主账户', as_of=batch.as_of,
                    holdings=batch.holdings, method='api', summary=summary,
                    warnings=['Simple Earn 仅含活期与定期；不含双币、质押、RWUSD 等其他产品。'] if data['service'] == 'earn' else [],
                    adapter={'id': package['manifest']['id'], 'version': package['manifest']['version'], 'digest': package['digest']})


def document(registry, platform, data, password='', account=None):
    package = registry.load(OFFICIAL[platform])
    batch = run_parser(package, {}, pdf=data, password=password)
    if platform == 'usmart':
        account = '盈立 SG · ' + digest(batch.account_key.encode())[:8]
    summary = {'account_fingerprint': digest((platform + ':' + batch.account_key).encode()),
               'totals': {c: str(v) for c, v in batch.totals.items()}}
    if platform == 'usmart' and batch.cost_activity:
        summary['cost_activity'] = batch.cost_activity.model_dump(mode='json')
    return Snapshot(source=platform, account=account or '微信理财通', as_of=batch.as_of,
                    holdings=batch.holdings, liabilities=batch.liabilities, warnings=batch.warnings,
                    source_hash=digest(data), method='statement' if platform == 'usmart' else 'certificate',
                    summary=summary, adapter={'id': OFFICIAL[platform], 'version': package['manifest']['version'], 'digest': package['digest']})


class LegacyMailHandler:
    def __init__(self, service, source, config):
        self.service, self.source, self.config = service, source, config

    def begin(self, kind, fingerprint, checkpoint):
        self.service.vault.put('adapter_blocked', self.source, {'kind': kind, 'fingerprint': fingerprint, 'checkpoint': checkpoint})

    def finish(self):
        self.service.vault.delete('adapter_blocked', self.source)

    def parse(self, data, password):
        platform = self.source.removesuffix('_mail')
        snap = document(self.service.registry, platform, data, password, self.config['expected_account'])
        if snap.account != self.config['expected_account']:
            raise AdapterError('结单账户与已验证账户不一致。')
        if platform == 'licaitong':
            from ..mail_documents import check_certificate_account
            check_certificate_account(self.service.vault, snap)
        return snap

    def save(self, snap):
        return save_snapshot(self.service.vault, snap)


from .migration import migrate_official
