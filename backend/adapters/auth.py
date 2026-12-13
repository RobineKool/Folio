"""Host-owned fixed authentication algorithms; packages cannot supply signing code."""
import hashlib
import hmac
from urllib.parse import urlencode
from .package import canonical, AdapterError

CAPABILITIES = ('none','header','bearer','bybit_v5_hmac','binance_hmac')


def signed_request(auth, secret, parameters, encoding, timestamp):
    query=urlencode(sorted(parameters.items())) if encoding=='query' else ''
    content=canonical(parameters) if encoding=='json' else None
    headers={}
    if content is not None:headers['Content-Type']='application/json'
    kind=auth.kind
    if kind=='none':return query,content,headers
    key=secret.get('api_key','')
    if not key or any(ord(c)<32 or ord(c)>126 for c in key):
        raise AdapterError('API_CREDENTIALS：请保存有效的 API 凭证。')
    if kind=='header':headers[auth.header]=key
    elif kind=='bearer':headers['Authorization']='Bearer '+key
    else:
        private=secret.get('api_secret','')
        if not private:raise AdapterError('API_CREDENTIALS：此认证需要 API Secret。')
        if kind=='bybit_v5_hmac':
            stamp,window=str(timestamp),str(auth.recv_window)
            payload=(stamp+key+window).encode()+(query.encode() if content is None else content)
            headers.update({'X-BAPI-API-KEY':key,'X-BAPI-TIMESTAMP':stamp,'X-BAPI-RECV-WINDOW':window,
                'X-BAPI-SIGN':hmac.new(private.encode(),payload,hashlib.sha256).hexdigest()})
        elif kind=='binance_hmac':
            if encoding!='query' or {'timestamp','recvWindow','signature'}&set(parameters):
                raise AdapterError('API_AUTH_PARAMETERS：签名参数不能由策略覆盖。')
            query=urlencode(sorted({**parameters,'timestamp':timestamp,'recvWindow':auth.recv_window}.items()))
            query+='&signature='+hmac.new(private.encode(),query.encode(),hashlib.sha256).hexdigest()
            headers['X-MBX-APIKEY']=key
        else:raise AdapterError('API_AUTH：认证能力不受支持。')
    return query,content,headers
