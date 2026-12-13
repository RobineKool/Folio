"""Host-only export guard for known session material; never guest observations.

Remember custody, authentication traffic and current storage across rotations.
This detects raw/common encoded reflection, not arbitrary information flow from
an untrusted website. No values, hashes or matched positions enter diagnostics.
"""
import base64
import html
import json
import threading
from http.cookies import SimpleCookie
from urllib.parse import quote, quote_plus, unquote, unquote_plus

from .errors import ConnectorError


class SessionSecrets:
    def __init__(self):
        self._values = set()
        self._long = set()
        self._short = set()
        self._raw_bytes = self._encoded_bytes = 0
        self._lock = threading.RLock()
        self._closed = False

    def protect(self, value):
        if not isinstance(value, str) or not value: return
        with self._lock:
            if self._closed: raise ConnectorError('CANCELLED')
            if value in self._values: return
            raw = value.encode('utf-8')
            if len(value)>65536 or len(self._values)>=6000 or self._raw_bytes+len(raw)>4*1024*1024:
                raise ConnectorError('LIMIT')
            # Short preferences/flags must not reject every amount containing a
            # digit. Exact reflected scalars still fail; opaque tokens also fail
            # when embedded, URL/JSON escaped, or base64 encoded.
            if len(value)<8: self._short.add(value)
            else:
                variants={value,quote(value,safe=''),quote_plus(value,safe=''),
                    json.dumps(value,ensure_ascii=True)[1:-1],base64.b64encode(raw).decode(),
                    base64.urlsafe_b64encode(raw).decode().rstrip('=')}
                additional=variants-self._long
                size=sum(len(v.encode('utf-8')) for v in additional)
                if self._encoded_bytes+size>16*1024*1024: raise ConnectorError('LIMIT')
                self._long.update(additional); self._encoded_bytes+=size
            self._values.add(value); self._raw_bytes+=len(raw)

    def _json_credentials(self, value, depth=0, private=False):
        if depth>24: raise ConnectorError('LIMIT')
        if isinstance(value,str):
            if private:self.protect(value)
        elif isinstance(value,dict):
            for name, child in value.items():
                label=''.join(c.lower() for c in name if c.isascii() and c.isalpha())
                sensitive=private or label in ('auth','authorization','session','csrf') or label.endswith(('token','secret','password','sessionid'))
                self._json_credentials(child,depth+1,sensitive)
        elif isinstance(value,list):
            for child in value:self._json_credentials(child,depth+1,private)

    def storage(self, state):
        try:
            if (not isinstance(state,dict) or set(state)!={'cookies','origins'}
                    or len(state['cookies'])>1000 or len(state['origins'])>30
                    or len(json.dumps(state,ensure_ascii=False,allow_nan=False).encode())>2*1024*1024):
                raise ConnectorError('LIMIT')
            for cookie in state['cookies']:self.protect(cookie['value'])
            for origin in state['origins']:
                entries=origin['localStorage']
                if len(entries)>2000:raise ConnectorError('LIMIT')
                for entry in entries:
                    value=entry['value'];self.protect(value)
                    try:decoded=json.loads(value)
                    except (ValueError,TypeError):continue
                    self._json_credentials(decoded,private=isinstance(decoded,str))
        except ConnectorError:raise
        except Exception:raise ConnectorError('SOURCE_CHANGED') from None

    def headers(self, headers, *, response=False, credential_headers=()):
        try:
            selected={'authorization',*[name.lower() for name in credential_headers]}
            for name,value in headers:
                name=name.lower()
                if name=='set-cookie' and response:
                    cookie=SimpleCookie();cookie.load(value)
                    # Fail closed on a nonempty malformed cookie header; native
                    # cookie parsing must not silently bypass export protection.
                    if not cookie and value.strip():raise ConnectorError('SOURCE_CHANGED')
                    for morsel in cookie.values():self.protect(morsel.value)
                elif name=='cookie' and not response:
                    for part in value.split(';'):
                        if '=' in part:self.protect(part.split('=',1)[1].strip().strip('"'))
                elif name in selected and not response:
                    self.protect(value)
                    if name=='authorization' and ' ' in value:self.protect(value.split(' ',1)[1])
        except ConnectorError:raise
        except Exception:raise ConnectorError('SOURCE_CHANGED') from None

    def check(self, data):
        strings=[]
        def visit(value):
            if isinstance(value,str):strings.append(value)
            elif isinstance(value,dict):
                for item in value.values():visit(item)
            elif isinstance(value,list):
                for item in value:visit(item)
        visit(data)
        normalized=[]
        for value in strings:
            try:normalized.extend((unquote(value,errors='strict'),unquote_plus(value,errors='strict'),html.unescape(value)))
            except (ValueError,UnicodeError):pass
        with self._lock:
            if self._closed:raise ConnectorError('CANCELLED')
            if any(value in self._short for value in [*strings,*normalized]):raise ConnectorError('SOURCE_CHANGED')
            # Also detect a token split over adjacent exported scalar values.
            separated='\x00'.join([*strings,*normalized]); joined=''.join(strings)
            if any(value in separated or value in joined for value in self._long):
                raise ConnectorError('SOURCE_CHANGED')
        return data

    def close(self):
        with self._lock:
            self._closed=True
            self._values.clear();self._long.clear();self._short.clear()
            self._raw_bytes=self._encoded_bytes=0
