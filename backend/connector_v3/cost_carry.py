"""Host-derived eligibility for an explicit equal-quantity cost confirmation."""

POLICY='confirmed_equal_quantity.v1'


def same_identity(vault,current,previous):
    """Bridge only host-migrated digests after the new stable bind is committed."""
    summary=current.get('summary',{});prior=previous.get('summary',{})
    fingerprint=summary.get('account_fingerprint')
    if not fingerprint:return False
    if prior.get('account_fingerprint')==fingerprint:return True
    namespace=summary.get('identity_namespace')
    if (summary.get('identity_kind')!='stable' or not namespace or not prior.get('migrated_coverage')
            or prior.get('migrated_identity_namespace')!=namespace):return False
    account=vault.get('account',current.get('account_id',''),{})
    if (account.get('platform_id')!=current.get('platform_id') or
            account.get('connector_identities',{}).get(namespace)!=fingerprint):return False
    return any(rule.get('expected')==prior.get('account_fingerprint') and rule.get('length')==64
        for rule in account.get('connector_identity_constraints',{}).get(namespace,[]))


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
