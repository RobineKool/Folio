"""Package-only source-format experiments against the already frozen host."""
import argparse
from copy import deepcopy
from pathlib import Path
import re

from exercise_http import Experiment,read,save


class Updates(Experiment):
    def __init__(self,args):
        super().__init__(args)
        self.base={v['kind']:v for v in read(args.work/args.base_index)['artifacts']}
        self.updates={v['kind']:v for v in read(args.work/args.update_index)['artifacts']}
        assert set(self.updates)==set(self.base)
        assert all(v['id']==self.base[k]['id'] and v['version'] in ('0.2.0','0.2.1') and v['publisher']==self.base[k]['publisher'] for k,v in self.updates.items())
        names={'formats':'HTTP-formats-'+(args.kind if args.only else 'all')+'.json',
            'rebase':'HTTP-origin-rebase.json','rollback':'HTTP-rollback-'+(args.kind if args.only else 'all')+'.json','authority':'HTTP-authority.json'}
        self.out=args.work/names[args.phase]
        if self.out.exists():
            previous=read(self.out)
            assert previous['phase']==args.phase and previous['manifest_sha256']==args.manifest_sha256
            self.evidence=previous
        self.evidence['before']=self.evidence.get('before',{})

    def done(self,name):return any(c['name']==name and c['passed'] for c in self.evidence['cases'])
    def signature(self,kind):return [list(row) for row in self.current(kind)]

    def source_version(self,kind,version):
        if kind=='file':return
        if kind!='desktop':return self.state(**{kind:version})
        path=self.args.state.parent/'desktop-final/source-state.json'
        assert path.parent.name=='desktop-final' and path.parent.parent.name=='stage7-source-20261025'
        value=read(path);value['desktop']=version
        staged=path.with_suffix('.next.json');save(staged,value);staged.replace(path)

    def source_preview(self,kind,*,expected=200,error=None):
        data=(self.args.repo/'tests/fixtures/connector_lab/statement-v2.json').read_bytes() if kind=='file' else None
        return self.preview(kind,expected=expected,error=error,data=data)

    def restore_read(self,kind,item,version):
        self.packages[kind]=deepcopy(item);self.configure(kind)
        if kind=='api':self.credential()
        data=(self.args.repo/('tests/fixtures/connector_lab/statement-'+version+'.json')).read_bytes() if kind=='file' else None
        preview=self.preview(kind,data=data)
        assert all(s['adapter']['digest']==item['digest'] for s in preview['snapshots'])
        self.commit(preview)
        assert self.connection(kind)['authorized'] and self.connection(kind)['verified'] and self.connection(kind)['schedule']['mode']=='off'

    def rollback(self):
        kinds=(self.args.kind,) if self.args.only else ('file','api','web','desktop')
        for kind in kinds:
            old=self.base[kind];new=self.updates[kind]
            if kind not in self.evidence['before']:
                assert self.package(kind)['active']==new['digest'] and self.connection(kind)['verified']
                self.evidence['before'][kind]=dict(signature=self.signature(kind));save(self.out,self.evidence)
            before=self.evidence['before'][kind]['signature']
            if not self.done(kind+'-rollback-installed'):
                package=self.package(kind)
                preview=self.request('POST','/api/adapters/'+package['id']+'/action',json={'action':'rollback','revision':package['revision'],'digest':old['digest']})
                assert preview['digest']==old['digest'] and not preview['trust_changed'] and self.package(kind)['active']==new['digest']
                body=dict(preview_id=preview['preview_id'],digest=old['digest'],permissions=new['permissions'])
                self.request('POST','/api/adapters/install',json=body,expected=400,error='AUTHORIZATION')
                assert self.package(kind)['active']==new['digest'] and self.signature(kind)==before
                body['permissions']=old['permissions'];self.request('POST','/api/adapters/install',json=body)
                assert self.package(kind)['active']==old['digest'] and not self.connection(kind)['authorized'] and not self.connection(kind)['verified']
                assert self.signature(kind)==before
                self.case(kind+'-rollback-installed',digest=old['digest'],old_permissions_required=True,authorization_revoked=True)
            if not self.done(kind+'-rollback-v1-read'):
                self.source_version(kind,'v1');self.restore_read(kind,old,'v1');assert self.signature(kind)==before
                self.case(kind+'-rollback-v1-read',version=old['version'],rows=len(before))
            if not self.done(kind+'-update-v2-restored-after-rollback'):
                self.source_version(kind,'v2');preview=self.inspect(new)
                self.request('POST','/api/adapters/install',json=dict(preview_id=preview['preview_id'],digest=new['digest'],permissions=new['permissions']))
                assert not self.connection(kind)['authorized'] and self.signature(kind)==before
                self.restore_read(kind,new,'v2');assert self.signature(kind)==before
                self.case(kind+'-update-v2-restored-after-rollback',digest=new['digest'],rows=len(before),schedules_off=True)
            assert self.package(kind)['active']==new['digest'] and self.connection(kind)['verified'] and self.signature(kind)==before

    def authority(self):
        kind='api';variants=read(self.args.work/'AUTHORITY.json')['artifacts'];before=self.evidence['before'].get(kind)
        if before is None:
            assert self.package(kind)['active']==self.updates[kind]['digest'] and self.connection(kind)['verified']
            before=dict(signature=self.signature(kind));self.evidence['before'][kind]=before;save(self.out,self.evidence)
        signature=before['signature']
        for item in variants:
            label=item['case'];finish=label+'-read-confirmed';old=self.package(kind)
            if self.done(finish):continue
            if not self.done(label+'-installed'):
                changing=label=='new-publisher'
                if old['active']!=item['digest']:
                    preview=self.inspect(item)
                    assert preview['trust_changed']==changing and (item['publisher']!=old['publisher'])==changing
                    assert item['permissions']!=old['permissions']
                    if changing:assert preview['manifest']['operations']==old['manifest']['operations']
                    connection=self.connection(kind);revision=connection['revision'];assert connection['credentials']['api']
                    body=dict(preview_id=preview['preview_id'],digest=item['digest'],permissions=old['permissions'] if not changing else item['permissions'])
                    self.request('POST','/api/adapters/install',json=body,expected=400,error='AUTHORIZATION')
                    assert self.package(kind)['active']==old['active'] and self.connection(kind)['revision']==revision and self.connection(kind)['credentials']['api']
                    assert self.signature(kind)==signature
                    self.case(label+'-unconfirmed-rejected',active_unchanged=True,credentials_unchanged=True)
                    body.update(permissions=item['permissions'],renew_trust=changing);self.request('POST','/api/adapters/install',json=body)
                else:assert self.done(label+'-unconfirmed-rejected')
                connection=self.connection(kind)
                assert not connection['authorized'] and not connection['verified'] and connection['schedule']['mode']=='off'
                assert connection['credentials']['api']==(not changing)
                assert self.package(kind)['active']==item['digest'] and self.signature(kind)==signature
                self.preview(kind,expected=400,error='AUTHORIZATION')
                self.case(label+'-installed',digest=item['digest'],publisher=item['publisher'],permissions=item['permissions'],old_credential_unavailable=changing,
                    same_publisher_request_credential_retained=not changing,authorization_revoked=True)
            self.packages[kind]=deepcopy(item);self.configure(kind)
            if label=='new-publisher':
                assert not self.connection(kind)['credentials']['api']
                self.preview(kind,expected=400,error='CREDENTIALS');assert self.signature(kind)==signature
                self.credential()
            else:assert self.connection(kind)['credentials']['api']
            preview=self.preview(kind);assert self.signature(kind)==signature
            self.commit(preview);assert self.signature(kind)==signature and self.connection(kind)['verified']
            self.case(finish,rows=len(signature),explicit_new_credential_required=label=='new-publisher')
        final=self.package(kind);connection=self.connection(kind)
        assert final['active']==variants[-1]['digest'] and final['publisher']==variants[-1]['publisher']
        assert connection['authorized'] and connection['verified'] and connection['schedule']['mode']=='off' and self.signature(kind)==signature

    def inspect(self,item):
        with Path(item['archive']).open('rb') as file:
            preview=self.request('POST','/api/adapters/inspect',files={'file':('synthetic-update.folio-adapter',file,'application/octet-stream')})
        assert preview['digest']==item['digest'] and preview['publisher']==item['publisher'] and preview['permission_hash']==item['permissions']
        return preview

    def rebase(self):
        assert read(self.args.state)['api']=='v1' and read(self.args.state)['web']=='v1'
        for kind in ('api','web'):
            item=self.base[kind];name=kind+'-new-origin-v1-restored';package=self.package(kind)
            if self.done(name):
                assert package['active']==item['digest'] and self.connection(kind)['verified']
                continue
            if kind not in self.evidence['before']:
                self.evidence['before'][kind]=dict(signature=self.signature(kind),imports=package['local_data']['imports']);save(self.out,self.evidence)
            before=self.evidence['before'][kind]['signature']
            if package['active']!=item['digest']:
                preview=self.inspect(item);assert not preview['trust_changed'] and preview['previous_version']=='0.1.0'
                self.request('POST','/api/adapters/install',json=dict(preview_id=preview['preview_id'],digest=item['digest'],permissions=item['permissions']))
                assert not self.connection(kind)['authorized'] and not self.connection(kind)['verified']
            self.packages=deepcopy(self.base);self.configure(kind)
            if kind=='api':self.credential()
            preview=self.preview(kind);assert self.signature(kind)==before;self.commit(preview)
            assert self.signature(kind)==before and self.connection(kind)['verified']
            self.case(name,digest=item['digest'],version=item['version'],host_changed=False)

    def formats(self):
        kinds=(self.args.kind,) if self.args.only else ('file','api','web','desktop')
        for kind in kinds:
            old=self.base[kind];new=self.updates[kind];package=self.package(kind)
            finish=kind+'-v2-restored'
            if self.done(finish):
                assert package['active']==new['digest'] and self.connection(kind)['verified']
                assert self.signature(kind)==self.evidence['before'][kind]['signature']
                continue
            self.evidence['complete']=False
            if kind not in self.evidence['before']:
                assert package['active']==old['digest'] and self.connection(kind)['verified']
                self.evidence['before'][kind]=dict(signature=self.signature(kind),imports=package['local_data']['imports'])
                save(self.out,self.evidence)
            before=self.evidence['before'][kind]['signature']
            self.source_version(kind,'v2')
            if not self.done(kind+'-v1-rejects-v2-source'):
                assert package['active']==old['digest']
                result=self.source_preview(kind,expected=400)
                match=re.search(r'CONNECTOR_([A-Z_]+)',result.get('detail',''));assert match
                allowed={'file':{'EVIDENCE','INCOMPLETE'},'api':{'HTTP'},'web':{'SOURCE_CHANGED','INCOMPLETE','EVIDENCE','BROWSER_SOURCE_CHANGED'},'desktop':{'INCOMPLETE','SOURCE_CHANGED'}}
                assert match[1] in allowed[kind],('Wrong source-format failure',kind,match[1])
                assert self.signature(kind)==before and self.package(kind)['local_data']['imports']==self.evidence['before'][kind]['imports']
                self.case(kind+'-v1-rejects-v2-source',code=match[1],current_preserved=True)
            if not self.done(kind+'-v2-installed'):
                assert self.package(kind)['active'] in (old['digest'],new['digest'])
                preview=self.inspect(new);assert not preview['trust_changed'] and new['permissions']!=old['permissions']
                body=dict(preview_id=preview['preview_id'],digest=new['digest'],permissions=old['permissions'])
                previous=self.package(kind)['active'];connection=self.connection(kind)
                self.request('POST','/api/adapters/install',json=body,expected=400,error='AUTHORIZATION')
                assert self.package(kind)['active']==previous and self.connection(kind)['revision']==connection['revision'] and self.signature(kind)==before
                if not self.done(kind+'-old-permissions-rejected'):self.case(kind+'-old-permissions-rejected',active_unchanged=True)
                if kind=='api' and previous==old['digest']:
                    self.request('POST','/api/connectors/connections/'+connection['id']+'/schedule',
                        json={'schedule':{'mode':'interval','minutes':5},'revision':connection['revision']})
                body['permissions']=new['permissions'];self.request('POST','/api/adapters/install',json=body)
                connection=self.connection(kind)
                assert not connection['authorized'] and not connection['verified'] and connection['schedule']['mode']=='off'
                assert self.package(kind)['active']==new['digest'] and self.signature(kind)==before
                self.case(kind+'-v2-installed',digest=new['digest'],publisher_unchanged=True,authorization_revoked=True,schedule_off=True)
            self.packages=deepcopy(self.updates)
            self.configure(kind)
            if kind=='api' and not self.done('api-v2-old-credential-binding-rejected'):
                assert not self.connection(kind)['credentials']['api']
                self.source_preview(kind,expected=400,error='CREDENTIALS');assert self.signature(kind)==before
                self.case('api-v2-old-credential-binding-rejected')
            if kind=='api':self.credential()
            preview=self.source_preview(kind)
            assert self.signature(kind)==before and preview['snapshots']
            assert all(s['adapter']['digest']==new['digest'] for s in preview['snapshots'])
            self.commit(preview)
            assert self.signature(kind)==before and self.connection(kind)['verified'] and self.connection(kind)['authorized']
            runs=[v for v in self.request('GET','/api/import-runs') if v.get('connection_id')==self.connection(kind)['id']]
            assert runs and runs[0]['status']=='success' and runs[0]['adapter']['digest']==new['digest']
            self.case(finish,digest=new['digest'],rows=len(before),current_preserved=True)
            self.packages=deepcopy(self.base)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--repo',required=True,type=Path);parser.add_argument('--work',required=True,type=Path)
    parser.add_argument('--data',required=True,type=Path);parser.add_argument('--state',required=True,type=Path);parser.add_argument('--manifest-sha256',required=True)
    parser.add_argument('--phase',choices=['formats','rebase','rollback','authority'],default='formats');parser.add_argument('--kind',choices=['file','api','web','desktop'],default='api')
    parser.add_argument('--base-index',choices=['PACKAGES.json','PACKAGES-REBASE.json'],default='PACKAGES.json')
    parser.add_argument('--update-index',choices=['UPDATES.json','UPDATES-REBASE.json'],default='UPDATES.json')
    parser.add_argument('--only',action='store_true')
    args=parser.parse_args();args.label='checkpoint';args.rows=None;args.imports=None
    Updates(args).run()


if __name__=='__main__':main()
