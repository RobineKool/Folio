"""Protocol-3 boundaries exercised with isolated vaults, synthetic statements and public payloads."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from backend.adapters.package import build_package, canonical, digest, read_json
from backend.app import create_app
from backend.connector_v3 import bundled, coverage, partitions
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.evidence import validate_method_proofs
from backend.connector_v3.http_evidence import ApiScope
from backend.connector_v3.inventory import partition_title
from backend.connector_v3.schema import Batch, SecurityRules, WireManifest
from backend.connector_v3.service import ConnectorService, ConnectionBody
from backend.connector_v3.tooling import load_files
from backend.instruments import identify
from backend.market import SOURCES, MarketEngine, MarketSettings, Providers, refresh_instrument
from backend.market_approvals import pending, approve, ApprovalBody
from backend.portfolio import dashboard, holding_id
from backend.portfolio_partitions import annotate
from backend.quote_api import MarketError, PublicIO, quote
from backend.quote_sources import load_sources
from backend.statement_costs import statement_costs
from backend.vault import Vault

ROOT = Path(__file__).parents[1]
PACKAGES = ROOT / 'backend/connector_v3/packages'
STAMP = '2025-09-05T12:00:00+00:00'


@pytest.fixture
def vault(tmp_path):
    local = Vault(tmp_path / 'local', test_key=b'J' * 32)
    try:
        yield local
    finally:
        local.db.close()


def test_public_cache_cannot_reprice_private_or_unapproved_symbols(vault):
    data = load_files(ROOT / 'backend/connector_v3/examples/statement')
    manifest = read_json(data['manifest.json'])
    ident = 'dev.synth.localshares'
    manifest.update(id=ident, name='合成资产演练')
    manifest['scopes']['holdings']['kind'] = 'quantity_value'
    data['manifest.json'] = canonical(manifest)
    holdings = [dict(market=market, category=category, currency='USD', symbol='MSFT',
                     name='Example ' + market, quantity='2', value='200')
                for market, category in [('us', 'other'), ('us_stock', 'stock'), ('internal', 'other')]]
    for case in manifest['tests']:
        row = read_json(data[case])
        tx = row['transcript'][-1]['response']['data']
        doc = read_json(tx['text'])
        changes = dict(kind='quantity_value', holdings=holdings, totals={'USD': '600'})
        tx['text'] = canonical({**doc, **changes}).decode()
        if 'expected' in row:
            row['expected']['batches'][0].update(changes)
            invoice = tx['text'].encode()
        data[case] = canonical(row)
    svc = ConnectorService(vault, enabled=True)
    try:
        pkg = svc.inspect(build_package(data, Ed25519PrivateKey.generate()))
        svc.install(pkg['preview_id'], pkg['digest'], pkg['permission_hash'])
        account = svc.create_account(ident, '合成账户')['id']
        key = svc.configure(ConnectionBody(account_id=account, adapter_id=ident, method='file',
            scopes=['holdings'], accepted_digest=pkg['digest'], accepted_permissions=pkg['permission_hash']))['id']
        svc.commit(svc.preview(key, data=invoice)['preview_id'], approve_quotes=False)
        assert Decimal(dashboard(vault)['gross']) == 600
        public = quote('125', 'USD', datetime.now(timezone.utc).isoformat(), 'Synthetic public', 'quote')
        vault.put('market_data', 'us:MSFT', {'quote': public})
        state = dashboard(vault)
        assert Decimal(state['gross']) == 600
        assert len({h['instrument_id'] for h in state['holdings']}) == 3
        requests = pending(vault)
        assert [h['market'] for h in requests['items']] == ['us_stock']
        approve(vault, ApprovalBody(revision=requests['revision'], selected=[requests['items'][0]['id']]))
        state = dashboard(vault)
        assert Decimal(state['gross']) == 650
        assert [h['instrument_id'] for h in state['holdings'] if Decimal(h['value']) == 250] == ['us:MSFT']
    finally:
        svc.close()


def test_private_symbols_preserve_source_market_case_and_currency():
    item = dict(market='crypto', currency='USD', symbol='LDO', name='Example', category='other')
    keys = {identify(source, {**item, **change})['id'] for source in ('custom.a', 'custom.b')
            for change in ({}, {'market': 'internal'}, {'symbol': 'ldo'}, {'currency': 'EUR'})}
    assert len(keys) == 8 and all(key.startswith('private:') for key in keys)


def test_same_display_group_with_independent_coverage_cannot_share_edit_identity():
    from tests.fixtures.synthetic_http_portfolio import synthetic_http_manifest_dict
    raw = synthetic_http_manifest_dict()
    raw.update(id='dev.example.custody', name='Example custody', coverage={})
    raw['required_host_capabilities'].append('portfolio.scoped_coverage.v1')
    for name, scope in raw['scopes'].items():
        scope.update(identity_partition='fund', covers=[name])
        raw['coverage'][name] = dict(label=name, scopes=[name], remaining_holdings=True)
    manifest = WireManifest.model_validate(raw)
    validate_method_proofs(manifest)
    pair = ['fund', 'unified']
    partitions.validate(manifest, dict(id='c', adapter_id=manifest.id, account_id='a',
                        partition_map={x:x for x in pair}, scopes=pair), [], [])
    snaps = []
    for index, name in enumerate(pair, 1):
        h = dict(symbol='BTC', market='crypto', currency='USD', name='BTC', category='crypto', quantity=str(index))
        batch = Batch(scope=name, kind='quantity', holdings=[h], as_of=STAMP,
                      timestamp_kind='retrieved', evidence=['r1'])
        summary = {'kind':batch.kind, 'partition_title':partition_title(manifest, name),
                   'connector_scope':name, **coverage.describe(manifest, batch)}
        snaps.append(dict(id=name, platform_id=manifest.id, account_id='a', method='connector',
                          source='custom.' + manifest.id, partition_id=name, summary=summary,
                          adapter={'protocol':3}, holdings=[h], as_of=STAMP))
    current = coverage.compose(snaps)
    assert len({s['summary']['partition_title'] for s in current}) == 1
    assert len({holding_id(s, s['holdings'][0]) for s in current}) == 2


@pytest.mark.parametrize('kind', ['value', 'quantity_value', 'quantity'])
def test_every_verified_scope_can_be_filtered_without_inventing_a_total(kind):
    snapshots, rows = [], []
    for name in ('USD custody', 'HKD custody'):
        summary = dict(connector_scope=name, partition_title=name, kind=kind,
                       identity_kind='stable', identity_namespace='ledger', account_fingerprint='proof')
        snapshots.append(dict(id=name, platform_id='demo', account_id='a', method='connector', summary=summary))
        rows.append(dict(snapshot_id=name, excluded=False, hidden_by_default=False,
                         quantity=None if kind == 'value' else '1', currency='USD', instrument_id=name))
    annotate(rows, snapshots, 'USD', {})
    assert [row['partition_name'] for row in rows] == ['USD custody', 'HKD custody']
    assert len({row['partition_key'] for row in rows}) == 2
    assert all(not row.get('partition_members') for row in rows)


@pytest.mark.parametrize('interruption,expected', [
    ('none', '80'), ('other_unit', '80'), ('same_unit', None), ('empty', None), ('calendar', None)])
def test_cost_carry_requires_continuous_proof_across_methods_and_nontrading_days(vault, interruption, expected):
    for day in (5, 6, 8):
        if day == 6 and interruption in ('none', 'calendar'):
            continue
        stamp = f'2025-09-0{day}T12:00:00+00:00'
        summary = dict(identity_namespace='securities', identity_kind='stable', account_fingerprint='a' * 64,
                       statement_activity=dict(complete=True, reason='verified', trades=[]),
                       statement_calendar=dict(weekdays=list(range(5))), coverage_units={'units':{}})
        rows = [dict(symbol='TEST', market='us_stock', currency='USD', quantity='2',
                     cost='80' if day == 5 else None, category='etf')]
        if day == 6:
            summary.pop('statement_activity')
            summary.update(identity_kind='weak')
            rows[0]['quantity'] = '3'
            if interruption == 'other_unit':
                summary.update(coverage_units={'unrelated':{}})
            elif interruption == 'empty':
                rows = []
        if interruption == 'calendar' and day == 8:
            summary['statement_calendar']['weekdays'].append(5)
        vault.put('snapshot', str(day), dict(id=str(day), source='custom.demo', platform_id='demo',
            account_id='single', account='single', partition_id='live' if day == 6 else 'statement',
            as_of=stamp, fetched_at=stamp, method='connector', adapter={'protocol':3, 'id':'demo'},
            holdings=rows, summary=summary))
    assert statement_costs(vault)['8', 'us_stock', 'TEST', 'USD']['cost'] == expected


def test_unavailable_catalog_entries_never_hide_unrelated_packages(vault, tmp_path, monkeypatch):
    record = read_json(bundled.RELEASE_FILE.read_bytes())
    path = tmp_path / 'catalog.json'
    monkeypatch.setattr(bundled, 'RELEASE_FILE', path)
    optional = next(p for p in record['packages'] if p['channel'] == 'optional')
    valid = [p for p in record['packages'] if p['channel'] == 'bundled']
    optional['path'] = '../invalid'
    valid[0].pop('permission_hash')
    path.write_bytes(canonical(record))
    with pytest.raises(ValueError):
        bundled.release_entries(record)
    svc = ConnectorService(vault, enabled=True)
    try:
        status = svc.catalog()
        assert len(status['issues']) == 2
        assert {item['id'] for item in status['bundled']} == {p['id'] for p in valid[1:]}
        assert not svc.connections() and not vault.all('secret')
        assert dashboard(vault)['holdings'] == []
    finally:
        svc.close()


def test_stale_form_and_partial_save_never_reactivate_another_source(vault, monkeypatch):
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        def settings():
            return client.get('/api/market').json()['settings']
        def save(body):
            return client.post('/api/market/settings', json=body).status_code
        initial = settings()
        assert save({'sources':{'crypto':'coinbase'}}) == 409
        assert save({'revision':initial['revision'], 'sources':{'crypto':'coinbase'}}) == 200
        assert save({'include_estimates':False}) == 200
        stale = settings()
        assert stale['sources'] == {**initial['sources'], 'crypto':'coinbase'}
        assert save(initial) == 409
        monkeypatch.setitem(SOURCES, 'coinbase', replace(SOURCES['coinbase'], revision='2' * 64))
        assert save(stale) == 409
        current = settings()
        assert current['sources']['crypto'] == 'off'
        assert save(current) == 200
        assert vault.get('settings', 'market')['sources']['crypto'] == 'coinbase'
        assert save({'revision':settings()['revision'], 'sources':{'crypto':'coinbase'}}) == 200
        assert settings()['sources']['crypto'] == 'coinbase'


def test_inflight_response_cannot_overwrite_newer_price_or_history(vault, monkeypatch):
    key = 'us:TEST'
    meta = dict(id=key, market='us_stock', symbol='TEST')
    engine = MarketEngine(vault)
    provider = Providers(vault, engine.settings())
    provider.guard_settings = True
    def outdated(symbol):
        engine.configure(MarketSettings(sources={'us_stock':'off'}))
        vault.put('market_data', key, {'newer':True})
        return quote('10', 'USD', STAMP, 'synthetic', 'quote')
    monkeypatch.setattr(provider, 'equity', outdated)
    monkeypatch.setattr(provider, 'benchmark', lambda symbol: {})
    try:
        assert refresh_instrument(vault, provider, meta) is False
        assert vault.get('market_data', key) == {'newer':True}
        assert vault.get('price_history', key) is None
    finally:
        provider.close()


def test_declarative_series_and_fx_need_no_account_package(tmp_path):
    specs = {
        'price': dict(id='price', name='Quote', market='us_stock', codec='json-price.v1', currency='USD',
                      url='https://example.test/{symbol}', fields={k:['rows', 0, k] for k in ('symbol', 'currency', 'price')},
                      series=dict(rows=['history'], date=[0], value=[1]), basis='Daily close'),
        'rates': dict(id='rates', name='Rates', market='fx', codec='json-fx.v1', base='USD',
                      url='https://example.test/latest', history='https://example.test/history',
                      fields={k:[k] for k in ('base', 'rows', 'date', 'rates')})}
    providers = {}
    for key, item in specs.items():
        raw = canonical(item)
        (tmp_path / (key + '.json')).write_bytes(raw)
        providers[key] = digest(raw)
    (tmp_path / 'catalog.json').write_bytes(canonical(dict(format=1, providers=providers, defaults={'fx':'rates'})))
    sources, defaults = load_sources(tmp_path)
    assert defaults['fx'] == 'rates'
    prices = dict(rows=[dict(symbol='TEST', currency='USD', price='10')], history=[['2025-01-01','9']])
    fx = dict(base='USD', rows=[dict(date='2025-01-01', rates={'CNY':'7', 'HKD':'8', 'SGD':'1.3'})])
    io = PublicIO(lambda url: prices if url.endswith('/TEST') else fx, None)
    observed = sources['price'].read(io, 'TEST')
    assert observed['closed_history'] == [{'date':'2025-01-01', 'value':'9'}]
    assert observed['history_basis'] == 'Daily close'
    assert sources['rates'].read(io, 'history')['2025-01-01'] == {'USD':'1', **fx['rows'][0]['rates']}
    fx['base'] = 'EUR'
    with pytest.raises(MarketError):
        sources['rates'].read(io, 'daily')
    prices['history'] *= 2
    with pytest.raises(MarketError):
        sources['price'].read(io, 'TEST')


def test_no_implicit_ticker_precision_currency_or_obsolete_proof_fields():
    spec = SecurityRules(first='0123456789', alphabet='0123456789', max_length=5,
                         category='stock', categories={'00001':'etf'}, risk='medium',
                         quantity_places=3, price_places=2, value_places=2)
    assert spec.classify('00700', Decimal('2'), Decimal('1.25'), Decimal('2.50')) == 'stock'
    assert spec.classify('00001', Decimal('2'), Decimal('1.25'), Decimal('2.50')) == 'etf'
    with pytest.raises(ValueError):
        spec.classify('00001', Decimal('2.0001'), Decimal('1.25'), Decimal('2.50'))
    scope = read_json((PACKAGES / 'bybit/manifest.json').read_bytes())['methods']['api']['proof']['scopes']['fund']
    ApiScope.model_validate(scope)
    with pytest.raises(ValueError):
        ApiScope.model_validate({**scope, 'operation':None})
    with pytest.raises(ValueError):
        ApiScope.model_validate({k:v for k,v in scope.items() if k != 'unknown_currency'})



def test_unselected_partition_requests_no_extra_key():
    from backend.connector_v3.credentials import uses, validate_manifest
    raw = read_json((PACKAGES / 'bybit/manifest.json').read_bytes())
    raw['id'] = 'dev.example.custody'
    raw['credentials']['custody_only'] = dict(label='Custody key', description='One scope only')
    raw['operations']['fund']['spec']['auth']['key'] = 'custody_only'
    manifest = WireManifest.model_validate(raw)
    validate_manifest(manifest)
    validate_method_proofs(manifest)
    assert 'custody_only' in uses(manifest, 'api', ['fund'])
    assert 'custody_only' not in uses(manifest, 'api', ['unified'])


@pytest.mark.parametrize('package,scope,symbol', [('binance','spot','LDO'), ('bybit','fund','SOL')])
def test_instrument_mapping_is_provided_by_the_signed_package(package, scope, symbol):
    from backend.connector_v3.package import inspect_package
    from backend.connector_v3.instrument_evidence import normalize
    release = read_json(bundled.RELEASE_FILE.read_bytes())
    entry = next(row for row in release['packages'] if Path(row['source']).name == package)
    archive = inspect_package((ROOT / entry['path']).read_bytes())
    manifest, _ = archive.contents()
    rule = ApiScope.model_validate(manifest.methods['api'].proof['scopes'][scope])
    item, known = normalize(rule, symbol)
    assert known and (item['symbol'], item['market'], item['category']) == (symbol, 'crypto', 'crypto')


@pytest.mark.parametrize('package,capability', [
    ('usmart', 'portfolio.security_rules.v1'), ('usmart', 'portfolio.cost_policy.v1'),
    ('licaitong', 'browser.read_order.v1'), ('licaitong', 'portfolio.cost_policy.v1')])
def test_behavior_requires_an_explicit_host_capability(package, capability):
    raw = read_json((PACKAGES / package / 'manifest.json').read_bytes())
    raw['required_host_capabilities'].remove(capability)
    with pytest.raises(ValueError):
        WireManifest.model_validate(raw)


def test_retired_or_damaged_package_never_blocks_backup_or_ledger_history(vault, tmp_path, monkeypatch):
    import base64
    from backend import backup
    from backend.adapters import trust
    from backend.adapters.package import read_signed_archive
    from backend.ledger_format import require_current
    from backend.models import Holding, Snapshot
    from backend.portfolio import save_snapshot

    svc = ConnectorService(vault, enabled=True)
    try:
        files = load_files(ROOT / 'backend/connector_v3/examples/statement')
        manifest = read_json(files['manifest.json'])
        manifest.update(id='dev.healthy.broker', name='健康合成平台', version='1.0.0')
        files['manifest.json'] = canonical(manifest)
        key = Ed25519PrivateKey.generate()
        healthy = svc.inspect(build_package(files, key))
        svc.install(healthy['preview_id'], healthy['digest'], healthy['permission_hash'])
        healthy_acc = svc.create_account('dev.healthy.broker', '健康账户')['id']
        save_snapshot(vault, Snapshot(
            source='custom.dev.healthy.broker', platform_id='dev.healthy.broker',
            account_id=healthy_acc, account=healthy_acc, partition_id='holdings',
            method='connector', as_of=STAMP, adapter={'protocol': 3, 'id': 'dev.healthy.broker', 'version': '1.0.0'},
            holdings=[Holding(symbol='CASH.USD', name='美元现金', category='cash', currency='USD', quantity='100', price='1', value='100')],
            summary={'valuation': 'source', 'provider': '健康合成平台'},
        ))

        retired_raw = (ROOT / 'packaging/optional/bybit-accounts-2.1.0.folio-adapter').read_bytes()
        env = read_signed_archive(retired_raw)
        retired_manifest = read_json(env['files']['manifest.json'])
        retired_id = retired_manifest['id']
        vault.put('platform', retired_id, {'id': retired_id, 'name': retired_manifest['name'], 'adapter_id': retired_id})
        vault.put('account', 'retired_acc', {'id': 'retired_acc', 'platform_id': retired_id, 'name': '历史账户', 'partitions': ['fund']})
        vault.put('connector_package', retired_id, {
            'id': retired_id, 'manifest': retired_manifest, 'active': env['digest'],
            'publisher': env['publisher'], 'permissions': '0' * 64,
            'versions': [{'version': retired_manifest['version'], 'digest': env['digest'], 'publisher': env['publisher']}],
            'installed': True, 'enabled': True, 'revision': 'rev-retired',
        })
        vault.put('connector_blob', env['digest'], {'data': base64.b64encode(retired_raw).decode()})
        save_snapshot(vault, Snapshot(
            source='custom.' + retired_id, platform_id=retired_id,
            account_id='retired_acc', account='retired_acc', partition_id='fund',
            method='connector', as_of=STAMP, adapter={'protocol': 3, 'id': retired_id, 'version': retired_manifest['version']},
            holdings=[Holding(symbol='CASH.USD', name='历史美元', category='cash', currency='USD', quantity='250', price='1', value='250')],
            summary={'valuation': 'source', 'provider': retired_manifest['name']},
        ))

        # Test enabled, disabled, and uninstalled states of the retired package.
        for stage in ('enabled', 'disabled', 'uninstalled'):
            if stage == 'disabled':
                svc.action(retired_id, 'disable', vault.get('connector_package', retired_id)['revision'])
            elif stage == 'uninstalled':
                svc.action(retired_id, 'uninstall', vault.get('connector_package', retired_id)['revision'])
            archive = backup.export_backup(vault, 'synthetic-backup-passphrase')
            target = Vault(tmp_path / ('restored_' + stage), test_key=b'K' * 32)
            try:
                backup.restore_backup(target, archive, 'synthetic-backup-passphrase')
                require_current(target)
                assert Decimal(dashboard(target, 'USD')['net']) == Decimal('350')
                restored_pkg = target.get('connector_package', retired_id)
                assert restored_pkg and not restored_pkg['installed'] and not restored_pkg['enabled']
                assert not target.all('connector_blob') and not target.all('secret')
                restored_svc = ConnectorService(target, enabled=True)
                try:
                    with pytest.raises(ConnectorError):
                        restored_svc.load(retired_id)
                finally:
                    restored_svc.close()
            finally:
                target.db.close()

        # Even raising minimum_versions on the healthy package or corrupting package records
        # in an active protocol-3 ledger must never prevent backing up or opening /api/adapters.
        require_current(vault)
        vault.put('connector_package', 'dev.broken.meta', {'id': 'dev.broken.meta', 'manifest': {'broken': True}})
        vault.put('connector_package', 'dev.broken.missing_id', {'manifest': None, 'versions': 'bad'})
        with TestClient(create_app(vault, run_scheduler=False)) as client:
            client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
            adapters_res = client.get('/api/adapters')
            assert adapters_res.status_code == 200
            adapters_data = adapters_res.json()
            assert any('损坏' in issue for issue in adapters_data['issues'])
            healthy_entry = next(p for p in adapters_data['installed'] if p['id'] == 'dev.healthy.broker')
            assert healthy_entry['enabled'] and healthy_entry['executable']
            broken_entry = next(p for p in adapters_data['retained'] if p['id'] == 'dev.broken.meta')
            assert broken_entry['incompatible'] and not broken_entry['enabled'] and not broken_entry['executable']
            assert client.get('/api/accounts').status_code == 200
            assert client.get('/api/connectors/connections').status_code == 200
            dash_res = client.get('/api/dashboard')
            assert dash_res.status_code == 200 and Decimal(dash_res.json()['net']) == Decimal('350')
        orig_policy = trust.policy()
        monkeypatch.setattr(trust, 'policy', lambda: {
            **orig_policy,
            'minimum_versions': {**orig_policy.get('minimum_versions', {}), healthy['publisher']: {'dev.healthy.broker': '9.0.0'}},
        })
        archive = backup.export_backup(vault, 'synthetic-backup-passphrase')
        recovered = Vault(tmp_path / 'restored_damaged', test_key=b'L' * 32)
        try:
            backup.restore_backup(recovered, archive, 'synthetic-backup-passphrase')
            require_current(recovered)
            assert Decimal(dashboard(recovered, 'USD')['net']) == Decimal('350')
            assert recovered.get('connector_package', 'dev.broken.meta') is None
            assert recovered.get('connector_package', 'dev.broken.missing_id') is None
        finally:
            recovered.db.close()
    finally:
        svc.close()


def test_unified_package_and_authorization_state_across_all_surfaces(vault, monkeypatch):
    from backend.adapters import trust
    from backend.cost_review import status as cost_status

    key = Ed25519PrivateKey.generate()
    files = load_files(ROOT / 'backend/connector_v3/examples/api')
    manifest = read_json(files['manifest.json'])
    manifest.update(id='dev.state.unified', name='统一状态测试', version='1.0.0')
    files['manifest.json'] = canonical(manifest)
    raw = build_package(files, key)

    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        svc = client.app.state.engine.connectors
        preview = svc.inspect(raw)
        svc.install(preview['preview_id'], preview['digest'], preview['permission_hash'])
        account_id = svc.create_account('dev.state.unified', '状态账户')['id']
        conn_id = svc.configure(ConnectionBody(
            adapter_id='dev.state.unified', account_id=account_id, method='api', scopes=['holdings'],
            accepted_digest=preview['digest'], accepted_permissions=preview['permission_hash'],
        ))['id']

        def snapshot_states():
            cat = {p['id']: p for p in client.get('/api/adapters').json()['installed']}['dev.state.unified']
            conns = {c['id']: c for c in client.get('/api/connectors/connections').json()}[conn_id]
            acct = next(a for a in client.get('/api/accounts').json() if a['id'] == account_id)
            scope = {s['id']: s for s in acct['scope_status']}['holdings']
            dash = client.get('/api/dashboard').json()['installed_adapters']
            return cat, conns, scope, 'dev.state.unified' in dash

        # 0. Authorized API connection before saving credentials -> authorized=True, ready/executable=False
        cat, conns, scope, in_dash = snapshot_states()
        assert cat['enabled'] and cat['executable']
        assert conns['authorized'] and not conns['ready'] and not conns['executable'] and not conns['verified']
        assert conns['runtime_state']['reason'] == 'missing_credentials'
        assert scope['authorized'] and not scope['ready'] and not scope['executable'] and not scope['verified']

        svc.credentials(conn_id, {'api': {'api_key': 'SYNTHETIC-ONLY'}})
        conn = vault.get('connector_connection', conn_id)
        conn.update(verified=True, identity_kind='stable', schedule={'mode': 'interval', 'minutes': 5, 'times': ['09:00'], 'timezone': 'UTC', 'catch_up': True})
        vault.put('connector_connection', conn_id, conn)
        vault.put('connector_job', conn_id, {'next_run': '2020-01-01T00:00:00+00:00'})

        # 1. Normal enabled, ready & verified
        cat, conns, scope, in_dash = snapshot_states()
        assert cat['enabled'] and cat['executable'] and not cat['retired']
        assert conns['authorized'] and conns['ready'] and conns['verified'] and conns['executable'] and conns['credentials']['api']
        assert conns['runtime_state']['verified'] and conns['runtime_state']['executable']
        assert scope['authorized'] and scope['ready'] and scope['verified'] and scope['executable'] and in_dash

        # 2. Manually disabled: connection list, account scopes, dashboard, tick and load must all agree
        dispatched = []
        monkeypatch.setattr(svc, 'scheduled_run', lambda cid: dispatched.append(cid))
        svc.action('dev.state.unified', 'disable', cat['revision'])
        cat, conns, scope, in_dash = snapshot_states()
        assert not cat['enabled'] and not cat['executable'] and not cat['retired']
        assert not conns['authorized'] and not conns['ready'] and not conns['verified'] and not conns['executable'] and not conns['credentials']['api']
        assert not conns['runtime_state']['verified'] and not conns['runtime_state']['executable']
        assert not scope['authorized'] and not scope['verified'] and not scope['executable'] and not in_dash
        svc.tick()
        assert dispatched == []
        with pytest.raises(ConnectorError):
            svc.load('dev.state.unified')

        # Re-enable cleanly, then simulate version retirement while enabled in DB
        re_preview = svc.action('dev.state.unified', 'enable', cat['revision'])
        svc.install(re_preview['preview_id'], re_preview['digest'], re_preview['permission_hash'])
        c_re = vault.get('connector_connection', conn_id)
        svc.configure(ConnectionBody(
            adapter_id='dev.state.unified', account_id=account_id, method='api', scopes=['holdings'],
            accepted_digest=re_preview['digest'], accepted_permissions=re_preview['permission_hash'],
            expected_revision=c_re['revision'],
        ), conn_id)
        c_re = vault.get('connector_connection', conn_id)
        c_re.update(verified=True, identity_kind='stable', schedule={'mode': 'interval', 'minutes': 5, 'times': ['09:00'], 'timezone': 'UTC', 'catch_up': True})
        vault.put('connector_connection', conn_id, c_re)

        orig_policy = trust.policy()
        monkeypatch.setattr(trust, 'policy', lambda: {
            **orig_policy,
            'minimum_versions': {**orig_policy.get('minimum_versions', {}), preview['publisher']: {'dev.state.unified': '2.0.0'}},
        })
        secret_reads = []
        orig_get = vault.get
        def spy_get(kind, ident, *args):
            if kind == 'secret' and ident == 'connector:' + conn_id:
                secret_reads.append(ident)
            return orig_get(kind, ident, *args)
        monkeypatch.setattr(vault, 'get', spy_get)

        cat, conns, scope, in_dash = snapshot_states()
        assert cat['retired'] and cat['incompatible'] and not cat['enabled'] and not cat['executable']
        assert conns['retired'] and not conns['authorized'] and not conns['ready'] and not conns['verified'] and not conns['executable'] and not conns['credentials']['api']
        assert not conns['runtime_state']['verified'] and not conns['runtime_state']['executable']
        assert not scope['authorized'] and not scope['verified'] and not scope['executable'] and not in_dash
        svc.tick()
        assert dispatched == [] and secret_reads == []
        assert cost_status(vault)['providers'] == {'statement': [], 'carry': []}
        with pytest.raises(ConnectorError):
            svc.load('dev.state.unified')


def test_sync_idempotency_tracks_business_rules_and_ignores_copy_or_version_changes(vault):
    from backend.connector_v3.inventory import standardize
    from backend.connector_v3.runtime import RunOutput
    from backend.connector_v3.schema import Identity, Result
    from backend.portfolio import save_snapshot

    key = Ed25519PrivateKey.generate()
    base_files = load_files(ROOT / 'backend/connector_v3/examples/statement')
    base_manifest = read_json(base_files['manifest.json'])
    base_manifest.update(id='dev.idempotency.rules', name='幂等规则测试', version='1.0.0')
    base_manifest['scopes']['holdings']['kind'] = 'quantity_value'
    doc_payload = None
    for case in base_manifest['tests']:
        row = read_json(base_files[case])
        tx = row['transcript'][-1]['response']['data']
        doc = read_json(tx['text'])
        changes = dict(
            kind='quantity_value',
            holdings=[dict(market='us_stock', category='stock', currency='USD', symbol='SYNTH', name='合成美股', quantity='10', value='100')],
            totals={'USD': '100'},
        )
        tx['text'] = canonical({**doc, **changes}).decode()
        if 'expected' in row:
            row['expected']['batches'][0].update(changes)
            doc_payload = tx['text'].encode()
        base_files[case] = canonical(row)
    assert doc_payload is not None

    svc = ConnectorService(vault, enabled=True)
    try:
        def deploy(version_str, mutate=lambda m: None):
            files = dict(base_files)
            m = read_json(canonical(base_manifest))
            m['version'] = version_str
            mutate(m)
            files['manifest.json'] = canonical(m)
            prev = svc.inspect(build_package(files, key))
            svc.install(prev['preview_id'], prev['digest'], prev['permission_hash'])
            return prev

        p0 = deploy('1.0.0')
        account = svc.create_account('dev.idempotency.rules', '合成账户')['id']
        conn = svc.configure(ConnectionBody(
            adapter_id='dev.idempotency.rules', account_id=account, method='file', scopes=['holdings'],
            accepted_digest=p0['digest'], accepted_permissions=p0['permission_hash'],
        ))['id']
        r0 = svc.commit(svc.preview(conn, data=doc_payload)['preview_id'])['saved'][0]
        assert not r0['duplicate']

        def reauthorize_and_import(prev):
            c = svc.connection(conn)
            svc.configure(ConnectionBody(
                adapter_id='dev.idempotency.rules', account_id=account, method='file', scopes=['holdings'],
                accepted_digest=prev['digest'], accepted_permissions=prev['permission_hash'],
                expected_revision=c['revision'],
            ), conn)
            return svc.commit(svc.preview(conn, data=doc_payload)['preview_id'])['saved'][0]

        # 1. Version bump + display wording changes only -> MUST remain duplicate
        p_copy = deploy('1.0.1', lambda m: (
            m.update(description='仅修改展示说明文字', changes='优化文案'),
            m['scopes']['holdings'].update(label='持仓凭据（新文案）'),
        ))
        r_copy = reauthorize_and_import(p_copy)
        assert r_copy['duplicate'] and r_copy['id'] == r0['id']
        assert len(vault.all('snapshot')) == 1

        # 2. Identity namespace change -> MUST NOT be deduplicated as old rule
        orig_ns = base_manifest['methods']['file'].get('identity_namespace', 'default')
        p_ns = deploy('1.1.0', lambda m: m['methods']['file'].update(identity_namespace='custody_v2'))
        r_ns = reauthorize_and_import(p_ns)
        assert not r_ns['duplicate'] and r_ns['id'] != r0['id']
        assert vault.get('snapshot', r_ns['id'])['summary']['identity_namespace'] == 'custody_v2'
        assert len(vault.all('snapshot')) == 2

        # 3. Rule reversion A -> B -> A -> MUST select A as the effective head (not stay stuck on B)
        p_revert = deploy('1.2.0', lambda m: m['methods']['file'].update(identity_namespace=orig_ns))
        r_revert = reauthorize_and_import(p_revert)
        assert not r_revert['duplicate'] and r_revert['id'] not in (r0['id'], r_ns['id'])
        assert vault.get('snapshot', r_revert['id'])['summary']['identity_namespace'] == orig_ns
        # Rebuilding current heads from raw snapshots must also pick the reverted A snapshot
        vault.delete('meta', 'indexed')
        from backend.portfolio import latest_snapshots
        active_snap = next(s for s in latest_snapshots(vault) if s['account_id'] == account)
        assert active_snap['id'] == r_revert['id'] and active_snap['summary']['identity_namespace'] == orig_ns
        # Re-importing the same reverted A rule again MUST deduplicate cleanly
        r_revert_dup = reauthorize_and_import(p_revert)
        assert r_revert_dup['duplicate'] and r_revert_dup['id'] == r_revert['id']
    finally:
        svc.close()

    # 4. Trading calendar, coverage units, namespace & A -> B -> A reversion on statements
    stmt_raw = read_json((PACKAGES / 'usmart/manifest.json').read_bytes())
    stmt_raw.update(id='dev.calendar.rules', name='交易日历规则测试')
    cal_account = {'id': 'cal-acc', 'platform_id': 'dev.calendar.rules', 'name': '日历账户', 'partitions': ['holdings']}
    vault.put('account', 'cal-acc', cal_account)

    def commit_calendar(version_str, weekdays, closures, *, namespace='statement', desc='说明', extra_coverage=False,
                        as_of=STAMP, cost=None):
        m = read_json(canonical(stmt_raw))
        m.update(version=version_str, description=desc)
        m['methods']['file']['identity_namespace'] = namespace
        m['methods']['file']['cost_policy'] = {'mode': 'statement_activity.v1', 'weekdays': weekdays, 'closures': closures}
        if extra_coverage:
            m['coverage']['statement_extra'] = {'label': '额外覆盖', 'holdings': [{'symbol_prefix': 'EXTRA_'}]}
            m['scopes']['holdings']['covers'].append('statement_extra')
        manifest_obj = WireManifest.model_validate(m)
        pkg_stub = type('Pkg', (), {'digest': digest(canonical([version_str, weekdays, closures, namespace, desc, extra_coverage]))})()
        perm = 'a' * 64
        conn_obj = {'id': 'cal-conn', 'adapter_id': manifest_obj.id, 'account_id': 'cal-acc', 'method': 'file',
                    'scopes': ['holdings'], 'partition_map': {'holdings': 'holdings'}, 'grant': {'permissions': perm}}
        batch_data = Batch(
            scope='holdings', kind='quantity_value', as_of=as_of, timestamp_kind='source',
            holdings=[dict(market='us_stock', category='stock', currency='USD', symbol='SYNTH', name='合成美股',
                           quantity='2', price='50', value='100', cost=cost)],
            totals={'USD': '100'}, evidence=['r1'],
            cost_activity={'complete': True, 'reason': 'verified', 'trades': []},
        )
        result_obj = Result(identity=Identity(kind='stable', value='ACC001', evidence=['r1']), batches=[batch_data])
        out = RunOutput('run', pkg_stub.digest, perm, {}, {'r1': {'operation': 'statement'}}, False, 'file', as_of)
        snaps = standardize(package=pkg_stub, manifest=manifest_obj, connection=conn_obj, account=cal_account,
                            output=out, result=result_obj, fingerprint='f' * 64, namespace=namespace, stamp=as_of)
        return save_snapshot(vault, snaps[0])

    # Baseline day 5 with cost='80', then day 8 with calendar A -> B -> A reversion
    c_day5 = commit_calendar('1.0.0', [0, 1, 2, 3, 4], [], as_of='2025-09-05T12:00:00+00:00', cost='80')
    assert not c_day5['duplicate']
    day8 = '2025-09-08T12:00:00+00:00'
    c0 = commit_calendar('1.0.0', [0, 1, 2, 3, 4], [], as_of=day8)
    assert not c0['duplicate']
    c_copy = commit_calendar('1.0.1', [0, 1, 2, 3, 4], [], desc='仅修改文字与版本号', as_of=day8)
    assert c_copy['duplicate'] and c_copy['id'] == c0['id']
    c_cal = commit_calendar('1.1.0', [0, 1, 2, 3, 4], ['2025-09-08'], as_of=day8)
    assert not c_cal['duplicate']
    assert vault.get('snapshot', c_cal['id'])['summary']['statement_calendar']['closures'] == ['2025-09-08']
    assert statement_costs(vault)[c_cal['id'], 'us_stock', 'SYNTH', 'USD']['cost'] is None
    # Revert day 8 calendar back to [] (matching day 5) -> MUST take effect AND restore cost carry!
    c_cal_revert = commit_calendar('1.2.0', [0, 1, 2, 3, 4], [], as_of=day8)
    assert not c_cal_revert['duplicate'] and c_cal_revert['id'] not in (c0['id'], c_cal['id'])
    assert vault.get('snapshot', c_cal_revert['id'])['summary']['statement_calendar']['closures'] == []
    assert statement_costs(vault)[c_cal_revert['id'], 'us_stock', 'SYNTH', 'USD']['cost'] == '80'
    assert commit_calendar('1.2.1', [0, 1, 2, 3, 4], [], desc='回退后文案微调', as_of=day8)['duplicate']
    c_ns = commit_calendar('1.3.0', [0, 1, 2, 3, 4], ['2025-09-08'], namespace='statement_v2', as_of=day8)
    assert not c_ns['duplicate']
    assert vault.get('snapshot', c_ns['id'])['summary']['identity_namespace'] == 'statement_v2'
    c_cov = commit_calendar('1.4.0', [0, 1, 2, 3, 4], ['2025-09-08'], namespace='statement_v2', extra_coverage=True, as_of=day8)
    assert not c_cov['duplicate']
    assert 'statement_extra' in vault.get('snapshot', c_cov['id'])['summary']['coverage_units']


def test_host_derived_permissions_distinguish_all_capabilities_across_signed_packages(vault):
    from backend.connector_v3.package import inspect_package
    from backend.connector_v3.permissions import describe_permissions

    release = read_json(bundled.RELEASE_FILE.read_bytes())
    all_rows = []
    for entry in release['packages']:
        manifest, _ = inspect_package((ROOT / entry['path']).read_bytes()).contents()
        all_rows.extend((entry['id'], row) for row in describe_permissions(manifest))

    assert len(all_rows) >= 49
    categories = {row['category'] for _, row in all_rows}
    assert {'local_file', 'mail_attachment', 'mail_access', 'desktop_read', 'desktop_action',
            'browser_web', 'remote_api', 'remote_api_host_check', 'optional_quote', 'local_baseline'} <= categories
    assert {row['reader'] for _, row in all_rows} == {'host', 'parser'}
    assert any(not row['required'] for _, row in all_rows)
    assert any(row['recipient'] != '仅本机' for _, row in all_rows)
    for _, row in all_rows:
        if row['category'] == 'optional_quote':
            assert row['reader'] == 'host' and row['required'] is False and row['recipient'].startswith('GET https://')
        if row['category'] == 'remote_api_host_check':
            assert row['reader'] == 'host'
        if row['category'] == 'mail_access':
            assert row['reader'] == 'host' and row['recipient'] != '仅本机'
        if row['category'] == 'browser_web':
            assert 'https://' in row['recipient']


def test_market_codecs_use_provider_identity_not_hardcoded_vendor_names(tmp_path):
    from datetime import timedelta
    ts = int((datetime.now(timezone.utc) - timedelta(days=2)).timestamp() * 1000)
    fund_text = (
        'var fS_code="018064"; var fS_name="合成基金"; var Data_netWorthTrend=['
        + f'{{"x":{ts - 86400000},"y":1.10,"equityReturn":"0.5"}},'
        + f'{{"x":{ts},"y":1.12,"equityReturn":"1.8"}}];'
    )
    chart_payload = {
        'chart': {'result': [{'meta': {
            'symbol': 'DEMO', 'currency': 'USD', 'regularMarketPrice': 50.25,
            'regularMarketTime': int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
            'exchangeTimezoneName': 'UTC',
        }, 'timestamp': [], 'indicators': {'quote': [{'close': []}]}}]}
    }
    specs = {
        'mock-fund': dict(id='mock-fund', market='cn_fund', name='模拟基金源', codec='nav-series.v1',
                          url='https://feed.example.test/{symbol}.js'),
        'mock-stock': dict(id='mock-stock', market='us_stock', name='模拟股票源', codec='chart.v1',
                           url='https://feed.example.test/{symbol}', params={'range': '1y'}),
    }
    providers = {}
    for key, item in specs.items():
        raw = canonical(item)
        (tmp_path / (key + '.json')).write_bytes(raw)
        providers[key] = digest(raw)
    (tmp_path / 'catalog.json').write_bytes(canonical(dict(format=1, providers=providers, defaults={})))
    sources, _ = load_sources(tmp_path)
    io = PublicIO(
        lambda url, params=None, as_text=False: fund_text if as_text else chart_payload,
        lambda k, s, fn: fn(),
    )
    fund_out = sources['mock-fund'].read(io, '018064')
    assert fund_out['quote']['source'] == '模拟基金源'
    assert '天天基金' not in fund_out['quote']['source'] and '天天基金' not in fund_out['history_basis']
    stock_out = sources['mock-stock'].read(io, 'DEMO')
    assert stock_out['quote']['source'] == '模拟股票源'
    assert 'Yahoo' not in stock_out['quote']['source'] and 'Yahoo' not in stock_out['history_basis']


def test_extensible_custom_market_end_to_end_without_host_changes(vault, tmp_path, monkeypatch):
    from datetime import timedelta
    from backend import quote_sources
    from backend.models import Holding, Snapshot
    from backend.portfolio import save_snapshot

    hk_provider = dict(
        id='hk-demo', market='hk_stock', name='模拟港股源', codec='json-price.v1', currency='HKD',
        url='https://hk.example.test/quote/{symbol}',
        fields={'symbol': ['symbol'], 'currency': ['currency'], 'price': ['price']},
        series={'rows': ['history'], 'date': [0], 'value': [1]},
        basis='模拟港股日收盘价',
    )
    raw = canonical(hk_provider)
    (tmp_path / 'hk-demo.json').write_bytes(raw)
    catalog_doc = {
        'format': 1,
        'markets': {
            'hk_stock': {
                'label': '港股行情', 'kind': 'security', 'currency': 'HKD',
                'categories': ['stock', 'etf'],
                'symbol_first': '0123456789', 'symbol_alphabet': '0123456789.HK',
                'min_length': 4, 'max_length': 10,
                'trading_days': 252, 'trading_weekdays': [0, 1, 2, 3, 4],
                'stale_hours': 96, 'supports_history': True,
                'risk_floor': 'medium', 'exposure': 'HKD',
            },
            'bad_market': {'label': '无效市场', 'kind': 'security', 'currency': 'BAD!', 'categories': ['stock'], 'symbol_alphabet': 'A'},
        },
        'providers': {'hk-demo': digest(raw)},
        'defaults': {'hk_stock': 'hk-demo'},
    }
    (tmp_path / 'catalog.json').write_bytes(canonical(catalog_doc))
    sources, defaults, markets = quote_sources.load_catalog(tmp_path)
    assert 'hk_stock' in markets and 'bad_market' not in markets
    assert defaults['hk_stock'] == 'hk-demo'

    monkeypatch.setitem(quote_sources.MARKETS, 'hk_stock', markets['hk_stock'])
    monkeypatch.setitem(quote_sources.SOURCES, 'hk-demo', sources['hk-demo'])
    monkeypatch.setitem(quote_sources.DEFAULTS, 'hk_stock', 'hk-demo')

    engine = MarketEngine(vault)
    status = engine.status()
    assert status['markets']['hk_stock']['label'] == '港股行情'
    assert status['selected']['hk_stock'] == 'hk-demo'

    save_snapshot(vault, Snapshot(
        source='custom.dev.example.hk', platform_id='dev.example.hk',
        account='合成港股账户', as_of=STAMP, method='connector',
        adapter={'protocol': 3, 'id': 'dev.example.hk'},
        holdings=[Holding(symbol='00700.HK', name='合成港股', market='hk_stock', category='stock',
                          currency='HKD', quantity='10', price='300', value='3000', quote_approved=False)],
        summary={'valuation': 'market', 'provider': '合成港股券商'},
    ))
    review = pending(vault)
    assert [(item['market'], item['symbol']) for item in review['items']] == [('hk_stock', '00700.HK')]
    approve(vault, ApprovalBody(revision=review['revision'], selected=[review['items'][0]['id']]))

    today = datetime.now(timezone.utc).date()
    history_rows = [[(today - timedelta(days=75 - i)).isoformat(), str(350 + (i % 5) * 3)] for i in range(70)]
    payload = {'symbol': '00700.HK', 'currency': 'HKD', 'price': '420.5', 'history': history_rows}
    import httpx
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload))) as http:
        provider = Providers(vault, engine.settings(), http)
        meta = identify('custom.dev.example.hk', {'symbol': '00700.HK', 'name': '合成港股', 'market': 'hk_stock', 'category': 'stock', 'currency': 'HKD', 'quote_approved': True})
        assert meta['id'] == 'hk_stock:00700.HK' and meta['market'] == 'hk_stock' and meta['risk_floor'] == 'medium'
        assert refresh_instrument(vault, provider, meta) is True
    row, = dashboard(vault, 'HKD')['holdings']
    assert Decimal(row['value']) == Decimal('4205.0')
    assert row['price_source'] == '模拟港股源'
    assert row['volatility'] is not None and row['volatility']['observations'] == 69

    # Pinning market definition revision: saving binds market_revisions, and changing
    # the market definition without changing the provider file MUST pause that market.
    engine.configure(MarketSettings(sources={'hk_stock': 'hk-demo'}))
    saved_market_cfg = vault.get('settings', 'market')
    assert saved_market_cfg['market_revisions']['hk_stock'] == markets['hk_stock'].revision
    assert engine.status()['selected']['hk_stock'] == 'hk-demo'
    mutated_market = replace(markets['hk_stock'], risk_floor='high', revision='9' * 64)
    monkeypatch.setitem(quote_sources.MARKETS, 'hk_stock', mutated_market)
    paused_status = engine.status()
    assert paused_status['selected']['hk_stock'] == 'off'
    assert 'hk_stock' in paused_status['paused_sources']
    engine.configure(MarketSettings(sources={'hk_stock': 'hk-demo'}))
    assert engine.status()['selected']['hk_stock'] == 'hk-demo'

    # Custom market risk_floor='high' must clamp measured risk and provisional risk to 'high'
    from backend.instruments import default_risk
    high_meta = identify('custom.dev.example.hk', {'symbol': '00700.HK', 'name': '合成港股', 'market': 'hk_stock', 'category': 'stock', 'currency': 'HKD', 'quote_approved': True})
    assert high_meta['risk_floor'] == 'high'
    assert default_risk(high_meta, {'level': 'low', 'annualized': 0.05})[0] == 'high'
    assert default_risk(high_meta, {'level': 'medium', 'annualized': 0.18})[0] == 'high'
    assert default_risk(high_meta, None)[0] == 'unclassified'
    high_row, = dashboard(vault, 'HKD')['holdings']
    assert high_row['risk'] == 'high'
    # Provisional risk on source-valued holdings without volatility history uses risk_floor='high'
    vault.delete('market_data', 'hk_stock:00700.HK')
    save_snapshot(vault, Snapshot(
        source='custom.dev.example.hk', platform_id='dev.example.hk',
        account='合成港股来源账户', as_of=STAMP, method='connector',
        adapter={'protocol': 3, 'id': 'dev.example.hk'},
        holdings=[Holding(symbol='00999.HK', name='合成来源港股', market='hk_stock', category='stock',
                          currency='HKD', quantity='5', value='500', quote_approved=True)],
        summary={'valuation': 'source', 'provider': '合成港股券商'},
    ))
    provisional_row = next(h for h in dashboard(vault, 'HKD')['holdings'] if h['symbol'] == '00999.HK')
    assert provisional_row['risk'] == 'high' and provisional_row['risk_provisional'] and '高风险' in provisional_row['risk_reason']

    # Custom market risk_floor='high' must also clamp imported low/medium risk in auto mode,
    # while still respecting an explicit user manual risk override.
    for imported_risk in ('low', 'medium'):
        save_snapshot(vault, Snapshot(
            source='custom.dev.example.hk', platform_id='dev.example.hk',
            account=f'合成港股导入风险-{imported_risk}', as_of=STAMP, method='connector',
            adapter={'protocol': 3, 'id': 'dev.example.hk'},
            holdings=[Holding(symbol='00888.HK', name='合成导入风险港股', market='hk_stock', category='stock',
                              risk=imported_risk, currency='HKD', quantity='4', value='400', quote_approved=True)],
            summary={'valuation': 'market', 'provider': '合成港股券商'},
        ))
        clamped = next(h for h in dashboard(vault, 'HKD')['holdings'] if h['account'] == f'合成港股导入风险-{imported_risk}')
        assert clamped['risk'] == 'high' and clamped['risk_mode'] == 'auto'
    manual_target = next(h for h in dashboard(vault, 'HKD')['holdings'] if h['account'] == '合成港股导入风险-low')
    vault.put('override', manual_target['id'], {'risk': 'low', 'risk_mode': 'manual'})
    overridden = next(h for h in dashboard(vault, 'HKD')['holdings'] if h['account'] == '合成港股导入风险-low')
    assert overridden['risk'] == 'low' and overridden['risk_mode'] == 'manual'


def test_generalized_desktop_statement_and_receipt_prefix_verifiers():
    from backend.connector_v3.desktop_positions import PositionProof
    from backend.connector_v3.representations import prefix_matches
    from backend.connector_v3.schema import RepresentationPrefix
    from backend.connector_v3.text_evidence import TextPortfolioProof, reconstruct

    # 1. Generalized desktop group count modes (total at index 1, zero allowed on index 0)
    raw_pos = read_json((PACKAGES / 'usmart/manifest.json').read_bytes())['methods']['desktop_stocks']['proof']
    custom_pos = {**raw_pos, 'allow_first_total': False, 'allow_zero_secondary_badge': False, 'count_modes': [
        [{'members': [0], 'allow_zero_count': True}, {'members': [0, 1], 'allow_zero_count': False}],
    ]}
    parsed_pos = PositionProof.model_validate(custom_pos)
    assert len(parsed_pos.resolved_count_modes()) == 1
    with pytest.raises(ValueError):
        PositionProof.model_validate({**custom_pos, 'count_modes': [
            [{'members': [0], 'allow_zero_count': True}, {'members': [1], 'allow_zero_count': False}],
        ]})

    # 2. Generalized text statement proof with custom summary fields, multiple cash items and no liabilities
    text_proof = read_json((PACKAGES / 'usmart/statement-proof.json').read_bytes())
    custom_text_proof = {
        **text_proof,
        'summary': {
            'equities': {'pattern': r'^Equities\s+(?P<value>[0-9.,]+)$'},
            'settled_cash': {'pattern': r'^Settled Cash\s+(?P<value>[0-9.,]+)$'},
            'unsettled_cash': {'pattern': r'^Unsettled Cash\s+(?P<value>[0-9.,]+)$'},
            'total_assets': {'pattern': r'^Total Assets\s+(?P<value>[0-9.,]+)$'},
        },
        'holdings_total_field': 'equities',
        'cash_fields': ['settled_cash', 'unsettled_cash'],
        'liability_fields': [],
        'equations': [{'terms': {'equities': 1, 'settled_cash': 1, 'unsettled_cash': 1, 'total_assets': -1}, 'tolerance': '0.02'}],
        'required': ['Statement', 'Positions'],
        'empty_sections': [],
        'positions': {'start': 'Positions', 'end': 'Summary End'},
        'row_pattern': r'^(?P<symbol>[A-Z]+)\s+(?P<name>[A-Za-z]+)\s+(?P<currency>[A-Z]{3})\s+(?P<quantity>[0-9.]+)\s+(?P<settled>[0-9.]+)\s+(?P<price>[0-9.]+)\s+(?P<value>[0-9.]+)$',
        'row_guard': r'^[A-Z]+\s+[A-Za-z]+\s+[A-Z]{3}\s+',
        'activity': None,
        'identity': {'pattern': r'^Account\s+(?P<value>[0-9]+)$'},
        'date': {'pattern': r'^Date\s+(?P<value>[0-9-]+)$'},
        'currency_capture': {'pattern': r'^Currency\s+(?P<value>[A-Z]{3})$'},
    }
    doc = '\n'.join([
        'Statement', 'Account 88001234', 'Date 2026-03-10', 'Currency USD',
        'Equities 100.00', 'Settled Cash 30.00', 'Unsettled Cash 20.00', 'Total Assets 150.00',
        'Positions', 'AAA SynthCorp USD 2.0000 2.0000 50.0000 100.00', 'Summary End',
    ])
    identity, batch = reconstruct(custom_text_proof, {'text': doc}, 'r1')
    assert identity.value == '88001234'
    assert batch.totals == {'USD': '150.00'} and batch.liabilities == {}
    assert [h.symbol for h in batch.holdings] == ['AAA', 'CASH.USD']
    assert next(h for h in batch.holdings if h.symbol == 'CASH.USD').quantity == '50.00'
    # Incomplete equation omitting unsettled_cash must be rejected (even with valid <=0.02 tolerance)
    with pytest.raises(ValueError):
        TextPortfolioProof.model_validate({**custom_text_proof, 'equations': [
            {'terms': {'equities': 1, 'settled_cash': 1, 'total_assets': -1}, 'tolerance': '0.02'},
        ]})
    # Disconnected dummy equation referencing unsettled_cash without tying it to total_assets must be rejected
    with pytest.raises(ValueError):
        TextPortfolioProof.model_validate({**custom_text_proof, 'summary': {
            **custom_text_proof['summary'],
            'dummy': {'pattern': r'^Dummy\s+(?P<value>[0-9.,]+)$'},
        }, 'equations': [
            {'terms': {'equities': 1, 'settled_cash': 1, 'total_assets': -1}, 'tolerance': '0.01'},
            {'terms': {'unsettled_cash': 1, 'dummy': -1}, 'tolerance': '0.01'},
        ]})
    # Flipped sign on unsettled_cash must be rejected
    with pytest.raises(ValueError):
        TextPortfolioProof.model_validate({**custom_text_proof, 'equations': [
            {'terms': {'equities': 1, 'settled_cash': 1, 'unsettled_cash': -1, 'total_assets': -1}, 'tolerance': '0.02'},
        ]})
    # Valid 2-equation subtotal decomposition (settled + unsettled = total_cash; equities + total_cash = total_assets)
    sub_proof = {
        **custom_text_proof,
        'summary': {
            **custom_text_proof['summary'],
            'total_cash': {'pattern': r'^Total Cash\s+(?P<value>[0-9.,]+)$'},
        },
        'equations': [
            {'terms': {'settled_cash': 1, 'unsettled_cash': 1, 'total_cash': -1}, 'tolerance': '0.01'},
            {'terms': {'equities': 1, 'total_cash': 1, 'total_assets': -1}, 'tolerance': '0.01'},
        ],
    }
    sub_doc = '\n'.join([
        'Statement', 'Account 88001234', 'Date 2026-03-10', 'Currency USD',
        'Equities 100.00', 'Settled Cash 30.00', 'Unsettled Cash 20.00', 'Total Cash 50.00', 'Total Assets 150.00',
        'Positions', 'AAA SynthCorp USD 2.0000 2.0000 50.0000 100.00', 'Summary End',
    ])
    _, sub_batch = reconstruct(sub_proof, {'text': sub_doc}, 'r1')
    assert sub_batch.totals == {'USD': '150.00'}
    assert next(h for h in sub_batch.holdings if h.symbol == 'CASH.USD').quantity == '50.00'
    # Over-limit tolerance still rejected
    with pytest.raises(ValueError):
        TextPortfolioProof.model_validate({**custom_text_proof, 'equations': [
            {'terms': {'equities': 1, 'settled_cash': 1, 'unsettled_cash': 1, 'total_assets': -1}, 'tolerance': '0.05'},
        ]})

    # 3. Generalized representation prefix rules with custom charset and explicit exclusions
    rule = RepresentationPrefix(
        market='custody_receipt', prefix='ST-', target_scope='staking', target_market='crypto',
        group='staked', label='质押凭证', min_suffix=2, max_suffix=10,
        suffix_first='ABCDEFGHIJKLMNOPQRSTUVWXYZ',
        suffix_characters='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-',
        exclude_symbols=['ST-EXEMPT'],
    )
    assert prefix_matches(rule, 'ST-ETH')
    assert prefix_matches(rule, 'ST-SOL-1')
    assert not prefix_matches(rule, 'ST-EXEMPT')
    assert not prefix_matches(rule, 'ST-1ABC')


def test_damaged_package_with_existing_holdings_null_record_and_missing_versions(vault, tmp_path):
    import copy
    from backend import backup
    from backend.ledger_format import require_current

    key = Ed25519PrivateKey.generate()
    files = load_files(ROOT / 'backend/connector_v3/examples/statement')
    manifest = read_json(files['manifest.json'])
    ident = 'dev.corrupt.holdings'
    manifest.update(id=ident, name='损坏隔离测试', version='1.0.0')
    manifest['scopes']['holdings']['kind'] = 'quantity_value'
    files['manifest.json'] = canonical(manifest)
    payload = None
    for case in manifest['tests']:
        row = read_json(files[case])
        tx = row['transcript'][-1]['response']['data']
        doc = read_json(tx['text'])
        changes = dict(
            kind='quantity_value',
            holdings=[dict(market='us_stock', category='stock', currency='USD', symbol='DEMO', name='合成股票', quantity='2', value='200')],
            totals={'USD': '200'},
        )
        tx['text'] = canonical({**doc, **changes}).decode()
        if 'expected' in row:
            row['expected']['batches'][0].update(changes)
            payload = tx['text'].encode()
        files[case] = canonical(row)
    assert payload is not None

    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        svc = client.app.state.engine.connectors
        prev = svc.inspect(build_package(files, key))
        svc.install(prev['preview_id'], prev['digest'], prev['permission_hash'])
        account_id = svc.create_account(ident, '持仓损坏测试账户')['id']
        conn_id = svc.configure(ConnectionBody(
            adapter_id=ident, account_id=account_id, method='file', scopes=['holdings'],
            accepted_digest=prev['digest'], accepted_permissions=prev['permission_hash'],
        ))['id']
        svc.commit(svc.preview(conn_id, data=payload)['preview_id'], approve_quotes=False)
        healthy_record = copy.deepcopy(vault.get('connector_package', ident))
        assert Decimal(client.get('/api/dashboard').json()['gross']) == Decimal('200')

        corruptions = [
            ('scopes_null', lambda r: r['manifest'].__setitem__('scopes', None)),
            ('scope_entry_null', lambda r: r['manifest']['scopes'].__setitem__('holdings', None)),
            ('missing_versions', lambda r: r.pop('versions', None)),
        ]
        for label, mutate in corruptions:
            broken = copy.deepcopy(healthy_record)
            mutate(broken)
            vault.put('connector_package', ident, broken)
            dash_res = client.get('/api/dashboard')
            assert dash_res.status_code == 200 and Decimal(dash_res.json()['gross']) == Decimal('200'), label
            assert len(dash_res.json()['holdings']) == 1
            acct_res = client.get('/api/accounts')
            assert acct_res.status_code == 200, label
            conn_res = client.get('/api/connectors/connections')
            assert conn_res.status_code == 200, label
            imp_res = client.get('/api/imports')
            assert imp_res.status_code == 200, label
            cat_res = client.get('/api/adapters')
            assert cat_res.status_code == 200, label
            entry = next(p for p in cat_res.json()['installed'] if p['id'] == ident)
            assert entry['incompatible'] and not entry['enabled'] and not entry['executable'], label
            with pytest.raises(ConnectorError):
                svc.load(ident)
            archive = backup.export_backup(vault, 'synthetic-backup-passphrase')
            restored = Vault(tmp_path / ('restored_' + label), test_key=b'M' * 32)
            try:
                backup.restore_backup(restored, archive, 'synthetic-backup-passphrase')
                require_current(restored)
                assert Decimal(dashboard(restored, 'USD')['gross']) == Decimal('200')
            finally:
                restored.db.close()

        # Null connector_package record must not break views or backup export
        vault.put('connector_package', ident, healthy_record)
        vault.put('connector_package', 'dev.null.pkg', None)
        assert client.get('/api/dashboard').status_code == 200
        assert client.get('/api/accounts').status_code == 200
        assert client.get('/api/adapters').status_code == 200
        assert client.get('/api/connectors/connections').status_code == 200
        archive = backup.export_backup(vault, 'synthetic-backup-passphrase')
        restored = Vault(tmp_path / 'restored_null_pkg', test_key=b'N' * 32)
        try:
            backup.restore_backup(restored, archive, 'synthetic-backup-passphrase')
            require_current(restored)
            assert Decimal(dashboard(restored, 'USD')['gross']) == Decimal('200')
            assert restored.get('connector_package', 'dev.null.pkg') is None
        finally:
            restored.db.close()


def test_manual_and_csv_dedup_on_reversion_and_liability_updates(vault):
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']

        def submit_manual(account, qty, *, liabilities=None):
            body = {
                'source': 'manual', 'account': account, 'as_of': STAMP,
                'holdings': [{'symbol': 'AAPL', 'name': 'Synthetic', 'category': 'stock',
                              'currency': 'USD', 'quantity': str(qty), 'price': '100', 'value': str(qty * 100)}],
                'liabilities': liabilities or {},
            }
            preview = client.post('/api/import/manual', json=body)
            assert preview.status_code == 200
            commit = client.post('/api/import/commit/' + preview.json()['preview_id'])
            assert commit.status_code == 200
            return commit.json()

        # 1 -> 2 -> 1 -> 1 -> 1 must produce 1, 2, 3, 3, 3 snapshots (no runaway duplicates)
        counts, dupes = [], []
        for qty in (1, 2, 1, 1, 1):
            res = submit_manual('手动回退账户', qty)
            dupes.append(res['duplicate'])
            counts.append(len([s for s in vault.all('snapshot') if s['account'] == '手动回退账户']))
        assert dupes == [False, False, False, True, True]
        assert counts == [1, 2, 3, 3, 3]
        assert Decimal(client.get('/api/dashboard').json()['gross']) == Decimal('100')

        # Liabilities-only change (20 -> 40 -> 40 -> 20 -> 20) must NOT be deduplicated as unchanged
        r1 = submit_manual('负债变更账户', 1, liabilities={'USD': '20'})
        assert not r1['duplicate']
        assert Decimal(client.get('/api/dashboard').json()['net']) == Decimal('180')  # 100 + (100 - 20)
        r2 = submit_manual('负债变更账户', 1, liabilities={'USD': '40'})
        assert not r2['duplicate']
        assert Decimal(client.get('/api/dashboard').json()['net']) == Decimal('160')  # 100 + (100 - 40)
        r3 = submit_manual('负债变更账户', 1, liabilities={'USD': '40'})
        assert r3['duplicate']
        r4 = submit_manual('负债变更账户', 1, liabilities={'USD': '20'})
        assert not r4['duplicate']
        assert Decimal(client.get('/api/dashboard').json()['net']) == Decimal('180')
        r5 = submit_manual('负债变更账户', 1, liabilities={'USD': '20'})
        assert r5['duplicate']

        # CSV import 1 -> 2 -> 1 -> 1 -> 1 must also stop at 3 snapshots
        csv_counts, csv_dupes = [], []
        for qty in (1, 2, 1, 1, 1):
            csv_body = f'symbol,name,category,risk,currency,quantity,price,value,cost,note\nMSFT,Synth,stock,medium,USD,{qty},10,{qty * 10},,\n'
            prev = client.post(
                '/api/import/csv',
                data={'source': 'manual', 'account': 'CSV回退账户', 'as_of': STAMP},
                files={'file': ('holdings.csv', csv_body.encode('utf-8'), 'text/csv')},
            )
            assert prev.status_code == 200
            com = client.post('/api/import/commit/' + prev.json()['preview_id'])
            assert com.status_code == 200
            csv_dupes.append(com.json()['duplicate'])
            csv_counts.append(len([s for s in vault.all('snapshot') if s['account'] == 'CSV回退账户']))
        assert csv_dupes == [False, False, False, True, True]
        assert csv_counts == [1, 2, 3, 3, 3]

        # High-precision decimals (>28 digits, up to 35 significant digits) MUST NOT collide
        # during dedup, while trailing zeros still deduplicate cleanly!
        hp_results = []
        for qty in (
            '1',
            '1.00',
            '1.0000000000000000000000000001',
            '1.000000000000000000000000000100',
            '1.0000000000000000000000000000000001',
        ):
            csv_hp = f'symbol,name,category,risk,currency,quantity,price,value,cost,note\nPREC,Synth,crypto,high,USD,{qty},1,{qty},,\n'
            prev = client.post(
                '/api/import/csv',
                data={'source': 'manual', 'account': '高精度去重账户', 'as_of': STAMP},
                files={'file': ('hp.csv', csv_hp.encode('utf-8'), 'text/csv')},
            )
            assert prev.status_code == 200
            com = client.post('/api/import/commit/' + prev.json()['preview_id'])
            assert com.status_code == 200
            hp_results.append(com.json()['duplicate'])
        assert hp_results == [False, True, False, True, False]
        assert len([s for s in vault.all('snapshot') if s['account'] == '高精度去重账户']) == 3

        # Reformatting decimals (1 -> 1.00) or reordering CSV rows must deduplicate cleanly
        csv_a = (
            'market,symbol,name,category,risk,currency,quantity,price,value,cost,note\n'
            'us_stock,DEMO,美股示例,stock,medium,USD,1,100,100,,\n'
            'crypto,DEMO,加密示例,crypto,high,USD,3,100,300,,\n'
        )
        csv_b = (
            'market,symbol,name,category,risk,currency,quantity,price,value,cost,note\n'
            'crypto,DEMO,加密示例,crypto,high,USD,3.00,100.0,300.00,,\n'
            'us_stock,DEMO,美股示例,stock,medium,USD,1.00,100.00,100.0,,\n'
        )
        p_a = client.post('/api/import/csv', data={'source': 'manual', 'account': '跨市场手动账户', 'as_of': STAMP},
                          files={'file': ('a.csv', csv_a.encode('utf-8'), 'text/csv')})
        assert p_a.status_code == 200
        c_a = client.post('/api/import/commit/' + p_a.json()['preview_id'])
        assert c_a.status_code == 200 and not c_a.json()['duplicate']

        p_b = client.post('/api/import/csv', data={'source': 'manual', 'account': '跨市场手动账户', 'as_of': STAMP},
                          files={'file': ('b.csv', csv_b.encode('utf-8'), 'text/csv')})
        assert p_b.status_code == 200
        c_b = client.post('/api/import/commit/' + p_b.json()['preview_id'])
        assert c_b.status_code == 200 and c_b.json()['duplicate']
        assert len([s for s in vault.all('snapshot') if s['account'] == '跨市场手动账户']) == 1

        # Cross-market same-symbol manual holdings must have distinct holding IDs,
        # independent costs, and independent visibility exclusions/restores.
        dash = client.get('/api/dashboard').json()
        cross = [h for h in dash['holdings'] if h['account'] == '跨市场手动账户']
        assert len(cross) == 2
        stock_row = next(h for h in cross if h['market'] == 'us_stock')
        crypto_row = next(h for h in cross if h['market'] == 'crypto')
        assert stock_row['id'] != crypto_row['id']
        assert stock_row['instrument_id'] != crypto_row['instrument_id']

        cost_res = client.post(
            f"/api/holdings/{stock_row['id']}/cost",
            json={'snapshot_id': stock_row['snapshot_id'], 'cost': '50', 'cost_mode': 'total'},
        )
        assert cost_res.status_code == 200
        after_cost = [h for h in client.get('/api/dashboard').json()['holdings'] if h['account'] == '跨市场手动账户']
        stock_after = next(h for h in after_cost if h['market'] == 'us_stock')
        crypto_after = next(h for h in after_cost if h['market'] == 'crypto')
        assert Decimal(stock_after['cost']) == Decimal('50')
        assert crypto_after['cost'] is None

        hide_res = client.post(
            '/api/assets/visibility',
            json={'action': 'remove', 'holdings': [{'id': stock_row['id'], 'snapshot_id': stock_row['snapshot_id']}]},
        )
        assert hide_res.status_code == 200
        after_hide = [h for h in client.get('/api/dashboard').json()['holdings'] if h['account'] == '跨市场手动账户']
        assert len(after_hide) == 1 and after_hide[0]['market'] == 'crypto'
        assert Decimal(after_hide[0]['value']) == Decimal('300')

        restore_res = client.post(
            '/api/assets/visibility',
            json={'action': 'restore', 'holdings': [{'id': stock_row['id'], 'snapshot_id': stock_row['snapshot_id']}]},
        )
        assert restore_res.status_code == 200
        after_restore = [h for h in client.get('/api/dashboard').json()['holdings'] if h['account'] == '跨市场手动账户']
        assert len(after_restore) == 2
        assert Decimal(next(h for h in after_restore if h['market'] == 'us_stock')['cost']) == Decimal('50')
        assert next(h for h in after_restore if h['market'] == 'crypto')['cost'] is None


def test_mail_connection_reports_not_ready_and_pauses_schedule_when_credentials_cleared(vault, monkeypatch):
    key = Ed25519PrivateKey.generate()
    files = load_files(ROOT / 'backend/connector_v3/examples/statement')
    manifest = read_json(files['manifest.json'])
    ident = 'dev.mail.readiness'
    manifest.update(id=ident, name='邮件就绪测试', version='1.0.0')
    files['manifest.json'] = canonical(manifest)

    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        vault.put('config', 'mail_connection', {
            'mail_provider': 'imap', 'host': 'imap.example.test', 'port': 993,
            'username': 'synth@example.test', 'security': 'ssl',
        })
        vault.put('secret', 'mail', {'auth_code': 'SYNTHETIC-IMAP-CODE'})
        svc = client.app.state.engine.connectors
        prev = svc.inspect(build_package(files, key))
        svc.install(prev['preview_id'], prev['digest'], prev['permission_hash'])
        account_id = svc.create_account(ident, '邮件账户')['id']
        conn_id = svc.configure(ConnectionBody(
            adapter_id=ident, account_id=account_id, method='mail', scopes=['holdings'],
            accepted_digest=prev['digest'], accepted_permissions=prev['permission_hash'],
        ))['id']
        conn = vault.get('connector_connection', conn_id)
        conn.update(verified=True, schedule={'mode': 'interval', 'minutes': 5, 'times': ['09:00'], 'timezone': 'UTC', 'catch_up': True})
        vault.put('connector_connection', conn_id, conn)
        vault.put('connector_job', conn_id, {'status': 'success', 'last_success': STAMP, 'next_run': '2020-01-01T00:00:00+00:00'})

        # Ready before clearing credentials
        c_ok = next(c for c in client.get('/api/connectors/connections').json() if c['id'] == conn_id)
        assert c_ok['authorized'] and c_ok['verified'] and c_ok['ready'] and c_ok['executable']

        # Clear mail credentials via vault (mirrors clearing IMAP auth_code)
        vault.put('secret', 'mail', {})
        dispatched = []
        monkeypatch.setattr(svc, 'scheduled_run', lambda cid: dispatched.append(cid))
        svc.tick()
        assert dispatched == []

        c_lost = next(c for c in client.get('/api/connectors/connections').json() if c['id'] == conn_id)
        assert c_lost['authorized'] and c_lost['verified']
        assert not c_lost['ready'] and not c_lost['executable']
        assert c_lost['runtime_state']['reason'] == 'missing_mail_credentials'
        acct = next(a for a in client.get('/api/accounts').json() if a['id'] == account_id)
        scope = {s['id']: s for s in acct['scope_status']}['holdings']
        assert scope['verified'] and not scope['ready'] and not scope['executable']


def test_legacy_manual_and_cash_holding_id_migration_and_conflict_handling(vault, tmp_path):
    from backend import backup
    from backend.cash import CashBody, save_cash
    from backend.identities import current_key
    from backend.ledger_format import require_current
    from backend.models import Holding, Snapshot
    from backend.portfolio import legacy_manual_holding_id, save_snapshot
    from backend.profit import ProfitOverride

    # Simulate an existing pre-fix protocol-3 vault (already marked platform_protocol=3,
    # before holding_id_migration_v1 existed) with:
    # 1) Unambiguous manual account (AAPL + MSFT) & off-platform cash account
    # 2) Ambiguous cross-market same-symbol manual account (us_stock:DEMO + crypto:DEMO)
    vault.put('meta', 'platform_protocol', 3)
    manual_saved = save_snapshot(vault, Snapshot(
        source='manual', account='存量手动账户', as_of=STAMP, method='manual',
        holdings=[
            Holding(symbol='AAPL', name='美股A', category='stock', currency='USD', quantity='2', price='100', value='200'),
            Holding(symbol='MSFT', name='美股B', category='stock', currency='USD', quantity='1', price='150', value='150'),
        ],
    ))
    cash_saved = save_cash(vault, CashBody(
        name='存量场外现金', currency='USD', balance=Decimal('500'), as_of=STAMP,
    ))
    conflict_saved = save_snapshot(vault, Snapshot(
        source='manual', account='冲突跨市场账户', as_of=STAMP, method='manual',
        holdings=[
            Holding(market='us_stock', symbol='DEMO', name='旧美股DEMO', category='stock', currency='USD', quantity='1', price='100', value='100'),
            Holding(market='crypto', symbol='DEMO', name='旧加密DEMO', category='crypto', currency='USD', quantity='3', price='100', value='300'),
        ],
    ))

    manual_snap = vault.get('snapshot', manual_saved['id'])
    cash_snap = vault.get('snapshot', cash_saved['id'])
    conflict_snap = vault.get('snapshot', conflict_saved['id'])

    aapl_h, msft_h = manual_snap['holdings']
    cash_h = cash_snap['holdings'][0]
    us_demo_h, crypto_demo_h = conflict_snap['holdings']

    legacy_aapl = legacy_manual_holding_id(manual_snap, aapl_h)
    legacy_msft = legacy_manual_holding_id(manual_snap, msft_h)
    legacy_cash = legacy_manual_holding_id(cash_snap, cash_h)
    legacy_demo = legacy_manual_holding_id(conflict_snap, us_demo_h)
    assert legacy_demo == legacy_manual_holding_id(conflict_snap, crypto_demo_h)

    new_aapl = holding_id(manual_snap, aapl_h)
    new_msft = holding_id(manual_snap, msft_h)
    new_cash = holding_id(cash_snap, cash_h)
    new_us_demo = holding_id(conflict_snap, us_demo_h)
    new_crypto_demo = holding_id(conflict_snap, crypto_demo_h)
    assert len({legacy_aapl, new_aapl, legacy_msft, new_msft, legacy_cash, new_cash, legacy_demo, new_us_demo, new_crypto_demo}) == 9

    # Write legacy-ID user settings (overrides, pnl_overrides, history, asset_exclusion)
    aapl_override = {'cost': '120', 'snapshot_id': manual_snap['id'], 'risk': 'high', 'risk_mode': 'manual', 'category': 'etf', 'exposure': 'mixed'}
    aapl_pnl = ProfitOverride(mode='amount', amount='45', currency='USD', snapshot_id=manual_snap['id'], quantity='2', at=STAMP).model_dump(mode='json')
    vault.put('override', legacy_aapl, aapl_override)
    vault.put('override_history', 'hist-aapl-ov', {'holding': legacy_aapl, 'previous': None, 'next': aapl_override, 'at': STAMP})
    vault.put('pnl_override', legacy_aapl, aapl_pnl)
    vault.put('pnl_override_history', 'hist-aapl-pnl', {'holding': legacy_aapl, 'previous': None, 'next': aapl_pnl, 'at': STAMP})
    vault.put('asset_exclusion', current_key(manual_snap), {'id': current_key(manual_snap), 'all': False, 'holdings': {legacy_msft: STAMP}, 'at': STAMP})
    vault.put('asset_exclusion', current_key(cash_snap), {'id': current_key(cash_snap), 'all': False, 'holdings': {legacy_cash: STAMP}, 'at': STAMP})

    # Write legacy-ID settings on the colliding cross-market DEMO account
    demo_override = {'cost': '50', 'snapshot_id': conflict_snap['id'], 'risk': 'low', 'risk_mode': 'manual', 'category': 'stock'}
    demo_pnl = ProfitOverride(mode='amount', amount='25', currency='USD', snapshot_id=conflict_snap['id'], quantity='1', at=STAMP).model_dump(mode='json')
    vault.put('override', legacy_demo, demo_override)
    vault.put('pnl_override', legacy_demo, demo_pnl)
    vault.put('asset_exclusion', current_key(conflict_snap), {'id': current_key(conflict_snap), 'all': False, 'holdings': {legacy_demo: STAMP}, 'at': STAMP})

    # Export a pre-migration backup BEFORE startup migration to also test backup-restore migration!
    pre_migration_backup = backup.export_backup(vault, 'synthetic-backup-passphrase')

    # 1. Startup via create_app triggers one-time migration cleanly
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        state = client.get('/api/dashboard').json()
        # Only AAPL is visible (MSFT, cash, and colliding DEMOs stay hidden -> net == 200)
        assert Decimal(state['net']) == Decimal('200')
        assert len(state['holdings']) == 1
        row = state['holdings'][0]
        assert row['id'] == new_aapl
        assert Decimal(row['cost']) == Decimal('120')
        assert row['risk'] == 'high' and row['risk_mode'] == 'manual'
        assert row['category'] == 'etf' and row['exposure'] == 'mixed'
        assert Decimal(row['pnl_amount']) == Decimal('45') and row['pnl_source'] == 'manual'

        # Legacy keys cleaned up & unambiguous history rewritten
        assert vault.get('override', legacy_aapl) is None and vault.get('override', new_aapl) == aapl_override
        assert vault.get('pnl_override', legacy_aapl) is None and vault.get('pnl_override', new_aapl) == aapl_pnl
        assert vault.get('override_history', 'hist-aapl-ov')['holding'] == new_aapl
        assert vault.get('pnl_override_history', 'hist-aapl-pnl')['holding'] == new_aapl

        # Ambiguous DEMO overrides MUST NOT be duplicated to either asset, and BOTH override &
        # pnl_override audits must carry candidate_holdings in backup-portable history tables.
        assert vault.get('override', legacy_demo) is None
        assert vault.get('override', new_us_demo) is None and vault.get('override', new_crypto_demo) is None
        assert vault.get('pnl_override', legacy_demo) is None
        assert vault.get('pnl_override', new_us_demo) is None and vault.get('pnl_override', new_crypto_demo) is None
        expected_demo_candidates = sorted([new_us_demo, new_crypto_demo])
        ov_audits = [e for e in vault.all('override_history') if e.get('migration_conflict') and e.get('holding') == legacy_demo]
        pnl_audits = [e for e in vault.all('pnl_override_history') if e.get('migration_conflict') and e.get('holding') == legacy_demo]
        assert len(ov_audits) == 1 and ov_audits[0]['candidate_holdings'] == expected_demo_candidates
        assert ov_audits[0]['previous'] == demo_override and ov_audits[0]['migration_action'] == 'skipped_ambiguous'
        assert len(pnl_audits) == 1 and pnl_audits[0]['candidate_holdings'] == expected_demo_candidates
        assert pnl_audits[0]['previous'] == demo_pnl and pnl_audits[0]['migration_action'] == 'skipped_ambiguous'
        report = vault.get('meta', 'holding_id_migration_v1')
        assert report and report['version'] == 1
        conflict_actions = {(c['kind'], c['action']) for c in report['conflicts']}
        assert ('override', 'skipped_ambiguous') in conflict_actions
        assert ('pnl_override', 'skipped_ambiguous') in conflict_actions
        assert ('asset_exclusion', 'expanded_reversible_exclusion') in conflict_actions

        # Restoring ONLY us_stock DEMO restores only us_stock DEMO (+100), with no duplicated cost/pnl,
        # while crypto DEMO, MSFT and cash stay hidden!
        res_restore = client.post('/api/assets/visibility', json={
            'action': 'restore',
            'holdings': [{'id': new_us_demo, 'snapshot_id': conflict_snap['id']}],
        })
        assert res_restore.status_code == 200
        after = client.get('/api/dashboard').json()
        assert Decimal(after['net']) == Decimal('300')
        us_row = next(h for h in after['holdings'] if h['id'] == new_us_demo)
        assert us_row['cost'] is None and us_row['pnl_manual'] is None and us_row['risk_mode'] == 'auto'
        assert not any(h['id'] in (new_crypto_demo, new_msft, new_cash) for h in after['holdings'])

        # Restoring MSFT and cash works seamlessly under their migrated IDs
        res_mc = client.post('/api/assets/visibility', json={
            'action': 'restore',
            'holdings': [
                {'id': new_msft, 'snapshot_id': manual_snap['id']},
                {'id': new_cash, 'snapshot_id': cash_snap['id']},
            ],
        })
        assert res_mc.status_code == 200
        assert Decimal(client.get('/api/dashboard').json()['net']) == Decimal('950')

        # Re-running require_current is idempotent and does not duplicate conflict logs
        conflict_count_before = len(vault.get('meta', 'holding_id_migration_v1')['conflicts'])
        require_current(vault)
        assert len(vault.get('meta', 'holding_id_migration_v1')['conflicts']) == conflict_count_before

        # Migrated vault (including pnl_override_history & override_history conflict audits with
        # candidate_holdings) exports & restores cleanly with full traceability intact.
        post_migration_backup = backup.export_backup(vault, 'synthetic-backup-passphrase')
        reloaded = Vault(tmp_path / 'reloaded_post_migration', test_key=b'P' * 32)
        try:
            backup.restore_backup(reloaded, post_migration_backup, 'synthetic-backup-passphrase')
            require_current(reloaded)
            assert Decimal(dashboard(reloaded, 'USD')['net']) == Decimal('950')
            reloaded_pnl_audits = [e for e in reloaded.all('pnl_override_history') if e.get('migration_conflict') and e.get('holding') == legacy_demo]
            assert len(reloaded_pnl_audits) == 1 and reloaded_pnl_audits[0]['candidate_holdings'] == expected_demo_candidates
            assert reloaded_pnl_audits[0]['previous'] == demo_pnl
        finally:
            reloaded.db.close()

    # 2. Restoring the pre-migration backup into a brand-new already-migrated vault migrates on
    #    restore, AND re-restoring the exact same legacy backup repeatedly must NOT duplicate
    #    conflict entries or audit history records!
    target = Vault(tmp_path / 'restored_legacy_backup', test_key=b'Q' * 32)
    try:
        require_current(target)
        assert target.get('meta', 'holding_id_migration_v1') is not None
        backup.restore_backup(target, pre_migration_backup, 'synthetic-backup-passphrase')
        restored_dash = dashboard(target, 'USD')
        assert Decimal(restored_dash['net']) == Decimal('200')
        restored_aapl, = restored_dash['holdings']
        assert restored_aapl['id'] == new_aapl
        assert Decimal(restored_aapl['cost']) == Decimal('120')
        assert Decimal(restored_aapl['pnl_amount']) == Decimal('45')
        assert restored_aapl['category'] == 'etf' and restored_aapl['risk'] == 'high'
        assert target.get('override', new_us_demo) is None and target.get('override', new_crypto_demo) is None
        assert target.get('pnl_override', new_us_demo) is None and target.get('pnl_override', new_crypto_demo) is None

        ov_count_1 = len(target.all('override_history'))
        pnl_count_1 = len(target.all('pnl_override_history'))
        conflicts_1 = list(target.get('meta', 'holding_id_migration_v1')['conflicts'])
        # Restore the exact same pre-migration backup twice more -> zero duplicate audits/conflicts
        backup.restore_backup(target, pre_migration_backup, 'synthetic-backup-passphrase')
        backup.restore_backup(target, pre_migration_backup, 'synthetic-backup-passphrase')
        assert len(target.all('override_history')) == ov_count_1
        assert len(target.all('pnl_override_history')) == pnl_count_1
        assert target.get('meta', 'holding_id_migration_v1')['conflicts'] == conflicts_1
    finally:
        target.db.close()

    # 3. Both legacy and new keys present with DIFFERENT values (e.g. target vault already edited
    #    new_aapl before merging an older backup): keep target value, archive discarded legacy value
    #    in portable history + conflicts, survive export/restore, and stay idempotent on repeat restore.
    merged = Vault(tmp_path / 'merged_target_conflict', test_key=b'R' * 32)
    try:
        require_current(merged)
        newer_override = {'cost': '180', 'snapshot_id': manual_snap['id'], 'risk': 'medium', 'risk_mode': 'manual', 'category': 'stock'}
        newer_pnl = ProfitOverride(mode='amount', amount='90', currency='USD', snapshot_id=manual_snap['id'], quantity='2', at=STAMP).model_dump(mode='json')
        merged.put('override', new_aapl, newer_override)
        merged.put('pnl_override', new_aapl, newer_pnl)
        backup.restore_backup(merged, pre_migration_backup, 'synthetic-backup-passphrase')
        # Target values preserved
        assert merged.get('override', new_aapl) == newer_override
        assert merged.get('pnl_override', new_aapl) == newer_pnl
        assert merged.get('override', legacy_aapl) is None and merged.get('pnl_override', legacy_aapl) is None
        # Discarded legacy values archived in backup-portable history with candidate_holdings=[new_aapl]
        kept_ov = [e for e in merged.all('override_history') if e.get('migration_action') == 'kept_existing_target' and e.get('holding') == legacy_aapl]
        kept_pnl = [e for e in merged.all('pnl_override_history') if e.get('migration_action') == 'kept_existing_target' and e.get('holding') == legacy_aapl]
        assert len(kept_ov) == 1 and kept_ov[0]['previous'] == aapl_override and kept_ov[0]['candidate_holdings'] == [new_aapl]
        assert len(kept_pnl) == 1 and kept_pnl[0]['previous'] == aapl_pnl and kept_pnl[0]['candidate_holdings'] == [new_aapl]
        kept_meta = [c for c in merged.get('meta', 'holding_id_migration_v1')['conflicts'] if c.get('action') == 'kept_existing_target']
        assert len(kept_meta) == 2 and {c['kind'] for c in kept_meta} == {'override', 'pnl_override'}
        assert all(c['preserved_value'] in (aapl_override, aapl_pnl) for c in kept_meta)

        # Re-export and restore into another fresh vault -> archived discarded legacy values survive!
        exported_merged = backup.export_backup(merged, 'synthetic-backup-passphrase')
        check_vault = Vault(tmp_path / 'merged_roundtrip', test_key=b'S' * 32)
        try:
            backup.restore_backup(check_vault, exported_merged, 'synthetic-backup-passphrase')
            assert check_vault.get('override', new_aapl) == newer_override
            assert check_vault.get('pnl_override', new_aapl) == newer_pnl
            rt_ov = [e for e in check_vault.all('override_history') if e.get('migration_action') == 'kept_existing_target' and e.get('holding') == legacy_aapl]
            rt_pnl = [e for e in check_vault.all('pnl_override_history') if e.get('migration_action') == 'kept_existing_target' and e.get('holding') == legacy_aapl]
            assert len(rt_ov) == 1 and rt_ov[0]['previous'] == aapl_override and rt_ov[0]['candidate_holdings'] == [new_aapl]
            assert len(rt_pnl) == 1 and rt_pnl[0]['previous'] == aapl_pnl and rt_pnl[0]['candidate_holdings'] == [new_aapl]
        finally:
            check_vault.db.close()

        # Re-restoring pre_migration_backup again onto merged must not duplicate kept_existing_target audits
        ov_n, pnl_n = len(merged.all('override_history')), len(merged.all('pnl_override_history'))
        conf_n = len(merged.get('meta', 'holding_id_migration_v1')['conflicts'])
        backup.restore_backup(merged, pre_migration_backup, 'synthetic-backup-passphrase')
        assert len(merged.all('override_history')) == ov_n
        assert len(merged.all('pnl_override_history')) == pnl_n
        assert len(merged.get('meta', 'holding_id_migration_v1')['conflicts']) == conf_n
    finally:
        merged.db.close()

    # 4. Cross-snapshot market AND currency changes on the same manual symbol:
    #    snapshot_id must disambiguate current override / pnl_override / history cleanly,
    #    and asset_exclusion must resolve to the current head holding without spurious conflicts!
    evolved = Vault(tmp_path / 'cross_snapshot_evolution', test_key=b'T' * 32)
    try:
        evolved.put('meta', 'platform_protocol', 3)
        day1 = '2025-09-01T12:00:00+00:00'
        day2 = '2025-09-05T12:00:00+00:00'
        # Account A: market changed across snapshots ('' -> 'us_stock')
        m1_saved = save_snapshot(evolved, Snapshot(
            source='manual', account='跨期改市场账户', as_of=day1, method='manual',
            holdings=[Holding(market='', symbol='EVOL', name='演变美股', category='stock', currency='USD', quantity='2', price='50', value='100')],
        ))
        m2_saved = save_snapshot(evolved, Snapshot(
            source='manual', account='跨期改市场账户', as_of=day2, method='manual',
            holdings=[Holding(market='us_stock', symbol='EVOL', name='演变美股', category='stock', currency='USD', quantity='2', price='60', value='120')],
        ))
        # Account B: currency changed across snapshots ('HKD' -> 'USD'), plus hidden on current head
        c1_saved = save_snapshot(evolved, Snapshot(
            source='manual', account='跨期改币种账户', as_of=day1, method='manual',
            holdings=[Holding(market='', symbol='FXSYM', name='演变币种', category='stock', currency='HKD', quantity='10', price='10', value='100')],
        ))
        c2_saved = save_snapshot(evolved, Snapshot(
            source='manual', account='跨期改币种账户', as_of=day2, method='manual',
            holdings=[Holding(market='', symbol='FXSYM', name='演变币种', category='stock', currency='USD', quantity='10', price='20', value='200')],
        ))
        m1, m2 = evolved.get('snapshot', m1_saved['id']), evolved.get('snapshot', m2_saved['id'])
        c1, c2 = evolved.get('snapshot', c1_saved['id']), evolved.get('snapshot', c2_saved['id'])
        legacy_m = legacy_manual_holding_id(m2, m2['holdings'][0])
        assert legacy_m == legacy_manual_holding_id(m1, m1['holdings'][0])
        new_m1, new_m2 = holding_id(m1, m1['holdings'][0]), holding_id(m2, m2['holdings'][0])
        assert new_m1 != new_m2

        legacy_c = legacy_manual_holding_id(c2, c2['holdings'][0])
        assert legacy_c == legacy_manual_holding_id(c1, c1['holdings'][0])
        new_c1, new_c2 = holding_id(c1, c1['holdings'][0]), holding_id(c2, c2['holdings'][0])
        assert new_c1 != new_c2

        m_ov = {'cost': '90', 'snapshot_id': m2['id'], 'risk': 'high', 'risk_mode': 'manual', 'category': 'etf'}
        m_pnl = ProfitOverride(mode='amount', amount='30', currency='USD', snapshot_id=m2['id'], quantity='2', at=day2).model_dump(mode='json')
        evolved.put('override', legacy_m, m_ov)
        evolved.put('override_history', 'hist-m2-ov', {'holding': legacy_m, 'previous': None, 'next': m_ov, 'at': day2})
        evolved.put('pnl_override', legacy_m, m_pnl)
        evolved.put('pnl_override_history', 'hist-m2-pnl', {'holding': legacy_m, 'previous': None, 'next': m_pnl, 'at': day2})

        c_ov = {'cost': '160', 'snapshot_id': c2['id'], 'risk': 'medium', 'risk_mode': 'manual'}
        c_pnl = ProfitOverride(mode='amount', amount='40', currency='USD', snapshot_id=c2['id'], quantity='10', at=day2).model_dump(mode='json')
        evolved.put('override', legacy_c, c_ov)
        evolved.put('pnl_override', legacy_c, c_pnl)
        evolved.put('asset_exclusion', current_key(c2), {'id': current_key(c2), 'all': False, 'holdings': {legacy_c: day2}, 'at': day2})

        evolved_backup = backup.export_backup(evolved, 'synthetic-backup-passphrase')

        # Startup migration resolves both accounts cleanly via snapshot_id / current head with ZERO conflicts!
        require_current(evolved)
        ev_report = evolved.get('meta', 'holding_id_migration_v1')
        assert ev_report['conflicts'] == []
        assert evolved.get('override', new_m2) == m_ov and evolved.get('override', new_m1) is None and evolved.get('override', legacy_m) is None
        assert evolved.get('pnl_override', new_m2) == m_pnl and evolved.get('pnl_override', new_m1) is None and evolved.get('pnl_override', legacy_m) is None
        assert evolved.get('override_history', 'hist-m2-ov')['holding'] == new_m2
        assert evolved.get('pnl_override_history', 'hist-m2-pnl')['holding'] == new_m2
        assert evolved.get('override', new_c2) == c_ov and evolved.get('override', new_c1) is None
        assert evolved.get('pnl_override', new_c2) == c_pnl and evolved.get('pnl_override', new_c1) is None
        assert list(evolved.get('asset_exclusion', current_key(c2))['holdings']) == [new_c2]

        # Dashboard retains EVOL cost/pnl/risk/category and keeps FXSYM hidden
        ev_dash = dashboard(evolved, 'USD')
        assert Decimal(ev_dash['net']) == Decimal('120')
        ev_row, = ev_dash['holdings']
        assert ev_row['id'] == new_m2 and Decimal(ev_row['cost']) == Decimal('90') and Decimal(ev_row['pnl_amount']) == Decimal('30')
        assert ev_row['category'] == 'etf' and ev_row['risk'] == 'high'

        # Restoring FXSYM brings back its migrated USD cost & pnl cleanly
        from backend.asset_visibility import VisibilityChange, change_visibility
        change_visibility(evolved, VisibilityChange(action='restore', holdings=[{'id': new_c2, 'snapshot_id': c2['id']}]))
        fx_row = next(h for h in dashboard(evolved, 'USD')['holdings'] if h['id'] == new_c2)
        assert Decimal(fx_row['cost']) == Decimal('160') and Decimal(fx_row['pnl_amount']) == Decimal('40')

        # Restoring the pre-migration backup into a fresh vault also resolves cleanly with ZERO conflicts
        ev_target = Vault(tmp_path / 'cross_snapshot_restored', test_key=b'U' * 32)
        try:
            require_current(ev_target)
            backup.restore_backup(ev_target, evolved_backup, 'synthetic-backup-passphrase')
            assert ev_target.get('meta', 'holding_id_migration_v1')['conflicts'] == []
            assert ev_target.get('override', new_m2) == m_ov
            assert ev_target.get('pnl_override', new_m2) == m_pnl
            assert ev_target.get('override', new_c2) == c_ov
            assert ev_target.get('pnl_override', new_c2) == c_pnl
            assert list(ev_target.get('asset_exclusion', current_key(c2))['holdings']) == [new_c2]
        finally:
            ev_target.db.close()
    finally:
        evolved.db.close()

    # 5. Pre-merge backup isolation: restoring a legacy backup that hid us_stock:DEMO into a
    #    target vault that holds unhidden crypto:DEMO (300 USD) under the same manual account
    #    MUST resolve the legacy exclusion strictly against the backup's own snapshot and NEVER
    #    hide or overwrite the target vault's crypto:DEMO!
    src_legacy = Vault(tmp_path / 'src_legacy_isolation', test_key=b'V' * 32)
    dst_direct = Vault(tmp_path / 'dst_direct_restore', test_key=b'W' * 32)
    dst_migrated = Vault(tmp_path / 'dst_migrated_restore', test_key=b'X' * 32)
    try:
        src_legacy.put('meta', 'platform_protocol', 3)
        s_us = save_snapshot(src_legacy, Snapshot(
            source='manual', account='跨账本合并账户', as_of='2025-09-01T12:00:00+00:00', method='manual',
            holdings=[Holding(market='us_stock', symbol='DEMO', name='旧备份美股', category='stock', currency='USD', quantity='1', price='100', value='100')],
        ))
        us_snap = src_legacy.get('snapshot', s_us['id'])
        legacy_iso_id = legacy_manual_holding_id(us_snap, us_snap['holdings'][0])
        new_iso_us = holding_id(us_snap, us_snap['holdings'][0])
        src_legacy.put('asset_exclusion', current_key(us_snap), {
            'id': current_key(us_snap), 'all': False, 'holdings': {legacy_iso_id: '2025-09-01T12:00:00+00:00'}, 'at': '2025-09-01T12:00:00+00:00',
        })
        src_legacy.put('override', legacy_iso_id, {'cost': '50', 'snapshot_id': us_snap['id'], 'risk': 'low', 'risk_mode': 'manual'})
        src_legacy.put('pnl_override', legacy_iso_id, ProfitOverride(
            mode='amount', amount='20', currency='USD', snapshot_id=us_snap['id'], quantity='1', at='2025-09-01T12:00:00+00:00',
        ).model_dump(mode='json'))
        raw_legacy_backup = backup.export_backup(src_legacy, 'synthetic-backup-passphrase')
        # Migrate source first and export a second control backup for exact equivalence check
        require_current(src_legacy)
        migrated_control_backup = backup.export_backup(src_legacy, 'synthetic-backup-passphrase')

        for dst, archive_bytes in ((dst_direct, raw_legacy_backup), (dst_migrated, migrated_control_backup)):
            require_current(dst)
            s_cr = save_snapshot(dst, Snapshot(
                source='manual', account='跨账本合并账户', as_of='2025-09-05T12:00:00+00:00', method='manual',
                holdings=[Holding(market='crypto', symbol='DEMO', name='目标加密资产', category='crypto', currency='USD', quantity='3', price='100', value='300')],
            ))
            cr_snap = dst.get('snapshot', s_cr['id'])
            new_iso_crypto = holding_id(cr_snap, cr_snap['holdings'][0])
            assert Decimal(dashboard(dst, 'USD')['net']) == Decimal('300')
            backup.restore_backup(dst, archive_bytes, 'synthetic-backup-passphrase')
            after_merge = dashboard(dst, 'USD')
            assert Decimal(after_merge['net']) == Decimal('300')
            cr_row, = after_merge['holdings']
            assert cr_row['id'] == new_iso_crypto
            assert cr_row['cost'] is None and cr_row['pnl_manual'] is None
            excl = dst.get('asset_exclusion', current_key(cr_snap))
            assert excl and list(excl['holdings']) == [new_iso_us]
            assert dst.get('override', new_iso_us) is not None and dst.get('override', new_iso_crypto) is None
            assert dst.get('pnl_override', new_iso_us) is not None and dst.get('pnl_override', new_iso_crypto) is None
    finally:
        src_legacy.db.close()
        dst_direct.db.close()
        dst_migrated.db.close()
