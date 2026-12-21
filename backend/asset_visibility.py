"""Reversible portfolio exclusions; source snapshots and sync evidence stay intact."""
from .row_kinds import is_adjustment
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from .identities import current_key as storage_key, platform_for, account_name
from .usmart_desktop_data import is_desktop
from .models import now


def current_key(snap):
    # Desktop and statement equities keep the same visibility and manual row identity.
    return storage_key({**snap, 'partition_id': 'holdings'}) if is_desktop(snap) else storage_key(snap)


class HoldingSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(max_length=64)
    snapshot_id: str = Field(max_length=64)


class VisibilityChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['remove', 'restore']
    holdings: list[HoldingSelection] = Field(default_factory=list, max_length=1000)
    platforms: list[str] = Field(default_factory=list, max_length=100)


def inventory(vault):
    from .portfolio import latest_snapshots, holding_id
    platforms = {p['id']: p['name'] for p in vault.all('platform')}
    result = []
    for snap in latest_snapshots(vault):
        platform = snap.get('platform_id') or platform_for(snap['source'])
        exclusion = vault.get('asset_exclusion', current_key(snap), {})
        result.append({'snapshot_id': snap['id'], 'platform_id': platform,
            'platform': platforms.get(platform, platform), 'account': account_name(vault, snap),
            'partition': snap.get('partition_id', 'holdings'), 'removed': bool(exclusion.get('all')),
            'has_liabilities': any(float(v) for v in snap.get('liabilities', {}).values()),
            'holdings': [{'id': holding_id(snap, h), 'symbol': h['symbol'], 'name': h['name'],
                'quantity': h['quantity'], 'currency': h['currency'],
                'removed': bool(exclusion.get('all') or holding_id(snap, h) in exclusion.get('holdings', {}))}
                for h in snap['holdings'] if not is_adjustment(snap, h)]})
    return result


def change_visibility(vault, body):
    from .portfolio import latest_snapshots, holding_id
    if bool(body.holdings) == bool(body.platforms):
        raise ValueError('请选择资产或平台。')
    with vault.transaction():
        snapshots = latest_snapshots(vault)
        rows = {holding_id(s, h): (s, h) for s in snapshots for h in s['holdings']}
        for selection in body.holdings:
            if selection.id not in rows or rows[selection.id][0]['id'] != selection.snapshot_id:
                raise ValueError('持仓已更新，请刷新资产管理后重新选择。')
        known = {s.get('platform_id') or platform_for(s['source']) for s in snapshots}
        if set(body.platforms) - known:
            raise ValueError('平台已变化，请刷新后重试。')
        stamp = now()
        affected = 0
        for snap in snapshots:
            key = current_key(snap)
            selected = {r.id for r in body.holdings if r.snapshot_id == snap['id']}
            whole = (snap.get('platform_id') or platform_for(snap['source'])) in body.platforms
            if not selected and not whole:
                continue
            old = vault.get('asset_exclusion', key, {'id': key, 'holdings': {}})
            if whole:
                if body.action == 'remove':
                    vault.put('asset_exclusion', key, {'id': key, 'all': True, 'holdings': {}, 'at': stamp})
                else:
                    vault.delete('asset_exclusion', key)
            else:
                if old.get('all') and body.action == 'restore':
                    # Restoring selected assets does not restore the entire account's debt.
                    old['holdings'] = {holding_id(s, h): old['at'] for s in snapshots if current_key(s) == key for h in s['holdings']}
                    old['all'] = False
                    old['hide_liabilities'] = True
                for ident in selected:
                    if body.action == 'remove': old.setdefault('holdings', {})[ident] = stamp
                    else: old.setdefault('holdings', {}).pop(ident, None)
                old['at'] = stamp
                vault.put('asset_exclusion', key, old)
            affected += len(snap['holdings']) if whole else len(selected)
        return {'affected': affected}


def visible_snapshots(vault, snapshots):
    from .portfolio import holding_id
    visible = []
    for snap in snapshots:
        exclusion = vault.get('asset_exclusion', current_key(snap), {})
        if exclusion.get('all'):
            continue
        holdings = [h for h in snap['holdings'] if holding_id(snap, h) not in exclusion.get('holdings', {})]
        # A rounding row alone is not a remaining asset.
        if not any(not is_adjustment(snap, h) for h in holdings):
            holdings = []
        liabilities = {} if exclusion.get('hide_liabilities') else snap.get('liabilities', {})
        if holdings or any(float(v) for v in liabilities.values()) or not exclusion:
            visible.append({**snap, 'holdings': holdings, 'liabilities': liabilities})
    return visible


def restore_scopes(vault, snapshots, *, before=None, partial=False, restore_liabilities=False):
    """Explicit sync restores its scopes, but never undoes a removal made mid-sync."""
    with vault.transaction():
        for snap in snapshots:
            key = current_key(snap)
            old = vault.get('asset_exclusion', key)
            if old and (before is None or old.get('at') and old['at'] <= before):
                if is_desktop(snap) or partial:
                    from .portfolio import latest_snapshots, holding_id
                    if old.get('all'):
                        sources = vault.all('current') if partial else latest_snapshots(vault)
                        old['holdings'] = {holding_id(s, h): old['at'] for s in sources
                            if current_key(s) == key for h in s['holdings']}
                        old['all'], old['hide_liabilities'] = False, True
                    for h in snap['holdings']:
                        old.get('holdings', {}).pop(holding_id(snap, h), None)
                    if restore_liabilities:
                        old['hide_liabilities'] = False
                    vault.put('asset_exclusion', key, old)
                else:
                    vault.delete('asset_exclusion', key)


def restore_import(vault, saved):
    # An older history import must not re-add the current scope.
    records = saved.get('results', [saved])
    ids = {r['id'] for r in records}
    restore_scopes(vault, [s for s in vault.all('current') if s['id'] in ids])
