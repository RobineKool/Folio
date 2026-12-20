"""Generic connector lifecycle and transactional import; no platform branches."""
import base64
import copy
import secrets
import threading
import time
from datetime import datetime,timezone

from pydantic import Field

from ..adapters.schema import APP_VERSION
from ..adapters.package import canonical,digest
from ..adapters.archive_registry import official_key
from ..identities import current_key
from ..models import Holding,Snapshot,Schedule,now
from ..portfolio import latest_snapshots,save_snapshot
from ..scheduler import next_run
from .bundled import retired_method,retired_operations
from .authorization import Authorization
from .errors import ConnectorError
from .evidence import verify,validate_method_proofs
from .host import HostBroker
from .mailbox import mailbox_binding,resolved_spec
from .package import inspect_package,permission_digest
from .runtime import RunContext,run
from .schema import Strict,Name,PackageId,configured
from .coverage import describe as coverage_description,slots
from .partitions import validate as validate_partitions


class ConnectionBody(Strict):
    adapter_id: PackageId
    account_id: str = Field(min_length=1,max_length=100)
    method: Name
    scopes: list[Name] = Field(min_length=1,max_length=10)
    partition_map: dict[Name,Name] | None = None
    config: dict = Field(default_factory=dict,max_length=20)
    accepted_digest: str
    accepted_permissions: str
    desktop_navigation: bool = False
    browser_actions: bool = False
    expected_revision: str | None = None


def revision(value):
    return digest(canonical(value))


class ConnectorService:
    def __init__(self,vault,*,enabled=False,legacy_busy=lambda _:False):
        self.vault=vault
        self.enabled=enabled
        self.lock=threading.RLock()
        self.active={}
        self.previews={}
        self.feedback=None
        self.legacy_busy=legacy_busy
        self.started_at=datetime.now(timezone.utc)
        from .browser_sessions import BrowserSessions
        self.browser_sessions=BrowserSessions(vault)
        if self.enabled:
            for connection in self.vault.all('connector_connection'):
                if retired_method(connection['adapter_id'],connection['method']):
                    self._retire_connection(connection)
                else:
                    self._pause_desktop_plan(connection)

    def _retire_connection(self,connection):
        # Keep the connection identity for existing reports and holding history.
        with self.lock,self.vault.transaction():
            job=self.vault.get('connector_job',connection['id'],{})
            if (connection.get('grant') or connection.get('verified') or connection.get('pending_schedule')
                    or connection['schedule']['mode']!='off'):
                connection.update(grant=None,verified=False,schedule=Schedule().model_dump(),revision=secrets.token_hex(16))
                connection.pop('pending_schedule',None)
                self.vault.put('connector_connection',connection['id'],connection)
            if job.get('next_run'):
                job['next_run']=None
                self.vault.put('connector_job',connection['id'],job)

    def _pause_desktop_plan(self,connection):
        """Foreground-only desktop reads are manual, including restored old plans."""
        if connection['kind']!='desktop':return
        with self.lock,self.vault.transaction():
            job=self.vault.get('connector_job',connection['id'],{})
            if connection['schedule']['mode']=='off' and not job.get('next_run'):return
            if connection['schedule']['mode']!='off':
                connection['pending_schedule']=connection.get('pending_schedule',connection['schedule'])
            connection['schedule']=Schedule().model_dump()
            connection['revision']=secrets.token_hex(16)
            self.vault.put('connector_connection',connection['id'],connection)
            job['next_run']=None
            self.vault.put('connector_job',connection['id'],job)

    def available(self):
        if not self.enabled:raise ConnectorError('UNAVAILABLE')

    def _preview(self,kind,value,public):
        with self.lock:
            for item in self.previews.values():
                if item['expires']<=time.monotonic() and item['kind']=='import':
                    stage=item['value'].get('browser_stage')
                    if stage:stage.storage=None
            self.previews={k:v for k,v in self.previews.items() if v['expires']>time.monotonic()}
            if len(self.previews)>=20:raise ConnectorError('LIMIT')
            token='c3_'+secrets.token_urlsafe(24)
            self.previews[token]={'kind':kind,'value':value,'expires':time.monotonic()+900}
            return {'preview_id':token,**public}

    def _take(self,token,kind):
        item=self.previews.get(token)
        if not item or item['kind']!=kind or item['expires']<=time.monotonic():
            if item and item['kind']=='import' and item['value'].get('browser_stage'):
                item['value']['browser_stage'].storage=None
            raise ConnectorError('EXPIRED')
        return item['value']

    def load(self,ident,*,inactive=False):
        self.available()
        record=self.vault.get('connector_package',ident)
        if not record or not record.get('installed') or (not inactive and not record['enabled']):
            raise ConnectorError('NOT_FOUND')
        blob=self.vault.get('connector_blob',record['active'])
        if not blob:raise ConnectorError('PACKAGE')
        package=inspect_package(base64.b64decode(blob['data']))
        if package.digest!=record['active'] or package.publisher!=record['publisher']:
            raise ConnectorError('PACKAGE')
        return package

    def inspect(self,data,*,action='install',expected=None,migration_choices=None):
        self.available()
        package=inspect_package(data,host_version=APP_VERSION)
        manifest,_=package.contents()
        from .migration import prepare
        with self.vault.lock:
            migration=prepare(self.vault,package,choices=migration_choices)
            if migration:
                from .partitions import validate_plan
                validate_plan(manifest,migration)
        old=self.vault.get('connector_package',manifest.id)
        if expected is not None and (not old or old['revision']!=expected):raise ConnectorError('CONFLICT')
        if old and any(v['version']==manifest.version and v['digest']!=package.digest for v in old['versions']):
            raise ConnectorError('PACKAGE')
        capabilities={'workflow.v1',*HostBroker.capabilities}
        if set(manifest.required_host_capabilities)-capabilities:raise ConnectorError('COMPATIBILITY')
        validator=HostBroker(self.vault,browser_manifest=manifest)
        try:
            for operation in manifest.operations.values():validator.validate(operation)
            validate_method_proofs(manifest)
            from .credentials import validate_manifest
            validate_manifest(manifest)
        finally:validator.close()
        permissions=permission_digest(manifest)
        trust_changed=bool(old and old['publisher']!=package.publisher)
        public={'manifest':self._ui_manifest(manifest),'digest':package.digest,'publisher':package.publisher,
            'permission_hash':permissions,'permissions':self._permissions(manifest),'trust_changed':trust_changed,
            'previous_version':old['manifest']['version'] if old else migration['public']['previous_version'] if migration else None,
            'migration':migration['public'] if migration else None,'protocol_version':3}
        return self._preview('install',{'package':package,'old_revision':old['revision'] if old else None,
            'action':action,'trust_changed':trust_changed,
            'migration_revision':migration['revision'] if migration else None,
            'migration_choices':migration.get('choices',{}) if migration else {},
            'migration_reset_keys':migration.get('reset_keys',[]) if migration else []},public)

    def resolve_migration(self,token,choices):
        """Reinspect the cached signed package; no installation or data writes."""
        self.available()
        from .migration import prepare
        with self.lock,self.vault.lock:
            item=self._take(token,'install');package=item['package']
            migration=prepare(self.vault,package)
            if not migration or migration['revision']!=item.get('migration_revision'):raise ConnectorError('CONFLICT')
            from .migration_review import validate_choices
            choices=validate_choices(choices)
            resets=set(item.get('migration_reset_keys',[]))
            if any(choices.get(key)!=item.get('migration_choices',{}).get(key) for key in resets) and set(choices)-resets:
                raise ConnectorError('INPUT')
            result=self.inspect(package.raw,action=item['action'],expected=item.get('old_revision'),migration_choices=choices)
            del self.previews[token]
            return result

    @staticmethod
    def _permissions(manifest):
        hidden=retired_operations(manifest)
        return [{'data':key,'reader':'parser','purpose':op.purpose,'required':True,'recipient':'仅本机',
                 'retention':'仅处理期间；保存规范化持仓与来源摘要','capability':op.capability,'spec':op.spec}
                for key,op in manifest.operations.items() if key not in hidden]

    @staticmethod
    def _ui_manifest(manifest):
        from .sync_capabilities import method_summary
        value=manifest.model_dump(mode='json')
        for key in retired_operations(manifest):del value['operations'][key]
        for key,method in manifest.methods.items():
            if retired_method(manifest.id,key):
                del value['methods'][key]
            else:
                ui = value['methods'][key]
                ui['sync_data'] = method_summary(manifest,method)
                if (method.proof or {}).get('kind') == 'http_portfolio':
                    from .observation import observation_policy
                    # Display-only, never used to construct or authorize operations.
                    ui['absence_checks'] = {scope: [name for name, (_, sources) in
                        observation_policy(method, [scope]).items() if not sources] for scope in method.scopes}
        return {**value,'capabilities':list(dict.fromkeys(m.kind for m in manifest.methods.values()))}

    def install(self,token,accepted_digest,permissions,renew_trust=False,migrate_legacy=False):
        self.available()
        from .migration import prepare,apply
        # Checkpoint creation must precede the SQL savepoint: sqlite backup of a
        # connection holding its own write transaction would wait indefinitely.
        with self.lock,self.vault.lock:
            item=self._take(token,'install');package=item['package'];manifest,_=package.contents()
            if accepted_digest!=package.digest or permissions!=permission_digest(manifest):
                raise ConnectorError('AUTHORIZATION')
            migration=prepare(self.vault,package)
            if (migration['revision'] if migration else None)!=item.get('migration_revision'):
                raise ConnectorError('CONFLICT')
            if migration and item.get('migration_choices'):migration=prepare(self.vault,package,choices=item['migration_choices'])
            if migration:
                if not migrate_legacy:raise ConnectorError('AUTHORIZATION')
                if not migration.get('ready',True):raise ConnectorError('MIGRATION')
                from .partitions import validate_plan
                validate_plan(manifest,migration)
                if self.legacy_busy(manifest.id):raise ConnectorError('BUSY')
                checkpoint='connector3-'+secrets.token_hex(16)
                self.vault.migration_backup(checkpoint)
            with self.vault.transaction():
                if migration:
                    if self.legacy_busy(manifest.id):raise ConnectorError('BUSY')
                    apply(self.vault,package,migration,'before-schema-'+checkpoint+'.sqlite3')
                return self._install(token,accepted_digest,permissions,renew_trust)

    def _install(self,token,accepted_digest,permissions,renew_trust=False):
        self.available()
        with self.lock,self.vault.transaction():
            item=self._take(token,'install');package=item['package'];manifest,_=package.contents()
            old=self.vault.get('connector_package',manifest.id)
            if (accepted_digest!=package.digest or permissions!=permission_digest(manifest) or
                    (old['revision'] if old else None)!=item['old_revision'] or (item['trust_changed'] and not renew_trust)):
                raise ConnectorError('AUTHORIZATION')
            if any(v['adapter_id']==manifest.id for v in self.active.values()):raise ConnectorError('BUSY')
            versions=copy.deepcopy(old['versions']) if old else []
            if not any(v['digest']==package.digest for v in versions):
                versions.append({'digest':package.digest,'version':manifest.version,'publisher':package.publisher})
            if len(versions)>200:raise ConnectorError('LIMIT')
            changed=old and old['active']!=package.digest
            for c in self.vault.all('connector_connection'):
                if c['adapter_id']!=manifest.id:continue
                if old and (changed or not old.get('enabled')):
                    from .checkpoints import clear
                    clear(self.vault,c['id'])
                    self._invalidate_browser(c['id'])
                    c.update(verified=False,revision=secrets.token_hex(16),grant=None)
                    c['pending_schedule']=c.get('pending_schedule',c['schedule']);c['schedule']=Schedule().model_dump()
                    self.vault.put('connector_connection',c['id'],c)
                    if item['trust_changed']:self.vault.delete('secret','connector:'+c['id'])
                if retired_method(c['adapter_id'],c['method']):self._retire_connection(c)
            record={'id':manifest.id,'manifest':manifest.model_dump(mode='json'),'active':package.digest,
                'publisher':package.publisher,'permissions':permissions,'versions':versions,'enabled':True,'installed':True,
                'revision':secrets.token_hex(16)}
            self.vault.put('connector_package',manifest.id,record)
            self.vault.put('connector_blob',package.digest,{'data':base64.b64encode(package.raw).decode()})
            platform=self.vault.get('platform',manifest.id,{'id':manifest.id,'name':manifest.name,'adapter_id':manifest.id})
            self.vault.put('platform',manifest.id,platform)
            del self.previews[token]
            return {'ok':True}

    def action(self,ident,action,expected,selected_digest=None):
        self.available()
        with self.lock,self.vault.transaction():
            record=self.vault.get('connector_package',ident)
            if not record or record['revision']!=expected:raise ConnectorError('CONFLICT')
            if action in ('enable','rollback'):
                selected=selected_digest if action=='rollback' else record['active']
                if selected not in [v['digest'] for v in record['versions']]:raise ConnectorError('PACKAGE')
                blob=self.vault.get('connector_blob',selected)
                if not blob:raise ConnectorError('PACKAGE')
                return self.inspect(base64.b64decode(blob['data']),action=action,expected=expected)
            if action not in ('disable','uninstall'):raise ConnectorError('INPUT')
            for active in self.active.values():
                if active['adapter_id']==ident:active['cancel'].set()
            record.update(enabled=False,revision=secrets.token_hex(16))
            for c in self.vault.all('connector_connection'):
                if c['adapter_id']!=ident:continue
                c['pending_schedule']=c.get('pending_schedule',c['schedule']);c['schedule']=Schedule().model_dump();c['revision']=secrets.token_hex(16)
                from .checkpoints import clear
                clear(self.vault,c['id'])
                self._invalidate_browser(c['id'])
                if action=='uninstall':
                    c.update(grant=None,verified=False)
                    c.pop('migration_credential_ref',None)
                    self.vault.delete('secret','connector:'+c['id'])
                self.vault.put('connector_connection',c['id'],c)
                if retired_method(c['adapter_id'],c['method']):self._retire_connection(c)
            if action=='uninstall':
                from .credentials import prune_migration_secrets
                prune_migration_secrets(self.vault)
                record['installed']=False
                for v in record['versions']:self.vault.delete('connector_blob',v['digest'])
            self.vault.put('connector_package',ident,record)
            return {'ok':True}

    def catalog(self):
        if not self.enabled:return {'bundled':[],'installed':[],'retained':[]}
        from . import bundled
        releases=bundled.packages()
        result={'bundled':bundled.catalog(self,releases),'installed':[],'retained':[]}
        for record in self.vault.all('connector_package'):
            from .schema import Manifest
            manifest=Manifest.model_validate(record['manifest'])
            # Release history remains in the vault; rollback choices need their archive bytes.
            item={**record,'versions':[v for v in record['versions'] if self.vault.get('connector_blob',v['digest'])],
                'manifest':self._ui_manifest(manifest),'official':record['publisher']==official_key(),
                'access':self._permissions(manifest),'update_channel':'bundled' if record['id'] in releases else 'manual','local_data':self.local_data(record['id']),
                'missing':not bool(self.vault.get('connector_blob',record['active']))}
            result['installed' if record['installed'] else 'retained'].append(item)
        return result

    def create_account(self,ident,name):
        self.available();package=self.load(ident);manifest,_=package.contents()
        name=name.strip()
        if not 1<=len(name)<=100:raise ConnectorError('INPUT')
        with self.lock,self.vault.transaction():
            ident_account=secrets.token_hex(16)
            self.vault.put('account',ident_account,{'id':ident_account,'platform_id':ident,'name':name,
                'partitions':list(dict.fromkeys([*manifest.scopes,*(s.storage_partition for s in manifest.scopes.values() if s.storage_partition)])),'created_at':now()})
        return {'id':ident_account}

    def configure(self,body,key=None,*,authorize=True):
        self.available()
        with self.lock,self.vault.transaction():
            package=self.load(body.adapter_id);manifest,_=package.contents()
            account=self.vault.get('account',body.account_id)
            if (not account or account['platform_id']!=body.adapter_id or account.get('connector_account_alias')
                    or account.get('connector_migration_targets')):
                raise ConnectorError('AUTHORIZATION')
            old=self.vault.get('connector_connection',key) if key else None
            if key and not old:raise ConnectorError('NOT_FOUND')
            if old and body.expected_revision!=old['revision']:raise ConnectorError('CONFLICT')
            if old and (old['account_id']!=body.account_id or old['adapter_id']!=body.adapter_id):raise ConnectorError('AUTHORIZATION')
            if retired_method(body.adapter_id,body.method) or (old and retired_method(old['adapter_id'],old['method'])):
                raise ConnectorError('RETIRED_METHOD')
            if body.method not in manifest.methods:raise ConnectorError('INPUT')
            for existing in self.vault.all('connector_connection'):
                if ((not old or old['method']!=body.method or set(old['scopes'])!=set(body.scopes))
                        and existing['id']!=key and existing['adapter_id']==body.adapter_id and existing['account_id']==body.account_id
                        and existing['method']==body.method and set(existing['scopes'])&set(body.scopes)):
                    raise ConnectorError('DUPLICATE_CONNECTION')
            if body.partition_map is not None:
                mapping=body.partition_map
            else:
                previous=old.get('partition_map',{}) if old else {}
                mapping={s:manifest.scopes[s].storage_partition or previous.get(s,s) for s in body.scopes if s in manifest.scopes}
            allowed=set(account['partitions'])|{s.storage_partition for s in manifest.scopes.values() if s.storage_partition}
            if (set(mapping)!=set(body.scopes) or len(set(mapping.values()))!=len(mapping)
                    or set(mapping.values())-allowed):raise ConnectorError('AUTHORIZATION')
            validate_partitions(manifest,{'id':key,'adapter_id':body.adapter_id,'account_id':body.account_id,
                'scopes':body.scopes,'partition_map':mapping},self.vault.all('connector_connection'),self.vault.all('snapshot'))
            if key in self.active:raise ConnectorError('BUSY')
            key=key or secrets.token_hex(16)
            if authorize:
                grant=Authorization.accept(package,accepted_digest=body.accepted_digest,accepted_permissions=body.accepted_permissions,
                    connection_id=key,account_id=body.account_id,method=body.method,scopes=body.scopes,desktop_navigation=body.desktop_navigation,
                    browser_actions=body.browser_actions)
            else:
                # Saving a local PDF password pins its target but grants no source access.
                if (body.accepted_digest!=package.digest or body.accepted_permissions!=permission_digest(manifest)
                        or manifest.methods[body.method].kind not in ('file','mail') or body.desktop_navigation or body.browser_actions
                        or len(set(body.scopes))!=len(body.scopes) or set(body.scopes)-set(manifest.methods[body.method].scopes)):
                    raise ConnectorError('AUTHORIZATION')
                grant=None
            account['partitions']=list(dict.fromkeys([*account['partitions'],*mapping.values()]))
            self.vault.put('account',account['id'],account)
            try:config=configured(manifest.methods[body.method].config,body.config)
            except ValueError:raise ConnectorError('INPUT') from None
            for op_id in manifest.methods[body.method].operations:
                op=manifest.operations[op_id]
                if op.capability=='mail.attachments':
                    for field in ('sender_field','subject_field'):
                        if op.spec.get(field) and op.spec[field] not in manifest.methods[body.method].config:raise ConnectorError('OPERATION')
                    resolved_spec(op.spec,config)
            record={'id':key,'adapter_id':body.adapter_id,'account_id':body.account_id,'method':body.method,
                'kind':manifest.methods[body.method].kind,'scopes':body.scopes,'partition_map':mapping,'config':config,'grant':grant.wire() if grant else None,
                'verified':False,'schedule':Schedule().model_dump(),'revision':secrets.token_hex(16)}
            if record['kind']=='mail':record['mail_profile']=mailbox_binding(self.vault)
            if old:
                from .browser_sessions import _connection_binding
                self._drop_connection_previews(key)
                if _connection_binding(old)!=_connection_binding(record):self._invalidate_browser(key)
                record['pending_schedule']=old.get('pending_schedule',old['schedule'])
                if old.get('migration_source'):record['migration_source']=old['migration_source']
                if old.get('migration_credential_ref'):record['migration_credential_ref']=old['migration_credential_ref']
                if old.get('migration_credential_constraints'):record['migration_credential_constraints']=copy.deepcopy(old['migration_credential_constraints'])
            self.vault.put('connector_connection',key,record)
        return {'id':key,'revision':record['revision']}

    def connection(self,key,*,include_retired=False):
        self.available()
        c=self.vault.get('connector_connection',key)
        if not c:raise ConnectorError('NOT_FOUND')
        if not include_retired and retired_method(c['adapter_id'],c['method']):raise ConnectorError('RETIRED_METHOD')
        return c

    def disconnect(self,key,expected_revision,*,prune_migration=True):
        """Remove a task and its private credential; retain all portfolio history."""
        with self.lock,self.vault.transaction():
            c=self.connection(key,include_retired=True)
            if key in self.active:raise ConnectorError('BUSY')
            if c['revision']!=expected_revision:raise ConnectorError('CONFLICT')
            self._invalidate_browser(key)
            self.vault.delete('connector_connection',key)
            self.vault.delete('connector_job',key)
            self.vault.delete('secret','connector:'+key)
            from .credentials import prune_migration_secrets
            if prune_migration:prune_migration_secrets(self.vault)
            from .checkpoints import clear
            clear(self.vault,key)
            from .baselines import detach
            detach(self.vault,key)
            for token,item in list(self.previews.items()):
                if item['kind']=='import' and item['value']['connection']['id']==key:del self.previews[token]
        return {'ok':True}

    def connections(self):
        if not self.enabled:return []
        return [{**{k:v for k,v in c.items() if k not in ('grant','mail_profile')},'protocol_version':3,
            'authorized':bool(c.get('grant')),
            'partition_id':c.get('partition_map',{}).get(c['scopes'][0],c['scopes'][0]),
            'partition_map':c.get('partition_map') or {s:s for s in c['scopes']},'state':self.vault.get('connector_job',c['id'],{}),
            'running':c['id'] in self.active,'baseline':self._baseline_status(c),'credentials':{
                'pdf_password':bool(self.vault.get('secret','connector:'+c['id'],{}).get('pdf_password')),
                'api':self._api_credentials_ready(c),'browser':self._browser_session_ready(c)}} for c in self.vault.all('connector_connection')
                    if not retired_method(c['adapter_id'],c['method'])]

    def progress_status(self,key):
        """Polling must not recheck every package, credential or saved session."""
        self.available()
        self.connection(key)
        job=self.vault.get('connector_job',key,{})
        return {'running':key in self.active,'message':job.get('message') or ''}

    def _browser_session_ready(self,connection):
        if connection['kind']!='browser':return False
        from .browser_sessions import authority,PREFIX
        try:
            auth=authority(self.load(connection['adapter_id']),connection)
            record=self.vault.get('secret',PREFIX+connection['id'],{})
            self.browser_sessions.assert_generation(auth,record.get('generation'))
            return True
        except ConnectorError:return False

    def _drop_connection_previews(self,key):
        for token,item in list(self.previews.items()):
            if item['kind']=='import' and item['value']['connection']['id']==key:
                stage=item['value'].get('browser_stage')
                if stage:stage.storage=None
                del self.previews[token]

    def _invalidate_browser(self,key):
        self.browser_sessions.invalidate(key)
        # Preserve non-browser stale tokens so their established commit error
        # remains CONFLICT. Only browser stages carry private session material.
        for item in self.previews.values():
            if item['kind']=='import' and item['value']['connection']['id']==key:
                stage=item['value'].get('browser_stage')
                if stage:stage.storage=None

    def prune_removed(self):
        """Called by the shared local-data removal transaction."""
        for item in list(self.previews.values()):
            if item['kind']!='import':continue
            old=item['value']['connection'];current=self.vault.get('connector_connection',old['id'])
            if not current or current['revision']!=old['revision']:self._invalidate_browser(old['id'])
        from .credentials import prune_migration_secrets
        prune_migration_secrets(self.vault)

    def logout_browser(self,key,expected_revision):
        with self.lock,self.vault.transaction():
            connection=self.connection(key)
            if connection['revision']!=expected_revision:raise ConnectorError('CONFLICT')
            if connection['kind']!='browser':raise ConnectorError('AUTHORIZATION')
            if key in self.active:raise ConnectorError('BUSY')
            self._invalidate_browser(key)
            connection.update(verified=False,revision=secrets.token_hex(16))
            connection['pending_schedule']=connection.get('pending_schedule',connection['schedule'])
            connection['schedule']=Schedule().model_dump()
            self.vault.put('connector_connection',key,connection)
            return {'ok':True}

    def _api_credentials_ready(self,connection):
        from .credentials import load
        try:
            package=self.load(connection['adapter_id']);manifest,_=package.contents()
            return bool(load(self.vault,package,manifest,connection))
        except ConnectorError:return False

    def _baseline_context(self,connection,package=None,manifest=None,account=None,*,require_credentials=True):
        if connection['kind']!='api':return None
        package=package or self.load(connection['adapter_id'])
        manifest=manifest or package.contents()[0]
        declaration=manifest.methods[connection['method']].baseline
        if not declaration or declaration.scope not in connection['scopes']:return None
        account=account or self.vault.get('account',connection['account_id'])
        if not account:raise ConnectorError('NOT_FOUND')
        from .baselines import session
        return session(self.vault,package,manifest,connection,account,require_credentials=require_credentials)

    def _baseline_status(self,connection):
        raw=self.vault.get('connector_package',connection['adapter_id'],{}).get('manifest',{})
        declaration=raw.get('methods',{}).get(connection['method'],{}).get('baseline')
        if not declaration or declaration['scope'] not in connection['scopes']:return None
        try:
            context=self._baseline_context(connection)
            if context is None:return None
            from .baselines import current
            record=current(self.vault,context)
            return {'valid':True,'as_of':record.data.as_of.isoformat(),'holdings':len(record.data.holdings),'revision':record.revision}
        except ConnectorError:return {'valid':False}

    def baseline(self,key):
        self.available()
        with self.lock,self.vault.transaction():
            context=self._baseline_context(self.connection(key),require_credentials=False)
            if context is None:raise ConnectorError('AUTHORIZATION')
            from .baselines import view
            return view(self.vault,context)

    def _baseline_changed(self,connection):
        connection['pending_schedule']=connection.get('pending_schedule',connection['schedule'])
        connection.update(verified=False,schedule=Schedule().model_dump(),revision=secrets.token_hex(16))
        self.vault.put('connector_connection',connection['id'],connection)
        self._drop_connection_previews(connection['id'])

    def save_baseline(self,key,body):
        self.available()
        with self.lock,self.vault.transaction():
            connection=self.connection(key)
            if key in self.active:raise ConnectorError('BUSY')
            if connection['revision']!=body.connection_revision:raise ConnectorError('CONFLICT')
            context=self._baseline_context(connection)
            if context is None:raise ConnectorError('AUTHORIZATION')
            from .baselines import store
            record=store(self.vault,context,body)
            self._baseline_changed(connection)
            return {'revision':record.revision,'connection_revision':connection['revision']}

    def parse_baseline_csv(self,key,content):
        self.available()
        with self.lock:
            connection=self.connection(key);package=self.load(connection['adapter_id']);manifest,_=package.contents()
            from .baselines import definition,parse_csv
            return parse_csv(content,definition(manifest,connection).model_dump(mode='json'))

    def clear_baseline(self,key,body):
        self.available()
        with self.lock,self.vault.transaction():
            connection=self.connection(key)
            if key in self.active:raise ConnectorError('BUSY')
            if connection['revision']!=body.connection_revision:raise ConnectorError('CONFLICT')
            context=self._baseline_context(connection,require_credentials=False)
            if context is None:raise ConnectorError('AUTHORIZATION')
            from .baselines import CURRENT,retire
            value=self.vault.get(CURRENT,key)
            if not value or value['revision']!=body.expected_revision:raise ConnectorError('CONFLICT')
            retire(self.vault,value,'cleared');self.vault.delete(CURRENT,key)
            self._baseline_changed(connection)
            return {'ok':True,'connection_revision':connection['revision']}

    def save_pdf_password(self,body,password,key=None):
        if not isinstance(password,str) or not 1<=len(password)<=200:raise ConnectorError('INPUT')
        with self.lock,self.vault.transaction():
            saved=self.configure(body,key,authorize=False)
            self.credentials(saved['id'],{'pdf_password':password})
            return {'id':saved['id'],'revision':self.connection(saved['id'])['revision']}

    def credentials(self,key,value):
        with self.lock,self.vault.transaction():
            c=self.connection(key);package=self.load(c['adapter_id']);manifest,_=package.contents()
            if key in self.active:raise ConnectorError('BUSY')
            stored=self.vault.get('secret','connector:'+key,{})
            if set(value)-{'pdf_password','api'}:raise ConnectorError('INPUT')
            if value.get('pdf_password') is not None:
                password=value['pdf_password']
                if not isinstance(password,str) or len(password)>200:raise ConnectorError('INPUT')
                if c['kind'] not in ('file','mail'):raise ConnectorError('AUTHORIZATION')
                stored['pdf_password']=password
            if value.get('api') is not None:
                from .credentials import uses,binding,check_migration
                fields=value['api']
                if not isinstance(fields,dict) or not fields or set(fields)!=set(uses(manifest,c['method'])):
                    raise ConnectorError('CREDENTIALS')
                if any(not isinstance(v,str) or not 1<=len(v)<=2000 or not v.isascii() or any(ord(t)<33 or ord(t)>126 for t in v) for v in fields.values()):
                    raise ConnectorError('CREDENTIALS')
                check_migration(self.vault.get('account',c['account_id'],{}),manifest.methods[c['method']].identity_namespace,fields,c)
                old_api=stored.get('api',{});purpose=binding(package,manifest,c)
                epoch=old_api.get('generation') if old_api.get('binding')==purpose and old_api.get('values')==fields else None
                stored['api']={'binding':purpose,'values':fields,'generation':epoch or secrets.token_hex(32)}
            self.vault.put('secret','connector:'+key,stored)
            if value.get('api') is not None:c.pop('migration_credential_ref',None)
            c.update(revision=secrets.token_hex(16),verified=False)
            c['pending_schedule']=c.get('pending_schedule',c['schedule']);c['schedule']=Schedule().model_dump()
            self.vault.put('connector_connection',key,c)
            from .credentials import prune_migration_secrets
            prune_migration_secrets(self.vault)
        return {'ok':True}

    def preview(self,key,*,data=None,password='',broker=None,cancel=None,automatic=False):
        self.available()
        with self.lock,self.vault.transaction():
            connection=self.connection(key);package=self.load(connection['adapter_id']);manifest,_=package.contents()
            if automatic and connection['kind']=='desktop':raise ConnectorError('MANUAL_ONLY')
            account=self.vault.get('account',connection['account_id'])
            if not account or not connection.get('grant'):raise ConnectorError('AUTHORIZATION')
            if automatic and not connection['verified']:raise ConnectorError('AUTHORIZATION')
            validate_partitions(manifest,connection,self.vault.all('connector_connection'),self.vault.all('snapshot'))
            coverage_slots=slots(manifest,connection['scopes'])
            if key in self.active or any(a['account_id']==account['id'] and set(a.get('coverage_slots',a['scopes']))&coverage_slots for a in self.active.values()):
                raise ConnectorError('BUSY')
            if connection['kind']=='browser':self._drop_connection_previews(key)
            cancel=cancel or threading.Event()
            self.active[key]={'cancel':cancel,'adapter_id':connection['adapter_id'],'account_id':account['id'],'scopes':connection['scopes'],'coverage_slots':coverage_slots}
            stamp=now()
            job={**self.vault.get('connector_job',key,{}),'status':'running','last_attempt':stamp,'message':'正在读取并核对。'}
            job.pop('code',None);job.pop('finished_at',None)
            self.vault.put('connector_job',key,job)
        notice=None;baseline_context=None;cost_context=None;cost_heads=None;cost_manual=None
        try:
            from . import cost_pools
            cost_context=cost_pools.session(self.vault,package,manifest,connection)
            if cost_context:
                cost_heads=cost_pools.heads(self.vault,key)
                cost_manual=cost_pools.manual_state(self.vault,account['id'])
            baseline_context=self._baseline_context(connection,package,manifest,account)
            baseline_revision=None
            if baseline_context:
                from .baselines import current as baseline_current
                baseline_revision=baseline_current(self.vault,baseline_context).revision
            context=RunContext(connection_id=key,account_id=account['id'],method=connection['method'],scopes=connection['scopes'],config=connection['config'])
            grant=Authorization(**{**connection['grant'],'scopes':tuple(connection['grant']['scopes']),'operations':tuple(connection['grant']['operations'])})
            if connection['kind']=='mail' and connection.get('mail_profile')!=mailbox_binding(self.vault):
                raise ConnectorError('AUTHORIZATION')
            from .credentials import load as load_credentials
            from .checkpoints import session as checkpoint_session
            broker=broker or HostBroker(self.vault,data=data,credentials=load_credentials(self.vault,package,manifest,connection),
                checkpoint_session=checkpoint_session(package,manifest,connection,account),
                password=password or self.vault.get('secret','connector:'+key,{}).get('pdf_password',''),
                mail=connection['kind']=='mail',config=connection['config'],interactive=not automatic,navigation=grant.desktop_navigation,
                browser_package=package,browser_connection=connection if connection['kind']=='browser' else None,
                browser_sessions=self.browser_sessions,baseline_session=baseline_context)
            if connection['kind'] in ('desktop','browser') and not automatic and self.feedback:
                notice_options={'source_kind':'browser'} if connection['kind']=='browser' else {}
                notice=self.feedback(manifest.methods[connection['method']].label,platform=manifest.name,**notice_options)
            def progress(_id,label):
                self._progress(key,label)
                if notice:notice.update(label)
            output=run(package,grant,context,broker,cancel=cancel,progress=progress)
            if notice and connection['kind']=='browser':
                message='网页读取已结束，正在核对完整性；独立登录窗口已关闭。'
                self._progress(key,message);notice.update(message)
            result=verify(manifest,output,cancel=cancel)
            if cancel.is_set():raise ConnectorError('CANCELLED')
            fingerprint=digest(canonical([manifest.id,result.identity.kind,result.identity.value]))
            if baseline_context:
                record=baseline_current(self.vault,baseline_context)
                if record.revision!=baseline_revision:raise ConnectorError('CONFLICT')
                if result.identity.kind!='stable' or record.identity and record.identity!=fingerprint:raise ConnectorError('IDENTITY')
            namespace=manifest.methods[connection['method']].identity_namespace
            if connection.get('migration_credential_constraints',{}).get(namespace) and result.identity.kind!='stable':
                raise ConnectorError('IDENTITY')
            from .migration import check_identity
            check_identity(account,namespace,result.identity.value)
            self._identity(account,fingerprint,result.identity.kind,namespace=namespace,automatic=automatic)
            from .position_quotes import enrich as enrich_position_quotes
            enrich_position_quotes(self.vault,package,manifest,connection,result,output,broker,cancel=cancel)
            snapshots=[]
            from .cost_carry import describe as cost_carry_description
            from .representations import CAPABILITY,authority,describe as representation_description
            from .instrument_evidence import describe as instrument_description
            representation_binding=None
            if connection['kind']=='api' and CAPABILITY in manifest.required_host_capabilities and (any(s.representations or s.representation_prefixes for s in manifest.scopes.values()) or
                    any(b._quantity_groups for b in result.batches)):
                with self.lock,self.vault.transaction():
                    representation_binding=authority(self.vault,package,manifest,connection,fingerprint,namespace)
            for batch in sorted([*result.history,*result.batches],key=lambda b:b.as_of):
                raw=batch.model_dump(mode='json',exclude={'evidence','empty_evidence'})
                relations=representation_description(manifest,batch,representation_binding) if representation_binding else {}
                instruments=instrument_description(batch)
                positions={'position_reconstruction':batch._position_reconstruction} if batch._position_reconstruction else {}
                if batch._position_quotes:positions['position_quotes']=batch._position_quotes
                if batch._pooled_activity:
                    positions['pooled_activity']=batch._pooled_activity
                if cost_context and batch.scope in cost_context['activity']['scopes']:positions['pooled_authority']=cost_context['binding']
                raw.update(relations);raw.update(instruments);raw.update(positions)
                source_hash=digest(canonical(raw))
                snapshots.append(Snapshot(source='custom.'+manifest.id,platform_id=manifest.id,account_id=account['id'],
                    account=account['id'],partition_id=connection.get('partition_map',{}).get(batch.scope,batch.scope),
                    connection_id=key,method='connector',as_of=batch.as_of,
                    holdings=[Holding(**{**h.model_dump(mode='json',exclude={'reported_returns'}),
                        **({'cost':batch._position_reconstruction['remaining_costs'][h.market+':'+h.symbol]}
                            if h.market+':'+h.symbol in batch._position_reconstruction.get('remaining_costs',{}) else {}),
                        **batch._position_quotes.get('prices',{}).get(h.market+':'+h.symbol,{})},
                        quote_approved=False) for h in batch.holdings],liabilities=batch.liabilities,
                    warnings=batch.warnings,
                    source_hash=source_hash,adapter={'id':manifest.id,'protocol':3,'version':manifest.version,'digest':package.digest},
                    summary={'kind':batch.kind,'connector_scope':batch.scope,'connector_scope_label':manifest.scopes[batch.scope].label,
                        'totals':batch.totals,'account_fingerprint':fingerprint,'acquired_at':stamp,
                        'identity_namespace':namespace,'identity_kind':result.identity.kind,
                        **coverage_description(manifest,batch),
                        **({'coverage_account_id':account['id']} if 'connector_holding_ids_by_partition' in account else {}),
                        **cost_carry_description(manifest,batch,output.receipts),
                        **relations,
                        **instruments,
                        **positions,
                        'timestamp_kind':batch.timestamp_kind,'valuation':'quantity' if batch.kind=='quantity' else batch.valuation,'provider':manifest.name,
                        'statement_activity':batch.cost_activity.model_dump(mode='json') if batch.cost_activity else None,
                        **({'reported_totals':{**batch.reported_totals.model_dump(),'provider':manifest.name}} if batch.reported_totals else {}),
                        'reported_returns':{h.market+':'+h.symbol:{**h.reported_returns.model_dump(),'provider':manifest.name}
                            for h in batch.holdings if h.reported_returns}}))
            with self.lock,self.vault.transaction():
                if cancel.is_set():raise ConnectorError('CANCELLED')
                from ..identities import holding_aliases
                for snapshot in snapshots:
                    aliases=holding_aliases(snapshot.model_dump(mode='json'),account)
                    if aliases:snapshot.summary['holding_ids']=aliases
                latest_snapshots(self.vault)
                cost_report=None
                if cost_context:
                    cost_deadline=min(output.deadline or float('inf'),time.monotonic()+30)
                    def cost_budget():
                        if cancel.is_set():raise ConnectorError('CANCELLED')
                        if time.monotonic()>=cost_deadline:raise ConnectorError('TIMEOUT')
                    if cost_pools.manual_state(self.vault,account['id'])!=cost_manual:raise ConnectorError('CONFLICT')
                    cost_report=cost_pools.prepare(self.vault,cost_context,fingerprint,snapshots,cost_heads,budget=cost_budget)
                expected={s.partition_id:self.vault.get('current',current_key(s.model_dump()),{}).get('id') for s in snapshots}
                parsed={'connection':connection,'account_revision':revision(account),'package_digest':package.digest,'started_at':stamp,
                    'fingerprint':fingerprint,'identity_kind':result.identity.kind,'identity_namespace':namespace,
                    'snapshots':snapshots,'expected_current':expected,'baseline_revision':baseline_revision}
                if cost_report:parsed.update(cost_report=cost_report,cost_heads=cost_heads,cost_manual=cost_manual)
                browser=getattr(broker,'browser',None)
                if connection['kind']=='browser':
                    if browser is None or browser.stage is None:raise ConnectorError('EVIDENCE')
                    parsed['browser_stage']=browser.stage
                parsed['coverage_heads']=self._coverage_heads(account['id'],coverage_slots)
                public={'snapshots':[s.model_dump(mode='json') for s in snapshots],'account_name':account['name'],
                    'identity_kind':result.identity.kind,'automatic_allowed':result.identity.kind=='stable' and connection['kind'] not in ('file','desktop'),'protocol_version':3}
                if cost_report:public['cost_report']=cost_report.model_dump(mode='json',exclude={'binding'})
                if result.identity.kind=='weak':
                    # A temporary display hint makes manual account review
                    # possible after the bounded source window has closed.
                    # Stable identifiers stay private; hints are not snapshots.
                    public['identity_hint']=result.identity.value
                if connection['kind']=='browser':
                    public['browser_session_available']=browser.stage.authority.policy is not None
                public['previous']=[self.vault.get('current',current_key(s.model_dump()),{}) for s in snapshots]
                latest={}
                for value in [*public['previous'],*public['snapshots']]:
                    if value:
                        scope=value['partition_id'];stamp_value=datetime.fromisoformat(value['as_of'])
                        latest[scope]=max(latest.get(scope,stamp_value),stamp_value)
                for value in public['snapshots']:
                    value['historical']=datetime.fromisoformat(value['as_of'])<latest[value['partition_id']]
                job.update(status='preview',message='读取完成，请核对后确认入账。',finished_at=now())
                self.vault.put('connector_job',key,job)
                preview=self._preview('import',parsed,public)
                if notice:
                    message='读取与核对完成，请返回持仓簿确认预览；尚未保存。'
                    if connection['kind']=='browser':message='独立登录窗口已关闭，无需继续等待扫码。请返回持仓簿核对预览并确认保存；本次尚未保存。'
                    notice.finish('ready',message)
                return preview
        except Exception as exc:
            browser=getattr(broker,'browser',None)
            if browser:browser.discard()
            code=exc.code if isinstance(exc,ConnectorError) else 'OUTPUT'
            error=ConnectorError(code,start_page=manifest.methods[connection['method']].start_page,
                http_reason=exc.http_reason if isinstance(exc,ConnectorError) else '',
                desktop_reason=exc.desktop_reason if isinstance(exc,ConnectorError) else '',
                desktop_stage=exc.desktop_stage if isinstance(exc,ConnectorError) else '',
                desktop_fault=exc.desktop_fault if isinstance(exc,ConnectorError) else '')
            with self.lock,self.vault.transaction():
                if connection['kind']=='browser' and code=='LOGIN_REQUIRED':
                    current=self.vault.get('connector_connection',key)
                    if current and current['revision']==connection['revision']:
                        self.browser_sessions.invalidate(key)
                        current['pending_schedule']=current.get('pending_schedule',current['schedule'])
                        current.update(verified=False,revision=secrets.token_hex(16),schedule=Schedule().model_dump())
                        self.vault.put('connector_connection',key,current)
                if automatic and baseline_context and code in ('BASELINE','IDENTITY'):
                    current=self.vault.get('connector_connection',key)
                    if current and current['revision']==connection['revision']:self._baseline_changed(current)
                job.update(status='error',code=code,message=str(error),finished_at=now())
                self.vault.put('connector_job',key,job)
                self._record_run(connection,package,job)
            if notice:
                message=str(error)
                if connection['kind']=='browser':
                    message+=(' 独立登录窗口已关闭。' if getattr(browser,'closed',False) else ' 请关闭仍在显示的独立登录窗口。')+'本次未保存，请返回持仓簿处理。'
                notice.finish('cancelled' if code=='CANCELLED' else 'error',message)
            raise error from None
        finally:
            with self.lock:self.active.pop(key,None)

    def _progress(self,key,label):
        with self.vault.transaction():
            job=self.vault.get('connector_job',key,{})
            self.vault.put('connector_job',key,{**job,'message':label})

    def _coverage_heads(self,account,covered):
        from .coverage import account_scope
        return sorted(s['id'] for s in self.vault.all('current') if account_scope(s)==account
            and set(s.get('summary',{}).get('coverage_units') or [s.get('partition_id','holdings')])&set(covered))

    def _identity(self,account,fingerprint,kind,*,automatic,namespace='account'):
        if kind=='weak':
            if automatic:raise ConnectorError('IDENTITY')
            # A weak label is never used to merge distinct local accounts.
            return
        def bound(a):return a.get('connector_identities',{}).get(namespace) or (a.get('connector_identity') if namespace=='account' else None)
        if bound(account) and bound(account)!=fingerprint:
            raise ConnectorError('IDENTITY')
        if any(a['id']!=account['id'] and a['platform_id']==account['platform_id'] and bound(a)==fingerprint for a in self.vault.all('account')):
            raise ConnectorError('IDENTITY')

    def commit(self,token,*,automatic=False,approve_quotes=False,save_browser_session=False):
        self.available()
        with self.lock,self.vault.transaction():
            parsed=self._take(token,'import');old=parsed['connection'];connection=self.connection(old['id'])
            if automatic and connection['kind']=='desktop':raise ConnectorError('MANUAL_ONLY')
            stage=parsed.get('browser_stage')
            if stage and stage.automatic!=automatic:raise ConnectorError('AUTHORIZATION')
            package=self.load(connection['adapter_id']);account=self.vault.get('account',connection['account_id'])
            if (connection['revision']!=old['revision'] or package.digest!=parsed['package_digest'] or not account or
                    revision(account)!=parsed['account_revision']):raise ConnectorError('CONFLICT')
            if connection['kind']=='mail' and connection.get('mail_profile')!=mailbox_binding(self.vault):
                raise ConnectorError('CONFLICT')
            if automatic and not connection['verified']:raise ConnectorError('AUTHORIZATION')
            self._identity(account,parsed['fingerprint'],parsed['identity_kind'],namespace=parsed['identity_namespace'],automatic=automatic)
            manifest,_=package.contents()
            validate_partitions(manifest,connection,self.vault.all('connector_connection'),self.vault.all('snapshot'))
            if parsed.get('cost_report'):
                from . import cost_pools
                if (cost_pools.heads(self.vault,connection['id'])!=parsed['cost_heads'] or
                        cost_pools.manual_state(self.vault,account['id'])!=parsed['cost_manual']):raise ConnectorError('CONFLICT')
            if parsed.get('baseline_revision'):
                from .baselines import bind
                bind(self.vault,self._baseline_context(connection,package,manifest,account),parsed['baseline_revision'],parsed['fingerprint'])
            if parsed['coverage_heads']!=self._coverage_heads(account['id'],slots(manifest,connection['scopes'])):
                raise ConnectorError('CONFLICT')
            for snap in parsed['snapshots']:
                current=self.vault.get('current',current_key(snap.model_dump()),{})
                if current.get('id')!=parsed['expected_current'][snap.partition_id]:raise ConnectorError('CONFLICT')
            with self.browser_sessions.committing(parsed.get('browser_stage'),retain=save_browser_session):
                saved=[]
                for snap in parsed['snapshots']:
                    from ..identities import stable
                    for holding in snap.holdings:
                        if (approve_quotes and not automatic and snap.summary.get('valuation')!='source'
                                and holding.market in ('crypto','us_stock','cn_fund')):
                            self.vault.put('quote_approval',stable('quote',snap.account_id,holding.market,holding.symbol),
                                {'account_id':snap.account_id,'market':holding.market,'symbol':holding.symbol})
                        holding.quote_approved=bool(self.vault.get('quote_approval',stable('quote',snap.account_id,holding.market,holding.symbol)))
                    # Equal source timestamps resolve in commit order, not fetch order.
                    snap.fetched_at=now()
                    saved.append(save_snapshot(self.vault,snap))
                if not automatic:
                    from .visibility import restore_confirmed
                    restore_confirmed(self.vault,saved,before=parsed['started_at'])
                if parsed.get('cost_report'):
                    cost_pools.commit(self.vault,parsed['cost_report'],saved,parsed['cost_heads'])
                account=self.vault.get('account',account['id'])
                if parsed['identity_kind']=='stable':
                    account.setdefault('connector_identities',{})[parsed['identity_namespace']]=parsed['fingerprint']
                    if parsed['identity_namespace']=='account':account['connector_identity']=parsed['fingerprint']
                    connection.get('migration_credential_constraints',{}).pop(parsed['identity_namespace'],None)
                    if not connection.get('migration_credential_constraints'):connection.pop('migration_credential_constraints',None)
                self.vault.put('account',account['id'],account)
                connection.update(verified=True,identity_kind=parsed['identity_kind'],revision=secrets.token_hex(16))
                self.vault.put('connector_connection',connection['id'],connection)
                job=self.vault.get('connector_job',connection['id'],{})
                job.update(status='success',last_success=now(),finished_at=now(),message='持仓已核对并保存。')
                job.pop('code',None)
                self.vault.put('connector_job',connection['id'],job);self._record_run(connection,package,job)
            if parsed.get('browser_stage'):parsed['browser_stage'].storage=None
            del self.previews[token]
            return {'ok':True,'saved':saved}

    def cost_reports(self):
        if not self.enabled:return []
        from .cost_pools import REPORT,Report,describe
        result=[]
        with self.lock,self.vault.transaction():
            for value in self.vault.all(REPORT):
                report=Report.model_validate(value);connection=self.vault.get('connector_connection',report.connection_id)
                item=describe(self.vault,report)
                item['connection_revision']=connection['revision'] if connection else None
                valid=False;refresh=False
                item['retired']=retired_method(report.adapter_id,report.method)
                if connection and not item['retired']:
                    try:
                        from .cost_pools import session
                        package=self.load(connection['adapter_id']);manifest,_=package.contents()
                        context=session(self.vault,package,manifest,connection)
                        refresh=bool(context)
                        valid=bool(context and context['binding']==report.binding)
                    except ConnectorError:pass
                item['stale']=item['stale'] or not valid
                item['can_refresh']=refresh
                result.append(item)
        return result

    def confirm_cost(self,key,body):
        from . import cost_pools
        with self.lock,self.vault.transaction():
            connection=self.connection(key)
            if key in self.active:raise ConnectorError('BUSY')
            package=self.load(connection['adapter_id']);manifest,_=package.contents()
            context=cost_pools.session(self.vault,package,manifest,connection)
            if context is None:raise ConnectorError('AUTHORIZATION')
            cost_pools.confirm(self.vault,context,body)
            self._drop_connection_previews(key)
        return {'ok':True}

    def _record_run(self,connection,package,job):
        manifest,_=package.contents();ident=secrets.token_hex(16)
        account=self.vault.get('account',connection['account_id'],{})
        name=' · '.join((manifest.name,account.get('name') or '账户',manifest.methods[connection['method']].label))
        self.vault.put('import_run',ident,{'id':ident,'connection_id':connection['id'],'adapter':{
            'id':manifest.id,'version':manifest.version,'digest':package.digest,'protocol':3},'at':now(),
            'account_id':connection['account_id'],'method':connection['method'],'scopes':list(connection['scopes']),
            'display_name':name,
            'status':job['status'],'message':job['message'],'code':job.get('code')})

    def cancel(self,key):
        with self.lock:
            active=self.active.get(key)
            if active:active['cancel'].set()
            self._drop_connection_previews(key)
        return {'cancelled':bool(active)}

    def schedule(self,key,schedule,expected):
        with self.lock,self.vault.transaction():
            connection=self.connection(key);package=self.load(connection['adapter_id'])
            if connection['revision']!=expected:raise ConnectorError('CONFLICT')
            if schedule.mode!='off' and connection['kind']=='desktop':raise ConnectorError('MANUAL_ONLY')
            if schedule.mode!='off' and (not connection['verified'] or connection.get('identity_kind')!='stable' or connection['kind']=='file'):
                raise ConnectorError('AUTHORIZATION')
            if schedule.mode!='off':
                manifest,_=package.contents()
                validate_partitions(manifest,connection,self.vault.all('connector_connection'),self.vault.all('snapshot'))
                baseline_context=self._baseline_context(connection)
                if baseline_context:
                    from .baselines import current
                    current(self.vault,baseline_context)
            if schedule.mode!='off' and connection['kind']=='browser':
                from .browser_sessions import authority
                if authority(self.load(connection['adapter_id']),connection).policy and not self._browser_session_ready(connection):
                    raise ConnectorError('LOGIN_REQUIRED')
            connection['schedule']=schedule.model_dump();connection['revision']=secrets.token_hex(16)
            connection.pop('pending_schedule',None)
            self.vault.put('connector_connection',key,connection)
            job=self.vault.get('connector_job',key,{})
            job['next_run']=next_run(schedule,datetime.now(timezone.utc)).isoformat() if schedule.mode!='off' else None
            self.vault.put('connector_job',key,job)
            return {'ok':True}

    def scheduled_run(self,key):
        with self.lock:
            connection=self.connection(key)
            if connection['kind']=='desktop':
                self._pause_desktop_plan(connection)
                return
        try:
            preview=self.preview(key,automatic=True)
            self.commit(preview['preview_id'],automatic=True)
        except ConnectorError as exc:
            with self.vault.transaction():
                if self.vault.get('connector_connection',key):
                    job=self.vault.get('connector_job',key,{})
                    if exc.code!='BUSY' and job.get('status')!='error':
                        job.update(status='error',code=exc.code,message=str(exc),finished_at=now())
                        self.vault.put('connector_job',key,job)
                        c=self.connection(key)
                        try:self._record_run(c,self.load(c['adapter_id']),job)
                        except ConnectorError:pass
        finally:
            with self.lock,self.vault.transaction():
                c=self.vault.get('connector_connection',key)
                if c:
                    job=self.vault.get('connector_job',key,{})
                    schedule=Schedule.model_validate(c['schedule'])
                    job['next_run']=next_run(schedule,datetime.now(timezone.utc)).isoformat() if schedule.mode!='off' else None
                    self.vault.put('connector_job',key,job)

    def tick(self):
        self.browser_sessions.expire_stages()
        if not self.enabled:return
        with self.lock:
            for c in self.vault.all('connector_connection'):
                if retired_method(c['adapter_id'],c['method']):
                    self._retire_connection(c)
                    continue
                if c['kind']=='desktop':
                    self._pause_desktop_plan(c)
                    continue
                package=self.vault.get('connector_package',c['adapter_id'],{})
                if c['schedule']['mode']=='off' or not c['verified'] or not package.get('enabled') or c['id'] in self.active:continue
                state=self.vault.get('connector_job',c['id'],{})
                due=state.get('next_run')
                if due and datetime.fromisoformat(due)<=datetime.now(timezone.utc):
                    # Move the deadline before dispatch so repeated ticks cannot
                    # enqueue the same connection before its worker acquires a lock.
                    state['next_run']=next_run(Schedule.model_validate(c['schedule']),datetime.now(timezone.utc)).isoformat()
                    self.vault.put('connector_job',c['id'],state)
                    if not c['schedule'].get('catch_up',True) and datetime.fromisoformat(due)<self.started_at:
                        continue
                    threading.Thread(target=self.scheduled_run,args=(c['id'],),daemon=True).start()
                elif not due:
                    state['next_run']=next_run(Schedule.model_validate(c['schedule']),datetime.now(timezone.utc)).isoformat()
                    self.vault.put('connector_job',c['id'],state)

    def local_data(self,ident):
        from ..adapter_cleanup import cleanup_scope
        with self.vault.transaction():
            return cleanup_scope(self.vault,ident,self.vault.all('snapshot'))['local_data']

    def close(self):
        with self.lock:
            for active in self.active.values():active['cancel'].set()
            for key in {v['value']['connection']['id'] for v in self.previews.values() if v['kind']=='import'}:
                self._drop_connection_previews(key)
            self.browser_sessions.close()
            if self.feedback:self.feedback.close()
