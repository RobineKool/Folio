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
    raw = read_json((PACKAGES / 'bybit/manifest.json').read_bytes())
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
