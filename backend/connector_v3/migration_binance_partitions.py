"""Separate legacy physical partitions without changing their stored identities."""
import copy
import re
from datetime import datetime

from ..adapters.package import digest
from ..identities import stable
from .errors import ConnectorError
from .migration_binance_costs import SOURCES


def segment(accounts,latest,snapshots,vault,choices):
    logical=[];parents=[];tokens={};parts={};issues=[];created=0;merges=[];owners={};archives=set()
    for account in accounts:
        fingerprint=account.get('fingerprint')
        if fingerprint is not None and (not isinstance(fingerprint,str) or not re.fullmatch('[a-f0-9]{64}',fingerprint)):
            raise ConnectorError('MIGRATION')
        heads={s.get('partition_id','holdings'):s for s in latest if s['account_id']==account['id']}
        history=[s for s in snapshots if s['account_id']==account['id']]
        def reference(snap):
            if snap['source'] not in SOURCES:return None
            ref=snap.get('summary',{}).get('connection_ref')
            if ref is not None:
                if not isinstance(ref,str) or not re.fullmatch('[a-f0-9]{64}',ref):raise ConnectorError('MIGRATION')
                return digest(('binance:'+ref).encode())
            return None
        references={p:reference(s) for p,s in heads.items()}
        previous={s['id']:reference(s) for s in history if s.get('id')}
        if any(s.get('partition_id','holdings') not in account['partitions'] for s in history):
            raise ConnectorError('MIGRATION')
        families=(set(references.values())|set(previous.values())|{fingerprint})-{None}
        unidentified={s['id'] for s in history if s.get('id') and s['source'] in SOURCES
            and previous[s['id']] is None and references.get(s.get('partition_id','holdings'))
            and s['id']!=heads.get(s.get('partition_id','holdings'),{}).get('id')}
        if len(families)<=1 and not unidentified:
            logical.append(copy.deepcopy(account));tokens[account['id']]=next(iter(families),None)
            parts.update({(account['id'],p):account['id'] for p in account['partitions']})
            owners.update({s['id']:account['id'] for s in history if s.get('id')});continue
        grouped={token:[] for token in families}
        for partition in account['partitions']:
            # Missing acquisition references on an imported partition cannot be
            # attributed to an account-wide fingerprint once sources diverge.
            token=references.get(partition) or (fingerprint if partition not in heads else None) or 'unknown:'+partition
            grouped.setdefault(token,[]).append(partition)
        current={p:token for token,partitions in grouped.items() for p in partitions}
        snapshot_tokens={s['id']:('unknown:history:'+s.get('partition_id','holdings') if s['id'] in unidentified else
            previous[s['id']] or current[s.get('partition_id','holdings')]) for s in history if s.get('id')}
        for token in snapshot_tokens.values():grouped.setdefault(token,[])
        parent=copy.deepcopy(account);parent['connector_migration_targets']=[]
        for token,partitions in sorted(grouped.items()):
            ident=stable('connector-migration','org.folio.binance','partition-family',account['id'],token)
            if vault.get('account',ident) or any(a['id']==ident for a in logical):raise ConnectorError('MIGRATION')
            rows=[s for s in history if s.get('id') and snapshot_tokens[s['id']]==token]
            historical=not partitions
            missing=token.startswith('unknown:history:')
            old_parts=sorted({s.get('partition_id','holdings') for s in rows}|set(partitions))
            label=(('待确认历史 · ' if missing else '旧历史 · ' if historical and rows else '')+' / '.join(old_parts))[:36] or '旧账户配置'
            child=dict(id=ident,platform_id='binance',name=account['name'][:52]+' · '+label,
                partitions=list(partitions) or ['holdings'],created_at=account.get('created_at'),connector_migration_parent=account['id'],
                connector_migration_partitions=old_parts,connector_migration_history_only=historical,
                connector_migration_unknown_history=missing)
            if account.get('legacy_source'):child['legacy_source']=account['legacy_source']
            logical.append(child);tokens[ident]=None if token.startswith('unknown:') else token;created+=1
            parts.update({(account['id'],p):ident for p in partitions})
            entry=dict(account_id=ident,partitions=old_parts,history_only=historical,reference_missing=missing,snapshots=len(rows))
            dates=sorted((s['as_of'] for s in rows if s.get('as_of')),key=datetime.fromisoformat)
            if dates:entry.update(first_as_of=dates[0],last_as_of=dates[-1])
            parent['connector_migration_targets'].append(entry)
            owners.update({s['id']:ident for s in rows})
            for s in rows:
                p=s.get('partition_id','holdings')
                if token!=current[p] and s.get('id')!=heads.get(p,{}).get('id'):archives.add(s['id'])
        parents.append(parent)
        # A single known source plus unreferenced history needs the history
        # association choice below, not a redundant multi-Key merge choice.
        if len(families)<=1:continue
        issue_id='split_'+digest(account['id'].encode())[:32]
        if choices.get(issue_id)=='merge':merges.append(sorted(families))
        issues.append(dict(id=issue_id,label=account['name']+' 的分区归属',
            description='此旧账户的分区或不同时间的历史记录了不同 Key 来源。请选择分别配置或确认属于同一源站账户后合用配置。较早来源仅保留历史，不重建自动任务或重新计入当前持仓；各连接首次核对仍需对应旧 Key 和真实账户身份。',
            options=[dict(id='split',label='按记录的来源分别建立配置账户',description='我已核对分区归属。这里只建立本地历史关联，不证明源站 UID；原计划全部暂停，重复任务和人工设置另行预检。'),
                dict(id='merge',label='确认同一源站账户，合用配置账户',description='我确认这些来源属于同一源站账户；各旧连接首次仍须使用对应旧 Key，并由源站证明相同 UID。合并当前视图后重叠范围采用较新记录，合计可能变化；原数量和历史保留。')],reset_review=True))
    return dict(accounts=logical,parents=parents,tokens=tokens,parts=parts,issues=issues,created=created,merges=merges,
        snapshots=owners,archives=archives)


def union_tokens(tokens,merges):
    links={value:value for value in tokens.values() if value}
    def root(value):
        while links.get(value,value)!=value:value=links[value]
        return value
    for values in merges:
        group={root(v) for v in values};primary=min(group)
        for value in group:links[value]=primary
    result={key:root(value) if value else value for key,value in tokens.items()}
    combined={value for value in links if root(value)!=value}
    combined.update(root(value) for value in tuple(combined))
    return result,combined
