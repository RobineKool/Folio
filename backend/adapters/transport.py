"""Proxy-safe resolution and TLS names without relaxing public-IP pinning."""
import ipaddress
import ssl
import time
import certifi
import httpx
from .package import AdapterError, read_json

# A fixed HTTPS hostname lets proxies and TUN route the resolver by name.
# Only this bootstrap connection uses the resolver name. Service addresses
# are still checked for public routing and pinned by the host.
DNS_ENDPOINT = 'https://cloudflare-dns.com/dns-query'


class HostnameTLSContext(ssl.SSLContext):
    """HTTP CONNECT in httpcore 1.0.9 ignores its sni_hostname extension.

    The tunnel still targets the validated IP. Only TLS SNI and certificate
    identity use the original hostname, fixed for this one request context.
    """
    def wrap_socket(self, sock, server_side=False, do_handshake_on_connect=True,
                    suppress_ragged_eofs=True, server_hostname=None, session=None):
        return super().wrap_socket(sock, server_side=server_side,
            do_handshake_on_connect=do_handshake_on_connect,
            suppress_ragged_eofs=suppress_ragged_eofs,
            server_hostname=self.target_hostname, session=session)


def tls_context(hostname):
    context = HostnameTLSContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(certifi.where())
    context.target_hostname = hostname
    return context


def https_dns_addresses(hostname, proxy, deadline):
    # This separate client never receives caller headers, cookies, URLs or keys.
    for record_type in (1, 28):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AdapterError('API_TIMEOUT：域名解析超过查询时限。')
        with httpx.Client(proxy=proxy, trust_env=False, follow_redirects=False,
                          timeout=min(12, remaining)) as client:
            with client.stream('GET', DNS_ENDPOINT, params={'name':hostname, 'type':record_type},
                               headers={'Accept':'application/dns-json'}) as response:
                if response.status_code != 200:
                    raise AdapterError('API_DNS：无法访问 HTTPS DNS 服务，请检查网络设置。')
                body = bytearray()
                for part in response.iter_bytes():
                    if time.monotonic() > deadline:
                        raise AdapterError('API_TIMEOUT：域名解析超过查询时限。')
                    body.extend(part)
                    if len(body) > 64 * 1024:
                        raise AdapterError('API_DNS：域名解析响应过大。')
        try:
            value = read_json(body)
            question = value['Question']
            if (type(value['Status']) is not int or value['Status'] != 0 or value.get('TC', False) is not False
                    or len(question) != 1 or question[0]['type'] != record_type
                    or question[0]['name'].lower().rstrip('.') != hostname.lower().rstrip('.')):
                raise ValueError()
            answers = value.get('Answer', [])
            if not isinstance(answers, list) or len(answers) > 100:
                raise ValueError()
            addresses = {str(ipaddress.ip_address(row['data'])) for row in answers if row['type'] in (1, 28)}
        except Exception:
            raise AdapterError('API_DNS：HTTPS DNS 未返回有效地址，未发起券商请求。') from None
        if addresses:
            return addresses
    raise AdapterError('API_DNS：未找到服务域名的地址，未发起券商请求。')
