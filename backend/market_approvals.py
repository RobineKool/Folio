"""Explicit public ticker consent for current local holdings, without reimport."""
from pydantic import BaseModel,ConfigDict,Field

from .adapters.package import canonical,digest
from .identities import stable
from .instruments import identify,apply_quote_approval
from .portfolio import latest_snapshots


class ApprovalBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    revision: str = Field(pattern=r'^[0-9a-f]{64}$')
    selected: list[str] = Field(min_length=1,max_length=1000)


def pending(vault):
    items={}
    for snap in latest_snapshots(vault):
        for holding in snap['holdings']:
            holding=apply_quote_approval(vault,snap,holding)
            if not needs_approval(snap,holding):continue
            key=stable('quote',snap['account_id'],holding.get('market',''),holding['symbol'])
            account=vault.get('account',snap['account_id'],{})
            items[key]={'id':key,'account_id':snap['account_id'],'account':account.get('name',snap['account']),
                'market':holding.get('market',''),'symbol':holding['symbol']}
    rows=sorted(items.values(),key=lambda v:v['id'])
    return {'revision':digest(canonical(rows)),'items':rows}


def needs_approval(snapshot, holding):
    from . import quote_sources
    if not snapshot.get('account_id') or holding.get('quote_approved', True):
        return False
    meta = identify(snapshot['source'], {**holding, 'quote_approved': True})
    if meta['category'] == 'money_fund':
        return False
    spec = quote_sources.MARKETS.get(meta['market'])
    if not spec or spec.kind == 'fx':
        return False
    if not spec.require_quantity_for_approval:
        # Historical prices can measure risk even when the source only supplies value.
        return True
    return (holding.get('quantity') is not None
            and snapshot.get('summary', {}).get('valuation') != 'source')


def approve(vault,body):
    with vault.transaction():
        current=pending(vault);items={v['id']:v for v in current['items']}
        if body.revision!=current['revision'] or len(set(body.selected))!=len(body.selected) or set(body.selected)-items.keys():
            raise ValueError('行情授权列表已变化，请重新打开后核对。')
        for key in body.selected:
            row=items[key]
            vault.put('quote_approval',key,{k:row[k] for k in ('account_id','market','symbol')})
    return {'ok':True,'approved':len(body.selected)}
