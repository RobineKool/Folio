"""One-time mapping of protocol 2 Bybit records; never a live API driver."""
import copy
import secrets

from ..adapters.package import canonical,digest
from ..models import Schedule,now
from .credentials import binding
from .errors import ConnectorError
from .http import HttpSpec

IDENT='org.folio.bybit.accounts'
LEGACY_SCOPES=frozenset({'fund','unified','earn_flexible','earn_onchain'})
SERVICE='bybit.international.mainnet'


def prepare(vault,package):
    from ..adapters.archive_registry import official_key,ArchiveRegistry as Registry
    manifest,_=package.contents()
    old=vault.get('adapter',IDENT)
    accounts=[a for a in vault.all('account') if a['platform_id']==IDENT]
    connections=[c for c in vault.all('adapter_connection') if c['adapter_id']==IDENT]
    if not old and not accounts and not connections:return None
    ids={a['id'] for a in accounts}
    snapshots=[s for s in vault.all('snapshot') if s.get('platform_id')==IDENT or s.get('account_id') in ids]
    if (not old or old['publisher']!=package.publisher or package.publisher!=official_key()
            or old['manifest'].get('protocol_version')!=2 or
            any(c['account_id'] not in ids for c in connections) or
            any(s.get('account_id') not in ids for s in snapshots) or
            'api' not in manifest.methods or manifest.methods['api'].kind!='api' or manifest.methods['api'].identity_namespace!='account' or
            not LEGACY_SCOPES<=set(manifest.methods['api'].scopes) or
            any(k not in manifest.scopes or manifest.scopes[k].kind!='quantity'
                or manifest.scopes[k].identity_partition not in (None,k)
                or (manifest.scopes[k].covers or [k])!=[k] for k in LEGACY_SCOPES)):
        raise ConnectorError('MIGRATION')
    try:
        policy=Registry(vault).policy(old['manifest']['api_policy'],old['manifest']['api_policy_hash'])
        if policy['service']!=SERVICE or policy['origin']!='https://api.bybit.com' or policy['auth']['kind']!='bybit_v5_hmac':
            raise ValueError('Different credential purpose')
        # Credential inheritance is permitted only for the same publisher,
        # endpoint, verb, fixed parameters and key/secret use as the pinned old
        # signed policy. No raw response, token or credential goes to the guest.
        inherit = True
        for name in manifest.methods['api'].operations:
            operation = manifest.operations[name]
            if name not in policy['operations']:
                # A new endpoint cannot inherit an old credential envelope.
                inherit = False
                continue
            spec=HttpSpec.model_validate(operation.spec);previous=policy['operations'][name]
            if (spec.origin!=policy['origin'] or spec.path!=previous['path'] or spec.method!=previous['method']
                    or spec.constants!=previous.get('constants',{}) or spec.encoding!='query'):
                raise ValueError('Different endpoint')
            if previous.get('public'):
                if spec.auth.kind!='none':raise ValueError('Public endpoint received key')
            elif (spec.auth.kind!='hmac_sha256' or spec.auth.key!='api_key' or spec.auth.secret!='api_secret'
                    or spec.auth.key_header!='X-BAPI-API-KEY'):
                raise ValueError('Different authentication')
    except Exception:raise ConnectorError('MIGRATION') from None
    state={'adapter':old,'platform':vault.get('platform',IDENT),'accounts':accounts,'connections':connections,
        'snapshots':snapshots,'policy':policy,'inherit_credentials':inherit,
        'jobs':{c['id']:vault.get('adapter_job',c['id'],{}) for c in connections},
        'secrets':{c['id']:vault.get('secret','adapter:'+c['id'],{}) for c in connections}}
    drafts=[]
    for c in connections:
        account=next(a for a in accounts if a['id']==c['account_id'])
        mapping=c.get('partition_map',{})
        if (c['kind']!='api' or c.get('parameters') or not mapping or set(mapping)-LEGACY_SCOPES
                or len(set(mapping.values()))!=len(mapping) or set(mapping.values())-set(account['partitions'])
                or vault.get('connector_connection',c['id'])):
            raise ConnectorError('MIGRATION')
        drafts.append({'id':c['id'],'adapter_id':IDENT,'account_id':c['account_id'],'method':'api','kind':'api',
            'scopes':list(mapping),'partition_map':mapping,'config':{},'migration_source':c['id'],
            'pending_schedule':Schedule.model_validate(c.get('pending_schedule') or c.get('schedule') or {}).model_dump()})
    public={'accounts':len(accounts),'connections':len(drafts),'snapshots':len(snapshots),
        'scheduled':sum(c['pending_schedule']['mode']!='off' for c in drafts),'previous_version':old['manifest']['version']}
    return {'revision':digest(canonical(state)),'state':state,'drafts':drafts,'public':public}


def apply(vault,package,plan,checkpoint):
    manifest,_=package.contents();state=plan['state']
    for original in state['accounts']:
        account=copy.deepcopy(original)
        if account.get('fingerprint'):
            account.setdefault('connector_identity_constraints',{})['account']=[{
                'canonical_prefix':[SERVICE],'expected':account['fingerprint']}]
        account['partitions']=list(dict.fromkeys([*account['partitions'],*manifest.scopes]))
        vault.put('account',account['id'],account)
    for draft in plan['drafts']:
        c=copy.deepcopy(draft)
        c.update(verified=False,grant=None,schedule=Schedule().model_dump(),revision=secrets.token_hex(16))
        vault.put('connector_connection',c['id'],c)
        previous=state['secrets'][c['id']]
        if previous and state['inherit_credentials']:
            if set(previous)!={'api_key','api_secret'} or any(not isinstance(v,str) or not v for v in previous.values()):
                raise ConnectorError('MIGRATION')
            vault.put('secret','connector:'+c['id'],{'api':{'binding':binding(package,manifest,c),'values':previous}})
        success=state['jobs'][c['id']].get('last_success')
        vault.put('connector_job',c['id'],{'status':'review_required','message':('连接已迁移，请重新授权并核对。原计划尚未恢复。' if state['inherit_credentials']
                        else '请求范围已变更，请重新填写凭证并核对授权。原计划尚未恢复。'),
            **({'last_success':success} if success else {})})
        vault.delete('secret','adapter:'+c['id']);vault.delete('adapter_connection',c['id']);vault.delete('adapter_job',c['id'])
    old=copy.deepcopy(state['adapter']);old.update(enabled=False,migrated_to=3,revision=secrets.token_hex(16))
    vault.put('adapter',IDENT,old)
    vault.put('meta','connector-migration:'+IDENT,{'at':now(),'checkpoint':checkpoint,
        'publisher':package.publisher,'digest':package.digest,**plan['public']})
