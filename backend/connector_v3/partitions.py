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
    raw_scopes=manifest.get('scopes',{}) if isinstance(manifest,dict) else {}
    scopes={k:v for k,v in raw_scopes.items() if isinstance(k,str) and isinstance(v,dict)} if isinstance(raw_scopes,dict) else {}
    result={}
    for partition in partitions:
        selected=[]
        for connection in connections:
            if connection['account_id']!=account_id:continue
            mapping=connection['partition_map']
            selected.extend(scope for scope in connection['scopes'] if mapping.get(scope)==partition)
        if not selected:
            selected=[scope for scope,spec in scopes.items() if spec.get('storage_partition')==partition] or [partition]
        labels=list(dict.fromkeys(
            (scopes[scope].get('label') if isinstance(scopes.get(scope,{}).get('label'),str) and scopes[scope].get('label') else scope)
            for scope in selected
        ))
        result[partition]=' / '.join(labels) if any(scope in scopes for scope in selected) else ('完整持仓' if partition=='holdings' else partition)
    return result


def validate(manifest,connection,connections,snapshots,*,code='PARTITION'):
    mapping=connection['partition_map']
    if set(connection['scopes'])-manifest.scopes.keys():raise ConnectorError('AUTHORIZATION')
    if set(mapping)!=set(connection['scopes']) or len(set(mapping.values()))!=len(mapping):raise ConnectorError(code)
    assigned={mapping[scope]:slots(manifest,[scope]) for scope in connection['scopes']}
    for other in connections:
        if (other['id']==connection['id'] or other['account_id']!=connection['account_id']
                or other['adapter_id']!=connection['adapter_id']):continue
        previous=other['partition_map']
        for scope in other['scopes']:
            partition=previous[scope]
            covered=slots(manifest,[scope]) if scope in manifest.scopes else {scope}
            if partition in assigned and covered!=assigned[partition]:raise ConnectorError(code)
    for snap in select_latest_snapshots(snapshots):
        if snap.get('account_id')!=connection['account_id'] or snap.get('platform_id')!=connection['adapter_id']:continue
        partition=snap.get('partition_id','holdings')
        if partition not in assigned:continue
        summary=snap.get('summary',{})
        previous_scope=summary.get('connector_scope')
        covered=set(summary.get('coverage_units') or ([previous_scope] if previous_scope else []))
        if covered!=assigned[partition]:raise ConnectorError(code)


def account_partition(manifest, scope, summary=None):
    """A display group never changes the physical head, grant or cost identity."""
    summary = summary or {}
    raw_scopes = manifest.get('scopes', {}) if isinstance(manifest, dict) else {}
    scopes = raw_scopes if isinstance(raw_scopes, dict) else {}
    spec = scopes.get(scope) if isinstance(scopes.get(scope), dict) else {}
    key = summary.get('identity_partition') or spec.get('identity_partition') or scope
    root = scopes.get(key) if isinstance(scopes.get(key), dict) else {}
    # Display the signed root title verbatim. Never infer a title from punctuation.
    label = (summary.get('partition_title') or root.get('label') or
             summary.get('connector_scope_label') or spec.get('label') or key)
    return key, label


def account_partition_names(manifest):
    raw_scopes = manifest.get('scopes', {}) if isinstance(manifest, dict) else {}
    if not isinstance(raw_scopes, dict):
        return []
    groups = dict(account_partition(manifest, name) for name, spec in raw_scopes.items() if isinstance(name, str) and isinstance(spec, dict))
    return list(groups.values())


def account_scope_status(package, account_id, connections, *, vault=None, blobs=None):
    """Per-scope state for display derived from the single host runtime state."""
    from .state import connection_state, package_state
    pkg = package_state(vault, package, blobs=blobs)
    if not pkg.installed or pkg.manifest is None:
        return []
    ident = pkg.record['id']
    manifest = pkg.manifest
    methods = {name: set(spec.scopes) for name, spec in manifest.methods.items()}
    scopes = {key: spec for key, spec in manifest.scopes.items()
              if any(key in targets for targets in methods.values())}
    coverage = {key: set(spec.covers or [key]) for key, spec in scopes.items()}
    selected, authorized, ready, verified, executable = set(), set(), set(), set(), set()
    for c in connections:
        if c['account_id'] != account_id or c['adapter_id'] != ident:
            continue
        status = connection_state(pkg, c, vault=vault)
        if status.task_removed:
            continue
        chosen = set(c['scopes'])
        selected.update(chosen)
        if status.authorized:
            authorized.update(chosen)
        if status.ready:
            ready.update(chosen)
        if status.verified:
            verified.update(chosen)
        if status.executable:
            executable.update(chosen)
    return [{'id': key, 'label': spec.label, 'selected': key in selected,
             'installed': pkg.installed, 'enabled': pkg.enabled,
             'authorized': key in authorized, 'ready': key in ready,
             'verified': key in verified, 'executable': key in executable,
             'overlaps': [other for other in coverage if other != key and coverage[key] & coverage[other]]}
            for key, spec in scopes.items()]
