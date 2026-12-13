"""Review legacy global task ownership without treating a key hash as a UID."""
from ..adapters.package import digest
from .migration_review import resolve


def review(accounts,tokens,native_tokens,state,manifest,candidates,choices,extra_issues=(),snapshot_accounts=None):
    names={a['id']:a['name'] for a in accounts};issues=list(extra_issues);associations={};tasks={}
    by_id={a['id']:a for a in accounts}
    def label(account):
        source=by_id[account].get('legacy_source','').removeprefix('binance_')
        scope=manifest.scopes[source].label if source in manifest.scopes else '原 API 账户'
        return names[account]+' · '+scope+' · '+account[:8]
    def option(account,prefix='account_'):
        return prefix+digest(account.encode())[:32]
    def add(ident,label,description,items):
        issues.append(dict(id=ident,label=label,description=description,options=items,reset_review=True))
    families={};known={};joins={}
    for account in sorted(accounts,key=lambda a:(a.get('legacy_source')!='binance_spot',a['id'])):
        if tokens[account['id']]:known.setdefault(tokens[account['id']],account['id'])
        if (account.get('legacy_source') in ('binance_spot','binance_earn','binance_funding') or account.get('connector_migration_parent')) and tokens[account['id']]:
            families.setdefault(tokens[account['id']],account['id'])
    previous=[]
    for token,representative in known.items():
        if previous:
            ident='family_'+digest(representative.encode())[:32];mapping={'own':None}
            items=[dict(id='own',label='保持当前归属，不新增合并',description='不通过本项新增来源关联；已在分区归属中确认的关系保留，其他来源可保持独立配置。')]
            for other,account in previous:
                key=option(account,'join_');mapping[key]=other
                items.append(dict(id=key,label='确认同一源站账户，关联到 '+label(account),
                    description='仅确认本地历史属于同一账户；各旧连接首次仍须用对应旧 Key 核对相同 UID。重叠范围采用较新记录，合计可能变化；原历史和人工设置保留。'))
            add(ident,label(representative)+' 的来源关联','不同 Key 可能来自不同账户，也可能是同一账户换 Key。请明确是否与先前列出的来源共用配置；名称和 Key 摘要不能证明 UID 相同。',items)
            joins[ident]=(token,mapping)
        previous.append((token,representative))
    # One legacy native credential family is already accounted for by the old
    # shared-key design. Multiple families require an explicit local association
    # for history which never recorded a credential reference.
    for account in accounts:
        if (account.get('legacy_source') not in candidates and not account.get('connector_migration_parent')) or tokens[account['id']]:continue
        missing_history=account.get('connector_migration_unknown_history')
        if len(native_tokens)<=1 and not missing_history:
            tokens[account['id']]=next(iter(native_tokens),'native-credential-family');continue
        ident='account_'+digest(account['id'].encode())[:32]
        options=[dict(id='own',label='保留为独立历史账户',description='不与其他凭证来源合并；新的核对仍需确认真实账户。分开显示可能改变原重叠持仓的合计。')]
        mapping={'own':None}
        for token,representative in sorted(families.items(),key=lambda item:item[1]):
            key=option(representative,'family_');mapping[key]=token
            options.append(dict(id=key,label='关联到 '+label(representative),
                description='我确认这份旧历史属于此本地账户。仅建立历史关联，不代表源站身份已核验；新连接仍须使用该来源的旧 Key 完成首次账户核对。'))
        description=('较早记录没有凭证引用，不能由后来使用的 Key 推定其归属。请选择独立保留历史，或确认关联到已知来源；这不代表源站身份已核验。' if missing_history else
            '多个旧凭证来源不能按名称合并。请确认缺少凭证引用的这份旧历史如何关联；原记录和人工设置保留。')
        add(ident,account['name']+' 的历史归属',description,options)
        associations[ident]=(account['id'],mapping)
    sources=[source for source,values in candidates.items() if values or state['config'][source]
        or source=='binance_stocks' and state['baseline']]
    for source in sources:
        values=candidates[source]
        if len(values)==1:continue
        missing=not values
        if missing:
            values=sorted({account for wallet,items in candidates.items() if wallet!='binance_stocks' for account in items}) or sorted(names)
        ident='native_'+digest(source.encode())[:32]
        items=[dict(id='none',label='保留原任务配置，稍后重新配置',description='原全局任务仅作为平台迁移记录保留，不创建新的同步连接。')]
        mapping={'none':None}
        for account in sorted(values):
            key=option(account);mapping[key]=account
            count=sum((snapshot_accounts or {}).get(s['id'],s['account_id'])==account and s['source']==source for s in state['snapshots'])
            items.append(dict(id=key,label='迁移到 '+label(account),description=f'本地账户引用：{account}；保留此账户的 {count} 条旧来源历史；新任务在重新授权和完整持仓核对前不会运行。其他账户历史保留。'))
        add(ident,manifest.scopes[source.removeprefix('binance_')].label+' 的原全局任务',
            ('此旧任务尚无对应范围的历史账户。请选择配置账户，或仅保留原配置；选择账户不代表已经核验源站身份。' if missing else
            '原内置任务只有一份全局配置，但存在多个候选历史账户。请选择此任务的配置账户；不会自动复制计划到所有账户。'),items)
        tasks[source]=(ident,mapping)
    parent_ids={i['id'] for i in issues}
    selected,ready=resolve(issues,{k:v for k,v in choices.items() if k in parent_ids})
    if not ready and set(choices)-parent_ids:
        from .errors import ConnectorError
        raise ConnectorError('INPUT')
    for ident,(account,mapping) in associations.items():
        # An unreviewed history stays independent and cannot authorize install.
        tokens[account]=mapping.get(selected.get(ident)) or 'unassigned:'+account
    native={source:values[0] for source,values in candidates.items() if len(values)==1}
    skipped=[]
    for source,(ident,mapping) in tasks.items():
        if ident not in selected:continue
        chosen=mapping[selected[ident]]
        if chosen is None:skipped.append(source)
        else:native[source]=chosen
    merges=[[token,mapping[selected[ident]]] for ident,(token,mapping) in joins.items()
        if ident in selected and mapping[selected[ident]] is not None]
    return dict(issues=issues,ready=ready,tokens=tokens,native=native,skipped=skipped,sources=sources,merges=merges,
        pending=sum(i['id'] not in selected for i in issues),reset_keys=sorted(parent_ids))
