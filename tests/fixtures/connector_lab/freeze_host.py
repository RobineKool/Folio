"""Freeze a development host's actual source/resources and external runtime files.

This is acceptance tooling, not an adapter capability. It never opens a Vault.
The copy excludes personal data and test sources. External dependency files stay
in place and are hashed before/after experiments, not replaced or monkeypatched.
"""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

MANIFEST='FROZEN_HOST.json'
ROOT_FILES={'run.py','requirements.txt','requirements.lock.txt','LICENSE','THIRD_PARTY_NOTICES.md'}


def sha(path):
    value=hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):value.update(chunk)
    return value.hexdigest()


def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def regular(root,*,skip_site=False):
    result=[]
    if not root.is_dir():return result
    for folder,dirs,files in os.walk(root):
        dirs[:]=sorted(name for name in dirs if name!='__pycache__' and not (skip_site and name=='site-packages'))
        for name in dirs:
            path=Path(folder)/name
            if path.is_symlink() or (hasattr(path,'is_junction') and path.is_junction()):raise ValueError('Unexpected linked runtime directory')
        for name in sorted(files):
            path=Path(folder)/name
            if path.suffix=='.pyc':continue
            if path.is_symlink():raise ValueError('Unexpected linked runtime file')
            if path.is_file():result.append(path)
    return sorted(result)


def runtime_roots():
    roots={'site':Path(sysconfig.get_paths()['purelib']),'stdlib':Path(sys.base_prefix)/'Lib','dlls':Path(sys.base_prefix)/'DLLs'}
    return roots


def runtime_inventory(roots):
    files={}
    for label,root in roots.items():
        for path in regular(root,skip_site=label=='stdlib'):
            files[label+'/'+path.relative_to(root).as_posix()]=sha(path)
    return files


def create(repo,output):
    repo=repo.resolve(strict=True);output=output.absolute()
    if output.exists() or output.is_symlink():raise ValueError('New frozen host directory required')
    names=subprocess.check_output(['git','-C',str(repo),'ls-files','-z']).decode().split('\0')
    selected=[name for name in names if name and (name.startswith('backend/') or name.startswith('frontend/') and not name.startswith('frontend/tests/') or name in ROOT_FILES)]
    dirty=subprocess.check_output(['git','-C',str(repo),'diff','--name-only','HEAD','--',*selected]).decode().strip()
    if dirty:raise ValueError('Commit host source changes before freezing')
    if not (repo/'frontend/dist/index.html').is_file():raise ValueError('Built frontend required')
    for path in regular(repo/'frontend/dist'):
        name=path.relative_to(repo).as_posix()
        if name not in selected:selected.append(name)
    output.mkdir(parents=False)
    files={}
    for name in sorted(selected):
        path=repo/name
        if path.is_symlink() or not path.is_file():raise ValueError('Unexpected host input')
        target=output/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(path.read_bytes())
        files[name]=sha(target)
    os.environ['PYTHONDONTWRITEBYTECODE']='1';sys.dont_write_bytecode=True
    sys.path.insert(0,str(output))
    from backend.connector_v3.host import HostBroker
    from backend import __file__ as backend_file
    if not Path(backend_file).resolve().is_relative_to(output):raise ValueError('Host imported from wrong checkout')
    roots=runtime_roots();runtime=runtime_inventory(roots)
    binaries={str(path):sha(path) for path in [Path(sys.executable),*(Path(sys.base_prefix).glob('*.dll')),*(Path(sys.base_prefix).glob('python*.exe'))] if path.is_file()}
    edge=Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')
    if edge.is_file():
        binaries[str(edge)]=sha(edge)
        for path in sorted(edge.parent.glob('*/msedge.dll')):binaries[str(path)]=sha(path)
    runner=Path(__file__).with_name('run_host.py').resolve()
    manifest=dict(schema=1,kind='source-development-build',git_commit=subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD']).decode().strip(),
        host_files=files,host_digest=digest(files),capabilities=sorted({'workflow.v1',*HostBroker.capabilities}),
        python_version=sys.version,python_executable=str(Path(sys.executable).resolve()),
        runtime_roots={name:str(path.resolve()) for name,path in roots.items()},runtime_files=runtime,runtime_digest=digest(runtime),
        binaries=binaries,runner=str(runner),runner_sha256=sha(runner),verifier_sha256=sha(Path(__file__).resolve()),
        distributions=sorted((d.metadata['Name'],d.version) for d in metadata.distributions() if d.metadata['Name']),
        constraints=dict(personal_data_copied=False,network_guard_changed=False,bytecode_writes=False,release=False))
    (output/MANIFEST).write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    return {**summary(manifest),'manifest_sha256':sha(output/MANIFEST)}


def summary(value):
    return dict(kind=value['kind'],git_commit=value['git_commit'],host_files=len(value['host_files']),host_digest=value['host_digest'],
        runtime_files=len(value['runtime_files']),runtime_digest=value['runtime_digest'],capabilities=len(value['capabilities']),release=False)


def verify(root,*,expected_manifest=None,external=True):
    root=root.resolve(strict=True)
    if expected_manifest is not None and sha(root/MANIFEST)!=expected_manifest:raise ValueError('Frozen manifest changed')
    value=json.loads((root/MANIFEST).read_text(encoding='utf-8'))
    current={p.relative_to(root).as_posix():sha(p) for p in regular(root) if p.relative_to(root).as_posix()!=MANIFEST}
    problems=[]
    if current!=value['host_files']:problems.append('host_files')
    if digest(value['host_files'])!=value['host_digest']:problems.append('host_manifest')
    if external:
        runtime=runtime_inventory({name:Path(path) for name,path in value['runtime_roots'].items()})
        if runtime!=value['runtime_files'] or digest(runtime)!=value['runtime_digest']:problems.append('runtime_files')
        if any(not Path(path).is_file() or sha(Path(path))!=expected for path,expected in value['binaries'].items()):problems.append('runtime_binaries')
        if sha(Path(value['runner']))!=value['runner_sha256']:problems.append('runner')
        if sha(Path(__file__).resolve())!=value.get('verifier_sha256'):problems.append('verifier')
    if problems:raise ValueError('Frozen host changed: '+','.join(problems))
    return {**summary(value),'manifest_sha256':sha(root/MANIFEST),'verified':True}


def main():
    parser=argparse.ArgumentParser();commands=parser.add_subparsers(dest='action',required=True)
    create_parser=commands.add_parser('create');create_parser.add_argument('--repo',required=True,type=Path);create_parser.add_argument('--output',required=True,type=Path)
    check=commands.add_parser('verify');check.add_argument('root',type=Path);check.add_argument('--manifest-sha256',required=True)
    args=parser.parse_args()
    print(json.dumps(create(args.repo,args.output) if args.action=='create' else verify(args.root,expected_manifest=args.manifest_sha256),ensure_ascii=False))


if __name__=='__main__':main()
