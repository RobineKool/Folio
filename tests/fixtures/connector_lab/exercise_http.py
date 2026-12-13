"""Exercise the running synthetic host through its ordinary HTTP endpoints.

No backend imports, monkeypatches, Vault access or private credentials. This is
headless service evidence; it does not stand in for five-step UI acceptance.
"""
import argparse
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import time

import httpx

LABEL='阶段七 · 独立开发验收（全部为合成数据）'
PREFIX='dev.independent.stage7.'


def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def save(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


class Experiment:
    def __init__(self,args):
        self.args=args;self.meta=read(args.work/'PACKAGES.json')
        self.packages={v['kind']:v for v in self.meta['artifacts']}
        assert set(self.packages)=={'file','api','web','desktop'}
        assert all(v['id']==PREFIX+k for k,v in self.packages.items())
        marker=read(args.data/'STAGE7_SYNTHETIC.json')
        assert marker==dict(kind='connector-stage7-synthetic',manifest_sha256=args.manifest_sha256,personal_data=False,port=8796)
        self.root='http://127.0.0.1:8796'
        self.client=httpx.Client(base_url=self.root,trust_env=False,timeout=150)
        boot=self.client.get('/api/bootstrap');boot.raise_for_status();boot=boot.json()
        assert boot['instance_label']==LABEL
        self.client.headers.update({'x-folio-token':boot['token'],'origin':self.root})
        assert self.request('GET','/api/connectors/status')==dict(enabled=True,protocol_version=3)
        catalog=self.request('GET','/api/adapters')
        assert all(v['id'].startswith(PREFIX) for v in catalog['installed']+catalog.get('retained',[]))
        self.evidence={'phase':args.phase,'host_port':8796,'manifest_sha256':args.manifest_sha256,
            'interface':'ordinary HTTP; no GUI acceptance claimed','synthetic_only':True,'cases':[]}
        suffix='-'+args.kind+'-'+args.label if args.phase=='observe' else '-'+args.kind if args.phase=='schedule' or args.phase=='lifecycle' and args.only else ''
        self.out=args.work/('HTTP-'+args.phase+suffix+'.json')

    def request(self,method,path,*,expected=200,error=None,**kwargs):
        response=self.client.request(method,path,**kwargs)
        assert response.status_code==expected,(method,path,response.status_code)
        result=response.json()
        if error is not None:
            code=re.search(r'CONNECTOR_([A-Z_]+)',result.get('detail',''))
            assert code and code[1]==error,(path,'unexpected public error',code[1] if code else 'unrecognized')
        return result

    def case(self,name,**values):
        self.evidence['cases'].append(dict(name=name,passed=True,**values));save(self.out,self.evidence)
        print(name+' passed',flush=True)

    def package(self,kind):
        ident=self.packages[kind]['id'];catalog=self.request('GET','/api/adapters')
        return next(v for v in catalog['installed']+catalog.get('retained',[]) if v['id']==ident)

    def install(self,kind):
        package=self.packages[kind]
        catalog=self.request('GET','/api/adapters')
        installed=next((v for v in catalog['installed'] if v['id']==package['id']),None)
        if installed:
            assert installed['active']==package['digest'] and installed['publisher']==package['publisher']
            self.case(kind+'-independent-install',digest=installed['active'],publisher=installed['publisher'],already_installed=True)
            return installed
        with Path(package['archive']).open('rb') as file:
            preview=self.request('POST','/api/adapters/inspect',files={'file':('synthetic.folio-adapter',file,'application/octet-stream')})
        assert preview['publisher']==package['publisher'] and preview['digest']==package['digest']
        assert preview['permission_hash']==package['permissions'] and not preview['trust_changed']
        self.request('POST','/api/adapters/install',json=dict(preview_id=preview['preview_id'],digest=preview['digest'],permissions=preview['permission_hash']))
        result=self.package(kind);assert result['installed'] and result['enabled'] and not result['official']
        self.case(kind+'-independent-install',digest=result['active'],publisher=result['publisher'])
        return result

    def connection(self,kind):
        values=self.request('GET','/api/connectors/connections')
        matches=[c for c in values if c['adapter_id']==PREFIX+kind]
        assert len(matches)<=1
        return matches[0] if matches else None

    def configure(self,kind):
        package=self.packages[kind];ident=package['id'];name='合成 HTTP 验收 · '+kind
        current=self.connection(kind)
        if current and current['authorized']:return current
        accounts=self.request('GET','/api/accounts')
        matches=[a for a in accounts if a['platform_id']==ident and (a['id']==current['account_id'] if current else a['name']==name)];assert len(matches)<=1
        account=matches[0] if matches else self.request('POST','/api/accounts',json=dict(platform_id=ident,name=name))
        manifest=self.package(kind)['manifest'];expected_kind='browser' if kind=='web' else kind
        methods=[(n,m) for n,m in manifest['methods'].items() if m['kind']==expected_kind];assert len(methods)==1
        method,definition=methods[0]
        scopes=definition['default_scopes'] or list(manifest['scopes'])
        body=dict(adapter_id=ident,account_id=account['id'],method=method,scopes=scopes,config={},
            accepted_digest=package['digest'],accepted_permissions=package['permissions'])
        path='/api/connectors/connections'
        if current:path+='/'+current['id'];body['expected_revision']=current['revision']
        self.request('POST',path,json=body)
        result=self.connection(kind);assert result['authorized'] and result['schedule']['mode']=='off'
        return result

    def preview(self,kind,*,expected=200,error=None,data=None):
        connection=self.connection(kind);path='/api/connectors/connections/'+connection['id']
        if kind=='file':
            payload=data or (self.args.repo/'tests/fixtures/connector_lab/statement-v1.json').read_bytes()
            return self.request('POST',path+'/preview-file',expected=expected,error=error,
                files={'file':('synthetic-statement.json',payload,'application/json')})
        return self.request('POST',path+'/preview',expected=expected,error=error)

    def commit(self,preview,**kwargs):
        return self.request('POST','/api/connectors/commit',json={'preview_id':preview['preview_id']},**kwargs)

    def current(self,kind=None):
        holdings=self.request('GET','/api/dashboard')['holdings']
        if kind is not None:holdings=[h for h in holdings if h['source']=='custom.'+PREFIX+kind]
        return sorted((h['symbol'],h.get('quantity'),h.get('original_value'),h.get('cost'),h['currency']) for h in holdings)

    def credential(self):
        key=self.connection('api')['id']
        self.request('POST','/api/connectors/connections/'+key+'/credentials',json={'api':{'api_key':'SYNTHETIC-API-KEY'}})
        assert self.connection('api')['credentials']['api']
        assert 'SYNTHETIC-API-KEY' not in json.dumps(self.request('GET','/api/connectors/connections'))

    def state(self,**changes):
        assert self.args.state.name=='state.json' and self.args.state.parent.name=='stage7-source-20261025'
        value=read(self.args.state);value.update(changes)
        staged=self.args.state.with_suffix('.next.json');save(staged,value);staged.replace(self.args.state)

    def baseline(self):
        for kind in ('file','api'):
            self.install(kind);self.configure(kind)
            if kind=='api':self.credential()
            before=self.current();preview=self.preview(kind)
            assert self.current()==before
            snapshots=preview['snapshots'];assert len(snapshots)==1
            holdings=snapshots[0]['holdings']
            if kind=='file':
                assert len(holdings)==1 and holdings[0]['symbol']=='SYNTHF' and Decimal(holdings[0]['value'])==Decimal('125.30')
                assert holdings[0]['quantity'] is None and holdings[0]['cost'] is None
            else:
                quantities={h['symbol']:Decimal(h['quantity']) for h in holdings}
                assert quantities=={'SYNTHA':Decimal('1.2300'),'SYNTHB':Decimal('2'),'SYNTHC':Decimal('0.50')}
                assert all(h['cost'] is None for h in holdings)
            saved=self.commit(preview);assert saved['ok']
            after=self.current()
            assert sum(h[0]=='SYNTHF' for h in after)==1
            if kind=='api':assert len(after)==4
            second=self.preview(kind);assert self.current()==after
            self.commit(second);assert self.current()==after
            if kind=='file':assert self.package(kind)['local_data']['imports']==1
            self.case(kind+'-preview-commit-repeat',current_holdings=len(after),preview_rows=len(holdings),unknown_cost_preserved=True)
            cancelled=self.preview(kind)
            self.request('POST','/api/connectors/connections/'+self.connection(kind)['id']+'/cancel')
            self.commit(cancelled,expected=400,error='EXPIRED');assert self.current()==after
            self.case(kind+'-cancelled-preview-cannot-commit')
        connection=self.connection('file')
        self.request('POST','/api/connectors/connections/'+connection['id']+'/schedule',
            json={'schedule':{'mode':'interval','minutes':5},'revision':connection['revision']},expected=400,error='AUTHORIZATION')
        self.case('file-manual-only')

    def faults(self):
        before=self.current();count=self.package('api')['local_data']['imports']
        invalid=read(self.args.repo/'tests/fixtures/connector_lab/statement-v1.json');invalid['complete']=False
        self.preview('file',data=json.dumps(invalid).encode(),expected=400,error='INCOMPLETE')
        assert self.current()==before;self.case('file-incomplete-preserves-current')
        try:
            for fault in ('short','duplicate','changed'):
                self.state(api_fault=fault)
                result=self.preview('api',expected=400)
                code=re.search(r'CONNECTOR_([A-Z_]+)',result.get('detail',''));assert code
                assert code[1] in {'INCOMPLETE','SOURCE_CHANGED','IDENTITY','OUTPUT','EVIDENCE'}
                assert self.current()==before and self.package('api')['local_data']['imports']==count
                self.case('api-'+fault+'-preserves-current',code=code[1])
            self.state(api_fault='none',identity='changed')
            self.preview('api',expected=400,error='IDENTITY');assert self.current()==before
            self.case('api-bound-identity-change-rejected')
        finally:self.state(api_fault='none',identity='same')

    def automatic(self):
        kind=self.args.kind;assert kind!='file'
        connection=self.connection(kind);assert connection['verified'] and connection['identity_kind']=='stable'
        key=connection['id'];path='/api/connectors/connections/'+key+'/schedule'
        runs={v['id'] for v in self.request('GET','/api/import-runs') if v.get('connection_id')==key}
        target=datetime.now(timezone.utc)+timedelta(minutes=1)
        self.request('POST',path,json={'schedule':{'mode':'daily','times':[target.strftime('%H:%M')],'timezone':'UTC'},'revision':connection['revision']})
        self.case(kind+'-automatic-schedule-accepted',next_run=self.connection(kind)['state']['next_run'])
        before=self.current(kind);deadline=time.monotonic()+250
        try:
            while time.monotonic()<deadline:
                found=[v for v in self.request('GET','/api/import-runs') if v.get('connection_id')==key and v['id'] not in runs]
                if found:
                    self.evidence['scheduled_outcomes']=[{k:v.get(k) for k in ('status','code','adapter')} for v in found]
                    self.evidence['current_preserved']=self.current(kind)==before
                    save(self.out,self.evidence)
                    assert len(found)==1 and found[0]['status']=='success' and found[0]['adapter']['digest']==self.packages[kind]['digest']
                    assert self.current(kind)==before
                    self.case(kind+'-real-scheduler-committed',digest=found[0]['adapter']['digest'],current_holdings=len(before));break
                time.sleep(1)
            else:raise AssertionError('No terminal scheduled import within bound')
        finally:
            current=self.connection(kind)
            self.request('POST',path,json={'schedule':{'mode':'off'},'revision':current['revision']})

    def lifecycle(self):
        for kind in ((self.args.kind,) if self.args.only else ('file','api','web','desktop')):
            package=self.package(kind);before=self.current(kind);imports=package['local_data']['imports']
            self.request('POST','/api/adapters/'+package['id']+'/action',json={'action':'uninstall','revision':package['revision']})
            retained=self.package(kind);assert not retained['installed'] and not retained['enabled']
            assert retained['local_data']['imports']==imports and self.current(kind)==before
            connection=self.connection(kind)
            assert not connection['authorized'] and not connection['verified'] and not connection['credentials']['api'] and connection['schedule']['mode']=='off'
            self.case(kind+'-uninstall-retains-history-revokes-task',imports=imports)
            self.install(kind);connection=self.connection(kind);assert not connection['authorized'] and not connection['verified']
            self.configure(kind)
            if kind=='api':
                self.preview(kind,expected=400,error='CREDENTIALS');self.credential()
            preview=self.preview(kind);assert self.current(kind)==before;self.commit(preview);assert self.current(kind)==before
            self.case(kind+'-reinstall-requires-reauthorization',current_holdings=len(before))

    def observe(self):
        kind=self.args.kind;package=self.package(kind);connection=self.connection(kind);rows=self.current(kind)
        if self.args.rows is not None:assert len(rows)==self.args.rows
        if self.args.imports is not None:assert package['local_data']['imports']==self.args.imports
        self.case(kind+'-'+self.args.label,digest=package['active'],publisher=package['publisher'],
            imports=package['local_data']['imports'],authorized=connection['authorized'],verified=connection['verified'],
            job_status=connection['state'].get('status'),code=connection['state'].get('code'),schedule=connection['schedule'],
            holdings=[dict(zip(('symbol','quantity','value','cost','currency'),row)) for row in rows])

    def run(self):
        try:getattr(self,{'schedule':'automatic'}.get(self.args.phase,self.args.phase))()
        except BaseException:
            self.evidence['complete']=False;save(self.out,self.evidence);raise
        finally:self.client.close()
        self.evidence['complete']=True;save(self.out,self.evidence)
        print(json.dumps({'phase':self.args.phase,'passed':len(self.evidence['cases']),'complete':True}),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',required=True,type=Path);parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--data',required=True,type=Path);parser.add_argument('--state',required=True,type=Path);parser.add_argument('--manifest-sha256',required=True)
    parser.add_argument('--phase',required=True,choices=['baseline','faults','schedule','lifecycle','observe'])
    parser.add_argument('--kind',choices=['file','api','web','desktop'],default='api');parser.add_argument('--label',default='checkpoint')
    parser.add_argument('--only',action='store_true',help='Lifecycle: exercise only the selected synthetic kind')
    parser.add_argument('--rows',type=int);parser.add_argument('--imports',type=int)
    args=parser.parse_args()
    if not re.fullmatch('[a-z0-9-]{1,64}',args.label):parser.error('Use a bounded checkpoint label')
    Experiment(args).run()


if __name__=='__main__':main()
