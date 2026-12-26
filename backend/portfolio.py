import hashlib
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from .models import Snapshot, now
from .reported_returns import summarize_reported_returns, connector_provenance
from .profit import resolve_profit, apply_manual_cost
from .identities import bind_snapshot, current_key, account_name, manual_account_id, partition_label
from .instruments import identify, default_risk, apply_risk_floor, EXPOSURES, LIQUIDITY

D = Decimal
_HOLDING_DECIMAL_FIELDS = ('quantity', 'price', 'value', 'cost', 'settled')


def _norm_decimal(value):
    amount = D(str(value))
    if amount == 0:
        return '0'
    text = format(amount, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text


def _norm_holding(holding):
    return {
        k: (_norm_decimal(v) if k in _HOLDING_DECIMAL_FIELDS and v is not None else v)
        for k, v in holding.items()
    }


def _snapshot_content_digest(record):
    """Deterministic business-content digest separating content identity from revision IDs."""
    if record.get('source_hash'):
        return record['source_hash']
    from .adapters.package import canonical, digest as sha256_hex
    source = record['source']
    account = record['account']
    platform = record.get('platform_id') or source
    account_id = record.get('account_id') or manual_account_id(source, account)
    partition_id = record.get('partition_id') or 'holdings'
    holdings = sorted(
        (_norm_holding(h) for h in record.get('holdings', [])),
        key=lambda h: (h.get('market', ''), h.get('symbol', ''), h.get('currency', '')),
    )
    liabilities = {k: _norm_decimal(v) for k, v in sorted((record.get('liabilities') or {}).items())}
    return sha256_hex(canonical({
        'source': source,
        'platform_id': platform,
        'account_id': account_id,
        'partition_id': partition_id,
        'method': record.get('method'),
        'as_of': datetime.fromisoformat(record['as_of']).astimezone(timezone.utc).isoformat(),
        'holdings': holdings,
        'liabilities': liabilities,
        'summary': record.get('summary') or {},
    }))


def save_snapshot(vault, snap: Snapshot):
    record = snap.model_dump(mode='json')
    from .row_kinds import check_adjustments
    check_adjustments(record)
    content_digest = _snapshot_content_digest(record)
    resolved_account = snap.account_id or manual_account_id(snap.source, snap.account)
    resolved_partition = snap.partition_id or 'holdings'
    key = hashlib.sha256((snap.source + snap.account + content_digest).encode()).hexdigest()
    if snap.account_id:
        key = hashlib.sha256((snap.account_id + ':' + resolved_partition + ':' + content_digest).encode()).hexdigest()
    with vault.transaction():
        if not vault.get('meta', 'indexed'):
            latest_snapshots(vault)
        from .statement_costs import save_evidence
        all_snaps = vault.all('snapshot')
        superseded = {s.get('supersedes') for s in all_snaps if s.get('supersedes')}
        same_as_of = [
            s for s in all_snaps
            if s['id'] not in superseded
            and datetime.fromisoformat(s['as_of']) == snap.as_of
            and (s.get('account_id') or manual_account_id(s['source'], s['account'])) == resolved_account
            and s.get('partition_id', 'holdings') == resolved_partition
        ]
        latest_at_as_of = max(same_as_of, key=lambda s: datetime.fromisoformat(s['fetched_at'])) if same_as_of else None
        if latest_at_as_of is not None and _snapshot_content_digest(latest_at_as_of) == content_digest:
            return {'id': latest_at_as_of['id'], 'duplicate': True}
        if vault.get('snapshot', key):
            base_key, revision_no = key, 1
            while vault.get('snapshot', key):
                key = hashlib.sha256(f'{base_key}:rev:{revision_no}'.encode()).hexdigest()
                revision_no += 1
        if latest_at_as_of is not None:
            prior_fetched = datetime.fromisoformat(latest_at_as_of['fetched_at'])
            current_fetched = datetime.fromisoformat(record['fetched_at'])
            if current_fetched <= prior_fetched:
                record['fetched_at'] = (prior_fetched + timedelta(microseconds=1)).isoformat()
        save_evidence(vault, snap, key)
        record['id'] = key
        bind_snapshot(vault, record)
        vault.put('snapshot', key, record)
        pointer = current_key(record)
        previous = vault.get('current', pointer)
        if snap.supersedes:
            vault.delete('meta', 'indexed')
            latest_snapshots(vault)
        elif previous is None or (datetime.fromisoformat(record['as_of']), datetime.fromisoformat(record['fetched_at'])) >= (datetime.fromisoformat(previous['as_of']), datetime.fromisoformat(previous['fetched_at'])):
            vault.put('current', pointer, record)
    return {'id': key, 'duplicate': False}


def latest_snapshots(vault,*,include_empty=False):
    with vault.transaction():
        from .connector_v3.coverage import current_view
        return current_view(_latest_snapshots(vault),keep_empty=include_empty)


def _latest_snapshots(vault):
    if vault.get('meta', 'indexed'):
        return vault.all('current')
    latest = select_latest_snapshots(vault.all('snapshot'))
    with vault.transaction():
        for row in vault.db.execute("SELECT id FROM records WHERE kind='current'").fetchall():
            vault.delete('current', row[0])
        for snap in latest:
            vault.put('current', current_key(snap), snap)
        vault.put('meta', 'indexed', True)
    return latest


def select_latest_snapshots(records):
    """Select raw account/partition heads, also used by removal previews."""
    latest = {}
    superseded = {s.get('supersedes') for s in records if s.get('supersedes')}
    for snap in records:
        if snap['id'] in superseded:
            continue
        key = current_key(snap)
        if key not in latest or (datetime.fromisoformat(snap['as_of']), datetime.fromisoformat(snap['fetched_at'])) > (datetime.fromisoformat(latest[key]['as_of']), datetime.fromisoformat(latest[key]['fetched_at'])):
            latest[key] = snap
    return list(latest.values())


def holding_id(snap, holding):
    from .adapters.package import canonical
    from .connector_v3.coverage import managed
    summary = snap.get('summary', {})
    platform = snap.get('platform_id') or snap.get('source')
    account = snap.get('account_id') or (
        manual_account_id(snap['source'], snap['account']) if snap.get('source') and snap.get('account') else None
    )
    partition = snap.get('partition_id') or 'holdings'
    symbol = holding.get('market', '') + ':' + holding['symbol']
    # Two simultaneous balances may share a display group. Only equivalent
    # coverage (e.g. a statement and a live table) shares an edit identity.
    unit = summary.get('holding_units', {}).get(symbol) if managed(snap) else None
    scope = ['coverage', unit] if unit else ['storage', partition]
    return hashlib.sha256(canonical([platform, account, scope,
                                     symbol, holding.get('currency')])).hexdigest()[:24]


def legacy_manual_holding_id(snap, holding):
    """Pre-unification holding ID used by manual and cash accounts in 'holdings'."""
    if snap.get('source') in ('manual', 'cash') and snap.get('partition_id', 'holdings') == 'holdings':
        return hashlib.sha256(f"{snap['source']}:{snap['account']}:{holding['symbol']}".encode()).hexdigest()[:24]
    return None


def _records_by_id(vault, kind):
    return {
        key: vault._decode(kind, key, payload)
        for key, payload in vault.db.execute('SELECT id, payload FROM records WHERE kind=?', (kind,)).fetchall()
    }


def _build_legacy_maps(snapshots):
    """Build legacy -> unified holding ID maps strictly from the given snapshot set."""
    normalized = []
    for snap in snapshots:
        if not isinstance(snap, dict) or not snap.get('id'):
            continue
        account_id = snap.get('account_id') or manual_account_id(snap['source'], snap['account'])
        partition_id = snap.get('partition_id') or 'holdings'
        platform_id = snap.get('platform_id') or snap['source']
        normalized.append({**snap, 'account_id': account_id, 'partition_id': partition_id, 'platform_id': platform_id})
    current_ids = {s['id'] for s in select_latest_snapshots(normalized)}
    global_targets = defaultdict(set)
    scope_targets = defaultdict(lambda: defaultdict(set))
    current_scope_targets = defaultdict(lambda: defaultdict(set))
    snap_targets = defaultdict(dict)  # (snapshot_id, legacy_id) -> {new_id: currency}
    for snap in normalized:
        if snap.get('source') not in ('manual', 'cash') or snap.get('partition_id', 'holdings') != 'holdings':
            continue
        scope_key = current_key(snap)
        is_current = snap['id'] in current_ids
        for holding in snap.get('holdings', []):
            old_id = legacy_manual_holding_id(snap, holding)
            new_id = holding_id(snap, holding)
            if old_id and old_id != new_id:
                global_targets[old_id].add(new_id)
                scope_targets[scope_key][old_id].add(new_id)
                if is_current:
                    current_scope_targets[scope_key][old_id].add(new_id)
                snap_targets[snap['id'], old_id][new_id] = holding.get('currency')
    return global_targets, scope_targets, current_scope_targets, snap_targets


def _resolve_record_targets(global_targets, snap_targets, kind, legacy_key, value):
    targets = global_targets.get(legacy_key)
    if not targets:
        return None
    if len(targets) == 1:
        return set(targets)
    snap_id = value.get('snapshot_id') if isinstance(value, dict) else None
    if isinstance(snap_id, str) and (snap_id, legacy_key) in snap_targets:
        in_snap = snap_targets[snap_id, legacy_key]
        if kind in ('pnl_override', 'pnl_override_history'):
            currency = value.get('currency') if isinstance(value, dict) else None
            if isinstance(currency, str):
                matched = {nid for nid, cur in in_snap.items() if cur == currency}
                if matched:
                    return matched
        return set(in_snap.keys())
    return set(targets)


def _conflict_audit_record(history_kind, action, legacy_key, target_ids, legacy_value, stamp):
    from .adapters.package import canonical, digest as sha256_hex
    ordered = sorted(target_ids)
    audit_id = 'migration-' + sha256_hex(canonical([
        'holding_id_migration_v1', history_kind, action, legacy_key, ordered, legacy_value,
    ]))[:24]
    audit = {
        'holding': legacy_key,
        'previous': legacy_value,
        'next': None,
        'at': stamp,
        'migration_conflict': True,
        'migration_action': action,
        'candidate_holdings': ordered,
    }
    return audit_id, audit


def _make_conflict_entry(entry):
    from .adapters.package import canonical, digest as sha256_hex
    conflict_id = sha256_hex(canonical([
        entry['kind'], entry.get('scope_key'), entry['legacy_id'],
        entry['targets'], entry['action'], entry.get('preserved_value'),
    ]))[:24]
    return {'id': conflict_id, **entry}


def merge_migration_summary(vault, migrated, conflicts, *, stamp=None):
    from .adapters.package import canonical, digest as sha256_hex
    stamp = stamp or now()
    previous = vault.get('meta', 'holding_id_migration_v1')
    prev_migrated = previous.get('migrated', {}) if isinstance(previous, dict) else {}
    prev_conflicts = previous.get('conflicts', []) if isinstance(previous, dict) and isinstance(previous.get('conflicts'), list) else []
    merged_conflicts = []
    seen_conflicts = set()
    for entry in (*prev_conflicts, *conflicts):
        cid = entry.get('id') if isinstance(entry, dict) else None
        if cid is None:
            cid = sha256_hex(canonical(entry))[:24]
        if cid in seen_conflicts:
            continue
        seen_conflicts.add(cid)
        merged_conflicts.append(entry)
    keys = ('override', 'pnl_override', 'override_history', 'pnl_override_history', 'asset_exclusion')
    summary = {
        'version': 1,
        'migrated_at': stamp,
        'migrated': {k: prev_migrated.get(k, 0) + migrated.get(k, 0) for k in keys},
        'conflicts': merged_conflicts,
    }
    vault.put('meta', 'holding_id_migration_v1', summary)
    return summary


def record_migration_merge_conflict(vault, kind, legacy_id, target_id, legacy_value, *, stamp=None):
    stamp = stamp or now()
    history_kind = 'override_history' if kind == 'override' else 'pnl_override_history'
    audit_id, audit = _conflict_audit_record(
        history_kind, 'kept_existing_target', legacy_id, [target_id], legacy_value, stamp,
    )
    if vault.get(history_kind, audit_id) is None:
        vault.put(history_kind, audit_id, audit)
    return _make_conflict_entry({
        'kind': kind, 'legacy_id': legacy_id, 'targets': [target_id],
        'action': 'kept_existing_target', 'preserved_value': legacy_value,
        'audit_id': audit_id,
    })


def migrate_backup_records(records):
    """Resolve legacy manual/cash holding IDs inside a backup strictly against
    the backup's own snapshots before merging into a target vault."""
    snapshots = [r['value'] for r in records if r.get('kind') == 'snapshot']
    global_targets, scope_targets, current_scope_targets, snap_targets = _build_legacy_maps(snapshots)
    migrated = {
        'override': 0, 'pnl_override': 0,
        'override_history': 0, 'pnl_override_history': 0,
        'asset_exclusion': 0,
    }
    if not global_targets:
        return list(records), [], migrated
    stamp = now()
    conflicts = []
    extra_audits = []
    existing_in_backup = {
        (r['kind'], r['id']): r['value']
        for r in records
        if r['kind'] in ('override', 'pnl_override') and r['id'] not in global_targets
    }
    claimed = dict(existing_in_backup)
    output = []
    for record in records:
        kind, ident, value = record['kind'], record['id'], record['value']
        if kind in ('override', 'pnl_override'):
            history_kind = 'override_history' if kind == 'override' else 'pnl_override_history'
            targets = _resolve_record_targets(global_targets, snap_targets, kind, ident, value)
            if not targets:
                output.append(record)
                continue
            if len(targets) == 1:
                new_id = next(iter(targets))
                if (kind, new_id) in claimed:
                    if claimed[kind, new_id] != value:
                        audit_id, audit = _conflict_audit_record(
                            history_kind, 'kept_existing_target', ident, [new_id], value, stamp,
                        )
                        extra_audits.append({'kind': history_kind, 'id': audit_id, 'value': audit})
                        conflicts.append(_make_conflict_entry({
                            'kind': kind, 'legacy_id': ident, 'targets': [new_id],
                            'action': 'kept_existing_target', 'preserved_value': value,
                            'audit_id': audit_id,
                        }))
                else:
                    claimed[kind, new_id] = value
                    migrated[kind] += 1
                    output.append({'kind': kind, 'id': new_id, 'value': value, '_legacy_id': ident})
            else:
                ordered = sorted(targets)
                audit_id, audit = _conflict_audit_record(
                    history_kind, 'skipped_ambiguous', ident, ordered, value, stamp,
                )
                extra_audits.append({'kind': history_kind, 'id': audit_id, 'value': audit})
                conflicts.append(_make_conflict_entry({
                    'kind': kind, 'legacy_id': ident, 'targets': ordered,
                    'action': 'skipped_ambiguous', 'preserved_value': value,
                    'audit_id': audit_id,
                }))
        elif kind in ('override_history', 'pnl_override_history'):
            if isinstance(value, dict) and not value.get('migration_conflict'):
                old_holding = value.get('holding')
                targets = global_targets.get(old_holding)
                resolved = None
                if targets and len(targets) == 1:
                    resolved = next(iter(targets))
                elif targets:
                    sides = [s for s in (value.get('previous'), value.get('next')) if isinstance(s, dict)]
                    side_targets = [_resolve_record_targets(global_targets, snap_targets, kind, old_holding, s) for s in sides]
                    if side_targets and all(t and len(t) == 1 for t in side_targets):
                        unique = {next(iter(t)) for t in side_targets}
                        if len(unique) == 1:
                            resolved = next(iter(unique))
                if resolved:
                    migrated[kind] += 1
                    output.append({'kind': kind, 'id': ident, 'value': {**value, 'holding': resolved}})
                    continue
            output.append(record)
        elif kind == 'asset_exclusion':
            if isinstance(value, dict) and isinstance(value.get('holdings'), dict):
                per_current = current_scope_targets.get(ident, {})
                per_scope = scope_targets.get(ident, {})
                if per_current or per_scope:
                    holdings_map = dict(value['holdings'])
                    changed = False
                    for old_id, ts in list(holdings_map.items()):
                        targets = per_current.get(old_id) or per_scope.get(old_id)
                        if not targets:
                            continue
                        holdings_map.pop(old_id, None)
                        changed = True
                        if len(targets) == 1:
                            holdings_map.setdefault(next(iter(targets)), ts)
                            migrated['asset_exclusion'] += 1
                        else:
                            ordered = sorted(targets)
                            for target in ordered:
                                holdings_map.setdefault(target, ts)
                            migrated['asset_exclusion'] += 1
                            conflicts.append(_make_conflict_entry({
                                'kind': 'asset_exclusion', 'scope_key': ident,
                                'legacy_id': old_id, 'targets': ordered,
                                'action': 'expanded_reversible_exclusion',
                            }))
                    if changed:
                        output.append({'kind': kind, 'id': ident, 'value': {**value, 'holdings': holdings_map}})
                        continue
            output.append(record)
        else:
            output.append(record)
    seen_audit = {(r['kind'], r['id']) for r in output}
    for audit_rec in extra_audits:
        if (audit_rec['kind'], audit_rec['id']) not in seen_audit:
            seen_audit.add((audit_rec['kind'], audit_rec['id']))
            output.append(audit_rec)
    return output, conflicts, migrated


def migrate_manual_holding_ids(vault, *, force=False):
    """One-time atomic migration of legacy manual/cash holding IDs.

    - Unambiguous 1-to-1 legacy IDs migrate override, pnl_override, history and
      asset_exclusion entries to the unified holding_id.
    - When a legacy ID spans multiple snapshots with different markets or
      currencies, override / pnl_override / history entries disambiguate via
      their recorded snapshot_id (and currency for pnl_override), while
      asset_exclusion resolves against the current head snapshot of its scope.
    - If the resolved target new ID already carries a different setting, the
      newer target value is preserved and the discarded legacy value is
      archived deterministically in the backup-portable history table.
    - Genuinely ambiguous 1-to-many collisions (e.g. same-symbol cross-market
      manual rows within the same snapshot) NEVER duplicate cost, risk,
      category or P&L onto multiple assets; those legacy overrides are cleared
      and logged deterministically in portable history tables (with
      candidate_holdings) and meta/holding_id_migration_v1. Reversible
      asset_exclusion entries expand to the colliding new IDs in the current
      scope so hidden assets do not silently reappear in net worth, while
      allowing each asset to be restored separately.
    """
    with vault.transaction():
        previous = vault.get('meta', 'holding_id_migration_v1')
        if previous and not force:
            return previous
        stamp = now()
        global_targets, scope_targets, current_scope_targets, snap_targets = _build_legacy_maps(vault.all('snapshot'))
        migrated = {
            'override': 0, 'pnl_override': 0,
            'override_history': 0, 'pnl_override_history': 0,
            'asset_exclusion': 0,
        }
        conflicts = []

        if global_targets:
            for kind, history_kind in (('override', 'override_history'), ('pnl_override', 'pnl_override_history')):
                for key, value in list(_records_by_id(vault, kind).items()):
                    targets = _resolve_record_targets(global_targets, snap_targets, kind, key, value)
                    if not targets:
                        continue
                    if len(targets) == 1:
                        new_id = next(iter(targets))
                        existing = vault.get(kind, new_id)
                        if existing is None:
                            vault.put(kind, new_id, value)
                            migrated[kind] += 1
                        elif existing != value:
                            conflicts.append(record_migration_merge_conflict(
                                vault, kind, key, new_id, value, stamp=stamp,
                            ))
                        vault.delete(kind, key)
                    else:
                        ordered = sorted(targets)
                        vault.delete(kind, key)
                        audit_id, audit = _conflict_audit_record(
                            history_kind, 'skipped_ambiguous', key, ordered, value, stamp,
                        )
                        if vault.get(history_kind, audit_id) is None:
                            vault.put(history_kind, audit_id, audit)
                        conflicts.append(_make_conflict_entry({
                            'kind': kind, 'legacy_id': key, 'targets': ordered,
                            'action': 'skipped_ambiguous', 'preserved_value': value,
                            'audit_id': audit_id,
                        }))
            for history_kind in ('override_history', 'pnl_override_history'):
                for key, entry in list(_records_by_id(vault, history_kind).items()):
                    if not isinstance(entry, dict) or entry.get('migration_conflict'):
                        continue
                    old_holding = entry.get('holding')
                    targets = global_targets.get(old_holding)
                    if not targets:
                        continue
                    resolved = None
                    if len(targets) == 1:
                        resolved = next(iter(targets))
                    else:
                        sides = [s for s in (entry.get('previous'), entry.get('next')) if isinstance(s, dict)]
                        side_targets = [_resolve_record_targets(global_targets, snap_targets, history_kind, old_holding, s) for s in sides]
                        if side_targets and all(t and len(t) == 1 for t in side_targets):
                            unique = {next(iter(t)) for t in side_targets}
                            if len(unique) == 1:
                                resolved = next(iter(unique))
                    if resolved:
                        vault.put(history_kind, key, {**entry, 'holding': resolved})
                        migrated[history_kind] += 1
            for scope_key, exclusion in list(_records_by_id(vault, 'asset_exclusion').items()):
                if not isinstance(exclusion, dict) or not isinstance(exclusion.get('holdings'), dict):
                    continue
                per_current = current_scope_targets.get(scope_key, {})
                per_scope = scope_targets.get(scope_key, {})
                if not per_current and not per_scope:
                    continue
                holdings_map = dict(exclusion['holdings'])
                changed = False
                for old_id, ts in list(holdings_map.items()):
                    targets = per_current.get(old_id) or per_scope.get(old_id)
                    if not targets:
                        continue
                    holdings_map.pop(old_id, None)
                    changed = True
                    if len(targets) == 1:
                        holdings_map.setdefault(next(iter(targets)), ts)
                        migrated['asset_exclusion'] += 1
                    else:
                        ordered = sorted(targets)
                        for target in ordered:
                            holdings_map.setdefault(target, ts)
                        migrated['asset_exclusion'] += 1
                        conflicts.append(_make_conflict_entry({
                            'kind': 'asset_exclusion', 'scope_key': scope_key,
                            'legacy_id': old_id, 'targets': ordered,
                            'action': 'expanded_reversible_exclusion',
                        }))
                if changed:
                    vault.put('asset_exclusion', scope_key, {**exclusion, 'holdings': holdings_map})
        return merge_migration_summary(vault, migrated, conflicts, stamp=stamp)


def dashboard(vault, base='USD', include_estimates=None):
    from .connector_v3.state import safe_manifest
    manifests = {
        p['id']: safe_manifest(p) for p in vault.all('connector_package')
        if isinstance(p, dict) and isinstance(p.get('id'), str)
    }
    fx = vault.get('settings', 'fx', {'rates': {}, 'as_of': None})
    rates = {k: D(v) for k, v in fx['rates'].items()}

    def convert(amount, currency):
        if amount is None:
            return None
        if currency == base:
            return D(str(amount))
        if currency in rates and base in rates:
            return D(str(amount)) / rates[currency] * rates[base]
        return None

    from .asset_visibility import visible_snapshots
    from .row_kinds import is_adjustment, is_reconciliation
    from .quote_sources import convert_cost
    original_snapshots = latest_snapshots(vault,include_empty=True)
    from .connector_v3.coverage import managed
    snapshots = visible_snapshots(vault, [s for s in original_snapshots if not managed(s) or s['holdings'] or s.get('liabilities')])
    from .connector_v3.representations import declaration as receipt_declaration,match as match_representation
    from .tags import read_catalog, public_catalog, tag_index
    taxonomy = read_catalog(vault)
    custom_tags = tag_index(taxonomy)
    from .statement_costs import statement_costs
    statement_basis = statement_costs(vault)
    from .connector_v3.cost_pools import applied_costs as pooled_costs
    connector_basis=pooled_costs(vault,original_snapshots)
    if include_estimates is None:
        include_estimates = vault.get('settings', 'market', {}).get('include_estimates', True)
    estimated_value, estimated_count, excluded_count = D(0), 0, 0
    holdings, debts, gross, missing = [], D(0), D(0), 0
    known_value, pnl, noncash_value = D(0), D(0), D(0)
    known_cost_count = 0
    effective_pnl, effective_value, effective_basis = D(0), D(0), D(0)
    effective_count, effective_basis_count, reference_count = 0, 0, 0
    for snap in snapshots:
        source_metadata = snap.get('summary', {})
        connector_source = source_metadata.get('valuation') == 'source' and (
            (snap.get('adapter') or {}).get('protocol') == 3 and snap['method'] == 'connector')
        for h0 in snap['holdings']:
            h = {**h0, 'row_kind': 'adjustment' if is_adjustment(snap, h0) else 'asset'}
            h['is_receipt'] = receipt_declaration(snap, h0) is not None
            receipt_match = match_representation(snap,h0,snapshots) if h['is_receipt'] else None
            identity = holding_id(snap, h)
            override = vault.get('override', identity, {})
            manual_profit = vault.get('pnl_override', identity)
            # Cost is tied to this snapshot; a later trade invalidates a manually entered cost.
            for field in ('risk', 'category'):
                if field in override:
                    h[field] = override[field]
            if override.get('snapshot_id') == snap['id'] and 'cost' in override:
                h['cost'] = override['cost']
            h['cost_source'] = ('manual' if override.get('snapshot_id') == snap['id'] and 'cost' in override else 'imported') if h['cost'] is not None else 'unknown'
            h['cost_note'] = '缺少成本依据。' if h['cost'] is None else '当前持仓的剩余总成本。'
            h['cost_currency'] = h['currency']
            h.update(statement_basis.get((snap['id'],h.get('market',''),h['symbol'],h['currency']), {}))
            h.update(connector_basis.get((snap['id'],h.get('market',''),h['symbol']),{}))
            if override.get('snapshot_id') == snap['id'] and 'cost' in override:
                h.update(cost=override['cost'], cost_currency=h['currency'], cost_source=override.get('cost_source', 'manual') if override['cost'] is not None else 'unknown', cost_note=override.get('cost_note', '人工核对的当前持仓成本。'))
            apply_manual_cost(h, manual_profit)
            from .instruments import apply_quote_approval
            source_instrument = h.get('market','')+':'+h['symbol']
            h = apply_quote_approval(vault, snap, h)
            meta = identify(snap['source'], h, category_override=override.get('category'))
            if h['is_receipt']:
                meta={**meta,'is_receipt':True,'market':'none','icon':'receipt','category':'other','proxy':None,
                    'note':'凭证原始份额保留待核对；不能与对应资产数量相加或用差额推算收益。'}
            h['custom_tags'] = [custom_tags[t] for t in taxonomy['assignments'].get(meta['id'], []) if t in custom_tags]
            h['category'] = meta['category']
            for field in ('exposure', 'liquidity'):
                if override.get(field):
                    meta[field] = override[field]
            market = vault.get('market_data', meta['id'], {}) if meta['market'] != 'none' else {}
            risk_data = market.get('risk')
            automatic, risk_reason = default_risk(meta, risk_data)
            risk_mode = override.get('risk_mode', 'manual' if 'risk' in override else 'auto')
            provisional = False
            if risk_mode == 'auto':
                h['risk'] = automatic
                if automatic == 'unclassified' and not is_reconciliation(h):
                    if h0['risk'] != 'unclassified':
                        h['risk'], risk_reason = h0['risk'], '沿用导入记录中的风险分类。'
                    elif connector_source and meta.get('risk_floor'):
                        h['risk'], provisional = meta['risk_floor'], True
                        floor_label = {'low': '低风险', 'medium': '中风险', 'high': '高风险'}.get(meta['risk_floor'], '中风险')
                        risk_reason = f'按已识别产品类型暂列{floor_label}。有至少 60 个有效日收益后按历史波动调整。'
                h['risk'], risk_reason = apply_risk_floor(meta, h['risk'], risk_reason)
            h.update(instrument_id=meta['id'], market=meta['market'], icon=meta['icon'], issuer=meta['issuer'],
                     exposure=meta['exposure'], exposure_label=EXPOSURES.get(meta['exposure'], '待确认'),
                     liquidity=meta['liquidity'], liquidity_label=LIQUIDITY.get(meta['liquidity'], '待确认'),
                     risk_mode=risk_mode, risk_reason=risk_reason if risk_mode == 'auto' else '手动分类', risk_provisional=provisional,
                     volatility=risk_data, original_value=h['value'], original_price=h['price'],
                     official_quote=market.get('quote'), estimate_quote=market.get('estimate'),
                     market_error=market.get('error', ''), estimate_error=market.get('estimate_error', ''),
                     history_error=market.get('history_error',''),
                     valuation_kind='balance' if h['category'] in ('cash', 'money_fund') else 'statement',
                     price_source='手工余额' if snap['method'] == 'cash' else '最近持仓记录',
                     valuation_note=meta['note'], excluded=False, exclusion_reason=None,
                     hidden_by_default=bool(receipt_match), receipt_match=receipt_match,
                     cash_account_id=snap.get('summary', {}).get('cash_account_id'))
            if h['name'] == h['symbol'] and meta.get('display_name'):
                h['name'] = meta['display_name']
            if snap.get('summary', {}).get('valuation') == 'quantity':
                h.update(valuation_kind='quantity', price_source='已核验持仓数量',
                         valuation_note='持仓数量已核验；来源不提供市值，等待已确认标的的独立行情估值。')
                position_quote=snap.get('summary',{}).get('position_quotes',{}).get('prices',{}).get(source_instrument)
                if (position_quote and h.get('price_as_of')==position_quote['price_as_of'] and
                        h.get('price') is not None and D(h['price'])==D(position_quote['price'])):
                    h.update(valuation_kind='quote',price_source=snap['summary'].get('provider','来源')+'买卖中价',
                        valuation_note='独立核验数量后按代码读取买卖报价，以中价估值；时间为读取时间。',quote_timestamp_kind='retrieved')
            selected = market.get('quote')
            estimate = market.get('estimate')
            if include_estimates and estimate and selected and estimate.get('anchor_date') == selected.get('nav_date'):
                if datetime.fromisoformat(estimate['as_of']) > datetime.fromisoformat(selected['as_of']):
                    selected = estimate
            if selected and not h['is_receipt'] and not connector_source and h['quantity'] is not None and h['category'] not in ('cash', 'money_fund'):
                qtime = datetime.fromisoformat(selected['as_of'])
                old_time = datetime.fromisoformat(h['price_as_of']) if h.get('price_as_of') else None
                # Convert quote currency into the holding's original currency; cost remains in that currency.
                if selected['currency'] == h['currency']:
                    unit = D(selected['price'])
                elif selected['currency'] in rates and h['currency'] in rates:
                    unit = D(selected['price']) / rates[selected['currency']] * rates[h['currency']]
                else:
                    unit = None
                if unit is not None and (old_time is None or qtime >= old_time):
                    h.update(price=str(unit), value=str(D(h['quantity']) * unit), price_as_of=selected['as_of'],
                             valuation_kind=selected['kind'], price_source=selected['source'],
                             valuation_note=selected.get('note', ''), quote_timestamp_kind=selected.get('timestamp_kind', 'market'))
            if h['category'] == 'money_fund':
                h['valuation_note'] = '沿用已确认余额；收益结转会改变份额，请定期更新来源持仓记录。'
            if connector_source:
                h.update(valuation_kind='source',price_source=snap['summary']['provider']+'来源金额',
                         valuation_note=h.get('note') or '沿用已核对的来源金额；独立行情不会重估此快照。',
                         quote_timestamp_kind=snap['summary'].get('timestamp_kind','source'),
                         reported_returns=snap['summary'].get('reported_returns',{}).get(source_instrument))
                provenance = connector_provenance(snap)
                if h['reported_returns'] and provenance:
                    h['reported_returns_source'] = provenance
            from . import quote_sources
            price_time = h.get('price_as_of')
            age_hours = (datetime.now(timezone.utc) - datetime.fromisoformat(price_time)).total_seconds() / 3600 if price_time else None
            market_spec = quote_sources.MARKETS.get(meta['market'])
            stale_hours = market_spec.stale_hours if market_spec else 96
            h['price_stale'] = bool(age_hours is not None and age_hours > stale_hours)
            if receipt_match:
                h.update(excluded=True, exclusion_reason='representation_receipt',
                         valuation_note='对应资产已纳入统计，本条仅保留原始凭证份额供核对；不同单位不相加、不单独估值或计算盈亏。')
                excluded_count += 1
            elif h['is_receipt']:
                h.update(valuation_note=meta['note'],price_source='凭证待核对')
            value = convert(h['value'], h['currency'])
            cost = convert_cost(h, snap, selected, convert, lambda key: vault.get('market_data', key, {}).get('quote'))
            if h['excluded']:
                value, cost = None, None
            elif value is None:
                missing += 1
            else:
                gross += value
                if h['category'] != 'cash':
                    noncash_value += value
                if h['valuation_kind'] == 'estimate':
                    estimated_value += value
                    estimated_count += 1
            gain = value - cost if value is not None and cost is not None and h['category'] != 'cash' else None
            h['base_cost'] = str(cost) if cost is not None else None
            h['unit_cost'] = str(D(h['cost']) / D(h['quantity'])) if h['cost'] is not None and h['quantity'] is not None and D(h['quantity']) > 0 else None
            h['unrealized_percent'] = str(gain / cost * 100) if gain is not None and cost > 0 else None
            if gain is not None:
                pnl += gain
                known_value += value
                known_cost_count += 1
            profit = resolve_profit(h, manual_profit, convert, base, gain, cost)
            effective = profit['unrealized']
            if effective is not None:
                effective_pnl += D(effective)
                effective_value += value if value is not None else D(0)
                effective_count += 1
                reference_count += int(profit['pnl_rate_estimated'])
                if profit['pnl_basis'] is not None:
                    effective_basis += D(profit['pnl_basis'])
                    effective_basis_count += 1
            filters = {c: (str(convert(h['value'], h['currency']) / rates[base] * rates[c]) if base in rates and c in rates and value is not None else str(value) if c == base and value is not None else None) for c in ('USD', 'CNY', 'HKD', 'SGD')}
            h['threshold_values'] = filters
            holdings.append({**h, **profit, 'id': identity, 'snapshot_id': snap['id'], 'source': snap['source'],
                'account': account_name(vault, snap), 'account_id': snap.get('account_id'),
                'partition_id': snap.get('partition_id', 'holdings'),
                'partition_label': partition_label(snap, manifests.get(snap.get('platform_id'), {})),
                'timestamp_kind': snap['summary'].get('timestamp_kind','source'),
                'as_of': snap['as_of'], 'method': snap['method'], 'base_value': str(value) if value is not None else None})
        for currency, amount in snap.get('liabilities', {}).items():
            debt = convert(amount, currency)
            if debt is None:
                missing += 1
            else:
                debts += debt
    for h in holdings:
        h['weight'] = str(D(h['base_value']) / gross * 100) if h['base_value'] is not None and gross else None
    from .portfolio_partitions import annotate
    partitions = annotate(holdings, snapshots, base, manifests)
    effective_summary = {'unrealized': str(effective_pnl) if effective_count else None,
        'percent': str(effective_pnl / effective_basis * 100) if effective_basis > 0 and effective_basis_count == effective_count else None,
        'rate_estimated': bool(reference_count),
        'coverage': str(effective_value / noncash_value * 100) if noncash_value else '0',
        'known_value': str(effective_value), 'invested_value': str(noncash_value)}
    return {'tag_catalog': public_catalog(taxonomy), 'base': base, 'gross': str(gross), 'liabilities': str(debts), 'net': str(gross - debts), 'missing_valuations': missing, 'holdings': holdings, 'sources': [{**partitions.get(s['id'], {}), **{k: s[k] for k in ('id', 'source', 'as_of', 'fetched_at', 'method', 'warnings', 'summary')}, 'account': account_name(vault, s)} for s in snapshots], 'fx_as_of': fx['as_of'], 'reported_returns': summarize_reported_returns(holdings), 'pnl': effective_summary, 'cost_pnl': {'unrealized': str(pnl) if known_cost_count else None, 'coverage': str(known_value / noncash_value * 100) if noncash_value else '0', 'known_value': str(known_value), 'invested_value': str(noncash_value)}, 'valuation': {'include_estimates': include_estimates, 'estimated_value': str(estimated_value), 'estimated_count': estimated_count, 'estimated_weight': str(estimated_value / gross * 100) if gross else '0', 'excluded_count': excluded_count}, 'generated_at': now()}


def record_observation(vault, base='USD'):
    state = dashboard(vault, base)
    if not state['holdings'] or state['missing_valuations']:
        return
    # One observation per calendar day and base; no invented historical FX conversion.
    stamp = datetime.now().astimezone().date().isoformat()
    composition = sorted((s['source'], s['account']) for s in state['sources'])
    vault.put('observation', f'{stamp}:{base}', {'date': stamp, 'base': base, 'net': state['net'], 'gross': state['gross'], 'accounts': composition,
        'snapshot_ids': sorted(s['id'] for s in state['sources']), 'at': now()})
