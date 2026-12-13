"""Manual confirmation, automatic refresh and ordinary coverage visibility."""
import copy

import pytest

from backend.adapters.package import canonical
from backend.asset_visibility import VisibilityChange, change_visibility, current_key
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.visibility import restore_confirmed
from backend.models import Holding, Snapshot, now
from backend.portfolio import dashboard, holding_id, latest_snapshots, save_snapshot
from backend.vault import Vault
from tests.test_connector_v3_service import setup, statement


def hide(vault):
    snap = latest_snapshots(vault)[0]
    change_visibility(vault, VisibilityChange(action='remove', holdings=[
        {'id': holding_id(snap, snap['holdings'][0]), 'snapshot_id': snap['id']}]))


def test_manual_confirmation_restores_hidden_assets_but_automatic_commit_does_not(setup):
    service, key, _, _ = setup
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    hide(service.vault)
    hidden = copy.deepcopy(service.vault.all('asset_exclusion'))
    preview = service.preview(key, data=canonical(statement()), automatic=True)
    service.commit(preview['preview_id'], automatic=True)
    assert service.vault.all('asset_exclusion') == hidden
    assert dashboard(service.vault, 'CNY')['gross'] == '0'
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    assert dashboard(service.vault, 'CNY')['gross'] == '123.45'
    assert not service.vault.all('asset_exclusion')


def test_history_import_preserves_hidden_current_assets(setup):
    service, key, _, _ = setup
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    hide(service.vault)
    hidden = copy.deepcopy(service.vault.all('asset_exclusion'))
    older = statement()
    older['as_of'] = '2025-01-01T00:00:00Z'
    older['holdings'][0]['value'] = '100'
    older['totals']['CNY'] = '100'
    service.commit(service.preview(key, data=canonical(older))['preview_id'])
    assert len(service.vault.all('snapshot')) == 2
    assert service.vault.all('asset_exclusion') == hidden
    assert dashboard(service.vault, 'CNY')['gross'] == '0'


def test_removal_after_read_started_survives_manual_confirmation(setup):
    service, key, _, _ = setup
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    preview = service.preview(key, data=canonical(statement()))
    hide(service.vault)
    hidden = copy.deepcopy(service.vault.all('asset_exclusion'))
    service.commit(preview['preview_id'])
    assert service.vault.all('asset_exclusion') == hidden
    assert dashboard(service.vault, 'CNY')['gross'] == '0'


def test_cancelled_preview_does_not_restore_hidden_assets(setup):
    service, key, _, _ = setup
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    hide(service.vault)
    preview = service.preview(key, data=canonical(statement()))
    hidden = copy.deepcopy(service.vault.all('asset_exclusion'))
    service.cancel(key)
    with pytest.raises(ConnectorError, match='EXPIRED'):
        service.commit(preview['preview_id'])
    assert service.vault.all('asset_exclusion') == hidden


def test_legacy_exclusion_without_a_timestamp_is_retained_during_confirmation(setup):
    service, key, _, _ = setup
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    snap = latest_snapshots(service.vault)[0]
    service.vault.put('asset_exclusion', current_key(snap), {'all': True})
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    assert service.vault.get('asset_exclusion', current_key(snap)) == {'all': True}
    assert dashboard(service.vault, 'CNY')['gross'] == '0'


def test_failed_transaction_rolls_back_visibility_restoration(setup, monkeypatch):
    service, key, _, _ = setup
    service.commit(service.preview(key, data=canonical(statement()))['preview_id'])
    hide(service.vault)
    preview = service.preview(key, data=canonical(statement()))
    retained = {kind: copy.deepcopy(service.vault.all(kind)) for kind in ('snapshot', 'current', 'asset_exclusion')}

    def unavailable(*args):
        raise RuntimeError('Synthetic storage failure')

    monkeypatch.setattr(service, '_record_run', unavailable)
    with pytest.raises(RuntimeError, match='Synthetic storage failure'):
        service.commit(preview['preview_id'])
    assert all(service.vault.all(kind) == value for kind, value in retained.items())
    assert dashboard(service.vault, 'CNY')['gross'] == '0'


@pytest.fixture
def coverage(tmp_path):
    vault = Vault(tmp_path, test_key=b'C' * 32)
    vault.put('account', 'synthetic', {'id': 'synthetic', 'platform_id': 'dev.example.coverage',
        'name': 'Synthetic', 'partitions': ['statement', 'equities', 'other']})

    def add(partition, day, rows, units, liabilities=None, account='synthetic'):
        snap = Snapshot(source='custom.dev.example.coverage', platform_id='dev.example.coverage',
            account_id=account, account=account, partition_id=partition, as_of=f'2026-01-{day:02d}T00:00:00Z',
            holdings=[Holding(symbol=symbol, name=symbol, currency='USD', quantity=1, value=value) for symbol, value in rows],
            liabilities=liabilities or {}, adapter={'protocol': 3},
            summary={'coverage_units': units, 'identity_partition': 'holdings'})
        return save_snapshot(vault, snap)

    yield vault, add
    vault.db.close()


def test_partial_current_contribution_restores_only_read_rows_and_preserves_other_task(coverage):
    vault, add = coverage
    statement = add('statement', 1, [('STOCK', 100), ('CASH', 50)], {
        'equities': {'holdings': [0], 'liabilities': []}, 'cash': {'holdings': [1], 'liabilities': ['USD']}}, {'USD': 20})
    newer = add('equities', 2, [('STOCK', 200)], {'equities': {'holdings': [0], 'liabilities': []}})
    change_visibility(vault, VisibilityChange(action='remove', platforms=['dev.example.coverage']))
    restore_confirmed(vault, [statement], before=now())
    result = dashboard(vault)
    assert result['gross'] == '50' and result['liabilities'] == '20'
    assert [row['symbol'] for row in result['holdings']] == ['CASH']
    original = vault.get('snapshot', statement['id'])
    exclusion = vault.get('asset_exclusion', current_key(original))
    assert holding_id(original, original['holdings'][0]) in exclusion['holdings']
    assert vault.get('asset_exclusion', current_key(vault.get('snapshot', newer['id'])))['all']


def test_fully_superseded_scope_keeps_exclusion_and_history(coverage):
    vault, add = coverage
    older = add('statement', 1, [('STOCK', 100)], {'equities': {'holdings': [0], 'liabilities': []}})
    newer = add('equities', 2, [('STOCK', 200)], {'equities': {'holdings': [0], 'liabilities': []}})
    original = vault.get('snapshot', older['id'])
    vault.put('asset_exclusion', current_key(original), {'all': True, 'at': now()})
    hidden = copy.deepcopy(vault.all('asset_exclusion'))
    history = copy.deepcopy(vault.all('snapshot'))
    restore_confirmed(vault, [older], before=now())
    assert vault.all('asset_exclusion') == hidden and vault.all('snapshot') == history
    assert latest_snapshots(vault)[0]['id'] == newer['id']
