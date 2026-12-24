"""Explicit, snapshot-guarded cost confirmations; data stays in the encrypted vault."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from .models import now
from .portfolio import dashboard, holding_id

D = Decimal


def _carry_predecessor(vault,current,row,snapshots):
    from .connector_v3.coverage import managed
    from .connector_v3.cost_carry import POLICY,same_identity
    if not managed(current):return None
    if current.get('summary',{}).get('cost_carry')!=POLICY:return None
    # Find coverage from the raw snapshot: filtered current views can have
    # different indices. Name/currency/label comparisons are not account IDs.
    summary=current['summary'];units=summary.get('coverage_units',{})
    indices={i for i,h in enumerate(current['holdings']) if holding_id(current,h)==row['id']}
    covered={unit for unit,data in units.items() if indices&set(data['holdings'])}
    if units and not covered:return None
    partition=summary.get('identity_partition',current.get('partition_id','holdings'))
    for candidate in snapshots:
        if (candidate['id']==current['id'] or candidate.get('platform_id')!=current.get('platform_id')
                or not current.get('account_id') or candidate.get('account_id')!=current['account_id']):continue
        if datetime.fromisoformat(candidate['as_of'])>datetime.fromisoformat(current['as_of']):continue
        prior=candidate.get('summary',{})
        if prior.get('identity_partition',candidate.get('partition_id','holdings'))!=partition:continue
        if units:
            if not covered&set(prior.get('coverage_units',{})):continue
        elif candidate.get('partition_id','holdings')!=current.get('partition_id','holdings'):continue
        # Do not skip an intervening value-only, empty, revised or changed-
        # quantity source in order to find an older, convenient baseline.
        if datetime.fromisoformat(candidate['as_of'])==datetime.fromisoformat(current['as_of']):return None
        if prior.get('cost_carry') != POLICY or not same_identity(current,candidate):return None
        return candidate
    return None


class CostConflict(ValueError):
    pass


class CarryBody(BaseModel):
    holding_id: str
    snapshot_id: str
    previous_snapshot_id: str
    cost: Decimal = Field(ge=0, allow_inf_nan=False)
    confirmed_no_activity: Literal[True]


def carry_candidates(vault, current_rows, *, snapshots=None):
    candidates = []
    snapshots = sorted(vault.all('snapshot') if snapshots is None else snapshots, key=lambda s: (datetime.fromisoformat(s['as_of']), datetime.fromisoformat(s['fetched_at'])), reverse=True)
    by_id={s['id']:s for s in snapshots}
    overrides = {}
    for entry in sorted(vault.all('override_history'), key=lambda e: e.get('at', '')):
        for value in (entry.get('previous'), entry.get('next')):
            if value:
                overrides[entry['holding'], value['snapshot_id']] = value
    for row in current_rows:
        if row['cost'] is not None or row['excluded'] or row['quantity'] is None:
            continue
        current=by_id.get(row['snapshot_id'])
        if current is None:continue
        change=vault.get('override',row['id'],{})
        if change.get('snapshot_id')==current['id'] and 'cost' in change:continue
        # Only propose the immediately preceding holding snapshot. An intervening
        # quantity change or explicit cost clear cannot be skipped over.
        previous=_carry_predecessor(vault,current,row,snapshots)
        if previous is None:
            continue
        h=next((h for h in previous['holdings'] if holding_id(previous,h)==row['id']),None)
        if not h or h['quantity'] is None or h['currency'] != row['currency'] or D(h['quantity']) != D(row['quantity']):
            continue
        change = vault.get('override', row['id'], {})
        if change.get('snapshot_id') != previous['id']:
            change = overrides.get((row['id'], previous['id']), {})
        cost = change.get('cost', h.get('cost'))
        if cost is None:
            continue
        candidates.append({'holding_id': row['id'], 'snapshot_id': row['snapshot_id'], 'previous_snapshot_id': previous['id'],
            'previous_as_of': previous['as_of'],'provider':current.get('summary',{}).get('provider') or vault.get('platform', current.get('platform_id',''),{}).get('name','来源'),
            'confirmation_note': current.get('summary', {}).get('cost_carry_note', ''),
            'account':row['account'],'symbol': row['symbol'], 'name': row['name'], 'quantity': row['quantity'], 'cost': cost, 'currency': row['currency']})
    return candidates


def status(vault):
    from .connector_v3.state import blob_ids, package_state
    rows = dashboard(vault)['holdings']
    # Derive advertised features from installed, enabled, executable source proofs.
    providers = {'statement': [], 'carry': []}
    blobs = blob_ids(vault)
    for package in vault.all('connector_package'):
        pkg = package_state(vault, package, blobs=blobs)
        if not pkg.executable or pkg.manifest is None:
            continue
        manifest = pkg.manifest
        for task in manifest.methods.values():
            policy = task.cost_policy.mode if task.cost_policy else None
            feature = {'statement_activity.v1': 'statement', 'confirmed_equal_quantity.v1': 'carry'}.get(policy)
            if feature and manifest.name not in providers[feature]:
                providers[feature].append(manifest.name)
    snapshots = vault.all('snapshot')
    evidence = [s.get('summary', {}) for s in snapshots if (s.get('adapter') or {}).get('protocol') == 3]
    history = {'statement': any(s.get('statement_activity') is not None for s in evidence),
               'carry': any(s.get('cost_carry') for s in evidence)}
    return {'carry': carry_candidates(vault, rows, snapshots=snapshots), 'providers': providers, 'history': history,
        'statement_known': sum(h['cost_source'] == 'statement_trades' for h in rows)}


def confirm_carry(vault, body):
    with vault.lock:
        rows = dashboard(vault)['holdings']
        match = next((c for c in carry_candidates(vault, rows) if c['holding_id'] == body.holding_id and c['snapshot_id'] == body.snapshot_id and c['previous_snapshot_id'] == body.previous_snapshot_id and D(c['cost']) == body.cost), None)
        if not match:
            raise CostConflict('成本建议或持仓已变化，请刷新后重新核对。')
        previous = vault.get('override', body.holding_id, {})
        value = {**previous, 'snapshot_id': body.snapshot_id, 'cost': str(body.cost), 'cost_source': 'confirmed_carry', 'cost_note': '已人工确认两份来源记录之间没有影响持仓成本的业务变化，沿用上期成本。'}
        vault.put('override_history', uuid.uuid4().hex, {'holding': body.holding_id, 'previous': previous, 'next': value, 'at': now()})
        vault.put('override', body.holding_id, value)
