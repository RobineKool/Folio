"""Host-derived eligibility for an explicit equal-quantity cost confirmation."""

POLICY='confirmed_equal_quantity.v1'


def same_identity(current, previous):
    """An identical remote label is meaningful only in the same identity namespace."""
    left, right = current.get('summary', {}), previous.get('summary', {})
    return (all(current.get(k) and current[k] == previous.get(k) for k in ('platform_id', 'account_id'))
            and left.get('identity_kind') == right.get('identity_kind') == 'stable'
            and all(left.get(k) and left[k] == right.get(k)
                    for k in ('identity_namespace', 'account_fingerprint')))


def describe(manifest, batch, receipts, method):
    """A signed request for a facility is not evidence of eligibility."""
    task = manifest.methods[method]
    policy = task.cost_policy
    if (not policy or batch.kind != 'quantity_value' or batch.timestamp_kind != 'source'
            or batch.scope not in task.scopes or len(batch.evidence) != 1):
        return {}
    operation = receipts.get(batch.evidence[0], {}).get('operation')
    if operation not in task.operations:
        return {}
    op = manifest.operations[operation]
    if op.capability != 'file.read_text' or (op.spec.get('proof') or {}).get('scope') != batch.scope:
        return {}
    if policy.mode == 'statement_activity.v1':
        if not batch.cost_activity:
            return {}
        return {'statement_calendar': policy.model_dump(mode='json')}
    if policy.mode != POLICY or batch.valuation != 'source':
        return {}
    result = {'cost_carry': POLICY}
    note = getattr(policy, 'confirmation_note', '')
    if note:
        result['cost_carry_note'] = note
    return result
