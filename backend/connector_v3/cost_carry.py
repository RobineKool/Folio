"""Host-derived eligibility for an explicit equal-quantity cost confirmation."""

POLICY='confirmed_equal_quantity.v1'


def same_identity(vault,current,previous):
    summary=current.get('summary',{});prior=previous.get('summary',{})
    fingerprint=summary.get('account_fingerprint')
    if not fingerprint:return False
    return prior.get('account_fingerprint') == fingerprint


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
