"""Host-owned import provenance; never inferred from names or guest fields."""


def connection_owner(snapshot):
    summary=snapshot.get('summary',{})
    # Presence with None explicitly records that no duplicate task was adopted.
    if summary.get('migrated_coverage') and 'migration_connection_id' in summary:
        return summary['migration_connection_id']
    return snapshot.get('connection_id')


def overlapping_connections(vault,snapshot):
    from .coverage import managed,account_scope
    if not managed(snapshot):return set()
    units=set(snapshot.get('summary',{}).get('coverage_units',{}))
    if not units:return set()
    package=vault.get('connector_package',snapshot.get('platform_id'),{})
    scopes=package.get('manifest',{}).get('scopes',{})
    return {c['id'] for c in vault.all('connector_connection')
        if c['adapter_id']==snapshot.get('platform_id') and c['account_id']==account_scope(snapshot)
        and units.intersection(unit for scope in c['scopes'] for unit in (scopes.get(scope,{}).get('covers') or [scope]))}


RETAINED_KINDS={'config','job','baseline','cost_binance_basis','cost_basis_history','cost_report','cost_report_history'}


def retain_records(vault,references):
    """Bind exact retired records for later whole-platform cleanup, not execution."""
    from ..adapters.package import canonical,digest
    return [{'kind':kind,'id':ident,'digest':digest(canonical(value))} for kind,ident in sorted(set(references))
        if kind in RETAINED_KINDS and (value:=vault.get(kind,ident)) is not None]


def retained_records(vault,platform):
    import re
    from ..adapters.package import canonical,digest
    references=platform.get('connector_migration_retained_records',[])
    if not isinstance(references,list) or len(references)>100000:raise ValueError('Invalid retained record list')
    result={}
    for ref in references:
        if (not isinstance(ref,dict) or set(ref)!={'kind','id','digest'} or type(ref['kind']) is not str
                or ref['kind'] not in RETAINED_KINDS or type(ref['id']) is not str or not 1<=len(ref['id'])<=1000
                or type(ref['digest']) is not str or not re.fullmatch('[a-f0-9]{64}',ref['digest'])):
            raise ValueError('Invalid retained record')
        row=vault.get(ref['kind'],ref['id'])
        if row is None:continue  # Backups intentionally omit legacy job states.
        if digest(canonical(row))!=ref['digest']:raise ValueError('Retained record changed purpose')
        if ref['kind'] in ('config','job') and row.get('migrated_to')!=platform['id']:
            raise ValueError('Different retired configuration owner')
        result.setdefault(ref['kind'],{})[ref['id']]=row
    return result
