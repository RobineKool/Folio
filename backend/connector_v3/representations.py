"""Signed receipt relationships over independently verified quantity sources.

Raw receipt shares are retained. A relationship only suppresses their separate
valuation while a fresh, positive target from the same authority is present.
Shares and target quantities deliberately have no equality or exchange-rate rule.
"""
from datetime import datetime
from decimal import Decimal

from ..adapters.package import canonical,digest

CAPABILITY='portfolio.representations.v1'
PREFIX_CAPABILITY='portfolio.representation_prefixes.v1'
DEFAULT_SUFFIX_CHARS='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'


def suffix_matches(rule,symbol):
    chars = rule.suffix_characters or DEFAULT_SUFFIX_CHARS
    first = rule.suffix_first or chars
    return (rule.min_suffix<=len(symbol)<=rule.max_suffix and bool(symbol)
            and symbol[0] in first and all(ch in chars for ch in symbol))


def prefix_matches(rule,symbol):
    return (symbol not in rule.exclude_symbols
            and symbol.startswith(rule.prefix)
            and suffix_matches(rule,symbol[len(rule.prefix):]))


def intersects(a0,a1,b0,b1):return max(a0,b0)<=min(a1,b1)


def chained(rule,target):
    if hasattr(rule,'target_symbol'):
        return (any(r.market==rule.target_market and r.symbol==rule.target_symbol for r in target.representations) or
            any(r.market==rule.target_market and prefix_matches(r,rule.target_symbol) for r in target.representation_prefixes))
    return (any(r.market==rule.target_market and suffix_matches(rule,r.symbol) for r in target.representations) or
        any(r.market==rule.target_market and intersects(rule.min_suffix,rule.max_suffix,
            len(r.prefix)+r.min_suffix,len(r.prefix)+r.max_suffix) for r in target.representation_prefixes))


def validate_manifest(manifest):
    for name,scope in manifest.scopes.items():
        rules=[*scope.representations,*scope.representation_prefixes]
        if not rules:continue
        if CAPABILITY not in manifest.required_host_capabilities:raise ValueError('Missing representation capability')
        if scope.kind!='quantity' or len({(r.market,r.symbol) for r in scope.representations})!=len(scope.representations):
            raise ValueError('Invalid representation source')
        if scope.representation_prefixes:
            if PREFIX_CAPABILITY not in manifest.required_host_capabilities:raise ValueError('Missing representation prefix capability')
            if len({(r.market,r.prefix) for r in scope.representation_prefixes})!=len(scope.representation_prefixes):
                raise ValueError('Repeated receipt prefix')
            for index,left in enumerate(scope.representation_prefixes):
                for right in scope.representation_prefixes[index+1:]:
                    if (left.market==right.market and (left.prefix.startswith(right.prefix) or right.prefix.startswith(left.prefix)) and
                            intersects(len(left.prefix)+left.min_suffix,len(left.prefix)+left.max_suffix,
                                len(right.prefix)+right.min_suffix,len(right.prefix)+right.max_suffix)):
                        raise ValueError('Ambiguous receipt prefixes')
        for r in rules:
            target=manifest.scopes.get(r.target_scope)
            if (not target or target.kind!='quantity' or r.target_scope==name or
                    chained(r,target)):
                raise ValueError('Invalid or chained representation target')
        for method in manifest.methods.values():
            if name not in method.scopes:continue
            if (method.kind!='api' or not method.proof or method.proof.get('kind')!='http_portfolio' or
                    any(r.target_scope not in method.scopes for r in rules)):
                raise ValueError('Representation requires independently verified API scopes')


def authority(vault,package,manifest,connection,fingerprint,namespace):
    """An opaque epoch, never a dictionary-testable hash of a user's API key."""
    from .credentials import generation
    epoch=generation(vault,package,manifest,connection)
    return digest(canonical([manifest.id,package.publisher,package.digest,connection['account_id'],
        connection['id'],connection['method'],namespace,fingerprint,epoch]))


def describe(manifest,batch,binding):
    scope=manifest.scopes[batch.scope]
    rules=[r.model_dump(mode='json') for r in scope.representations]
    for holding in batch.holdings:
        for r in scope.representation_prefixes:
            symbol=holding.symbol;suffix=symbol[len(r.prefix):]
            if holding.market!=r.market or not prefix_matches(r,symbol):continue
            # Materialize only the declared bounded transformation. Matching
            # still requires a separate fresh positive product component.
            if any(v['market']==holding.market and v['symbol']==symbol for v in rules):continue
            rules.append({'market':r.market,'symbol':symbol,'target_scope':r.target_scope,'target_market':r.target_market,
                'target_symbol':suffix,'group':r.group,'label':r.label+' '+suffix,'max_age_seconds':r.max_age_seconds})
    groups=batch._quantity_groups
    targets={r.target_scope for s in manifest.scopes.values() for r in [*s.representations,*s.representation_prefixes]}
    if not rules and not groups and batch.scope not in targets:return {}
    return {'representations':{'version':1,'authority':binding,
        'source_label':manifest.scopes[batch.scope].label,
        'rules':rules,'groups':groups}}


def declaration(snap,holding):
    summary=snap.get('summary',{})
    if ((snap.get('adapter') or {}).get('protocol')!=3 or snap.get('method')!='connector' or
            summary.get('identity_kind')!='stable' or not summary.get('identity_namespace') or
            not summary.get('account_fingerprint')):return None
    metadata=summary.get('representations') or {}
    if not isinstance(metadata,dict) or type(metadata.get('version')) is not int or metadata['version']!=1 or not metadata.get('authority'):return None
    from .schema import Representation
    try:
        rule=next((r for r in metadata.get('rules',[]) if isinstance(r,dict) and
            r.get('market')==holding.get('market') and r.get('symbol')==holding['symbol']),None)
        return Representation.model_validate(rule).model_dump() if rule else None
    except (TypeError,ValueError):return None


def match(snap,holding,snapshots):
    rule=declaration(snap,holding)
    if not rule:return None
    try:
        quantity=Decimal(holding['quantity'])
        if not quantity.is_finite() or quantity<=0:return None
        source=snap['summary'];binding=source['representations']['authority']
        candidates=[s for s in snapshots if s.get('platform_id')==snap.get('platform_id') and
            s.get('account_id')==snap.get('account_id') and s.get('connection_id')==snap.get('connection_id') and
            s.get('summary',{}).get('connector_scope')==rule['target_scope']]
        if not candidates or not all(snap.get(k) for k in ('platform_id','account_id','connection_id')):return None
        # Do not fall back to an older matching authority if the current source
        # changed key/package/identity, became empty, or lost its target row.
        target=max(candidates,key=lambda s:(datetime.fromisoformat(s['as_of']),datetime.fromisoformat(s['fetched_at'])))
        summary=target.get('summary',{});metadata=summary.get('representations') or {}
        if (metadata.get('version')!=1 or metadata.get('authority')!=binding or
                summary.get('identity_kind')!='stable' or target.get('method')!='connector' or
                (target.get('adapter') or {}).get('protocol')!=3 or
                source.get('account_fingerprint')!=summary.get('account_fingerprint') or
                source.get('identity_namespace')!=summary.get('identity_namespace') or
                abs((datetime.fromisoformat(snap['as_of'])-datetime.fromisoformat(target['as_of'])).total_seconds())>rule['max_age_seconds']):return None
        row=next((h for h in target['holdings'] if h.get('market')==rule['target_market'] and h['symbol']==rule['target_symbol']),None)
        # An independently held asset with the *full* code is ambiguous; do
        # not suppress it merely because its letters also fit a receipt rule.
        if any(h['symbol']==holding['symbol'] for h in target['holdings']):return None
        if not row:return None
        total=Decimal(row['quantity']);key=rule['target_market']+':'+rule['target_symbol']
        component=Decimal(metadata['groups'].get(rule['group'],{}).get(key,'0')) if rule['group'] else total
        if not total.is_finite() or not component.is_finite() or not 0<component<=total:return None
        from ..portfolio import holding_id
        return {'symbol':row['symbol'],'holding_id':holding_id(target,row),'snapshot_id':target['id'],
            'account':target['account'],'as_of':target['as_of'],'matched_quantity':str(component),
            'total_quantity':str(total),'provider':summary['provider'],'label':rule['label'],
            'source_label':source['representations']['source_label'],'max_age_seconds':rule['max_age_seconds']}
    except (KeyError,TypeError,ValueError,ArithmeticError,AttributeError):return None
