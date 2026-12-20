"""Sum platform-reported amounts without mixing labels, currencies or cost P&L."""
from decimal import Decimal, InvalidOperation, localcontext


def connector_provenance(snapshot):
    """Project the host's source identity, never a guest-supplied provider label.

    Historical imports without this protocol's acquisition evidence are not
    promoted merely because their summaries contain similarly named fields.
    """
    adapter = snapshot.get('adapter') or {}
    summary = snapshot.get('summary') or {}
    platform = snapshot.get('platform_id')
    provider = summary.get('provider')
    if (snapshot.get('method') == 'connector' and adapter.get('protocol') == 3
            and platform and adapter.get('id') == platform
            and snapshot.get('source') == 'custom.' + platform
            and summary.get('valuation') == 'source'
            and isinstance(provider, str) and provider.strip()):
        return {'source': snapshot['source'], 'provider': provider}
    return None


def summarize_reported_returns(holdings):
    groups = {}
    for row in holdings:
        reported = row.get('reported_returns')
        if row.get('excluded') or row.get('hidden_by_default') or not reported:
            continue
        origin = row.get('reported_returns_source')
        if not origin or origin.get('source') != row.get('source'):
            # Compatibility for existing native web history. No generic unknown
            # provider fallback: unrelated legacy summaries must stay separate.
            from .legacy_portfolio import historical_web
            if not historical_web(row.get('source'), row.get('method')):
                continue
            origin = {'source': row['source'], 'provider': '理财通'}
        key = (origin['source'], origin['provider'], row['currency'], reported['daily_label'], reported['cumulative_label'])
        if key not in groups:
            groups[key] = {**origin, 'currency': row['currency'],
                'daily_label': reported['daily_label'], 'cumulative_label': reported['cumulative_label'],
                'count': 0, 'daily_known': 0, 'cumulative_known': 0,
                'daily': Decimal(0), 'cumulative': Decimal(0),
                'oldest_read_at': row['as_of'], 'newest_read_at': row['as_of']}
        group = groups[key]
        group['count'] += 1
        group['oldest_read_at'] = min(group['oldest_read_at'], row['as_of'])
        group['newest_read_at'] = max(group['newest_read_at'], row['as_of'])
        for field in ('daily', 'cumulative'):
            try:
                amount = Decimal(reported.get(field))
            except (TypeError, ValueError, InvalidOperation):
                continue
            if amount.is_finite():
                # Candidate amounts have up to 35 digits; adding multiple rows
                # must not round them at Decimal's default 28-digit precision.
                with localcontext() as context:
                    context.prec = 72
                    group[field] += amount
                group[field + '_known'] += 1
    return [{**g, **{field: str(g[field]) if g[field + '_known'] else None
                    for field in ('daily', 'cumulative')}} for g in groups.values()]
