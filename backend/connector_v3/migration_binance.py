"""One-time mapping of legacy Binance records; never a source driver.

Legacy credential fingerprints establish local record continuity, not a verified
UID. New connections are ungranted, unverified and require fresh credentials.
"""
import copy
import re
import secrets
from datetime import datetime
from types import SimpleNamespace

from ..adapters.package import canonical,digest
from ..identities import stable
from ..models import Schedule,now
from .coverage import describe
from .errors import ConnectorError
from .migration_binance_costs import SOURCES

IDENT='org.folio.binance'
NATIVE={source:source.removeprefix('binance_') for source in (*SOURCES,'binance_stocks')}
TASKS=(*NATIVE,'binance_costs')


def prepare(vault,package,*,choices=None):
    from ..adapters.archive_registry import official_key
    from ..portfolio import select_latest_snapshots
    manifest,_=package.contents()
    from .migration_review import validate_choices
    choices=validate_choices(choices)
    old=vault.get('adapter',IDENT)
    accounts=[a for a in vault.all('account') if a['platform_id']=='binance']
    ids={a['id'] for a in accounts}
    connections=[c for c in vault.all('adapter_connection') if c['adapter_id']==IDENT]
    snapshots=[s for s in vault.all('snapshot') if s.get('platform_id')=='binance' or s.get('account_id') in ids]
    state={'adapter':old,'platform':vault.get('platform','binance'),'accounts':accounts,'connections':connections,'snapshots':snapshots,
        'config':{s:vault.get('config',s) for s in TASKS},'native_secret':vault.get('secret','binance'),
        'secrets':{c['id']:vault.get('secret','adapter:'+c['id'],{}) for c in connections},
        'jobs':{**{s:vault.get('job',s,{}) for s in TASKS},**{c['id']:vault.get('adapter_job',c['id'],{}) for c in connections}},
        'baseline':vault.get('baseline','stocks'),
        'financial':{kind:vault.all(kind) for kind in ('cost_binance_basis','cost_basis_history','cost_report','cost_report_history')}}
    configured=any((config or {}).get('pending_schedule',(config or {}).get('schedule',{})).get('mode','off')!='off'
        for config in state['config'].values())
    if not old and not accounts and not connections and not state['native_secret'] and not state['baseline'] and not configured:return None
    if (package.publisher!=official_key() or old and (old['publisher']!=package.publisher or old['manifest'].get('protocol_version',1)!=1)
            or any(c['account_id'] not in ids for c in connections) or any(s.get('account_id') not in ids for s in snapshots)
            or not set(NATIVE.values())<=manifest.scopes.keys()
            or not {'spot','funding','earn','equities'}<=manifest.coverage.keys()):
        raise ConnectorError('MIGRATION')
    required = {'api'}
    if 'portfolio.storage_partitions.v1' in manifest.required_host_capabilities:
        required.add('stock_history')
    if (not required <= manifest.methods.keys()
            or any(manifest.methods[k].kind!='api' or manifest.methods[k].identity_namespace!='uid'
                   for k in required | ({'stock_history','costs'} & manifest.methods.keys()))):
        raise ConnectorError('MIGRATION')
    for scope, unit in {'spot':'spot','funding':'funding','earn':'earn','stocks':'equities'}.items():
        spec = manifest.scopes[scope]
        if spec.kind!='quantity' or spec.covers != [unit] or spec.identity_partition not in (None, 'funding' if scope=='stocks' else scope):
            raise ConnectorError('MIGRATION')
    mapped_accounts=copy.deepcopy(accounts)
    created=not accounts and bool(state['native_secret'] or state['baseline'] or configured)
    if created:mapped_accounts.append({'id':stable('connector-migration',IDENT,'account'),'platform_id':'binance',
        'name':'币安账户','partitions':['holdings'],'created_at':now()})
    if created and vault.get('account',mapped_accounts[0]['id']):raise ConnectorError('MIGRATION')
    latest=select_latest_snapshots(snapshots)
    from .migration_binance_partitions import segment,union_tokens
    segments=segment(mapped_accounts,latest,snapshots,vault,choices)
    mapped_accounts=segments['accounts'];tokens=segments['tokens'];parts=segments['parts']
    native_tokens={tokens[a['id']] for a in mapped_accounts
        if (a.get('legacy_source') in SOURCES or a.get('connector_migration_parent')) and tokens[a['id']]}
    native_candidates={}
    for source in NATIVE:
        values=[a['id'] for a in mapped_accounts if a.get('legacy_source')==source and not a.get('connector_migration_history_only')]
        wants_wallets=bool(state['native_secret'] or any(state['config'][s] for s in SOURCES))
        if created and (source in SOURCES and wants_wallets or source=='binance_stocks' and (state['baseline']
                or (state['config'][source] or {}).get('schedule',{}).get('mode','off')!='off')):
            values=[a['id'] for a in mapped_accounts]
        native_candidates[source]=values
    from .migration_binance_accounts import review
    account_review=review(mapped_accounts,tokens,native_tokens,state,manifest,native_candidates,choices,segments['issues'],segments['snapshots'])
    source_tokens=dict(account_review['tokens'])
    tokens,merged_tokens=union_tokens(source_tokens,[*segments['merges'],*account_review['merges']])
    groups={}
    for account in mapped_accounts:groups.setdefault(tokens[account['id']] or account['id'],[]).append(account)
    targets={}
    for group in groups.values():
        primary=min(group,key=lambda a:(bool(a.get('connector_migration_history_only')),a.get('legacy_source')!='binance_spot',a['id']))['id']
        targets.update({a['id']:primary for a in group})
    constraints={}
    for group in groups.values():
        token=tokens[group[0]['id']]
        if isinstance(token,str) and re.fullmatch('[a-f0-9]{64}',token):
            constraints[targets[group[0]['id']]]=[{'field':'api_key','prefix':'binance:','expected':token}]
    drafts=[]
    def draft(key,account,method,scopes,schedule,origin):
        if vault.get('connector_connection',key) or any(c['id']==key for c in drafts):raise ConnectorError('MIGRATION')
        try:pending=Schedule.model_validate(schedule or {}).model_dump()
        except ValueError:raise ConnectorError('MIGRATION') from None
        drafts.append(dict(id=key,adapter_id=IDENT,account_id=targets[account],method=method,kind='api',scopes=scopes,
            partition_map={scope:manifest.scopes[scope].storage_partition or scope for scope in scopes},config={},migration_source=origin,
            migration_account_id=next(a for a in mapped_accounts if a['id']==account).get('connector_migration_parent',account),pending_schedule=pending))
        if source_tokens[account] in merged_tokens:
            drafts[-1]['migration_credential_constraints']={'uid':[{'field':'api_key','prefix':'binance:','expected':source_tokens[account]}]}
    for c in connections:
        scope=c.get('parameters',{}).get('wallet','spot')
        account=next(a for a in accounts if a['id']==c['account_id'])
        if (c['id'] in TASKS or c.get('kind')!='api' or c.get('partition_map') or set(c.get('parameters',{}))-{'wallet'} or scope not in ('spot','earn','funding')
                or c.get('partition_id') not in account['partitions']):raise ConnectorError('MIGRATION')
        draft(c['id'],parts[(c['account_id'],c['partition_id'])],'api',[scope],c.get('pending_schedule') or c.get('schedule'),c['id'])
    deferred_global=[]
    for source in account_review['sources']:
        config=state['config'][source] or {};scopes=[NATIVE[source]]
        method='stock_history' if source=='binance_stocks' and 'stock_history' in manifest.methods else 'api'
        if source in account_review['native']:
            account=account_review['native'][source]
            key=stable('connector-migration',IDENT,source,account if method=='api' else targets[account])
            draft(key,account,method,scopes,config.get('pending_schedule') or config.get('schedule'),source)
        elif source in account_review['skipped']:
            try:pending=Schedule.model_validate(config.get('pending_schedule') or config.get('schedule') or {}).model_dump()
            except ValueError:raise ConnectorError('MIGRATION') from None
            deferred_global.append(dict(id=stable('connector-migration',IDENT,source,'unassigned'),adapter_id=IDENT,
                account_id=None,method=method,kind='api',scopes=scopes,config={},migration_source=source,
                migration_account_id=None,pending_schedule=pending))
    mapped=[]
    for s in snapshots:
        source_account=segments['snapshots'][s['id']]
        row=map_snapshot(s,manifest,targets[source_account])
        row['summary']['migration_source_account_id']=source_account
        if s['id'] in segments['archives']:row['summary']['migration_archive_only']=True
        mapped.append(row)
    references={}
    for snapshot in mapped:
        for instrument,ident in snapshot['summary']['migration_holding_aliases'].items():
            references.setdefault((snapshot['summary']['coverage_account_id'],snapshot['summary']['identity_partition'],instrument),set()).add(ident)
    state['manual']={ident:{'override':vault.get('override',ident),'profit':vault.get('pnl_override',ident)}
        for ident in sorted({ident for values in references.values() for ident in values})}
    issues=list(account_review['issues']);manual_choices={};task_choices={};task_groups={}
    names={account['id']:account['name'] for account in [*accounts,*mapped_accounts]}
    for c in drafts:task_groups.setdefault((c['account_id'],c['method'],tuple(sorted(c['scopes']))),[]).append(c)
    for key,group in sorted(task_groups.items()):
        if len(group)<2:continue
        ident='task_'+digest(canonical(key))[:32]
        scope='、'.join(manifest.scopes[s].label for s in key[2])
        options=[{'id':'none','label':'暂不采用这些旧任务，稍后重新配置',
            'description':'旧任务配置仅作为账户的迁移记录保留；这些任务不创建新的连接，也不恢复计划。'}]
        task_choices[ident]={'none':None}
        for c in sorted(group,key=lambda item:item['id']):
            schedule=c['pending_schedule']
            plan=('仅手动' if schedule['mode']=='off' else f"每 {schedule['minutes']} 分钟" if schedule['mode']=='interval' else
                f"每天 {'、'.join(schedule['times'])}（{schedule['timezone']}）")
            native=c['migration_source'] in TASKS
            label='原生任务' if native else '旧适配包连接 '+c['id'][:8]
            description=f"原账户：{names[c['migration_account_id']]}；原计划：{plan}"
            success=state['jobs'].get(c['migration_source'],{}).get('last_success')
            if success:description+=f"；最近成功：{success}"
            option='keep_'+digest(c['id'].encode())[:32];task_choices[ident][option]=c['id']
            options.append({'id':option,'label':f"{label} · {names[c['migration_account_id']]}",'description':description})
        issues.append({'id':ident,'label':f"{names[key[0]]} · {scope} 的重复任务",
            'description':'多个旧任务查询同一账户、同一方式和范围。请选择保留哪个任务的配置；其他配置仅作为迁移记录保留，持仓历史不删除。',
            'options':options})
    for key,values in sorted(references.items()):
        shared=any(other[0]!=key[0] and values&ids for other,ids in references.items())
        if (len(values)<2 and not shared) or not any(any(state['manual'][ident].values()) for ident in values):continue
        ident='manual_'+digest(canonical(key))[:32]
        options=[{'id':'fresh','label':'保留旧设置为历史，重新核对新持仓',
            'description':'旧记录和人工设置都保留；新持仓使用新的行身份，不自动沿用这些设置。'}]
        for value in sorted(values):
            candidates=[(snapshot,holding) for snapshot in mapped for holding in snapshot['holdings']
                if snapshot['summary']['coverage_account_id']==key[0] and snapshot['summary']['identity_partition']==key[1]
                and snapshot['summary']['migration_holding_aliases'].get(key[2])==value
                and snapshot['summary']['holding_ids'].get(holding.get('market','')+':'+holding['symbol'])==value]
            snapshot,holding=max(candidates,key=lambda item:(datetime.fromisoformat(item[0]['as_of']),datetime.fromisoformat(item[0]['fetched_at'])))
            scope=manifest.scopes[NATIVE[snapshot['source']]].label
            record=state['manual'][value];description=[f"数量 {holding['quantity']}；持仓时点 {snapshot['as_of']}"]
            profit=record['profit']
            if profit:
                label={'unit_cost':'人工成本价','total_cost':'人工总成本','amount':'人工盈亏'}.get(profit.get('mode'),'人工设置')
                description.append(f"{label} {profit.get('amount')} {profit.get('currency')}")
            override=record['override'] or {}
            if 'cost' in override:description.append(f"旧快照成本 {override['cost']}（仅保存历史，不跨新快照沿用）")
            description.extend(f"{field}: {override[field]}" for field in ('risk','category','exposure','liquidity') if field in override)
            if not profit and not override:description.append('此行没有人工设置')
            options.append({'id':value,'label':f"沿用 {scope} · {holding['symbol']} 的行身份",'description':'；'.join(description)})
        description=('原来不同分区共用此持仓行和人工设置。现已分属不同配置账户，请选择新同步是否继续沿用；继续沿用会共用该行的人工设置，修改会影响其他采用此行的记录。原历史和人工设置保留。' if shared else
            '同一标的对应不同的旧持仓行。请选择新同步采用哪份行身份；未选择的旧记录及设置仍保留。')
        issues.append({'id':ident,'label':f"{names[key[0]]} · {key[2].partition(':')[2]} 的人工设置" if shared else f"{key[2].partition(':')[2]} 的人工设置",'description':description,
            'options':options})
        manual_choices[ident]=key
    from .migration_review import resolve
    if account_review['ready']:selected,ready=resolve(issues,choices)
    else:
        issues=list(account_review['issues']);selected,ready=resolve(issues,choices)
    alias_choices={key:selected[ident] for ident,key in manual_choices.items() if ident in selected}
    excluded={key for ident,values in task_choices.items() if ident in selected for key in values.values()
        if key is not None and key!=values[selected[ident]]}
    deferred=[c for c in drafts if c['id'] in excluded]
    try:
        scheduled=sum(Schedule.model_validate((state['config'][source] or {}).get('pending_schedule') or
            (state['config'][source] or {}).get('schedule') or {}).mode!='off'
            for source in (*account_review['sources'],*(['binance_costs'] if state['config']['binance_costs'] else [])))
        scheduled+=sum(Schedule.model_validate(c.get('pending_schedule') or c.get('schedule') or {}).mode!='off' for c in connections)
    except ValueError:raise ConnectorError('MIGRATION') from None
    drafts=[c for c in drafts if c['id'] not in excluded]
    owners={(c['account_id'],scope):c['id'] for c in drafts if c['method'] in ('api','stock_history') for scope in c['scopes']}
    for snapshot in mapped:
        snapshot['summary']['migration_connection_id']=owners.get((snapshot['summary']['coverage_account_id'],NATIVE[snapshot['source']]))
    # Only exact duplicate task ranges have a supported review choice. Partial
    # overlaps still need a separate, explicit mapping; never silently merge.
    if any(a['account_id']==b['account_id'] and a['method']==b['method'] and set(a['scopes'])&set(b['scopes'])
            and set(a['scopes'])!=set(b['scopes']) for i,a in enumerate(drafts) for b in drafts[i+1:]):raise ConnectorError('MIGRATION')
    public=dict(accounts=len(accounts),connections=len(drafts),snapshots=len(mapped),deferred_tasks=len(deferred),
        deferred_global_tasks=len(deferred_global),pending_mappings=account_review['pending'],archived_snapshots=len(segments['archives']),
        scheduled=scheduled,previous_version=old['manifest']['version'] if old else None,
        associated_accounts=sum(source!=target for source,target in targets.items()),credentials_review_required=bool(drafts),
        created_accounts=int(created)+segments['created'],
        legacy_key_required=bool(constraints),
        ready=ready,issues=issues,
        account_associations=[{'id':a['id'],'name':a['name'],'target':targets[a['id']],
            'range':manifest.scopes[NATIVE[a['legacy_source']]].label if a.get('legacy_source') in NATIVE else '原 API 账户'} for a in mapped_accounts],
        partition_associations=[dict(id=parent['id'],name=parent['name'],**{k:v for k,v in entry.items() if k!='account_id'},
            target=targets[entry['account_id']],target_name=names[targets[entry['account_id']]])
            for parent in segments['parents'] for entry in parent['connector_migration_targets']])
    return dict(revision=digest(canonical(state)),state=state,accounts=mapped_accounts,targets=targets,constraints=constraints,
        drafts=drafts,deferred=deferred,deferred_global=deferred_global,snapshots=mapped,alias_choices=alias_choices,
        parents=segments['parents'],choices=selected,reset_keys=account_review['reset_keys'],ready=ready,public=public)


def map_snapshot(original,manifest,target):
    from ..portfolio import holding_id
    from ..instruments import identify
    from .http_evidence import ApiScope
    from .instrument_evidence import normalize
    if original['source'] not in NATIVE:raise ConnectorError('MIGRATION')
    scope=NATIVE[original['source']];snap=copy.deepcopy(original);ids={};aliases={};classified=[]
    rule=ApiScope.model_validate(manifest.methods['api'].proof['scopes'][scope])
    for holding in original['holdings']:
        ident=holding_id(original,holding)
        ids[holding.get('market','')+':'+holding['symbol']]=ident
        meta=identify(original['source'],{**holding,'quote_approved':True})
        normalized=normalize(rule,holding['symbol'])[0] if scope!='stocks' else meta
        key=normalized['market']+':'+normalized['symbol']
        if key in aliases and aliases[key]!=ident:raise ConnectorError('MIGRATION')
        aliases[key]=ident
        classified.append(SimpleNamespace(**{**holding,'market':meta['market'],'symbol':meta['symbol'],'category':meta['category']}))
    if scope=='funding':
        # Legacy funding observations included equities even when today's
        # funding selection excludes them. Preserve those historical units;
        # the new physical funding head must not clear their stock coverage.
        metadata={'identity_partition':'funding','coverage_units':{
            'funding':{'holdings':[i for i,h in enumerate(classified) if h.market!='us_stock'],'liabilities':list(snap.get('liabilities',{}))},
            'equities':{'holdings':[i for i,h in enumerate(classified) if h.market=='us_stock'],'liabilities':[]}}}
    else:metadata=describe(manifest,SimpleNamespace(scope=scope,holdings=classified,liabilities=snap.get('liabilities',{})))
    snap['platform_id']=manifest.id
    snap['summary']={**snap.get('summary',{}),**metadata,'migrated_coverage':True,'holding_ids':ids,
        'coverage_account_id':target,'migration_holding_aliases':aliases}
    if scope in ('funding','stocks'):
        snap['summary'].update(coverage_order=1 if scope=='funding' else 0,partial_coverage=['equities'],
            coverage_keys={str(index):h.market+':'+h.symbol for index,h in enumerate(classified)})
    return snap


def apply(vault,package,plan,checkpoint):
    state=plan['state'];manifest,_=package.contents();aliases={}
    old_connections={c['id']:c for c in state['connections']}
    for snap in sorted(plan['snapshots'],key=lambda s:(datetime.fromisoformat(s['as_of']),s['summary'].get('coverage_order',2),datetime.fromisoformat(s['fetched_at']))):
        target=snap['summary']['coverage_account_id'];partition=snap['summary']['identity_partition']
        aliases.setdefault(target,{}).setdefault(partition,{}).update(snap['summary']['migration_holding_aliases'])
        vault.put('snapshot',snap['id'],snap)
    for (target,partition,instrument),selected in plan.get('alias_choices',{}).items():
        values=aliases.setdefault(target,{}).setdefault(partition,{})
        if selected=='fresh':values.pop(instrument,None)
        else:values[instrument]=selected
    for original in plan['accounts']:
        account=copy.deepcopy(original);target=plan['targets'][account['id']]
        account['platform_id']=IDENT
        if target!=account['id']:account['connector_account_alias']=target
        else:
            account['connector_holding_ids_by_partition']=aliases.get(target,{})
            deferred=[c for c in plan.get('deferred',[]) if c['account_id']==target]
            if deferred:
                history=copy.deepcopy(account.get('connector_migration_task_history',[]))
                for c in deferred:
                    entry=dict(connection=copy.deepcopy(c),last_success=state['jobs'].get(c['migration_source'],{}).get('last_success'))
                    previous=old_connections.get(c['migration_source'])
                    if previous:entry.update(legacy_partition_id=previous['partition_id'],legacy_parameters=copy.deepcopy(previous.get('parameters',{})))
                    history.append(entry)
                account['connector_migration_task_history']=history
            if target in plan['constraints']:account.setdefault('connector_credential_constraints',{})['uid']=plan['constraints'][target]
            account['partitions']=list(dict.fromkeys([*account['partitions'],*manifest.scopes,*(s.storage_partition for s in manifest.scopes.values() if s.storage_partition)]))
        vault.put('account',account['id'],account)
    for original in plan.get('parents',[]):
        parent=copy.deepcopy(original);parent['platform_id']=IDENT
        parent['connector_migration_targets']=[{**entry,'account_id':plan['targets'][entry['account_id']]}
            for entry in parent['connector_migration_targets']]
        vault.put('account',parent['id'],parent)
    archive='connector-migration:'+IDENT
    if state['native_secret'] or any(state['secrets'].values()):
        vault.put('secret',archive,{'native':state['native_secret'],'connections':state['secrets'],
            'publisher':package.publisher,'legacy_digest':(state['adapter'] or {}).get('active'),'checkpoint':checkpoint})
    for draft in plan['drafts']:
        c=copy.deepcopy(draft)
        c.update(verified=False,grant=None,schedule=Schedule().model_dump(),revision=secrets.token_hex(16))
        if (state['native_secret'] if c['migration_source'] in TASKS else state['secrets'].get(c['migration_source'])):
            c['migration_credential_ref']=archive
        vault.put('connector_connection',c['id'],c)
        success=state['jobs'].get(c['migration_source'],{}).get('last_success')
        vault.put('connector_job',c['id'],{'status':'review_required','message':'旧记录已关联。请重新填写凭证、确认授权并核对；原计划尚未恢复。',
            **({'last_success':success} if success else {})})
    for c in state['connections']:
        vault.delete('adapter_connection',c['id']);vault.delete('secret','adapter:'+c['id']);vault.delete('adapter_job',c['id'])
    vault.delete('secret','binance')
    for source,original in state['config'].items():
        if original:
            config=copy.deepcopy(original);config['schedule']=Schedule().model_dump();config['migrated_to']=IDENT
            vault.put('config',source,config)
        if state['jobs'].get(source):vault.put('job',source,{'status':'migrated','migrated_to':IDENT,'message':'已迁移至适配包连接，旧任务停止。'})
    if state['adapter']:
        old=copy.deepcopy(state['adapter']);old.update(enabled=False,migrated_to=3,revision=secrets.token_hex(16));vault.put('adapter',IDENT,old)
    from .history import retain_records
    references=[(kind,source) for source in TASKS for kind in ('config','job')]
    references.extend((kind,ident) for kind in state['financial'] for (ident,) in vault.db.execute('SELECT id FROM records WHERE kind=?',(kind,)).fetchall())
    if state['baseline']:references.append(('baseline','stocks'))
    platform=copy.deepcopy(state['platform'] or {'name':manifest.name});platform.update(id=IDENT,adapter_id=IDENT,
        connector_migration_retained_records=retain_records(vault,references))
    if plan.get('deferred_global'):
        platform['connector_migration_task_history']=[*platform.get('connector_migration_task_history',[]),
            *[dict(connection=copy.deepcopy(c),last_success=state['jobs'].get(c['migration_source'],{}).get('last_success')) for c in plan['deferred_global']]]
    vault.put('platform',IDENT,platform);vault.delete('platform','binance')
    vault.put('meta','connector-migration:'+IDENT,{'at':now(),'checkpoint':checkpoint,'publisher':package.publisher,'digest':package.digest,**plan['public']})
    from .credentials import prune_migration_secrets
    prune_migration_secrets(vault)
    for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():vault.delete('current',row[0])
    vault.delete('meta','indexed')
