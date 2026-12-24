"""Protocol 3 settlement boundary. Convert independently verified evidence to
the host's standard asset table without permissions to write to the ledger.
"""
import time
from decimal import Decimal

from ..adapters.package import canonical, digest
from ..models import Holding, Snapshot
from .coverage import describe as coverage_description
from .errors import ConnectorError
from .cost_carry import describe as cost_carry_description
from .representations import describe as representation_description
from .instrument_evidence import describe as instrument_description


def partition_title(manifest, scope):
    root = manifest.scopes[scope].identity_partition or scope
    return manifest.scopes[root].label


def evidence_summary(manifest, batch, identity, output):
    """Preserve provenance, not raw pages, identities, mail or credential material."""
    refs = list(dict.fromkeys([*identity.evidence, *batch.evidence]))
    if not batch.holdings and (not batch.empty_evidence or batch.empty_evidence not in batch.evidence):
        raise ConnectorError('EVIDENCE')
    evidence = []
    for ref in refs:
        receipt = output.receipts.get(ref)
        if not receipt or receipt['operation'] not in manifest.methods[output.method].operations:
            raise ConnectorError('EVIDENCE')
        evidence.append({'ref': ref, 'operation': receipt['operation'],
                         'identity': ref in identity.evidence, 'inventory': ref in batch.evidence})
    # A verified transaction replay must first reconstruct its entire scope.
    # Deltas and page fragments have no direct ledger write path.
    return {'version': 1, 'mode': 'full', 'complete': True,
            'acquisition': 'baseline_and_activity' if batch._position_reconstruction else 'inventory',
            'method': output.method, 'method_label': manifest.methods[output.method].label,
            'coverage': manifest.scopes[batch.scope].covers or [batch.scope],
            'empty_confirmed': not batch.holdings,
            'empty_ref': batch.empty_evidence if not batch.holdings else None, 'evidence': evidence}


def standardize(*, package, manifest, connection, account, output, result, fingerprint,
                namespace, stamp, representation_binding=None, cost_context=None):
    selected = set(connection['scopes'])
    if (output.simulation or output.method != connection['method']
            or output.package_digest != package.digest or output.permissions != connection['grant']['permissions']
            or connection['account_id'] != account['id'] or account['platform_id'] != manifest.id
            or connection['adapter_id'] != manifest.id
            or {b.scope for b in result.batches} != selected):
        raise ConnectorError('EVIDENCE')
    if output.deadline and time.monotonic() >= output.deadline:
        raise ConnectorError('TIMEOUT')
    key = connection['id']
    snapshots = []
    for batch in sorted([*result.history,*result.batches],key=lambda b:b.as_of):
        if batch.scope not in selected or batch.kind != manifest.scopes[batch.scope].kind:
            raise ConnectorError('EVIDENCE')
        proof = evidence_summary(manifest, batch, result.identity, output)
        proof['adjustments'] = sorted(batch._adjustments)
        if any(h.value is not None and Decimal(h.value) < 0 and
               (h.market or h.symbol not in batch._adjustments) for h in batch.holdings):
            raise ConnectorError('EVIDENCE')
        coverage = coverage_description(manifest, batch)
        cost_policy = cost_carry_description(manifest, batch, output.receipts, output.method)
        identity_partition = manifest.scopes[batch.scope].identity_partition or batch.scope
        statement_activity = (
            batch.cost_activity.model_dump(mode='json')
            if (batch.cost_activity and manifest.methods[output.method].cost_policy
                and manifest.methods[output.method].cost_policy.mode == 'statement_activity.v1')
            else None
        )
        raw=batch.model_dump(mode='json',exclude={'evidence','empty_evidence'})
        relations=representation_description(manifest,batch,representation_binding) if representation_binding else {}
        instruments=instrument_description(batch)
        positions={'position_reconstruction':batch._position_reconstruction} if batch._position_reconstruction else {}
        if batch._position_quotes:positions['position_quotes']=batch._position_quotes
        if batch._pooled_activity:
            positions['pooled_activity']=batch._pooled_activity
        if cost_context and batch.scope in cost_context['activity']['scopes']:positions['pooled_authority']=cost_context['binding']
        policy_semantics = {k: v for k, v in cost_policy.items() if k != 'cost_carry_note'}
        if 'statement_calendar' in policy_semantics:
            policy_semantics['statement_calendar'] = {
                k: v for k, v in policy_semantics['statement_calendar'].items() if k != 'confirmation_note'
            }
        semantics = {
            'platform_id': manifest.id,
            'account_id': account['id'],
            'identity_namespace': namespace,
            'identity_kind': result.identity.kind,
            'account_fingerprint': fingerprint,
            'identity_partition': identity_partition,
            'asset_coverage': proof['coverage'],
            'adjustments': proof['adjustments'],
            'acquisition': proof['acquisition'],
            'coverage': coverage,
            'cost_policy': policy_semantics,
            'statement_activity_enabled': statement_activity is not None,
        }
        raw.update(relations);raw.update(instruments);raw.update(positions)
        raw['host_semantics'] = semantics
        source_hash=digest(canonical(raw))
        snapshots.append(Snapshot(source='custom.'+manifest.id,platform_id=manifest.id,account_id=account['id'],
            account=account['id'],partition_id=connection['partition_map'][batch.scope],
            connection_id=key,method='connector',as_of=batch.as_of,
            holdings=[Holding(**{**h.model_dump(mode='json',exclude={'reported_returns'}),
                **({'cost':batch._position_reconstruction['remaining_costs'][h.market+':'+h.symbol]}
                    if h.market+':'+h.symbol in batch._position_reconstruction.get('remaining_costs',{}) else {}),
                **batch._position_quotes.get('prices',{}).get(h.market+':'+h.symbol,{})},
                quote_approved=False) for h in batch.holdings],liabilities=batch.liabilities,
            warnings=batch.warnings,
            source_hash=source_hash,adapter={'id':manifest.id,'protocol':3,'version':manifest.version,'digest':package.digest},
            summary={'asset_table':proof,'partition_title':partition_title(manifest, batch.scope),
                'identity_partition':identity_partition,
                'kind':batch.kind,'connector_scope':batch.scope,'connector_scope_label':manifest.scopes[batch.scope].label,
                'totals':batch.totals,'account_fingerprint':fingerprint,'acquired_at':stamp,
                'identity_namespace':namespace,'identity_kind':result.identity.kind,
                **coverage,
                **cost_policy,
                **relations,
                **instruments,
                **positions,
                'timestamp_kind':batch.timestamp_kind,'valuation':'quantity' if batch.kind=='quantity' else batch.valuation,'provider':manifest.name,
                'statement_activity':statement_activity,
                **({'reported_totals':{**batch.reported_totals.model_dump(),'provider':manifest.name}} if batch.reported_totals else {}),
                'reported_returns':{h.market+':'+h.symbol:{**h.reported_returns.model_dump(),'provider':manifest.name}
                    for h in batch.holdings if h.reported_returns}}))
    return snapshots
