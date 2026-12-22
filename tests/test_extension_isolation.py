"""Cross-package regressions using ephemeral signing keys, a private vault and synthetic HTTP."""
from collections import Counter
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.adapters.package import build_package, canonical, digest, read_json
from backend.backup import export_backup, restore_backup
from backend.connector_v3.authorization import require_task
from backend.connector_v3.backup import portable_record
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import inspect_package
from backend.connector_v3.routes import connector_router
from backend.connector_v3.service import ConnectorService, ConnectionBody
from backend.connector_v3.tooling import load_files
from backend.market import DEFAULTS, SOURCES, MarketEngine, MarketSettings
from backend.quote_sources import convert_cost
from backend.statement_costs import statement_costs
from backend.vault import Vault
from tests.test_microkernel import synthetic_api


EXAMPLES = Path(__file__).parents[1] / 'backend/connector_v3/examples'
FIRST, SECOND = 'dev.harbor.first', 'dev.harbor.other'


@pytest.fixture
def service(tmp_path):
    vault = Vault(tmp_path / 'local', test_key=b'R' * 32)
    host = ConnectorService(vault, enabled=True)
    try:
        yield host
    finally:
        host.close()
        vault.db.close()


def package(key, ident, template='api', version='1.0.0', omit=None):
    files = load_files(EXAMPLES / template)
    manifest = read_json(files['manifest.json'])
    manifest.update(id=ident, version=version, name='Example ' + ident)
    if omit:
        del manifest[omit]
    files['manifest.json'] = canonical(manifest)
    return build_package(files, key)


def install(service, raw):
    preview = service.inspect(raw)
    service.install(preview['preview_id'], preview['digest'], preview['permission_hash'])
    return preview


def configure(service, key, ident):
    item = install(service, package(key, ident))
    account = service.create_account(ident, '合成账户')['id']
    task = service.configure(ConnectionBody(account_id=account, adapter_id=ident,
        method='api', scopes=['holdings'], accepted_digest=item['digest'],
        accepted_permissions=item['permission_hash']))['id']
    service.credentials(task, {'api': {'api_key': 'SYNTHETIC-NONCREDENTIAL'}})
    return task


def test_replaced_task_is_inert_and_other_platform_can_commit(service, monkeypatch):
    calls = synthetic_api(monkeypatch)
    key = Ed25519PrivateKey.generate()
    first, second = (configure(service, key, name) for name in (FIRST, SECOND))
    service.commit(service.preview(first)['preview_id'])
    calls.clear()
    app = FastAPI()
    app.include_router(connector_router(SimpleNamespace(connectors=service)))
    with TestClient(app) as client:
        def tasks():
            response = client.get('/api/connectors/connections')
            assert response.status_code == 200
            return {c['id']: c for c in response.json()}
        assert all(c['authorized'] and not c['task_removed'] for c in tasks().values())
        install(service, package(key, FIRST, 'statement', '2.0.0'))
        removed = tasks()[first]
        assert removed['task_removed'] and not removed['authorized']
        assert not any(removed['credentials'].values()) and removed['baseline'] is None
        assert removed['schedule']['mode'] == 'off' and not removed['verified']
        assert tasks()[second]['authorized'] and tasks()[second]['credentials']['api']
        with pytest.raises(ConnectorError):
            service.credentials(first, {'api': {'api_key': 'SYNTHETIC-NEW'}})
        with pytest.raises(ConnectorError):
            service.preview(first)
        assert not calls
        service.commit(service.preview(second)['preview_id'])
        assert calls
        # Returning to the original method must not restore its grant or start a job.
        current = service.vault.get('connector_package', FIRST)
        review = service.action(FIRST, 'rollback', current['revision'], current['versions'][0]['digest'])
        service.install(review['preview_id'], review['digest'], review['permission_hash'])
        restored = tasks()[first]
        assert not restored['task_removed'] and not restored['authorized']
        assert not restored['verified'] and restored['schedule']['mode'] == 'off'
        with pytest.raises(ConnectorError):
            service.preview(first)
        assert tasks()[second]['authorized']
        service.disconnect(first, service.connection(first)['revision'])
        assert set(tasks()) == {second}
        assert {s['platform_id'] for s in service.vault.all('snapshot')} == {FIRST, SECOND}


def test_a_retired_proof_cannot_break_the_catalog_or_trigger_credential_reads(service, monkeypatch):
    from base64 import b64encode
    key = Ed25519PrivateKey.generate()
    first, second = (configure(service, key, name) for name in (FIRST, SECOND))
    vault = service.vault
    record = vault.get('connector_package', FIRST)
    scope = record['manifest']['methods']['api']['proof']['scopes']['holdings']
    scope.pop('sources')
    scope['assets'] = {'DEMO': 'crypto'}
    files = load_files(EXAMPLES / 'api')
    files['manifest.json'] = canonical(record['manifest'])
    raw = build_package(files, key)
    record['active'] = inspect_package(raw).digest
    vault.put('connector_blob', record['active'], {'data': b64encode(raw).decode()})
    vault.put('connector_package', FIRST, record)
    original = vault.get

    def checked(kind, name, *args):
        assert kind != 'secret' or name != 'connector:' + first
        return original(kind, name, *args)

    monkeypatch.setattr(vault, 'get', checked)
    catalog = {row['id']: row for row in service.catalog()['installed']}
    assert catalog[FIRST]['incompatible'] and not catalog[FIRST]['enabled']
    assert catalog[SECOND]['enabled'] and not catalog[SECOND]['incompatible']
    tasks = {c['id']: c for c in service.connections()}
    assert tasks[first]['task_removed'] and tasks[second]['authorized']
    with pytest.raises(ConnectorError):
        service.preview(first)


def test_catalog_scans_each_snapshot_once_without_decoding_secrets_or_archives(service, monkeypatch):
    synthetic_api(monkeypatch)
    key = Ed25519PrivateKey.generate()
    first = configure(service, key, FIRST)
    configure(service, key, SECOND)
    service.commit(service.preview(first)['preview_id'])
    counts = Counter()
    original = service.vault._decode

    def counted(kind, *args):
        counts[kind] += 1
        return original(kind, *args)

    monkeypatch.setattr(service.vault, '_decode', counted)
    directory = service.catalog()
    assert counts['snapshot'] == 1
    assert counts['secret'] == counts['connector_blob'] == 0
    assert 'SYNTHETIC-NONCREDENTIAL' not in str(directory)
    by_id = {item['id']: item['local_data'] for item in directory['installed']}
    assert by_id[FIRST]['imports'] == 1 and by_id[SECOND]['imports'] == 0
    assert all(item['credentials'] == 1 for item in by_id.values())


@pytest.mark.parametrize('missing', ['protocol_version', 'format_version'])
def test_implicit_protocol_rejected_on_inspect_and_restore(service, missing):
    key = Ed25519PrivateKey.generate()
    with pytest.raises(ConnectorError):
        inspect_package(package(key, FIRST, omit=missing))
    install(service, package(key, FIRST))
    row = service.vault.get('connector_package', FIRST)
    del row['manifest'][missing]
    with pytest.raises(ValueError):
        portable_record('connector_package', FIRST, row)


@pytest.mark.parametrize('changes', [dict(kind='file'), dict(scopes=['gone']), dict(method='renamed')])
def test_task_must_still_match_kind_and_coverage(changes):
    manifest, _ = inspect_package(package(Ed25519PrivateKey.generate(), FIRST)).contents()
    with pytest.raises(ConnectorError) as error:
        require_task(manifest, {**dict(method='api', kind='api', scopes=['holdings']), **changes})
    assert error.value.code == 'AUTHORIZATION'


@pytest.mark.parametrize('middle,expected', [
    ({}, '80'), (dict(identity_namespace='another'), None), (dict(identity_namespace=''), None),
    (dict(account_fingerprint='b' * 64), None), (dict(identity_kind='weak'), None)])
def test_statement_cost_cannot_bridge_a_change_of_origin(service, middle, expected):
    vault = service.vault
    for day in (1, 2, 3):
        stamp = f'2025-09-0{day}T12:00:00+00:00'
        summary = dict(identity_namespace='securities', identity_kind='stable',
                       account_fingerprint=digest(canonical([FIRST, 'stable', 'example'])),
                       statement_activity=dict(complete=True, reason='verified', trades=[]))
        if day == 2:
            summary.update(middle)
        vault.put('snapshot', str(day), dict(id=str(day), source='custom.' + FIRST,
            platform_id=FIRST, account_id='single', account='single', partition_id='portfolio',
            as_of=stamp, fetched_at=stamp, method='connector', adapter={'protocol': 3, 'id': FIRST},
            holdings=[dict(symbol='TEST', market='us_stock', currency='USD', quantity='2',
                           cost='80' if day == 1 else None, category='stock')], summary=summary))
    results = statement_costs(vault)
    for day in ('2', '3'):
        assert results[day, 'us_stock', 'TEST', 'USD']['cost'] == expected


def test_market_pins_actual_source_and_requires_new_selection_after_revision(service, monkeypatch):
    engine = MarketEngine(service.vault)
    assert engine.status()['selected']['crypto'] == 'cross'
    monkeypatch.setitem(DEFAULTS, 'crypto', 'coinbase')
    assert engine.settings().selected('crypto') == 'cross'
    monkeypatch.setitem(SOURCES, 'cross', replace(SOURCES['cross'], revision='a' * 64))
    status = engine.status()
    assert status['selected']['crypto'] == 'off' and status['paused_sources'] == ['crypto']
    engine.configure(MarketSettings(sources={'crypto': 'cross'}))
    assert engine.settings().selected('crypto') == 'cross'
    assert not engine.status()['paused_sources']
    monkeypatch.delitem(SOURCES, 'cross')
    assert engine.settings().selected('crypto') == 'off'


def test_conversion_requires_an_exact_dated_pair_and_can_use_another_settlement_asset():
    holding = dict(cost='4', cost_currency='TOK', price_as_of='2026-04-02')
    selected = dict(conversion=dict(base='TOK', quote='USD', rate='2.5'),
                    currency='USD', as_of='2026-04-02')
    def value(quote):
        return convert_cost(holding, {'as_of': '2026-04-01'}, quote,
            lambda amount, currency: Decimal(amount) if currency == 'USD' else None,
            lambda key: None)
    assert value(selected) == 10
    assert value({**selected, 'as_of': '2026-04-01'}) is None
    assert value({**selected, 'currency': 'EUR'}) is None
    holding['cost_currency'] = 'ABC'
    assert value(selected) is None


def test_restore_cannot_silently_resume_queries_on_different_endpoints(service, tmp_path, monkeypatch):
    engine = MarketEngine(service.vault)
    engine.configure(MarketSettings(sources={'crypto': 'cross', 'us_stock': 'off'}))
    backup = export_backup(service.vault, 'offline synthetic exercise')
    monkeypatch.setitem(SOURCES, 'cross', replace(SOURCES['cross'], revision='d' * 64))
    restored = Vault(tmp_path / 'recovered', test_key=b'V' * 32)
    try:
        restore_backup(restored, backup, 'offline synthetic exercise')
        settings = MarketEngine(restored).settings()
        assert settings.selected('crypto') == settings.selected('us_stock') == 'off'
        assert settings.selected('fx') == DEFAULTS['fx']
        assert settings.schedule.mode == 'off'
    finally:
        restored.db.close()


def test_cost_activity_has_no_implicit_reward_group_or_lookback():
    from backend.connector_v3.http_activity import HttpActivity, CostPool
    assert {'lookback_days', 'quote_asset'} <= set(HttpActivity.model_json_schema()['required'])
    assert 'reward_group' in CostPool.model_json_schema()['required']


def test_public_reference_data_is_optional_and_cannot_override_manual_category(tmp_path, monkeypatch):
    from backend import instruments
    path = tmp_path / 'instruments.json'
    path.write_bytes(canonical({'version': 1, 'funds': {}, 'stock_names': {}, 'stablecoins': ['EXAMPLE']}))
    _, names, _ = instruments.load_reference(path)
    monkeypatch.setattr(instruments, 'STABLES', names)
    row = dict(market='crypto', symbol='EXAMPLE', category='crypto', currency='USD', name='Example')
    assert instruments.identify('manual', row)['category'] == 'stablecoin'
    assert instruments.identify('manual', row, category_override='crypto')['category'] == 'crypto'
    path.write_bytes(b'not-json')
    assert instruments.load_reference(path) == ({}, frozenset(), {})
