"""Shared local proxy settings for API and market HTTPS requests; never weaken TLS validation."""
import ipaddress
import sys
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, model_validator


class NetworkConfigError(ValueError):
    pass


def local_proxy_url(value):
    error = '代理地址仅支持本机 HTTP／混合端口，例如 http://127.0.0.1:10808；不能包含账号、密码或路径。'
    try:
        value = value.strip()
        if not value or any(c.isspace() for c in value):
            raise ValueError()
        parsed = urlsplit(value if '://' in value else 'http://' + value)
        host = parsed.hostname
        if host == 'localhost':
            host = '127.0.0.1'
        address = ipaddress.ip_address(host)
        if (parsed.scheme != 'http' or not address.is_loopback or not parsed.port
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
            raise ValueError()
        host = f'[{address}]' if address.version == 6 else str(address)
        return f'http://{host}:{parsed.port}'
    except (AttributeError, TypeError, ValueError):
        raise NetworkConfigError(error) from None


class ApiNetwork(BaseModel):
    mode: Literal['system', 'direct', 'manual', 'tun'] = 'system'
    proxy_url: str = Field(default='', max_length=200)

    @model_validator(mode='after')
    def validate_proxy(self):
        self.proxy_url = local_proxy_url(self.proxy_url) if self.mode == 'manual' else ''
        return self


def read_system_proxy():
    if sys.platform != 'win32':
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as key:
            def read(name, default):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except FileNotFoundError:
                    return default
            enabled = read('ProxyEnable', 0)
            value = read('ProxyServer', '')
            pac = read('AutoConfigURL', '')
    except FileNotFoundError:
        return None
    except OSError:
        raise NetworkConfigError('无法读取 Windows 代理设置，请在 API 与行情网络设置中手动填写本地代理。') from None
    if not enabled:
        if pac:
            raise NetworkConfigError('当前为 PAC 自动代理脚本，请在 API 与行情网络设置中手动填写本地 HTTP／混合代理地址。')
        return None
    if not isinstance(value, str) or not value.strip():
        raise NetworkConfigError('Windows 已开启代理但地址为空，请检查系统代理或手动填写。')
    return value


def resolve_proxy(config=None):
    try:
        settings = ApiNetwork.model_validate(config or {})
    except ValueError:
        raise NetworkConfigError('API 与行情网络配置无效，请重新保存网络设置。') from None
    if settings.mode in ('direct','tun'):
        return None
    if settings.mode == 'manual':
        return settings.proxy_url
    value = read_system_proxy()
    if value is None:
        return None
    if '=' in value:
        entries = dict(part.strip().split('=', 1) for part in value.split(';') if '=' in part)
        value = entries.get('https', '').strip()
        if not value:
            raise NetworkConfigError('Windows 未配置 HTTPS 代理，请手动填写本地 HTTP／混合代理地址。')
    return local_proxy_url(value)


def network_status(config=None):
    try:
        settings = ApiNetwork.model_validate(config or {})
    except ValueError:
        return {'mode': 'system', 'proxy_url': '', 'route': '', 'error': 'API 与行情网络配置无效，请重新保存。'}
    result = settings.model_dump()
    try:
        proxy = resolve_proxy(result)
        route = '系统路由（TUN 兼容）' if settings.mode == 'tun' else proxy or '直接连接'
        result.update(route=route, error='')
    except NetworkConfigError as exc:
        result.update(route='', error=str(exc))
    return result


API_NETWORK_KEY = 'api_network'


def api_settings(vault):
    from .legacy_settings import LEGACY_NETWORK_KEY
    saved = vault.get('settings', API_NETWORK_KEY)
    return saved if saved is not None else vault.get('settings', LEGACY_NETWORK_KEY, {})


def save_api_settings(vault, settings):
    from .legacy_settings import LEGACY_NETWORK_KEY
    with vault.transaction():
        vault.put('settings', API_NETWORK_KEY, settings.model_dump())
        vault.delete('settings', LEGACY_NETWORK_KEY)
