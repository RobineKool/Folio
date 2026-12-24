"""Host-owned import provenance; never inferred from names or guest fields."""


def connection_owner(snapshot):
    return snapshot.get('connection_id')


def overlapping_connections(vault,snapshot):
    from .coverage import managed,account_scope
    if not managed(snapshot):return set()
    units=set(snapshot.get('summary',{}).get('coverage_units',{}))
    if not units:return set()
    from .state import safe_manifest
    manifest=safe_manifest(vault.get('connector_package',snapshot.get('platform_id')))
    scopes=manifest.get('scopes',{})
    return {c['id'] for c in vault.all('connector_connection')
        if c['adapter_id']==snapshot.get('platform_id') and c['account_id']==account_scope(snapshot)
        and units.intersection(unit for scope in c['scopes'] for unit in (scopes.get(scope,{}).get('covers') or [scope]))}
