"""Read-only validation, catalog and export of retained signed policies."""
import base64
import re
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from .package import AdapterError,canonical,digest,read_json
from urllib.parse import urlsplit
from .schema import version

MAX_POLICY=256*1024

def validate_policy(policy):
    if policy.get('format_version') == 2:
        from .policy_schema import validate
        validate(policy)
        return
    import re
    origin = urlsplit(policy['origin'])
    if origin.scheme != 'https' or not origin.hostname or origin.username or origin.password or origin.path not in ('', '/') or origin.query or origin.fragment or origin.port not in (None, 443):
        raise AdapterError('核验接口策略的服务地址无效。')
    if not policy.get('read_only_basis'):
        raise AdapterError('接口策略缺少只读依据。')
    auth = policy['auth']
    if auth['kind'] not in ('none', 'bearer', 'header', 'binance_hmac'):
        raise AdapterError('当前核心尚不支持此认证方式。')
    if auth['kind'] == 'header' and (not re.fullmatch('[A-Za-z][A-Za-z0-9-]{0,60}', auth['header']) or auth['header'].lower() in ('host', 'connection', 'content-length')):
        raise AdapterError('凭证头字段无效。')
    if auth['kind'] == 'binance_hmac':
        if policy['id'] != 'org.folio.binance.v1' or policy['origin'] != 'https://api.binance.com':
            raise AdapterError('币安认证策略不得变更服务地址。')
        return
    for rule in policy['operations'].values():
        if not re.fullmatch(r'/[A-Za-z0-9_/-]+', rule['path']) or rule['path'].startswith('//') or rule['method'] not in ('GET', 'POST'):
            raise AdapterError('核验接口路径或方法无效。')
        if rule.get('encoding', 'query') not in ('query', 'json'):
            raise AdapterError('接口参数编码无效。')
        pagination = rule.get('pagination')
        if pagination and pagination['kind'] not in ('page', 'cursor'):
            raise AdapterError('分页策略无效。')


def verify(data, publisher):
    try:
        if not 0<len(data)<=MAX_POLICY:raise ValueError()
        doc=read_json(data)
        kind='revocation' if 'revocation' in doc else 'policy'
        if set(doc)!={kind,'public_key','signature'}:raise ValueError()
        public=base64.b64decode(doc['public_key'],validate=True)
        if digest(public)!=publisher:raise ValueError()
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(doc['signature'],validate=True),canonical(doc[kind]))
        value=doc[kind]
        if kind=='policy':validate_policy(value)
        elif (set(value)!={'digests','reason'} or not isinstance(value['reason'],str) or not 1<=len(value['reason'])<=500
            or not isinstance(value['digests'],list) or not 1<=len(value['digests'])<=1000
            or any(not isinstance(d,str) or not re.fullmatch('[a-f0-9]{64}',d) for d in value['digests'])):
            raise ValueError()
        return {'document':doc,'kind':kind,'digest':digest(canonical(value)),'publisher':digest(public)}
    except AdapterError:raise
    except Exception:raise AdapterError('POLICY_SIGNATURE：需要受信任维护者签名的有效策略或撤销公告。') from None


class PolicyArchive:
    def __init__(self,registry):
        self.registry,self.vault=registry,registry.vault

    def _documents(self):
        from .archive_registry import BUNDLED
        docs=[p.read_bytes() for p in (BUNDLED/'policies').glob('*.json')]
        docs += [canonical(row['document']) for row in self.vault.all('api_policy')]
        return docs


    def export(self, expected_digest):
        from .archive_registry import official_key
        for raw in self._documents():
            checked=verify(raw,official_key())
            if checked['kind']=='policy' and checked['digest']==expected_digest:
                return canonical(checked['document'])
        raise AdapterError('历史策略记录不存在。')


    def catalog(self):
        from .archive_registry import official_key
        result={}
        for raw in self._documents():
            checked=verify(raw,official_key())
            if checked['kind']!='policy':continue
            result[checked['digest']]={'policy':checked['document']['policy'],'digest':checked['digest'],
                'publisher':checked['publisher'],'revoked':bool(self.vault.get('policy_revoked',checked['digest']))}
        return list(result.values())


    def get(self,ident,expected_digest=None):
        choices=[p for p in self.catalog() if p['policy']['id']==ident and (not expected_digest or p['digest']==expected_digest)]
        if not choices:raise AdapterError('POLICY_MISSING：请安装此包引用的维护者签名接口策略。')
        # Version choice is for catalog inspection only. Connections always supply a pinned digest.
        item=sorted(choices,key=lambda p:version(p['policy']['version']) if isinstance(p['policy']['version'],str) else (p['policy']['version'],0,0))[-1]
        if item['revoked']:raise AdapterError('POLICY_REVOKED：此策略已被撤销，不能用于同步或回退。')
        return item['policy']
