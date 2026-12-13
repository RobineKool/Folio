"""Combine publisher-declared source coverage without platform dispatch.

Coverage assignments are computed by the host from the signed manifest and the
verified inventory. Empty covered units still supersede older inventories.
Snapshots and historical holdings remain immutable; only the current view is
filtered. Coverage is local to one platform and one bound account.
"""
from datetime import datetime
from decimal import Decimal
from .errors import ConnectorError


def matches(rule,holding):
    for key,value in rule.model_dump(exclude_none=True).items():
        if key=='symbol_prefix':
            if not holding.symbol.startswith(value):return False
        elif getattr(holding,key)!=value:return False
    return True


def describe(manifest,batch):
    scope=manifest.scopes[batch.scope]
    if not scope.covers:return {}
    assigned={name:{'holdings':[],'liabilities':[]} for name in scope.covers}
    applicable={name:c for name,c in manifest.coverage.items() if not c.scopes or batch.scope in c.scopes}
    remainder=next((name for name,c in applicable.items() if c.remaining_holdings),None)
    for index,h in enumerate(batch.holdings):
        candidates=[name for name,c in applicable.items() if any(matches(rule,h) for rule in c.holdings)]
        if not candidates and remainder:candidates=[remainder]
        if len(candidates)!=1 or candidates[0] not in assigned:raise ConnectorError('EVIDENCE')
        assigned[candidates[0]]['holdings'].append(index)
    for currency in batch.liabilities:
        candidates=[name for name,c in applicable.items() if currency in c.liabilities]
        if len(candidates)!=1 or candidates[0] not in assigned:raise ConnectorError('EVIDENCE')
        assigned[candidates[0]]['liabilities'].append(currency)
    return {'coverage_units':assigned,'identity_partition':scope.identity_partition or batch.scope}


def slots(manifest,scopes):
    return {unit for scope in scopes for unit in (manifest.scopes[scope].covers or [scope])}


def account_scope(snap):
    # Only host acquisition/migration metadata can supply this field. Guests do
    # not submit Snapshot.summary or decide relationships between local accounts.
    return snap.get('summary',{}).get('coverage_account_id',snap.get('account_id'))


def compose(snapshots,*,keep_empty=False):
    winners={};partial={}
    def position(snap,index):
        holding=snap['holdings'][index]
        return snap.get('summary',{}).get('coverage_keys',{}).get(str(index),holding.get('market','')+':'+holding['symbol'])
    for snap in snapshots:
        units=snap.get('summary',{}).get('coverage_units')
        if not managed(snap) or not units:continue
        scope=(snap.get('platform_id'),account_scope(snap))
        rank=(datetime.fromisoformat(snap['as_of']),snap.get('summary',{}).get('coverage_order',2),
            datetime.fromisoformat(snap.get('fetched_at',snap['as_of'])))
        for unit,data in units.items():
            key=(*scope,unit)
            if unit in snap.get('summary',{}).get('partial_coverage',[]):
                for index in data['holdings']:
                    item=(*key,position(snap,index))
                    if item not in partial or rank>partial[item][0]:partial[item]=(rank,snap['id'])
            elif key not in winners or rank>winners[key][0]:winners[key]=(rank,snap['id'])
    result=[]
    for snap in snapshots:
        units=snap.get('summary',{}).get('coverage_units')
        if not managed(snap) or not units:
            result.append(snap);continue
        scope=(snap.get('platform_id'),account_scope(snap))
        indices=set();currencies=set();selected=False
        for name,data in units.items():
            complete=winners.get((*scope,name))
            if name in snap.get('summary',{}).get('partial_coverage',[]):
                for index in data['holdings']:
                    candidate=partial[(*scope,name,position(snap,index))]
                    if candidate[1]==snap['id'] and (not complete or candidate[0]>complete[0]):
                        indices.add(index);selected=True
            elif complete and complete[1]==snap['id']:
                selected=True;currencies.update(data['liabilities'])
                for index in data['holdings']:
                    candidate=partial.get((*scope,name,position(snap,index)))
                    if not candidate or complete[0]>=candidate[0]:indices.add(index)
        if not selected:continue
        holdings=[h for i,h in enumerate(snap['holdings']) if i in indices]
        liabilities={c:v for c,v in snap.get('liabilities',{}).items() if c in currencies}
        # Keep complete empty heads as evidence for financial/current-reference
        # consumers. They suppress older units without adding a portfolio row.
        if not holdings and not liabilities and not keep_empty:continue
        totals={}
        for h in holdings:
            if h.get('value') is not None:totals[h['currency']]=totals.get(h['currency'],Decimal(0))+Decimal(h['value'])
        summary={**snap['summary'],'totals':{c:format(v,'f') for c,v in totals.items()}}
        result.append({**snap,'holdings':holdings,'liabilities':liabilities,'summary':summary})
    return result


def managed(snap):
    summary=snap.get('summary',{})
    return ((snap.get('adapter') or {}).get('protocol')==3 or bool(summary.get('migrated_coverage'))
            or snap.get('method')=='manual' and summary.get('manual_coverage',{}).get('protocol')==3)


def current_view(snapshots,*,keep_empty=False):
    # Legacy coverage rules only interpret records not yet migrated. Otherwise
    # they could filter rows before the generic, index-based coverage is applied.
    from ..usmart_desktop_data import compose_snapshots
    legacy=compose_snapshots([s for s in snapshots if not managed(s)])
    return compose([*legacy,*(s for s in snapshots if managed(s))],keep_empty=keep_empty)
