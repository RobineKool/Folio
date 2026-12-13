"""Manual browser QA: python -m tests.preview_adapters (or run with project PYTHONPATH).

Runs an isolated temporary vault on 127.0.0.1:8791. Every adapter request is
replayed locally. Never uses real credentials or the user's database.
"""
import base64
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from backend.adapters.cli import load_files
from backend.adapters.package import build_package,canonical,read_json,AdapterError,digest


def main():
    import uvicorn
    import argparse
    args=argparse.ArgumentParser();args.add_argument("--seed",action="store_true")
    args.add_argument("--fund-error",action="store_true",help="Replay a synthetic Bybit FUND permission error after seeding")
    args.add_argument("--accounts",action="store_true",help="Upgrade to the optional account and Earn package with synthetic responses")
    args.add_argument("--isolated",action="store_true",help="Replay a spot-only UTA 2.0 isolated-margin account (requires --accounts)")
    args=args.parse_args()
    if args.isolated and not args.accounts:raise ValueError('--isolated requires --accounts')
    from backend.app import create_app
    from backend.vault import Vault
    from backend.adapters import network,registry,routes
    source=Path(__file__).resolve().parents[1]/'backend/adapters/examples/bybit'
    files=load_files(source)
    key=Ed25519PrivateKey.generate()
    packages={}
    latest='1.1.1' if args.accounts else '1.1.0'
    for version in ('1.0.0',latest):
        if version==latest and args.accounts:
            files=load_files(source.parent/'bybit-accounts')
        manifest=read_json(files['manifest.json']);manifest['version']=version
        manifest['changes']='合成浏览器验收版本 '+version
        manifest['update_url']='https://synthetic.example/bybit-index.json'
        packages['https://synthetic.example/bybit-'+version+'.folio-adapter']=build_package({**files,'manifest.json':canonical(manifest)},key)
    releases=[{'id':manifest['id'],'version':v,'url':url,'digest':digest(packages[url])}
              for v in ('1.0.0',latest) for url in ['https://synthetic.example/bybit-'+v+'.folio-adapter']]
    packages[manifest['update_url']]=canonical({'releases':releases,
        'public_key':base64.b64encode(key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode(),
        'signature':base64.b64encode(key.sign(canonical(releases))).decode()})
    fixture_name='mock-isolated-responses.json' if args.isolated else 'mock-responses.json'
    fixtures=read_json(((source.parent/'bybit-accounts' if args.accounts else source)/fixture_name).read_bytes())
    fund_error=False
    def fetch(url,**kwargs):
        if url in packages:return packages[url]
        for case in fixtures['requests']:
            target=urlsplit(url)
            if (target.scheme=='https' and target.netloc=='api.bybit.com' and target.path==case['path']
                    and target.query==case.get('query','') and kwargs.get('method','GET')==case.get('method','GET')):
                if fund_error and target.path=='/v5/asset/transfer/query-account-coins-balance':
                    return canonical({'retCode':10005,'retMsg':'PRIVATE_SYNTHETIC_DIAGNOSTIC','result':{}})
                return canonical(copy.deepcopy(case['response']))
        raise AdapterError('QA_NETWORK：合成预览不访问外部网络。')
    network.fetch=registry.fetch=routes.fetch=fetch
    with TemporaryDirectory(prefix='folio-browser-qa-') as directory:
        vault=Vault(Path(directory),test_key=b'Q'*32)
        app=create_app(vault,run_scheduler=False)
        if args.seed:
            from backend.adapters.registry import permission_hash
            from backend.adapters.schema import ConnectionBody
            service=app.state.engine.adapters
            def install(version):
                p=service.registry.inspect(packages['https://synthetic.example/bybit-'+version+'.folio-adapter'])
                service.registry.install(p['preview_id'],p['digest'],permission_hash(p['manifest']))
            install('1.0.0')
            account=service.create_account('dev.example.bybit','合成验收 · Bybit FUND')['id']
            conn=service.configure(ConnectionBody(adapter_id='dev.example.bybit',account_id=account,kind='api',partition_map={'fund':'fund'}))
            vault.put('secret','adapter:'+conn['id'],{'api_key':'synthetic-only','api_secret':'synthetic-only'})
            service.commit(service.preview_api(conn['id'])['preview_id'],True)
            conn=vault.get('adapter_connection',conn['id'])
            service.configure(ConnectionBody(**{k:v for k,v in conn.items() if k in ConnectionBody.model_fields and k!='schedule'},expected_revision=conn['revision'],schedule={'mode':'interval','minutes':60}),conn['id'])
            service.run(conn['id'])
            install(latest)
        fund_error=args.fund_error
        async def isolated(scope,receive,send):
            if scope['type']=='http':
                headers=dict(scope['headers'])
                if headers.get(b'host')!=b'127.0.0.1:8791':
                    from starlette.responses import PlainTextResponse
                    return await PlainTextResponse('QA local only',status_code=403)(scope,receive,send)
                if scope['method'] not in ('GET','HEAD') and not scope['path'].startswith((
                        '/api/adapters/', '/api/accounts', '/api/platforms/',
                        '/api/connections/adapters', '/api/imports/', '/api/assets/')):
                    from starlette.responses import PlainTextResponse
                    return await PlainTextResponse('Synthetic adapter demo only',status_code=403)(scope,receive,send)
                # Test-only reverse proxy preserves the production app's fixed host checks.
                headers[b'host']=b'127.0.0.1:8765'
                if headers.get(b'origin')==b'http://127.0.0.1:8791':headers[b'origin']=b'http://127.0.0.1:8765'
                scope={**scope,'headers':list(headers.items())}
            await app(scope,receive,send)
        print('Synthetic Bybit demo: http://127.0.0.1:8791/', flush=True)
        print('Install URL: https://synthetic.example/bybit-1.0.0.folio-adapter', flush=True)
        print('API Key and API Secret: synthetic-only (no real keys required)', flush=True)
        print('Temporary data only; close with Ctrl+C. Scheduled jobs are disabled; use Sync now.', flush=True)
        try:uvicorn.run(isolated,host='127.0.0.1',port=8791,log_level='warning')
        finally:vault.db.close()


if __name__=='__main__':main()
