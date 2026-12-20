"""Limit what a parser observes. The host keeps intact receipts for independent proof."""
from .errors import ConnectorError
from .http_evidence import HttpPortfolioProof, check
from .instrument_evidence import normalize


def observation_policy(method, scopes):
    proof = method.proof or {}
    if proof.get('kind') != 'http_portfolio':
        return {}
    plan = HttpPortfolioProof.model_validate(proof)
    inventory = {}
    evidence = set()
    for name in scopes:
        rule = plan.scopes[name]
        evidence.update(rule.evidence)
        for source in rule.inventory_sources():
            inventory.setdefault(source.operation, []).append((source.symbol, rule))

    policies = {}
    for name in sorted(evidence):
        op = plan.operations[name]
        sources = inventory.get(name, [])
        if sources and all(rule.include_markets or rule.exclude_markets for _, rule in sources):
            policies[name] = (op, sources)
        elif (not sources and op.rows and op.row_checks and not plan.activity
              and not op.numbered_pages and not op.windows and not op.scan_pages
              and all(c.kind == 'zero' and not c.when_operation for c in op.row_checks)
              and not any(s.positions or any(q.catalog and q.catalog.operation == name
                          for q in s.inventory_sources()) for s in (plan.scopes[k] for k in scopes))):
            # Pure absence checks: preserve the guest's pagination, not the list of
            # unselected positions. Duplicate and repeat checks use host receipts.
            policies[name] = (op, [])
    return policies


def _selected(row, sources):
    for symbol, rule in sources:
        code = row.get(symbol)
        if not isinstance(code, str) or not code or len(code) > 80:
            raise ConnectorError('EVIDENCE')
        market = normalize(rule, code)[0]['market']
        if (not rule.include_markets or market in rule.include_markets) and market not in rule.exclude_markets:
            return True
    return False


def guest_observation(policy, name, data):
    if name not in policy:
        return data
    op, sources = policy[name]
    response = data.get('response')
    rows = response.get(op.rows) if isinstance(response, dict) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ConnectorError('EVIDENCE')
    if sources:
        visible = [row for row in rows if _selected(row, sources)]
    else:
        for row in rows:
            check(row, op.row_checks, {})
        visible = []
    # Response digests and the omitted rows belong exclusively to host evidence.
    return {'response': {**response, op.rows: visible}}
