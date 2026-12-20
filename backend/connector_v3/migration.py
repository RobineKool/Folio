"""Explicit legacy mappings. No mapping here participates in normal execution.

Preparing is read-only. Applying runs under the installation transaction, after
an encrypted checkpoint and a second revision/busy check. Financial values,
snapshot IDs, account IDs and manual override records are not replaced.
"""
import copy
import secrets
from datetime import datetime
from types import SimpleNamespace

from ..adapters.package import canonical,digest
from ..identities import stable
from ..models import Schedule,now
from .errors import ConnectorError
from .coverage import describe


USMART='org.folio.usmart'
NATIVE={'usmart_desktop':('desktop_stocks','desktop_us_equities'),
        'usmart_desktop_cash':('desktop_cash','desktop_usd_cash')}


# Read-only history. These archived presets must never become executable again.
RETIRED_METHODS = frozenset({('org.folio.binance', 'costs')})


def _constraint(prefix,expected,length=64):
    return {'prefix':prefix,'expected':expected,'length':length}


def check_identity(account,namespace,value):
    """Only digest recipes persisted by the host migration can constrain a bind."""
    for rule in account.get('connector_identity_constraints',{}).get(namespace,[]):
        actual=(digest(canonical([*rule['canonical_prefix'],value])) if 'canonical_prefix' in rule
            else digest((rule['prefix']+value).encode())[:rule['length']])
        if not secrets.compare_digest(actual,rule['expected']):raise ConnectorError('IDENTITY')


def _state(vault,ident):
    accounts=[a for a in vault.all('account') if a['platform_id']=='usmart']
    ids={a['id'] for a in accounts}
    snapshots=[s for s in vault.all('snapshot') if s.get('account_id') in ids or s.get('platform_id')=='usmart']
    if any(s.get('account_id') not in ids for s in snapshots):raise ConnectorError('MIGRATION')
    connections=[c for c in vault.all('adapter_connection') if c['adapter_id']==ident]
    if any(c['account_id'] not in ids for c in connections):raise ConnectorError('MIGRATION')
    return {'adapter':vault.get('adapter',ident),'platform':vault.get('platform','usmart'),
        'accounts':accounts,'snapshots':snapshots,'connections':connections,
        'config':{s:vault.get('config',s) for s in (*NATIVE,'usmart_mail')},
        'jobs':{**{s:vault.get('job',s,{}) for s in (*NATIVE,'usmart_mail')},
            **{c['id']:vault.get('adapter_job',c['id'],{}) for c in connections}},
        'secrets':{s:vault.get('secret',s) for s in (*NATIVE, *('adapter:'+c['id'] for c in connections))},
        'pdf_password':vault.get('secret','mail',{}).get('pdf_password','')}


def prepare(vault,package,*,choices=None):
    manifest,_=package.contents()
    if vault.get('connector_package',manifest.id):return None
    if manifest.id=='org.folio.binance':
        from .migration_binance import prepare
        return prepare(vault,package,choices=choices)
    if choices:raise ConnectorError('INPUT')
    if manifest.id=='org.folio.bybit.accounts':
        from .migration_bybit import prepare
        return prepare(vault,package)
    if manifest.id=='org.folio.licaitong':
        from .migration_licaitong import prepare
        return prepare(vault,package)
    old=vault.get('adapter',manifest.id)
    if manifest.id!=USMART:
        if old:raise ConnectorError('MIGRATION')
        return None
    state=_state(vault,manifest.id)
    if not old and not state['accounts']:return None
    from ..adapters.archive_registry import official_key
    if package.publisher!=official_key() or (old and old['publisher']!=package.publisher):
        raise ConnectorError('MIGRATION')
    expected={'desktop_stocks':('desktop','desktop_us_equities','client'),
        'desktop_cash':('desktop','desktop_usd_cash','client'),
        'file':('file','holdings','statement'),'mail':('mail','holdings','statement')}
    if any(k not in manifest.methods or (manifest.methods[k].kind,manifest.methods[k].scopes,
            manifest.methods[k].identity_namespace)!=(kind,[scope],namespace)
            for k,(kind,scope,namespace) in expected.items()):
        raise ConnectorError('MIGRATION')
    if set(manifest.coverage)!={'us_equities','usd_cash','statement_other'}:raise ConnectorError('MIGRATION')
    drafts=[];constraints={a['id']:{} for a in state['accounts']}
    def draft(key,account,method,partition,schedule,password='',origin=''):
        if vault.get('connector_connection',key) or any(c['id']==key for c in drafts):raise ConnectorError('MIGRATION')
        drafts.append({'id':key,'adapter_id':manifest.id,'account_id':account,'method':method,
            'kind':manifest.methods[method].kind,'scopes':manifest.methods[method].scopes,
            'partition_map':{manifest.methods[method].scopes[0]:partition},'config':{},
            'pending_schedule':Schedule.model_validate(schedule or {}).model_dump(),
            'password':password,'migration_source':origin})
    accounts={a['id']:a for a in state['accounts']}
    for a in accounts.values():
        rules=[]
        if a.get('fingerprint'):rules.append(_constraint('usmart:',a['fingerprint']))
        label=a.get('legacy_account','')
        if a.get('legacy_source')=='usmart' and label.startswith('盈立 SG · '):
            suffix=label.removeprefix('盈立 SG · ')
            if len(suffix)!=8:raise ConnectorError('MIGRATION')
            rules.append(_constraint('',suffix,8))
        if rules:constraints[a['id']]['statement']=rules
    for source,(method,partition) in NATIVE.items():
        secret=state['secrets'][source]
        if not secret:continue
        account=secret.get('account_id')
        if account not in accounts or not secret.get('identity_hash'):raise ConnectorError('MIGRATION')
        rule=_constraint('usmart-sg-desktop:',secret['identity_hash'])
        rules=constraints[account].setdefault('client',[])
        if rule not in rules:rules.append(rule)
        if len(rules)>1:raise ConnectorError('MIGRATION')
        draft(stable('connector-migration',manifest.id,source),account,method,partition,
            (state['config'][source] or {}).get('pending_schedule') or (state['config'][source] or {}).get('schedule'),origin=source)
    for c in state['connections']:
        method={'file_pdf':'file','mail':'mail'}.get(c['kind'])
        if not method or c.get('partition_map') or c.get('parameters'):raise ConnectorError('MIGRATION')
        if c['partition_id'] not in accounts[c['account_id']]['partitions']:raise ConnectorError('MIGRATION')
        draft(c['id'],c['account_id'],method,c['partition_id'],c.get('pending_schedule') or c.get('schedule'),
            (state['secrets']['adapter:'+c['id']] or {}).get('pdf_password',''),origin=c['id'])
    mail=state['config']['usmart_mail'] or {}
    if mail.get('expected_account'):
        candidates=[a for a in accounts.values() if mail['expected_account'] in (a.get('legacy_account'),a['name'])]
        if len(candidates)!=1:raise ConnectorError('MIGRATION')
        draft(stable('connector-migration',manifest.id,'usmart_mail'),candidates[0]['id'],'mail','holdings',
            mail.get('pending_schedule') or mail.get('schedule'),state['pdf_password'],origin='usmart_mail')
    # Materialize mapped copies before creating a checkpoint or changing records.
    snapshots=[map_snapshot(s,manifest) for s in state['snapshots']]
    public={'accounts':len(accounts),'connections':len(drafts),'snapshots':len(snapshots),
        'scheduled':sum(d['pending_schedule']['mode']!='off' for d in drafts),
        'previous_version':old['manifest']['version'] if old else None}
    return {'revision':digest(canonical(state)),'state':state,'drafts':drafts,'constraints':constraints,
        'snapshots':snapshots,'public':public}


def map_snapshot(original,manifest):
    from ..portfolio import holding_id
    from ..instruments import identify
    snap=copy.deepcopy(original)
    partition=snap.get('partition_id','holdings')
    if snap['source']!='usmart':raise ConnectorError('MIGRATION')
    if snap.get('method')=='desktop':
        scopes={'desktop_us_equities':['desktop_us_equities'],'desktop_usd_cash':['desktop_usd_cash'],
                'desktop_us_stocks':['desktop_us_equities','desktop_usd_cash']}
        if partition not in scopes:raise ConnectorError('MIGRATION')
        selected=scopes[partition]
    else:selected=['holdings']
    ids={}
    for h,old in zip(snap['holdings'],original['holdings']):
        inferred=identify('usmart',{**h,'quote_approved':True})['market']
        h['market']=h.get('market') or (inferred if inferred!='none' else '')
        ids[h['market']+':'+h['symbol']]=holding_id(original,old)
    # These are already stored legacy records, not newly acquired evidence.
    # Classify their coverage without reinterpreting financial fields or claiming
    # that old data passed the new protocol's acquisition proof.
    full=SimpleNamespace(scope='holdings',holdings=[SimpleNamespace(**h) for h in snap['holdings']],
        liabilities=snap.get('liabilities',{}))
    metadata=describe(manifest,full)
    covered={u for scope in selected for u in manifest.scopes[scope].covers}
    if any(data['holdings'] or data['liabilities'] for u,data in metadata['coverage_units'].items() if u not in covered):
        raise ConnectorError('MIGRATION')
    metadata['coverage_units']={k:v for k,v in metadata['coverage_units'].items() if k in covered}
    if snap.get('method')=='desktop':
        # Rebinding the connection removes legacy reader dispatch. Preserve its
        # source-valuation semantics explicitly, including reported P&L, so cached
        # market quotes cannot silently revalue the migrated history.
        reported=copy.deepcopy(snap.get('summary',{}).get('reported_returns',{}))
        for h in snap['holdings']:
            if h['symbol'] in reported:
                reported[h['market']+':'+h['symbol']]=copy.deepcopy(reported[h['symbol']])
        metadata.update(valuation='source',provider=manifest.name,reported_returns=reported)
    snap['platform_id']=manifest.id
    snap['summary']={**snap.get('summary',{}),**metadata,'migrated_coverage':True,'holding_ids':ids}
    return snap


def apply(vault,package,plan,checkpoint):
    """Caller holds vault lock/transaction and revalidated the prepared state."""
    manifest,_=package.contents()
    if manifest.id=='org.folio.binance':
        from .migration_binance import apply
        return apply(vault,package,plan,checkpoint)
    if manifest.id=='org.folio.bybit.accounts':
        from .migration_bybit import apply
        return apply(vault,package,plan,checkpoint)
    if manifest.id=='org.folio.licaitong':
        from .migration_licaitong import apply
        return apply(vault,package,plan,checkpoint)
    aliases={}
    connections={d['migration_source']:d['id'] for d in plan['drafts']}
    for snap in sorted(plan['snapshots'],key=lambda s:(datetime.fromisoformat(s['as_of']),datetime.fromisoformat(s['fetched_at']))):
        aliases.setdefault(snap['account_id'],{}).update(snap['summary']['holding_ids'])
        if snap.get('connection_id') in connections:
            snap['summary']['legacy_connection_id']=snap['connection_id']
            snap['connection_id']=connections[snap['connection_id']]
        vault.put('snapshot',snap['id'],snap)
    for account in plan['state']['accounts']:
        account=copy.deepcopy(account)
        account.update(platform_id=manifest.id,connector_identity_constraints=plan['constraints'][account['id']],
            connector_holding_ids=aliases.get(account['id'],{}))
        account['partitions']=list(dict.fromkeys([*account['partitions'],*manifest.scopes]))
        vault.put('account',account['id'],account)
    for draft in plan['drafts']:
        c={k:v for k,v in draft.items() if k!='password'}
        c.update(verified=False,grant=None,schedule=Schedule().model_dump(),revision=secrets.token_hex(16))
        vault.put('connector_connection',c['id'],c)
        if draft['password']:vault.put('secret','connector:'+c['id'],{'pdf_password':draft['password']})
        previous_success=plan['state']['jobs'].get(draft['migration_source'],{}).get('last_success')
        vault.put('connector_job',c['id'],{'status':'review_required','message':'连接已迁移，请重新授权并核对；原计划尚未恢复。',
            **({'last_success':previous_success} if previous_success else {})})
    for c in plan['state']['connections']:
        vault.delete('adapter_connection',c['id']);vault.delete('secret','adapter:'+c['id'])
        vault.delete('adapter_job',c['id'])
    for source,config in plan['state']['config'].items():
        if config:
            config=copy.deepcopy(config);config['schedule']=Schedule().model_dump()
            config['migrated_to']=manifest.id
            vault.put('config',source,config)
        if source in NATIVE:vault.delete('secret',source)
        if vault.get('job',source):
            vault.put('job',source,{'status':'migrated','message':'已迁移至适配包连接，旧任务停止。'})
    if any(d['migration_source']=='usmart_mail' for d in plan['drafts']):
        mail=vault.get('secret','mail',{});mail.pop('pdf_password',None);vault.put('secret','mail',mail)
    old=plan['state']['adapter']
    if old:
        old=copy.deepcopy(old);old.update(enabled=False,migrated_to=3,revision=secrets.token_hex(16))
        vault.put('adapter',manifest.id,old)
    if plan['state']['platform']:
        platform=copy.deepcopy(plan['state']['platform']);platform.update(id=manifest.id,adapter_id=manifest.id)
        vault.put('platform',manifest.id,platform);vault.delete('platform','usmart')
    vault.put('meta','connector-migration:'+manifest.id,{'at':now(),'checkpoint':checkpoint,
        'publisher':package.publisher,'digest':package.digest,**plan['public']})
    for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():vault.delete('current',row[0])
    vault.delete('meta','indexed')
