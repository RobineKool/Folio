"""Developer replay runs against a disposable vault; never opens a user's database."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit
from .package import AdapterError,canonical,digest,read_json
from .schema import Manifest,ConnectionBody
from .gateway import acquire
from .runtime import run_parser
from .imports_v2 import bind,preview
from .service import AdapterService
from ..vault import Vault


def simulate(files, fixtures):
    manifest=Manifest.model_validate(read_json(files['manifest.json'])).model_dump()
    if manifest['protocol_version']!=2:raise AdapterError('SIM_PROTOCOL：离线 API 模拟需要协议 2。')
    raw=read_json(files[manifest['policy_file']])['policy'] if manifest.get('policy_file') else read_json(files['policy-request.json'])
    if digest(canonical(raw))!=manifest['api_policy_hash']:raise AdapterError('SIM_POLICY：清单与策略摘要不一致。')
    remaining=list(fixtures['requests'])
    if not 1<=len(remaining)<=100:raise AdapterError('SIM_FIXTURE：响应样本数量无效。')
    def replay(url,**kwargs):
        if not remaining:raise AdapterError('SIM_FIXTURE：模拟响应不足。')
        item=remaining.pop(0)
        target=urlsplit(url)
        if target.path!=item['path'] or kwargs['method']!=item.get('method','GET') or target.query!=item.get('query',''):
            raise AdapterError('SIM_REQUEST：实际操作或编码参数与模拟样本不匹配。')
        return canonical(item['response'])
    with patch('backend.adapters.network.fetch',replay):
        acquired=acquire(raw,manifest,{'api_key':'synthetic-only','api_secret':'synthetic-only'},fixtures.get('parameters',{}),scopes=fixtures.get('scopes'))
    if remaining:raise AdapterError('SIM_FIXTURE：存在未执行的必需模拟响应。')
    package={'manifest':manifest,'files':files,'digest':digest(canonical({k:digest(v) for k,v in files.items()}))}
    result=run_parser(package,acquired.payload())
    with TemporaryDirectory(prefix='folio-synthetic-') as directory:
        vault=Vault(Path(directory),test_key=b'S'*32)
        try:
            service=AdapterService(vault)
            service.registry.load=lambda *a,**kw:package
            vault.put('platform',manifest['id'],{'id':manifest['id'],'name':manifest['name']})
            account=service.create_account(manifest['id'],'合成测试账户')['id']
            row=vault.get('account',account);row['partitions']=['holdings',*manifest['scopes']];vault.put('account',account,row)
            conn=service.configure(ConnectionBody(adapter_id=manifest['id'],account_id=account,kind='api',partition_map={s:s for s in acquired.scopes}))
            return preview(service,bind(service,conn,package,acquired,result))
        finally:vault.db.close()
