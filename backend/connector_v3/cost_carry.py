"""Host-derived eligibility for an explicit equal-quantity cost confirmation."""

POLICY='confirmed_equal_quantity.v1'


def same_identity(current, previous):
    """An identical remote label is meaningful only in the same identity namespace."""
    left, right = current.get('summary', {}), previous.get('summary', {})
    return (all(current.get(k) and current[k] == previous.get(k) for k in ('platform_id', 'account_id'))
            and left.get('identity_kind') == right.get('identity_kind') == 'stable'
            and all(left.get(k) and left[k] == right.get(k)
                    for k in ('identity_namespace', 'account_fingerprint')))


def describe(manifest,batch,receipts):
    # This runs only after independent financial verification. A guest result
    # has no cost-policy field and cannot opt itself into continuation.
    if batch.kind!='quantity_value' or batch.timestamp_kind!='source' or batch.valuation!='source':return {}
    if len(batch.evidence)!=1:return {}
    record=receipts.get(batch.evidence[0],{})
    op=manifest.operations.get(record.get('operation'))
    if not op or op.capability!='file.read_text':return {}
    proof=op.spec.get('proof') or {}
    if proof.get('kind')!='paged_portfolio' or proof.get('scope')!=batch.scope:return {}
    return {'cost_carry':POLICY}
