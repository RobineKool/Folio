"""Historical protocol 2 query execution; not part of the current host."""
from . import network as _transport
from .package import AdapterError, read_json
from .policy_archive import validate_policy


def fetch(*args, **kwargs):
    # Keep historical transport injection bound to the shared transport module.
    return _transport.fetch(*args, **kwargs)


def query_policy(policy, operations, secret, parameters, *, network=None):
    """Policy comes ONLY from a maintainer-signed registry, never from a package."""
    from .json_paths import path_value
    import time
    responses = {}
    validate_policy(policy)
    deadline = time.monotonic() + 180
    for operation in operations:
        if operation not in policy['operations']:
            raise AdapterError('未核验的查询操作。')
        rule = policy['operations'][operation]
        params = dict(rule.get('constants', {}))
        if rule.get('time_parameters'):
            from datetime import datetime, timedelta, timezone
            end = datetime.now(timezone.utc)
            for name, spec in rule['time_parameters'].items():
                days = spec.get('lookback_days', 1)
                if type(days) is not int or not 0 <= days <= 366 or spec['source'] not in ('window_start', 'window_end'):
                    raise AdapterError('时间窗口策略无效。')
                stamp = end - timedelta(days=days) if spec['source'] == 'window_start' else end
                if spec.get('format') not in ('iso8601', 'epoch_ms'):
                    raise AdapterError('时间参数格式无效。')
                params[name] = stamp.isoformat() if spec['format'] == 'iso8601' else int(stamp.timestamp() * 1000)
        for name, field in rule.get('parameters', {}).items():
            value = parameters.get(field, '')
            if len(value) > 200:
                raise AdapterError('查询参数过长。')
            params[name] = value
        auth = policy['auth']
        headers = {}
        if auth['kind'] == 'bearer':
            headers['Authorization'] = 'Bearer ' + secret['api_key']
        elif auth['kind'] == 'header':
            headers[auth['header']] = secret['api_key']
        elif auth['kind'] != 'none':
            raise AdapterError('当前核心尚不支持此认证方式。')
        pagination = rule.get('pagination')
        pages, cursor, expected_total, visited = [], None, None, set()
        for page in range(1, 101):
            if time.monotonic() > deadline:
                raise AdapterError('查询超过三分钟，保留原持仓。')
            if pagination:
                if pagination['kind'] == 'page':
                    params[pagination['parameter']] = page
                elif cursor is not None:
                    params[pagination['parameter']] = cursor
            value = read_json(fetch(policy['origin'] + rule['path'], network=network, method=rule['method'],
                                    headers=headers, params=params if rule.get('encoding', 'query') == 'query' else None,
                                    body=params if rule.get('encoding') == 'json' else None, limit=2 * 1024 * 1024))
            if not pagination:
                responses[operation] = value
                break
            rows = path_value(value, pagination['rows'])
            if not isinstance(rows, list) or sum(len(p) for p in pages) + len(rows) > 10000:
                raise AdapterError('API 分页内容异常。')
            pages.append(rows)
            if pagination['kind'] == 'page':
                total = path_value(value, pagination['total'])
                count = sum(map(len, pages))
                if type(total) is not int or count > total or (not rows and count < total) or (expected_total is not None and total != expected_total):
                    raise AdapterError('API 分页不完整。')
                expected_total = total
                done = count == total
            else:
                previous, cursor = cursor, path_value(value, pagination['next'])
                done = cursor in (None, '')
                if not done and (not isinstance(cursor, str) or len(cursor) > 500 or cursor == previous or cursor in visited):
                    raise AdapterError('API 分页游标异常。')
                if not done:
                    visited.add(cursor)
            if done:
                responses[operation] = {'rows': [row for batch in pages for row in batch], 'complete': True}
                break
        else:
            raise AdapterError('API 分页达到上限，未覆盖持仓。')
    return responses
