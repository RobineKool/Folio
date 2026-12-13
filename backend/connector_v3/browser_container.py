"""Host-only cross-origin container; untrusted content is never top level."""
import html
import secrets
from urllib.parse import urlsplit

from .errors import ConnectorError

SANDBOX='allow-scripts allow-same-origin allow-forms'


class BrowserContainer:
    def __init__(self,policy):
        origins=[rule.origin for rule in policy.rules.values()
            if 'document' in rule.resources and rule.frames!='child' and not rule.prefix]
        if not origins:raise ConnectorError('OPERATION')
        source=urlsplit(origins[0]).hostname
        # An additional label keeps the same site for SameSite cookies while
        # remaining a distinct origin. No DNS/TLS request is made for this URL.
        # It is fulfilled once, by the host, before a source frame is created.
        nonce=secrets.token_hex(16)
        host='folio-'+nonce+'.'+source
        if len(host)>253:raise ConnectorError('COMPATIBILITY')
        self.url='https://'+host+'/.folio/'+nonce
        self.name='folio-source-'+nonce
        self.booting=True
        self.body=('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>持仓簿 · 受控网页登录</title><link rel="icon" href="data:,"><style>
html,body{margin:0;height:100%;background:#101c3b;color:#d8e5ff;font:14px system-ui}
header{height:38px;box-sizing:border-box;padding:8px 12px;overflow:hidden;white-space:nowrap}
iframe{display:block;width:100%;height:calc(100% - 38px);border:0;background:white}
</style><header>持仓簿 · 受控读取窗口 · 连接起点：'''+html.escape(source)+
            '</header><iframe name="'+self.name+'" sandbox="'+SANDBOX+'"></iframe></html>').encode()

    def headers(self):
        return {'content-type':'text/html; charset=utf-8','cache-control':'no-store','referrer-policy':'no-referrer',
            'content-security-policy':"default-src 'none'; frame-src https:; img-src data:; style-src 'unsafe-inline'; sandbox "+SANDBOX}

    def __repr__(self):return '<BrowserContainer>'
