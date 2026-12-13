"""Build v2 format adapters using only the independent developer projects.

Keep all v1 sources, keys and archives. The frozen host is never imported or
modified; the ordinary SDK CLI compiles, signs, compares and replays each update.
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

from source_server import DEFAULT,web_page

ALIASES={'account':'owner','as_of':'cutoff','complete':'closed','kind':'shape','holdings':'positions','totals':'summaries'}
LABELS={'Assets':'Overview','Available':'Cash ready','Frozen':'Cash reserved','Net assets':'Total net','Positions':'Equities'}


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def sha(data):return hashlib.sha256(data).hexdigest()


def replace_checked(text,old,new):
    if old not in text:raise ValueError('Unexpected base project source')
    return text.replace(old,new)


def manifest_v2(kind,old):
    value=deepcopy(old);value['version']='0.2.0';value['changes']='仅适配本次独立合成来源 v2；宿主能力保持。'
    if kind=='file':
        for op in value['operations'].values():
            if op['capability']=='file.read_text':
                op['spec']['proof'].update(identity='owner',as_of='cutoff',shape='shape',holdings='positions',totals='summaries',complete='closed')
    elif kind=='api':
        identity=value['operations']['identity']['spec'];identity['path']='/v2/session'
        identity['fields']={'success':{'path':'ok'},'subject':{'path':'owner'},'read_only':{'path':'readonly'}}
        operation=value['operations']['inventory'];operation['parameters']['page'].update(minimum=0,maximum=3)
        operation['purpose']='按从 0 开始、每页一项的 v2 合成来源读取完整账户资产。'
        spec=operation['spec'];spec.update(path='/v2/inventory',constants={'batch':1},parameters={'index':'page'})
        spec['fields']={'success':{'path':'ok'},'subject':{'path':'owner'},'page':{'path':'index'},'total':{'path':'count'}}
        spec['rows']={'items':{'path':'positions','max_rows':1,'fields':{'symbol':{'path':'code'},'quantity':{'path':'units'}}}}
        value['methods']['api']['proof']['operations']['inventory']['numbered_pages'].update(first=0,size_parameter='batch')
    elif kind=='web':
        views=value['methods']['web']['browser']['views']
        views['identity']['root']='#holder';views['identity']['fields']['subject']['selector']='.holder-id'
        views['summary']['root']='#totals';views['summary']['fields']['total']['selector']='.nav-total';views['summary']['fields']['count']['selector']='.row-count'
        views['inventory'].update(root='#positions',rows='.asset')
        for field,selector in [('symbol','.code'),('name','.label'),('value','.amount')]:views['inventory']['fields'][field]['selector']=selector
    elif kind=='desktop':
        proof=value['methods']['desktop']['proof'];proof['start']['name']='Overview';proof['headers'][0]='Overview'
        proof['fields']={key:LABELS[label] for key,label in proof['fields'].items()}
        def versions(item):
            if isinstance(item,dict):return {k:versions(v) for k,v in item.items()}
            if isinstance(item,list):return [versions(v) for v in item]
            return 'synthetic-v2' if item=='synthetic-v1' else item
        value=versions(value)
    return value


def rust_v2(kind,text):
    if kind=='api':
        for old,new in [
            ('"page":1','"page":0'),('filter(|n| *n <= 8)','filter(|n| *n <= 4)'),
            ('state["page"].as_u64().unwrap_or(0)','state["page"].as_u64().unwrap_or(4)'),
            ('let pages = ((total + 1) / 2).max(1);','let pages = total.max(1);'),
            ('page == 0 || page > pages','page >= pages'),('page == 1 &&','page == 0 &&'),
            ('total.saturating_sub((page - 1) * 2).min(2)','total.saturating_sub(page).min(1)'),
            ('if page < pages','if page + 1 < pages'),('state["page"] = json!(1);','state["page"] = json!(0);')]:
            text=replace_checked(text,old,new)
    elif kind=='desktop':
        for old,new in LABELS.items():text=replace_checked(text,'"'+old+'"','"'+new+'"')
    return text


def operation_name(manifest,step):
    request=step['request']
    matches=[key for key,op in manifest['operations'].items() if op['capability']==request['capability']
        and op['spec']==request['spec'] and set(op.get('parameters',{}))==set(request['arguments'])]
    if len(matches)!=1:raise ValueError('Ambiguous fixture operation')
    return matches[0]


def fixture_v2(kind,original,old,new):
    result=deepcopy(original);transcript=[];receipts={}
    for index,step in enumerate(original['transcript'],1):
        name=operation_name(old,step);fragments=[deepcopy(step)]
        data=step['response'].get('data',{})
        if kind=='api' and name=='inventory':
            payload=data['response'];old_page=step['request']['arguments']['page'];base=(old_page-1)*2
            invalid_page=payload['page']!=old_page
            expected=min(2,max(0,payload['total']-base))
            rows=payload['items']
            groups=[rows[:1]] if invalid_page else [rows[i:i+1] for i in range(len(rows))] if len(rows)==expected and rows else [[]]
            fragments=[]
            for offset,group in enumerate(groups):
                fragment=deepcopy(step);fragment['request']['arguments']['page']=base+offset
                response=fragment['response']['data']['response'];response['page']=(payload['page']-1)*2+offset;response['items']=group
                fragments.append(fragment)
        mapped=[]
        for fragment in fragments:
            fragment['request']['spec']=deepcopy(new['operations'][name]['spec'])
            response=fragment['response'].get('data',{})
            if kind=='file' and 'text' in response:
                try:source=json.loads(response['text'])
                except (ValueError,TypeError):source=None
                if isinstance(source,dict):
                    response['text']=json.dumps({ALIASES.get(k,k):v for k,v in source.items()},ensure_ascii=False,separators=(',',':'))
                    if 'source_hash' in response:response['source_hash']=sha(response['text'].encode())
            if kind=='desktop':
                for node in response.get('nodes',[]):node['name']=LABELS.get(node.get('name'),node.get('name'))
            if kind=='api' and 'response' in response:
                response['response_hash']=sha(json.dumps(response['response'],sort_keys=True,separators=(',',':')).encode())
            transcript.append(fragment);mapped.append('r'+str(len(transcript)))
        receipts['r'+str(index)]=mapped
    result['transcript']=transcript
    def rebase(value):
        if isinstance(value,dict):return {k:rebase(v) for k,v in value.items()}
        if isinstance(value,list):
            out=[]
            for item in value:
                if isinstance(item,str) and item in receipts:out.extend(receipts[item])
                else:out.append(rebase(item))
            return out
        if isinstance(value,str) and value in receipts:
            if len(receipts[value])!=1:raise ValueError('Ambiguous scalar receipt')
            return receipts[value][0]
        return value
    if 'expected' in result:result['expected']=rebase(result['expected'])
    return result


def prepare(repo,work,*,base_index='PACKAGES.json',version='0.2.0',output_index='UPDATES.json',network_only=False):
    repo=repo.resolve(strict=True);work=work.resolve(strict=True);sys.path.insert(0,str(repo))
    base=read(work/base_index);registered=read(work/'PACKAGES.json')
    assert read(work/'OWNER.json')==dict(kind='connector-stage7-projects',origin=registered['origin'])
    updates=work/'updates';updates.mkdir(exist_ok=True)
    env={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','CARGO_HOME':str(repo/'tmp/connector-toolchain/cargo'),
        'RUSTUP_HOME':str(repo/'tmp/connector-toolchain/rustup'),'RUSTUP_TOOLCHAIN':'1.85.0-x86_64-pc-windows-msvc'}
    cargo=repo/'tmp/connector-toolchain/cargo/bin/cargo.exe';artifacts=[]
    def command(args,log):
        with log.open('ab') as out:subprocess.run([str(a) for a in args],cwd=repo,env=env,stdout=out,stderr=subprocess.STDOUT,check=True)
    def cli(*args,log):command([sys.executable,'-m','backend.connector_v3.cli',*args],log)
    from backend.connector_v3.package import inspect_package,permission_digest
    for item in base['artifacts']:
        if network_only and item['kind'] not in ('api','web'):
            prior=next(v for v in read(work/'UPDATES.json')['artifacts'] if v['kind']==item['kind'])
            assert prior['previous_digest']==item['digest'];artifacts.append(prior);continue
        kind=item['kind'];original=Path(item['project']);project=updates/(kind+'-v2' if version=='0.2.0' else kind+'-'+version);archive=work/'archives'/(kind+'-'+version+'.folio-adapter')
        log=work/'logs'/(kind+'-v2.log' if version=='0.2.0' else kind+'-'+version+'.log');identity=dict(kind='stage7-format-update',base_digest=item['digest'],id=item['id'],version=version)
        if project.exists():
            if not (project/'UPDATE_OWNER.json').is_file() or read(project/'UPDATE_OWNER.json')!=identity:raise ValueError('Unmarked update directory; preserve and use a new owned work profile')
        else:
            shutil.copytree(original,project,ignore=shutil.ignore_patterns('target','__pycache__','.git'));save(project/'UPDATE_OWNER.json',identity)
        if not archive.exists():
            old=read(original/'manifest.json');new=manifest_v2(kind,old);new['version']=version
            assert old['id']==item['id'] and old['version']==item['version']
            save(project/'manifest.json',new)
            (project/'connector.rs').write_text(rust_v2(kind,(original/'connector.rs').read_text(encoding='utf-8')),encoding='utf-8')
            if kind=='file':
                library=(original/'.folio-sdk/lib.rs').read_text(encoding='utf-8')
                for before,after in ALIASES.items():library=replace_checked(library,'statement["'+before+'"]','statement["'+after+'"]')
                (project/'.folio-sdk/lib.rs').write_text(library,encoding='utf-8')
            if kind=='web':(project/'source.html').write_bytes(web_page({**DEFAULT,'web':'v2'}))
            for name in old['tests']:save(project/name,fixture_v2(kind,read(original/name),old,new))
            command([cargo,'build','--manifest-path',project/'Cargo.toml','--offline','--locked','--target','wasm32-unknown-unknown','--release'],log)
            shutil.copyfile(project/'target/wasm32-unknown-unknown/release/folio_connector_example.wasm',project/'connector.wasm')
            cli('pack',project,'--key',work/'keys'/(kind+'.key'),'--output',archive,log=log)
            cli('validate',archive,log=log);cli('test',archive,log=log);cli('diff',item['archive'],archive,log=log)
        package=inspect_package(archive.read_bytes());manifest,_=package.contents()
        assert manifest.id==item['id'] and manifest.version==version and package.publisher==item['publisher'] and package.digest!=item['digest']
        artifacts.append(dict(kind=kind,id=manifest.id,version=manifest.version,publisher=package.publisher,digest=package.digest,
            permissions=permission_digest(manifest),previous_digest=item['digest'],archive=str(archive),project=str(project),log=str(log),
            wasm_changed=sha((project/'connector.wasm').read_bytes())!=sha((original/'connector.wasm').read_bytes())))
        print(kind+' v2 independent update ready',flush=True)
    save(work/output_index,dict(origin=base['origin'],artifacts=artifacts))
    return dict(artifacts=len(artifacts),host_changed=False,official_keys_used=False)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',required=True,type=Path);parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--base-index',choices=['PACKAGES.json','PACKAGES-REBASE.json'],default='PACKAGES.json')
    parser.add_argument('--version',choices=['0.2.0','0.2.1'],default='0.2.0');parser.add_argument('--output-index',choices=['UPDATES.json','UPDATES-REBASE.json'],default='UPDATES.json')
    parser.add_argument('--network-only',action='store_true')
    args=parser.parse_args();print(json.dumps(prepare(args.repo,args.work,base_index=args.base_index,version=args.version,output_index=args.output_index,network_only=args.network_only)))


if __name__=='__main__':main()
