"""Compatibility URLs for upgrade notices and metadata-only disconnection."""
from fastapi import APIRouter, HTTPException

from .adapters.package import AdapterError


# A rollback or restored template cannot re-enable a retired operation.
RETIRED_METHODS = frozenset({('org.folio.binance', 'costs')})


class LegacyConnectorRetired(AdapterError):
    def __init__(self):
        super().__init__('旧版连接入口已停用。请安装协议 3 适配包，在“连接与同步”中重新授权并完成首次核对；原有持仓和历史仍可查看。')


def retired():
    raise LegacyConnectorRetired()


def validate_retained_manual(snapshot):
    """Keep the existing stock-only domain of an explicitly retained account.

    New connector accounts use signed coverage instead. This compatibility
    check neither creates old accounts nor refreshes a retired source baseline.
    """
    if snapshot.account_id and snapshot.source == 'binance_stocks':
        if any(h.currency != 'USD' or h.category not in ('stock', 'etf') for h in snapshot.holdings):
            raise HTTPException(400, '历史股票账户仅支持 USD 股票与 ETF；其他资产请选择对应账户和范围。')


def legacy_router(engine):
    router = APIRouter()
    for prefix in ('/api/usmart-desktop', '/api/usmart-desktop-cash', '/api/licaitong-web'):
        router.add_api_route(prefix, retired, methods=['GET'])
        source = prefix.removeprefix('/api/').replace('-', '_')
        router.add_api_route(prefix, disconnect_retained(engine, source), methods=['DELETE'])
        for action in ('start', 'confirm', 'cancel'):
            router.add_api_route(prefix + '/' + action, retired, methods=['POST'])
    for path in ('/api/import/usmart', '/api/import/licaitong', '/api/costs/binance/confirm'):
        router.add_api_route(path, retired, methods=['POST'])
    return router


def disconnect_retained(engine, source):
    """Drop an old local binding without loading a reader or deleting history."""
    def disconnect():
        with engine.lock, engine.connectors.lock, engine.vault.transaction():
            if engine.active or engine.adapters.active or engine.connectors.active:
                raise HTTPException(409, '请等待当前同步结束后再断开旧连接。')
            engine.vault.delete('secret', source)
            config = engine.vault.get('config', source)
            if config:
                config['schedule'] = {**config.get('schedule', {}), 'mode': 'off'}
                engine.vault.put('config', source, config)
            job = engine.vault.get('job', source)
            if job:
                job['next_run'] = None
                engine.vault.put('job', source, job)
        return {'ok': True, 'history_retained': True, 'retired': True}
    return disconnect
