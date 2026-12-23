"""Scheduled reference rates use the same selected extension as valuation."""
from .market import Providers, load_settings
from .source_errors import SyncError


def sync_fx(vault):
    settings = load_settings(vault)
    if settings.selected('fx') == 'off':
        raise SyncError('参考汇率已关闭，请在行情设置选择来源。')
    provider = Providers(vault, settings)
    provider.guard_settings = True
    try:
        provider.rates('daily')
        return '已更新参考汇率，日期 ' + vault.get('settings', 'fx')['as_of']
    except Exception:
        raise SyncError('无法获取参考汇率，已保留上次数据。') from None
    finally:
        provider.close()
