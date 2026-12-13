"""Independently distributed, immutable maintainer-signed policy documents."""
import base64
import re
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from .package import AdapterError, canonical, digest, read_json
from .policy_archive import validate_policy
from .schema import version

MAX_POLICY = 256*1024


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


class PolicyStore:
    def __init__(self, registry):self.registry=registry;self.vault=registry.vault

    def checked(self,data):
        from .registry import official_key
        result=verify(data,official_key())
        if result['kind']=='policy':
            policy=result['document']['policy']
            if self.vault.get('policy_revoked',result['digest']):raise AdapterError('POLICY_REVOKED：此策略已被维护者撤销。')
            for old in self.catalog():
                if old['policy']['id']==policy['id'] and old['policy']['version']==policy['version'] and old['digest']!=result['digest']:
                    raise AdapterError('POLICY_IMMUTABLE：同一策略版本的内容不可替换。')
        return result

    def _documents(self):
        from .registry import BUNDLED
        docs=[p.read_bytes() for p in (BUNDLED/'policies').glob('*.json')]
        docs += [canonical(row['document']) for row in self.vault.all('api_policy')]
        return docs

    def export(self, expected_digest):
        from .registry import official_key
        for raw in self._documents():
            checked=verify(raw,official_key())
            if checked['kind']=='policy' and checked['digest']==expected_digest:
                return canonical(checked['document'])
        raise AdapterError('历史策略记录不存在。')

    def catalog(self):
        from .registry import official_key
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

    def inspect(self,data):
        result=self.checked(data)
        old=[p for p in self.catalog() if result['kind']=='policy' and p['policy']['id']==result['document']['policy']['id']]
        return self.registry.preview('policy',data,{**result,'previous':old})

    def save(self,data):
        # Called again inside the installation transaction, closing preview/confirm races.
        result=self.checked(data)
        if result['kind']=='policy':
            self.vault.put('api_policy',result['digest'],result)
        else:
            for revoked in result['document']['revocation']['digests']:
                self.vault.put('policy_revoked',revoked,{'document':result['document']})
            for connection in self.vault.all('adapter_connection'):
                adapter=self.vault.get('adapter',connection['adapter_id'],{})
                if adapter.get('manifest',{}).get('api_policy_hash') in result['document']['revocation']['digests']:
                    import secrets
                    connection['schedule']['mode']='off';connection['verified']=False;connection['revision']=secrets.token_hex(16)
                    self.vault.put('adapter_connection',connection['id'],connection)
        return result

    def install(self,token,accepted_digest):
        data=self.registry.take(token,'policy')
        with self.vault.transaction():
            checked=self.checked(data)
            if checked['digest']!=accepted_digest:raise AdapterError('请确认本次策略摘要。')
            self.save(data)
        self.registry.previews.pop(token,None)
        return {'ok':True}
