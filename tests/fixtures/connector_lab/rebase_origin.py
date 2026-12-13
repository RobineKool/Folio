"""Issue new network package versions when a temporary synthetic URL expires."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

from prepare_updates import operation_name,read,save


def prepare(repo,work,origin):
    repo=repo.resolve(strict=True);work=work.resolve(strict=True);sys.path.insert(0,str(repo))
    parsed=urlsplit(origin)
    assert parsed.scheme=='https' and parsed.hostname and not any((parsed.path,parsed.query,parsed.fragment,parsed.username,parsed.port))
    baseline=read(work/'PACKAGES.json');assert read(work/'OWNER.json')==dict(kind='connector-stage7-projects',origin=baseline['origin'])
    result=deepcopy(baseline);result['origin']=origin
    from backend.connector_v3.package import inspect_package,permission_digest
    for index,item in enumerate(baseline['artifacts']):
        kind=item['kind']
        if kind not in ('api','web'):continue
        original=Path(item['project']);project=work/'updates'/(kind+'-origin-0.1.1');archive=work/'archives'/(kind+'-0.1.1.folio-adapter')
        identity=dict(kind='stage7-origin-rebase',base_digest=item['digest'],origin=origin,version='0.1.1')
        if project.exists():assert (project/'UPDATE_OWNER.json').is_file() and read(project/'UPDATE_OWNER.json')==identity
        else:
            shutil.copytree(original,project,ignore=shutil.ignore_patterns('target','__pycache__','.git'));save(project/'UPDATE_OWNER.json',identity)
        log=work/'logs'/(kind+'-origin-0.1.1.log')
        def cli(*args):
            with log.open('ab') as out:subprocess.run([sys.executable,'-m','backend.connector_v3.cli',*[str(a) for a in args]],cwd=repo,
                env={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'},stdout=out,stderr=subprocess.STDOUT,check=True)
        if not archive.exists():
            old=read(original/'manifest.json');new=deepcopy(old);new['version']='0.1.1';new['changes']='仅更换已失效的开发合成 HTTPS 来源地址；来源结构仍为 v1。'
            if kind=='api':
                for op in new['operations'].values():op['spec']['origin']=origin
            else:new['methods']['web']['browser']['network']['rules']['page']['origin']=origin
            save(project/'manifest.json',new)
            for name in old['tests']:
                fixture=read(original/name)
                for step in fixture['transcript']:step['request']['spec']=deepcopy(new['operations'][operation_name(old,step)]['spec'])
                save(project/name,fixture)
            cli('pack',project,'--key',work/'keys'/(kind+'.key'),'--output',archive)
            cli('validate',archive);cli('test',archive);cli('diff',item['archive'],archive)
        package=inspect_package(archive.read_bytes());manifest,_=package.contents()
        assert manifest.id==item['id'] and manifest.version=='0.1.1' and package.publisher==item['publisher']
        result['artifacts'][index]={**item,'version':manifest.version,'digest':package.digest,'permissions':permission_digest(manifest),
            'archive':str(archive),'project':str(project),'log':str(log),'previous_digest':item['digest']}
        print(kind+' synthetic origin rebase ready',flush=True)
    save(work/'PACKAGES-REBASE.json',result)
    return dict(rebased_network_packages=2,source_format='v1',host_changed=False)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',required=True,type=Path);parser.add_argument('--work',required=True,type=Path);parser.add_argument('--origin',required=True)
    args=parser.parse_args();print(json.dumps(prepare(args.repo,args.work,args.origin)))


if __name__=='__main__':main()
