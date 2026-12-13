"""Ordinary update, rollback, missing-file repair and portable recovery.

Uses the unchanged normal SDK statement Wasm, a synthetic signing key and fake
mail transport. All records live in pytest's isolated vaults.
"""
from copy import deepcopy

import pytest

from backend.adapters.package import build_package, canonical, read_json
from backend.backup import export_backup, restore_backup
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectorService
from backend.models import Schedule
from backend.portfolio import dashboard
from backend.vault import Vault
from tests.test_connector_v3_service import setup
from tests.test_connector_v3_mail import configure_mail, fake_transport


IDENT = 'dev.example.statement'


def finances(vault):
    return {kind: deepcopy(vault.all(kind)) for kind in ('snapshot', 'current', 'override')}


def ready_mail(service, connection, monkeypatch):
    configure_mail(service, connection)
    fake_transport(monkeypatch)
    service.commit(service.preview(connection)['preview_id'])
    service.schedule(connection, Schedule(mode='interval', minutes=60), service.connection(connection)['revision'])


def confirm_install(service, preview):
    return service.install(preview['preview_id'], preview['digest'], preview['permission_hash'])


def reauthorize_and_restore_plan(service, connection, expected_plan):
    with pytest.raises(ConnectorError, match='AUTHORIZATION'):
        service.schedule(connection, expected_plan, service.connection(connection)['revision'])
    with pytest.raises(ConnectorError, match='AUTHORIZATION'):
        service.preview(connection)
    configure_mail(service, connection)
    service.commit(service.preview(connection)['preview_id'])
    current = service.connection(connection)
    assert current['verified'] and current['schedule']['mode'] == 'off'
    assert current['pending_schedule'] == expected_plan.model_dump()
    service.schedule(connection, expected_plan, current['revision'])
    assert service.connection(connection)['schedule'] == expected_plan.model_dump()


def test_update_and_rollback_each_require_review_reauthorization_and_explicit_plan_restore(setup, monkeypatch):
    service, connection, key, files = setup
    ready_mail(service, connection, monkeypatch)
    before = finances(service.vault)
    original = deepcopy(service.vault.get('connector_package', IDENT))
    old_preview = service.preview(connection)
    plan = Schedule.model_validate(service.connection(connection)['schedule'])

    updated = deepcopy(files)
    manifest = read_json(updated['manifest.json'])
    manifest['version'] = '0.2.0'
    updated['manifest.json'] = canonical(manifest)
    review = service.inspect(build_package(updated, key))
    assert review['previous_version'] == original['manifest']['version']
    assert service.load(IDENT).digest == original['active'] and finances(service.vault) == before
    confirm_install(service, review)
    assert service.load(IDENT).digest == review['digest']
    with pytest.raises(ConnectorError, match='CONFLICT'):
        service.commit(old_preview['preview_id'])
    reauthorize_and_restore_plan(service, connection, plan)
    assert finances(service.vault) == before

    current = service.vault.get('connector_package', IDENT)
    rollback = service.action(IDENT, 'rollback', current['revision'], original['active'])
    assert rollback['previous_version'] == '0.2.0' and rollback['manifest']['version'] == original['manifest']['version']
    assert service.load(IDENT).digest == review['digest'] and finances(service.vault) == before
    confirm_install(service, rollback)
    assert service.load(IDENT).digest == original['active']
    reauthorize_and_restore_plan(service, connection, plan)
    assert len(service.vault.get('connector_package', IDENT)['versions']) == 2
    assert finances(service.vault) == before


def test_missing_current_package_preserves_history_and_exact_reimport_repairs_it(setup, monkeypatch):
    service, connection, key, files = setup
    ready_mail(service, connection, monkeypatch)
    record = service.vault.get('connector_package', IDENT)
    before = finances(service.vault)
    connection_before = deepcopy(service.connection(connection))
    service.vault.delete('connector_blob', record['active'])

    missing = service.catalog()['installed'][0]
    assert missing['missing'] and missing['local_data']['imports'] == 1
    assert dashboard(service.vault, 'CNY')['gross'] == '123.45'
    with pytest.raises(ConnectorError, match='PACKAGE'):
        service.preview(connection)
    assert finances(service.vault) == before and service.connection(connection) == connection_before

    review = service.inspect(build_package(files, key))
    assert review['digest'] == record['active'] and not review['trust_changed']
    confirm_install(service, review)
    assert not service.catalog()['installed'][0]['missing']
    # Identical bytes restore the same digest-bound authorization. This differs
    # from portable restoration, which carries no execution grant at all.
    assert service.connection(connection) == connection_before
    service.commit(service.preview(connection)['preview_id'])
    assert finances(service.vault) == before


def test_catalog_only_offers_present_archives_after_uninstall_reinstall(setup, monkeypatch):
    service, connection, key, files = setup
    ready_mail(service, connection, monkeypatch)
    before = finances(service.vault)
    original = deepcopy(service.vault.get('connector_package', IDENT))

    updated = deepcopy(files)
    manifest = read_json(updated['manifest.json'])
    manifest['version'] = '0.2.0'
    updated['manifest.json'] = canonical(manifest)
    review = service.inspect(build_package(updated, key))
    confirm_install(service, review)
    stored_versions = deepcopy(service.vault.get('connector_package', IDENT)['versions'])
    assert len(service.catalog()['installed'][0]['versions']) == 2

    current = service.vault.get('connector_package', IDENT)
    service.action(IDENT, 'uninstall', current['revision'])
    assert not service.catalog()['retained'][0]['versions']
    confirm_install(service, service.inspect(build_package(files, key)))

    public = service.catalog()['installed'][0]
    assert [version['digest'] for version in public['versions']] == [original['active']]
    assert not public['missing']
    # Keep immutable release history even though its removed bytes cannot be
    # offered as an installed version in the management card.
    assert service.vault.get('connector_package', IDENT)['versions'] == stored_versions
    assert finances(service.vault) == before
    assert service.connection(connection)['grant'] is None
    assert not service.connection(connection)['verified']
    assert service.connection(connection)['schedule']['mode'] == 'off'

    confirm_install(service, service.inspect(build_package(updated, key)))
    public = service.catalog()['installed'][0]
    assert len(public['versions']) == 2
    rollback = service.action(IDENT, 'rollback', public['revision'], original['active'])
    confirm_install(service, rollback)
    assert service.load(IDENT).digest == original['active']
    assert finances(service.vault) == before


def test_portable_recovery_needs_package_credentials_reauthorization_recheck_and_plan_confirmation(setup, monkeypatch, tmp_path):
    service, connection, key, files = setup
    ready_mail(service, connection, monkeypatch)
    row = dashboard(service.vault, 'CNY')['holdings'][0]
    service.vault.put('override', row['id'], {'snapshot_id': row['snapshot_id'], 'cost': '100'})
    before = finances(service.vault)
    plan = Schedule.model_validate(service.connection(connection)['schedule'])
    data = export_backup(service.vault, 'synthetic-lifecycle-backup-password')
    restored = Vault(tmp_path / 'portable', test_key=b'R' * 32)
    other = ConnectorService(restored, enabled=True)
    try:
        restore_backup(restored, data, 'synthetic-lifecycle-backup-password')
        assert not restored.all('secret') and not restored.all('connector_blob')
        assert not restored.get('connector_package', IDENT)['installed']
        current = other.connection(connection)
        assert current['grant'] is None and not current['verified'] and current['schedule']['mode'] == 'off'
        assert finances(restored) == before
        assert dashboard(restored, 'CNY')['holdings'][0]['cost'] == '100'
        with pytest.raises(ConnectorError, match='NOT_FOUND'):
            other.preview(connection)

        confirm_install(other, other.inspect(build_package(files, key)))
        assert other.connection(connection)['grant'] is None and restored.all('secret') == []
        reauthorize_and_restore_plan(other, connection, plan)
        assert finances(restored) == before
        assert dashboard(restored, 'CNY')['holdings'][0]['id'] == row['id']
        assert dashboard(restored, 'CNY')['holdings'][0]['cost'] == '100'
        assert finances(service.vault) == before
    finally:
        other.close()
        restored.db.close()
