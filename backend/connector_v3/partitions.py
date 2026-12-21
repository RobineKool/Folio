"""Physical heads may be shared only by inventories of the same coverage.

Holding identity aliases do not authorize replacing a broader source's physical
head. This check uses host metadata, including complete empty heads, rather than
the currently visible (already composed) holdings.
"""
from ..portfolio import select_latest_snapshots
from .coverage import slots
from .errors import ConnectorError


def display_labels(manifest, account_id, partitions, connections):
    """Read-only labels for physical targets; these do not authorize a scope."""
    scopes=manifest.get('scopes',{})
    if not isinstance(scopes,dict):scopes={}
    result={}
    for partition in partitions:
        selected=[]
        for connection in connections:
            if connection['account_id']!=account_id:continue
            mapping=connection.get('partition_map') or {s:s for s in connection['scopes']}
            selected.extend(scope for scope in connection['scopes'] if mapping.get(scope)==partition)
        if not selected:
            selected=[scope for scope,spec in scopes.items() if spec.get('storage_partition')==partition] or [partition]
        labels=list(dict.fromkeys(scopes.get(scope,{}).get('label',scope) for scope in selected))
        result[partition]=' / '.join(labels) if any(scope in scopes for scope in selected) else ('完整持仓' if partition=='holdings' else partition)
    return result


def validate(manifest,connection,connections,snapshots,*,code='PARTITION'):
    mapping=connection.get('partition_map') or {s:s for s in connection['scopes']}
    if set(connection['scopes'])-manifest.scopes.keys():raise ConnectorError('AUTHORIZATION')
    if set(mapping)!=set(connection['scopes']) or len(set(mapping.values()))!=len(mapping):raise ConnectorError(code)
    assigned={mapping.get(scope,scope):slots(manifest,[scope]) for scope in connection['scopes']}
    for other in connections:
        if (other['id']==connection['id'] or other['account_id']!=connection['account_id']
                or other['adapter_id']!=connection['adapter_id']):continue
        previous=other.get('partition_map') or {s:s for s in other['scopes']}
        for scope in other['scopes']:
            partition=previous.get(scope,scope)
            covered=slots(manifest,[scope]) if scope in manifest.scopes else {scope}
            if partition in assigned and covered!=assigned[partition]:raise ConnectorError(code)
    for snap in select_latest_snapshots(snapshots):
        if snap.get('account_id')!=connection['account_id'] or snap.get('platform_id')!=connection['adapter_id']:continue
        partition=snap.get('partition_id','holdings')
        if partition not in assigned:continue
        summary=snap.get('summary',{})
        # Unknown legacy coverage cannot establish equivalence with a new scope.
        acquisition=summary.get('acquisition',{}) if (snap.get('adapter') or {}).get('protocol')==2 else {}
        previous_scope=summary.get('connector_scope') or (acquisition.get('scope') if acquisition.get('complete') is True else None)
        covered=set(summary.get('coverage_units') or [previous_scope or 'legacy:'+partition])
        if covered!=assigned[partition]:raise ConnectorError(code)


def validate_plan(manifest,plan):
    for connection in plan['drafts']:
        validate(manifest,connection,plan['drafts'],plan.get('snapshots',plan['state'].get('snapshots',[])),code='MIGRATION')


def account_partition(manifest, scope, summary=None):
    """A display group never changes the physical head, grant or cost identity."""
    summary = summary or {}
    scopes = manifest.get('scopes', {})
    spec = scopes.get(scope, {})
    key = summary.get('identity_partition') or spec.get('identity_partition') or scope
    root = scopes.get(key, {})
    # Display the signed root title verbatim. Never infer a title from punctuation.
    label = (summary.get('partition_title') or root.get('label') or
             summary.get('connector_scope_label') or spec.get('label') or key)
    return key, label


def account_partition_names(manifest):
    scopes = manifest.get('scopes', {})
    if not scopes or any(s.get('kind') != 'quantity' for s in scopes.values()):
        return []
    groups = dict(account_partition(manifest, name) for name in scopes)
    return list(groups.values())


def account_scope_status(package, account_id, connections):
    """Per-scope state for display. A physical partition never implies consent."""
    if not package or not package.get('installed'):
        return []
    from .bundled import retired_method
    ident = package['id']
    manifest = package['manifest']
    methods = {name: set(spec['scopes']) for name, spec in manifest['methods'].items()
               if not retired_method(ident, name)}
    scopes = {key: spec for key, spec in manifest['scopes'].items()
              if any(key in targets for targets in methods.values())}
    coverage = {key: set(spec.get('covers') or [key]) for key, spec in scopes.items()}
    selected, authorized, verified = set(), set(), set()
    for c in connections:
        if c['account_id'] != account_id or c['adapter_id'] != ident:
            continue
        targets = methods.get(c['method'], set())
        chosen = set(c['scopes'])
        selected.update(chosen & targets)
        grant = c.get('grant') or {}
        if not (package.get('enabled') and chosen <= targets and
                grant.get('package_digest') == package['active'] and
                grant.get('publisher') == package['publisher'] and
                grant.get('permissions') == package['permissions'] and
                grant.get('connection_id') == c['id'] and grant.get('account_id') == account_id and
                grant.get('method') == c['method'] and set(grant.get('scopes', [])) == chosen):
            continue
        authorized.update(chosen)
        if c.get('verified'):
            verified.update(chosen)
    return [{'id': key, 'label': spec['label'], 'selected': key in selected,
             'authorized': key in authorized, 'verified': key in verified,
             'overlaps': [other for other in coverage if other != key and coverage[key] & coverage[other]]}
            for key, spec in scopes.items()]
