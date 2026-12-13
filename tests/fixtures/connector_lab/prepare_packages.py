"""Independent SDK client: produce four new IDs/publishers outside the host.

Only template assets, project files and synthetic fixture declarations change.
No installed state, host source, native policy or official key is touched.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

TEMPLATES={'file':'statement','api':'api','web':'browser','desktop':'desktop'}


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def prepare(repo,work,origin):
    repo=repo.resolve(strict=True);work=work.absolute();identity=dict(kind='connector-stage7-projects',origin=origin)
    sys.path.insert(0,str(repo))
    if work.exists():
        if not (work/'OWNER.json').is_file() or read(work/'OWNER.json')!=identity:raise ValueError('Use a new owned project directory')
    else:work.mkdir();save(work/'OWNER.json',identity)
    for folder in ('projects','keys','archives','logs'):(work/folder).mkdir(exist_ok=True)
    env={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1',
        'CARGO_HOME':str(repo/'tmp/connector-toolchain/cargo'),'RUSTUP_HOME':str(repo/'tmp/connector-toolchain/rustup'),
        'RUSTUP_TOOLCHAIN':'1.85.0-x86_64-pc-windows-msvc'}
    cargo=repo/'tmp/connector-toolchain/cargo/bin/cargo.exe'
    def command(args,log):
        with log.open('ab') as out:subprocess.run([str(a) for a in args],cwd=repo,env=env,stdout=out,stderr=subprocess.STDOUT,check=True)
    def cli(*args,log):command([sys.executable,'-m','backend.connector_v3.cli',*args],log)
    result=[]
    for kind,template in TEMPLATES.items():
        ident='dev.independent.stage7.'+kind;project=work/'projects'/kind;log=work/'logs'/(kind+'-v1.log')
        archive=work/'archives'/(kind+'-0.1.0.folio-adapter');key=work/'keys'/(kind+'.key')
        if archive.exists():
            from backend.connector_v3.package import inspect_package,permission_digest
            package=inspect_package(archive.read_bytes());manifest,_=package.contents()
            if manifest.id!=ident or manifest.version!='0.1.0':raise ValueError('Unexpected existing artifact')
        else:
            if not project.exists():cli('init',project,'--template',template,'--id',ident,'--name','独立合成 · '+kind,'--author','Independent Acceptance Publisher',log=log)
            manifest_path=project/'manifest.json';old=read(manifest_path)
            if old['id']!=ident:raise ValueError('Unexpected project identity')
            updated=deepcopy(old)
            if kind=='api':
                for op in updated['operations'].values():op['spec']['origin']=origin
            if kind=='web':updated['methods']['web']['browser']['network']['rules']['page']['origin']=origin
            for name in old['tests']:
                fixture=read(project/name)
                for step in fixture['transcript']:
                    request=step['request'];matches=[n for n,op in old['operations'].items() if op['capability']==request['capability']
                        and op['spec']==request['spec'] and set(op.get('parameters',{}))==set(request['arguments'])]
                    if len(matches)!=1:raise ValueError('Ambiguous synthetic fixture operation')
                    request['spec']=deepcopy(updated['operations'][matches[0]]['spec'])
                save(project/name,fixture)
            save(manifest_path,updated)
            command([cargo,'build','--manifest-path',project/'Cargo.toml','--offline','--locked','--target','wasm32-unknown-unknown','--release'],log)
            shutil.copyfile(project/'target/wasm32-unknown-unknown/release/folio_connector_example.wasm',project/'connector.wasm')
            if not key.exists():cli('keygen',key,log=log)
            cli('pack',project,'--key',key,'--output',archive,log=log)
            cli('validate',archive,log=log);cli('test',archive,log=log)
            from backend.connector_v3.package import inspect_package,permission_digest
            package=inspect_package(archive.read_bytes());manifest,_=package.contents()
        from backend.adapters.registry import official_key
        if package.publisher==official_key():raise ValueError('Independent publisher required')
        result.append(dict(kind=kind,id=manifest.id,version=manifest.version,publisher=package.publisher,digest=package.digest,
            permissions=permission_digest(manifest),archive=str(archive),project=str(project),log=str(log)))
        print(kind+' independent package ready',flush=True)
    save(work/'PACKAGES.json',dict(origin=origin,artifacts=result))
    return dict(artifacts=len(result),official_keys_used=False,host_changed=False)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',required=True,type=Path);parser.add_argument('--work',required=True,type=Path);parser.add_argument('--origin',required=True)
    args=parser.parse_args()
    from urllib.parse import urlsplit
    parsed=urlsplit(args.origin)
    if parsed.scheme!='https' or parsed.path or parsed.query or parsed.fragment or parsed.username:raise ValueError('Exact public HTTPS origin required')
    print(json.dumps(prepare(args.repo,args.work,args.origin)))


if __name__=='__main__':main()
