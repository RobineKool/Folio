"""Read-only timeline of host jobs and protocol 3 connector runs."""


def recent_events(vault, limit=30):
    events = list(vault.all('event'))
    for run in vault.all('import_run'):
        adapter = run.get('adapter', {})
        if not (adapter.get('id') and adapter.get('version') and run.get('at') and run.get('connection_id')):
            continue
        source = adapter['id']
        fallback = source + ' · 连接 ' + run['connection_id'][:8]
        events.append({'id': 'connector:' + run['id'], 'source': source,
                       'name': run.get('display_name') or fallback,
                       'version': adapter['version'], 'code': run.get('code'),
                       **({'policy_version': adapter['policy']['version']} if adapter.get('policy', {}).get('version') else {}),
                       'at': run['at'], 'message': run['message'],
                       'status': 'cancelled' if run.get('code') == 'CANCELLED' else run['status']})
    return sorted(events, key=lambda event: event['at'], reverse=True)[:limit]
