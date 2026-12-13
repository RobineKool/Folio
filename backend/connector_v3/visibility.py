"""Restore only the current contribution of a confirmed manual read."""
from ..asset_visibility import restore_scopes
from ..portfolio import latest_snapshots, holding_id


def restore_confirmed(vault, saved, *, before):
    ids = {result['id'] for result in saved}
    raw = {snap['id']: snap for snap in vault.all('current') if snap['id'] in ids}
    for view in latest_snapshots(vault, include_empty=True):
        if view['id'] not in raw:
            continue  # History or a fully superseded coverage unit.
        original = raw[view['id']]
        complete_rows = {holding_id(original, h) for h in original['holdings']}
        current_rows = {holding_id(view, h) for h in view['holdings']}
        all_liabilities = original.get('liabilities', {}) == view.get('liabilities', {})
        partial = complete_rows != current_rows or not all_liabilities
        # The legacy exclusion record hides debt as a whole. Keep that setting
        # when only some of the original currencies still contribute.
        restore_scopes(vault, [view], before=before, partial=partial,
            restore_liabilities=all_liabilities and bool(view.get('liabilities')))
