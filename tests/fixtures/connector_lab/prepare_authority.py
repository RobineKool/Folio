"""Sign explicit permission-expansion and publisher-change test updates."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from prepare_updates import operation_name,read,save


def prepare(repo,work,index):
    repo=repo.resolve(strict=True);work=work.resolve(strict=True);sys.path.insert(0,str(repo))
    registered=read(work/'PACKAGES.json');assert read(work/'OWNER.json')==dict(kind='connector-stage7-projects',origin=registered['origin'])
    source=next(v for v in read(work/index)['artifacts'] if v['kind']=='api')
    assert source['id']=='dev.independent.stage7.api' and source['version'] in ('0.2.0','0.2.1')
    from backend.connector_v3.package import inspect_package,permission_digest,permission_descriptor
    source_package=inspect_package(Path(source['archive']).read_bytes())
    assert source_package.digest==source['digest'] and source_package.publisher==source['publisher']
    artifacts=[]
    for label,version,key in [('expanded-response-limit','0.3.0',work/'keys/api.key'),('new-publisher','0.4.0',work/'keys/api-other-publisher.key')]:
        original=Path(source['project']);project=work/'updates'/('api-'+version);archive=work/'archives'/('api-'+version+'.folio-adapter')
        identity=dict(kind='stage7-authority-update',case=label,base_digest=source['digest'],version=version)
        if project.exists():assert (project/'UPDATE_OWNER.json').is_file() and read(project/'UPDATE_OWNER.json')==identity
        else:
            shutil.copytree(original,project,ignore=shutil.ignore_patterns('target','__pycache__','.git','UPDATE_OWNER.json'));save(project/'UPDATE_OWNER.json',identity)
        log=work/'logs'/('api-'+version+'.log')
        def cli(*args):
            with log.open('ab') as out:subprocess.run([sys.executable,'-m','backend.connector_v3.cli',*[str(a) for a in args]],cwd=repo,
                env={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'},stdout=out,stderr=subprocess.STDOUT,check=True)
        if not archive.exists():
            old=read(original/'manifest.json');new=deepcopy(old);new['version']=version
            new['changes']='合成授权验收：扩大响应读取上限，或更换开发签名发布者；必须重新确认。'
            for op in new['operations'].values():
                assert op['spec']['max_bytes']==65536;op['spec']['max_bytes']=131072
            if label=='new-publisher':new['author']='Second Independent Acceptance Publisher'
            save(project/'manifest.json',new)
            for name in old['tests']:
                fixture=read(original/name)
                for step in fixture['transcript']:step['request']['spec']=deepcopy(new['operations'][operation_name(old,step)]['spec'])
                save(project/name,fixture)
            if not key.exists():
                assert label=='new-publisher';cli('keygen',key)
            cli('pack',project,'--key',key,'--output',archive);cli('validate',archive);cli('test',archive)
            cli('diff',source['archive'] if not artifacts else artifacts[-1]['archive'],archive)
        package=inspect_package(archive.read_bytes());manifest,_=package.contents()
        assert manifest.id==source['id'] and manifest.version==version
        assert (package.publisher==source['publisher'])==(label=='expanded-response-limit')
        permissions=permission_digest(manifest)
        if artifacts:
            previous,_=inspect_package(Path(artifacts[-1]['archive']).read_bytes()).contents()
            before=permission_descriptor(previous);after=permission_descriptor(manifest)
            assert {k for k in set(before)|set(after) if before.get(k)!=after.get(k)}=={'author'}
            assert previous.operations==manifest.operations and permissions!=artifacts[-1]['permissions']
        else:assert permissions!=source['permissions']
        artifacts.append(dict(case=label,kind='api',id=manifest.id,version=version,digest=package.digest,publisher=package.publisher,
            permissions=permissions,archive=str(archive),project=str(project),log=str(log),previous_digest=source['digest'] if not artifacts else artifacts[-1]['digest']))
        print(label+' package ready',flush=True)
    save(work/'AUTHORITY.json',dict(artifacts=artifacts))
    return dict(artifacts=len(artifacts),official_keys_used=False,host_changed=False)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',required=True,type=Path);parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--index',choices=['UPDATES.json','UPDATES-REBASE.json'],default='UPDATES-REBASE.json')
    args=parser.parse_args();print(json.dumps(prepare(args.repo,args.work,args.index)))


if __name__=='__main__':main()
