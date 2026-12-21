"""One-time mapping of stored LCT history; never a browser or PDF reader."""
import copy
import re
import secrets
from datetime import datetime
from types import SimpleNamespace

from ..adapters.package import canonical,digest
from ..identities import stable
from ..models import Schedule,now
from .coverage import describe
from .cost_carry import POLICY
from .errors import ConnectorError

IDENT='org.folio.licaitong'
SOURCES=('licaitong_web','licaitong_mail')


def prepare(vault,package):
    from ..adapters.archive_registry import official_key
    manifest,_=package.contents()
    accounts=[a for a in vault.all('account') if a['platform_id']=='licaitong']
    ids={a['id'] for a in accounts}
    old=vault.get('adapter',IDENT)
    connections=[c for c in vault.all('adapter_connection') if c['adapter_id']==IDENT]
    snapshots=[s for s in vault.all('snapshot') if s.get('account_id') in ids or s.get('platform_id')=='licaitong']
    state={'adapter':old,'platform':vault.get('platform','licaitong'),'accounts':accounts,
        'connections':connections,'snapshots':snapshots,
        'config':{s:vault.get('config',s) for s in SOURCES},
        'jobs':{**{s:vault.get('job',s,{}) for s in SOURCES},
            **{c['id']:vault.get('adapter_job',c['id'],{}) for c in connections}},
        'web_secret':vault.get('secret','licaitong_web'),
        'secrets':{c['id']:vault.get('secret','adapter:'+c['id'],{}) for c in connections},
        'pdf_password':vault.get('secret','mail',{}).get('licaitong_pdf_password','')}
    if not old and not accounts and not connections and not state['web_secret']:return None
    if (package.publisher!=official_key() or (old and old['publisher']!=package.publisher)
            or any(c['account_id'] not in ids for c in connections)
            or any(s.get('account_id') not in ids for s in snapshots)):
        raise ConnectorError('MIGRATION')
    expected={'file':('file','holdings','certificate'),'mail':('mail','holdings','certificate'),
        'web':('browser','web_holdings','web_display')}
    if (not set(expected)<=manifest.methods.keys() or 'funds' not in manifest.coverage
            or not {'holdings','web_holdings'}<=manifest.scopes.keys() or
            manifest.scopes['holdings'].kind!='quantity_value' or manifest.scopes['web_holdings'].kind!='value' or
            any((manifest.methods[k].kind,manifest.methods[k].identity_namespace)!=(kind,namespace)
                or scope not in manifest.methods[k].scopes for k,(kind,scope,namespace) in expected.items()) or
            any(manifest.scopes[k].covers!=['funds'] or manifest.scopes[k].identity_partition!='holdings'
                   for k in ('holdings','web_holdings'))):
        raise ConnectorError('MIGRATION')
    by_id={a['id']:a for a in accounts};constraints={};drafts=[]
    for account in accounts:
        # A legacy nickname/browser hash is deliberately not a stable bind.
        fingerprints={s.get('summary',{}).get('account_fingerprint') for s in snapshots
            if s['account_id']==account['id'] and s.get('method')=='certificate'}
        fingerprints.discard(None)
        if account.get('fingerprint'):fingerprints.add(account['fingerprint'])
        if len(fingerprints)>1 or any(not re.fullmatch('[a-f0-9]{64}',v) for v in fingerprints):
            raise ConnectorError('MIGRATION')
        constraints[account['id']]={'certificate':[{'prefix':'licaitong:','expected':v,'length':64}
            for v in sorted(fingerprints)]} if fingerprints else {}
    def draft(key,account,method,partition,schedule,*,password='',origin='',config=None):
        if account not in by_id or partition not in by_id[account]['partitions'] or vault.get('connector_connection',key):
            raise ConnectorError('MIGRATION')
        if any(d['id']==key for d in drafts):raise ConnectorError('MIGRATION')
        scope=expected[method][1]
        drafts.append({'id':key,'adapter_id':IDENT,'account_id':account,'method':method,
            'kind':manifest.methods[method].kind,'scopes':[scope],'partition_map':{scope:partition},
            'config':config or {},'password':password,'migration_source':origin,
            'pending_schedule':Schedule.model_validate(schedule or {}).model_dump()})
    for c in connections:
        method={'file_pdf':'file','mail':'mail'}.get(c['kind'])
        if not method or c.get('partition_map') or c.get('parameters'):raise ConnectorError('MIGRATION')
        config={'mail_sender':c['sender'],'mail_subject':c['subject']} if method=='mail' else {}
        draft(c['id'],c['account_id'],method,c['partition_id'],c.get('pending_schedule') or c.get('schedule'),
            password=state['secrets'][c['id']].get('pdf_password',''),origin=c['id'],config=config)
    saved=state['web_secret']
    if saved:
        if not saved.get('identity_hash'):raise ConnectorError('MIGRATION')
        config=state['config']['licaitong_web'] or {}
        draft(stable('connector-migration',IDENT,'licaitong_web'),saved.get('account_id'),'web','holdings',
            config.get('pending_schedule') or config.get('schedule'),origin='licaitong_web')
    mail=state['config']['licaitong_mail'] or {}
    if mail.get('expected_account'):
        candidates=[a for a in accounts if mail['expected_account'] in (a.get('legacy_account'),a['name'])]
        if len(candidates)!=1:raise ConnectorError('MIGRATION')
        draft(stable('connector-migration',IDENT,'licaitong_mail'),candidates[0]['id'],'mail','holdings',
            mail.get('pending_schedule') or mail.get('schedule'),password=state['pdf_password'],origin='licaitong_mail',
            config={'mail_sender':mail.get('sender','Licaitong_kf@tencent.com'),
                'mail_subject':mail.get('subject','腾讯理财通持有明细证明')})
    # Validate settings before a checkpoint/transaction, preserving exact filters.
    from .schema import configured
    from .mailbox import resolved_spec
    try:
        for d in drafts:
            d['config']=configured(manifest.methods[d['method']].config,d['config'])
            if d['method']=='mail':resolved_spec(manifest.operations['mailbox'].spec,d['config'])
    except (ValueError,ConnectorError):raise ConnectorError('MIGRATION') from None
    mapped=[map_snapshot(s,manifest,constraints[s['account_id']]) for s in snapshots]
    public={'accounts':len(accounts),'connections':len(drafts),'snapshots':len(mapped),
        'scheduled':sum(d['pending_schedule']['mode']!='off' for d in drafts),
        'previous_version':old['manifest']['version'] if old else None}
    return {'revision':digest(canonical(state)),'state':state,'drafts':drafts,'constraints':constraints,
        'snapshots':mapped,'public':public}


def map_snapshot(original,manifest,constraints):
    from ..portfolio import holding_id
    from ..instruments import identify
    if original['source']!='licaitong':raise ConnectorError('MIGRATION')
    snap=copy.deepcopy(original);ids={}
    for h,old in zip(snap['holdings'],original['holdings'],strict=True):
        h['market']=h.get('market') or identify('licaitong',h)['market']
        ids[h['market']+':'+h['symbol']]=holding_id(original,old)
    batch=SimpleNamespace(scope='holdings',holdings=[SimpleNamespace(**h) for h in snap['holdings']],
        liabilities=snap.get('liabilities',{}))
    metadata=describe(manifest,batch)
    # Stored history is not relabelled as new-protocol acquisition evidence.
    # Source values/returns and the old fingerprint are retained verbatim.
    metadata.update(migrated_coverage=True,holding_ids=ids,valuation='source',provider=manifest.name)
    summary=snap.get('summary',{})
    reported=copy.deepcopy(summary.get('reported_returns',{}))
    for h in snap['holdings']:
        if h['symbol'] in reported:reported[h['market']+':'+h['symbol']]=copy.deepcopy(reported[h['symbol']])
    if reported:metadata['reported_returns']=reported
    if (snap.get('method')=='certificate' and summary.get('account_fingerprint') in
            {r['expected'] for r in constraints.get('certificate',[])}):
        metadata.update(migrated_identity_namespace='certificate',cost_carry=POLICY)
    snap['platform_id']=IDENT;snap['summary']={**summary,**metadata}
    return snap


def apply(vault,package,plan,checkpoint):
    state=plan['state'];manifest,_=package.contents();aliases={}
    for snap in sorted(plan['snapshots'],key=lambda s:(datetime.fromisoformat(s['as_of']),datetime.fromisoformat(s['fetched_at']))):
        aliases.setdefault(snap['account_id'],{}).update(snap['summary']['holding_ids'])
        vault.put('snapshot',snap['id'],snap)
    for original in state['accounts']:
        account=copy.deepcopy(original)
        account.update(platform_id=IDENT,connector_identity_constraints=plan['constraints'][account['id']],
            connector_holding_ids=aliases.get(account['id'],{}))
        account['partitions']=list(dict.fromkeys([*account['partitions'],*manifest.scopes]))
        vault.put('account',account['id'],account)
    for d in plan['drafts']:
        c={k:v for k,v in d.items() if k!='password'}
        c.update(verified=False,grant=None,schedule=Schedule().model_dump(),revision=secrets.token_hex(16))
        vault.put('connector_connection',c['id'],c)
        if d['password']:vault.put('secret','connector:'+c['id'],{'pdf_password':d['password']})
        success=state['jobs'].get(d['migration_source'],{}).get('last_success')
        vault.put('connector_job',c['id'],{'status':'review_required',
            'message':'连接已迁移，请重新授权并核对；原计划尚未恢复。'+
                ('网页需重新扫码，弱身份暂不支持自动计划。' if c['method']=='web' else ''),
            **({'last_success':success} if success else {})})
    for c in state['connections']:
        vault.delete('adapter_connection',c['id']);vault.delete('secret','adapter:'+c['id']);vault.delete('adapter_job',c['id'])
    for source,original in state['config'].items():
        if original:
            config=copy.deepcopy(original);config.update(schedule=Schedule().model_dump(),migrated_to=IDENT)
            vault.put('config',source,config)
        if vault.get('job',source):vault.put('job',source,{'status':'migrated','message':'已迁移至适配包连接，旧任务停止。'})
    # Unknown old browser storage cannot be imported into a new signed policy.
    vault.delete('secret','licaitong_web')
    mail=vault.get('secret','mail',{});mail.pop('licaitong_pdf_password',None)
    if vault.get('secret','mail') is not None:vault.put('secret','mail',mail)
    if state['adapter']:
        old=copy.deepcopy(state['adapter']);old.update(enabled=False,migrated_to=3,revision=secrets.token_hex(16))
        vault.put('adapter',IDENT,old)
    if state['platform']:
        platform=copy.deepcopy(state['platform']);platform.update(id=IDENT,adapter_id=IDENT)
        vault.put('platform',IDENT,platform);vault.delete('platform','licaitong')
    vault.put('meta','connector-migration:'+IDENT,{'at':now(),'checkpoint':checkpoint,
        'publisher':package.publisher,'digest':package.digest,**plan['public']})
    for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():vault.delete('current',row[0])
    vault.delete('meta','indexed')
