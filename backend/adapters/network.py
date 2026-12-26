"""Host-owned egress: public HTTPS, DNS pinning, no redirects or parser URLs."""
import base64
from contextlib import nullcontext
import ipaddress
import socket
import time
from urllib.parse import urlsplit, urlunsplit
import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from .package import AdapterError, canonical, digest, read_json, MAX_PACKAGE
from ..network import resolve_proxy, NetworkConfigError
from .transport import https_dns_addresses, tls_context


def _public_host(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in (None, 443) or parsed.fragment or '\\' in url or '%' in parsed.netloc):
        raise AdapterError('仅支持无认证信息的公共 HTTPS 地址。')
    return parsed.hostname.encode('idna').decode('ascii')


def public_target(url, *, proxy=None, deadline=None, https_dns=False):
    parsed = urlsplit(url)
    host = _public_host(url)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = {str(literal)}
    elif proxy or https_dns:
        try:
            addresses = https_dns_addresses(host, proxy, deadline or time.monotonic() + 60)
        except httpx.TimeoutException:
            raise AdapterError('API_DNS_TIMEOUT：查询 HTTPS DNS 超时，请检查 TUN 路由或本地代理。') from None
        except httpx.ConnectError:
            raise AdapterError('API_DNS_CONNECT：无法连接 HTTPS DNS 服务，请检查 TUN 路由或本地代理。') from None
    else:
        addresses = {entry[4][0] for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        if any(ipaddress.ip_address(address) in ipaddress.ip_network('198.18.0.0/15') for address in addresses):
            raise AdapterError('API_FAKE_IP：本机 DNS 返回了保留地址，请在网络设置中选择 TUN 兼容模式。')
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise AdapterError('访问目标必须是公共网络地址。')
    address = sorted(addresses)[0]
    netloc = '[' + address + ']' if ':' in address else address
    return urlunsplit(('https', netloc, parsed.path or '/', parsed.query, '')), host


class RequestSession:
    """One pinned service at a time, owned by a single isolated HTTP run."""
    def __init__(self):
        self.client = self.route = None
        self.expires = 0

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None
        self.route = None

    def connect(self, url, proxy, https_dns, deadline):
        host = _public_host(url)
        route = (host, proxy, https_dns)
        if self.route != route or time.monotonic() >= self.expires:
            self.close()
            target, _ = public_target(url, proxy=proxy, deadline=deadline, https_dns=https_dns)
            self.address = urlsplit(target).netloc
            self.client = httpx.Client(follow_redirects=False, trust_env=False, proxy=proxy,
                                       **({'verify':tls_context(host)} if proxy else {}))
            self.route = route
            self.expires = time.monotonic() + 30
        # Retain neither a path, signed query nor a response cookie across calls.
        self.client.cookies.clear()
        parsed = urlsplit(url)
        target = urlunsplit(('https', self.address, parsed.path or '/', parsed.query, ''))
        return target, host, self.client


def fetch(url, *, network=None, method='GET', headers=None, params=None, body=None, content=None, limit=MAX_PACKAGE, deadline=None, refresh_headers=None, session=None):
    return _fetch(url,network=network,method=method,headers=headers,params=params,body=body,content=content,
        limit=limit,deadline=deadline,refresh_headers=refresh_headers,session=session)[1]


def fetch_response(url, *, network=None, method='GET', headers=None, content=None, limit=MAX_PACKAGE,
                   deadline=None, error_status=None, refresh_request=None, session=None):
    """Host-only status/body transport for declared authentication recovery.

    Only one exact authentication-error status may be read. Redirects, rate
    limits and every other failure still stop before reading or following them.
    """
    if error_status is not None and (type(error_status) is not int or error_status not in (400,401)):
        raise AdapterError('认证恢复状态无效。')
    return _fetch(url,network=network,method=method,headers=headers,content=content,limit=limit,
        deadline=deadline,error_status=error_status,refresh_request=refresh_request,session=session)


def _fetch(url, *, network=None, method='GET', headers=None, params=None, body=None, content=None,
           limit=MAX_PACKAGE, deadline=None, refresh_headers=None, error_status=None, refresh_request=None, session=None):
    try:
        deadline = min(deadline or float('inf'), time.monotonic() + 60)
        if deadline <= time.monotonic():
            raise AdapterError('API_TIMEOUT：远程查询超过时限。')
        proxy = resolve_proxy(network)
        https_dns = (network or {}).get('mode') == 'tun'
        if session is None:
            target, host = public_target(url, proxy=proxy, deadline=deadline, https_dns=https_dns)
        else:
            target, host, pooled = session.connect(url, proxy, https_dns, deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AdapterError('远程查询超过时限。')
        manager = nullcontext(pooled) if session is not None else httpx.Client(
            timeout=min(20, remaining), follow_redirects=False, trust_env=False,
            proxy=proxy, **({'verify':tls_context(host)} if proxy else {}))
        with manager as client:
            if time.monotonic() >= deadline:
                raise AdapterError('API_TIMEOUT：远程查询超过时限。')
            # Host-owned callback only. DNS/proxy setup must not consume a signed
            # request's validity window; no credentials are passed to the resolver.
            if refresh_headers is not None:
                headers = refresh_headers()
            if refresh_request is not None:
                # This factory is trusted host code, never a guest callback.
                # Re-sign query/body after DNS while keeping the pinned target.
                fresh=refresh_request();original=urlsplit(url);updated=urlsplit(fresh['url'])
                if ((original.scheme,original.netloc,original.path,original.fragment)!=
                        (updated.scheme,updated.netloc,updated.path,updated.fragment) or
                        params is not None or body is not None or refresh_headers is not None):
                    raise AdapterError('重签名不能修改请求目标。')
                target=urlunsplit(urlsplit(target)._replace(query=updated.query))
                headers=fresh['headers'];content=fresh['content']
            if time.monotonic()>=deadline:
                raise AdapterError('API_TIMEOUT：远程查询超过时限。')
            with client.stream(method, target, timeout=min(20, deadline-time.monotonic()), headers={**(headers or {}), 'Host': host}, params=params,
                               **({'content': content} if content is not None else {'json': body}), extensions={'sni_hostname': host}) as response:
                if response.status_code != 200 and response.status_code != error_status:
                    raise AdapterError(f'API_HTTP_{response.status_code}：远程服务未返回成功响应；不跟随重定向。')
                parts, size = [], 0
                for part in response.iter_bytes():
                    if time.monotonic() > deadline:
                        raise AdapterError('远程下载超过时限。')
                    size += len(part)
                    if size > limit:
                        raise AdapterError('远程响应过大。')
                    parts.append(part)
                return response.status_code,b''.join(parts)
    except AdapterError:
        raise
    except NetworkConfigError as exc:
        raise AdapterError(str(exc)) from None
    except socket.gaierror:
        raise AdapterError('API_DNS：本机域名解析失败，请检查网络或设置本地代理。') from None
    except httpx.ProxyError:
        raise AdapterError('API_PROXY：本地代理连接失败，请确认代理已运行且使用 HTTP／混合端口。') from None
    except httpx.TimeoutException:
        raise AdapterError('API_TIMEOUT：网络请求超时，请检查代理连接或稍后重试。') from None
    except httpx.ConnectError:
        raise AdapterError('API_TLS：无法建立 HTTPS 安全连接，请检查本地代理端口、代理连接及证书。') from None
    except Exception:
        raise AdapterError('无法安全访问远程服务，请检查网络或地址。') from None


def verified_index(data, publisher):
    try:
        value = read_json(data)
        public = base64.b64decode(value['public_key'], validate=True)
        if digest(public) != publisher:
            raise AdapterError('更新索引的发布者与已安装包不一致。')
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(value['signature'], validate=True), canonical(value['releases']))
        if not isinstance(value['releases'], list) or len(value['releases']) > 100:
            raise AdapterError('更新索引过大。')
        return value['releases']
    except AdapterError:
        raise
    except Exception:
        raise AdapterError('更新索引签名无效。') from None
