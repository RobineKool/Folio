"""Protocol admission, ledger isolation and independent public market extensions."""
import base64
import json
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend import backup, quote_sources
from backend.adapters.package import digest, read_json, read_signed_archive
from backend.connector_v3 import bundled
from backend.connector_v3.backup import portable_record
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectorService
from backend.ledger_format import require_current
from backend.market import MarketSettings, Providers, stored_settings
from backend.quote_api import MarketError
from backend.vault import Vault

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def vault(tmp_path):
    db = Vault(tmp_path / 'ledger', test_key=b'T' * 32)
    try:
        yield db
    finally:
        db.db.close()


def test_all_ten_signed_previews_are_offline_and_do_not_inspect_records(vault, monkeypatch):
    service = ConnectorService(vault, enabled=True)
    original = vault.get
    def read_package_only(kind, *args, **kwargs):
        assert kind == 'connector_package'
        return original(kind, *args, **kwargs)
    monkeypatch.setattr(vault, 'get', read_package_only)
    monkeypatch.setattr(vault, 'all', lambda *args: pytest.fail('Preview read ledger rows'))
    try:
        release = read_json(bundled.RELEASE_FILE.read_bytes())
        methods = set()
        for record in release['packages']:
            preview = service.inspect((ROOT / record['path']).read_bytes())
            assert preview['protocol_version'] == 3 and 'migration' not in preview
            assert preview['digest'] == record['sha256']
            methods.update((record['id'], method) for method in preview['manifest']['methods'])
        from backend.connector_v3.host import HostBroker
        validator = HostBroker(None)
        try:
            with pytest.raises(ConnectorError, match='AUTHORIZATION'):
                validator.execute(None, {})
        finally:
            validator.close()
        assert len(methods) == 10 and vault.db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 0
    finally:
        service.close()


def test_release_floor_guards_import_execution_rollback_and_portable_restore(vault, tmp_path):
    data = (ROOT / 'tests/fixtures/connector_packages/binance-2.3.0.folio-adapter').read_bytes()
    envelope = read_signed_archive(data)
    manifest = read_json(envelope['files']['manifest.json'])
    ident, publisher, key = manifest['id'], envelope['publisher'], envelope['digest']
    version = dict(version=manifest['version'], publisher=publisher, digest=key)
    item = dict(id=ident, publisher=publisher, active=key, versions=[version], manifest=manifest,
                installed=True, enabled=True, revision='demo')
    service = ConnectorService(vault, enabled=True)
    try:
        with pytest.raises(ConnectorError, match='PACKAGE'):
            service.inspect(data)
        # Retired packages stay exportable/restorable as inert retained metadata
        # so historical ledger assets remain owned by the user, with zero authority.
        inert = portable_record('connector_package', ident, item)
        assert not inert['installed'] and not inert['enabled'] and inert['permissions'] is None
        vault.put('connector_package', ident, item)
        vault.put('connector_blob', key, {'data':base64.b64encode(data).decode()})
        with pytest.raises(ConnectorError, match='PACKAGE'):
            service.load(ident)
        with pytest.raises(ConnectorError, match='PACKAGE'):
            service.action(ident, 'rollback', 'demo', key)
        with pytest.raises(ConnectorError, match='PACKAGE'):
            service.action(ident, 'enable', 'demo')
        archive = backup.export_backup(vault, 'synthetic-retired-backup')
        restored = Vault(tmp_path / 'restored-retired', test_key=b'Y' * 32)
        try:
            backup.restore_backup(restored, archive, 'synthetic-retired-backup')
            require_current(restored)
            row = restored.get('connector_package', ident)
            assert row and not row['installed'] and not row['enabled'] and not restored.all('connector_blob')
        finally:
            restored.db.close()
        assert vault.get('connector_package', ident) == item
        assert not vault.all('connector_connection')
    finally:
        service.close()


def test_catalog_does_not_authorize_an_unexpected_signed_archive(tmp_path, monkeypatch):
    release = read_json(bundled.RELEASE_FILE.read_bytes())
    release['packages'][0]['sha256'] = '0' * 64
    path = tmp_path / 'release.json'
    path.write_text(json.dumps(release), encoding='utf8')
    monkeypatch.setattr(bundled, 'RELEASE_FILE', path)
    damaged = release['packages'][0]['id']
    assert set(bundled.packages()) == bundled.catalog_ids() - {damaged}
    with pytest.raises(ConnectorError, match='PACKAGE'):
        bundled.for_install(damaged)


def test_unrecognized_snapshot_or_old_backup_never_replaces_ledger(vault):
    vault.put('snapshot', 'old', {'source':'custom.example.history', 'adapter':{'protocol':2}})
    before = list(vault.db.execute('SELECT * FROM records'))
    with pytest.raises(ValueError, match='不支持'):
        require_current(vault)
    password = 'test-only-password'
    salt, nonce = b'S'*16, b'N'*12
    data = json.dumps({'version':2, 'records':[]}).encode()
    encrypted = AESGCM(backup.derive(password, salt)).encrypt(nonce, data, backup.MAGIC)
    archive = backup.MAGIC + salt + nonce + encrypted
    with pytest.raises(ValueError, match='格式不受支持'):
        backup.restore_backup(vault, archive, password)
    assert list(vault.db.execute('SELECT * FROM records')) == before


def register(directory, **changes):
    spec = dict(id='test-feed', market='us_stock', name='Test prices', codec='json-price.v1',
                currency='USD', url='https://feed.example.test/{symbol}',
                fields={'symbol':['data','symbol'], 'currency':['data','unit'], 'price':['data','last']})
    spec.update(changes)
    data = json.dumps(spec).encode()
    (directory / 'test-feed.json').write_bytes(data)
    index = dict(format=1, providers={'test-feed':digest(data)}, defaults={'us_stock':'test-feed'})
    (directory / 'catalog.json').write_text(json.dumps(index), encoding='utf8')
    return quote_sources.load_sources(directory)


def test_install_and_disable_external_price_definition_without_platform(vault, tmp_path, monkeypatch):
    sources, defaults = register(tmp_path)
    key = defaults['us_stock']
    assert key == 'test-feed' and len(sources) == 1
    monkeypatch.setitem(quote_sources.SOURCES, key, sources[key])
    calls = []
    price = dict(symbol='DEMO', unit='USD', last='123.45')
    def public(request):
        assert request.method == 'GET' and str(request.url) == 'https://feed.example.test/DEMO'
        assert 'authorization' not in request.headers and 'cookie' not in request.headers
        calls.append(request.url)
        return httpx.Response(200, json={'data':price})
    with httpx.Client(transport=httpx.MockTransport(public)) as http:
        engine = Providers(vault, MarketSettings(sources={'us_stock':key}), http)
        result = engine.equity('DEMO')
        assert result['price'] == '123.45' and result['source'] == 'Test prices'
        assert engine.benchmark('DEMO')['quote'] == result
        # Each new update gets a fresh observation.
        engine = Providers(vault, MarketSettings(sources={'us_stock':key}), http)
        price['symbol'] = 'OTHER'
        with pytest.raises(MarketError, match='不匹配'):
            engine.equity('DEMO')
        with pytest.raises(MarketError, match='代码无效'):
            engine.equity('../DEMO')
        monkeypatch.delitem(quote_sources.SOURCES, key)
        saved = stored_settings({'sources':{'us_stock':key}})
        assert saved.selected('us_stock') == 'off'
        with pytest.raises(MarketError, match='已关闭'):
            Providers(vault, saved, http).equity('DEMO')
    assert len(calls) == 2 and not vault.all('connector_package') and not vault.all('secret')


@pytest.mark.parametrize('changes', [
    {'url':'http://feed.example.test/{symbol}'}, {'url':'https://{symbol}.example.test/'},
    {'url':'https://user@feed.example.test/'}, {'codec':'arbitrary.module'}, {'fields':{}},
    {'market':'fx'}, {'currency':'BTC'}, {'codec':'chart.v1', 'params':None},
])
def test_bad_definition_leaves_market_off(tmp_path, changes):
    sources, defaults = register(tmp_path, **changes)
    assert sources == {} and set(defaults.values()) == {'off'}


def test_tampered_definition_and_malformed_catalog_fail_closed(tmp_path):
    register(tmp_path)
    (tmp_path / 'test-feed.json').write_bytes(b'{}')
    assert quote_sources.load_sources(tmp_path)[0] == {}
    (tmp_path / 'catalog.json').write_bytes(b'{not json')
    sources, defaults = quote_sources.load_sources(tmp_path)
    assert sources == {} and set(defaults.values()) == {'off'}


def test_changed_admission_policy_between_preview_and_install_cannot_authorize(vault, monkeypatch):
    from backend.adapters import trust
    entry = read_json(bundled.RELEASE_FILE.read_bytes())['packages'][0]
    service = ConnectorService(vault, enabled=True)
    try:
        preview = service.inspect((ROOT / entry['path']).read_bytes())
        rule = {entry['publisher']:{entry['id']:'999.0.0'}}
        monkeypatch.setattr(trust, 'policy', lambda: dict(publisher=entry['publisher'], minimum_versions=rule))
        with pytest.raises(ConnectorError, match='PACKAGE'):
            service.install(preview['preview_id'], preview['digest'], preview['permission_hash'])
        assert not vault.all('connector_package') and not vault.all('connector_blob')
    finally:
        service.close()


def test_nav_feed_can_supply_only_price_without_history(vault, tmp_path, monkeypatch):
    from backend.market import refresh_instrument
    sources, _ = register(tmp_path, market='cn_fund', currency='CNY')
    monkeypatch.setitem(quote_sources.SOURCES, 'test-feed', sources['test-feed'])
    def public(request):
        return httpx.Response(200, json={'data':{'symbol':'123456','unit':'CNY','last':'1.75'}})
    with httpx.Client(transport=httpx.MockTransport(public)) as http:
        provider = Providers(vault, MarketSettings(sources={'cn_fund':'test-feed'}), http)
        meta = dict(market='cn_fund', category='equity_fund', symbol='123456', id='cn_fund:123456')
        assert refresh_instrument(vault, provider, meta)
        assert vault.get('market_data', meta['id'])['quote']['price'] == '1.75'
        assert not vault.all('price_history')


@pytest.mark.parametrize('key', ['connector_account_alias', 'connector_identity', 'connector_identity_constraints', 'fingerprint'])
def test_old_account_binding_is_rejected_at_startup_and_restore(vault, tmp_path, key):
    vault.put('account', 'demo', {'id':'demo', 'platform_id':'dev.demo', 'name':'Demo',
                                  'partitions':['holdings'], key:'wrong'})
    with pytest.raises(ValueError, match='账户绑定'):
        require_current(vault)
    assert vault.get('meta', 'platform_protocol') is None
    target = Vault(tmp_path / 'clean', test_key=b'Q' * 32)
    try:
        password = 'test-only-password'
        with pytest.raises(ValueError, match='格式不受支持'):
            backup.restore_backup(target, backup.export_backup(vault, password), password)
        assert not target.all('account')
    finally:
        target.db.close()


def test_all_signed_tasks_coexist_on_fresh_accounts_and_restore_without_authority(vault, tmp_path):
    """Use real HTTP routes with fresh local accounts and never contact the sources."""
    from fastapi.testclient import TestClient
    from backend.app import create_app
    release = read_json(bundled.RELEASE_FILE.read_bytes())
    tasks = set()
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        def post(url, body):
            response = client.post('/api/' + url, json=body)
            assert response.status_code == 200, response.text
            return response.json()
        for entry in release['packages']:
            raw = (ROOT / entry['path']).read_bytes()
            result = client.post('/api/adapters/inspect', files={'file':('current.folio-adapter', raw)})
            assert result.status_code == 200, result.text
            preview = result.json()
            assert preview['digest'] == entry['sha256']
            post('adapters/install', dict(preview_id=preview['preview_id'], digest=entry['sha256'],
                                          permissions=preview['permission_hash']))
            account = post('accounts', dict(platform_id=entry['id'], name='Synthetic account'))['id']
            for method, spec in preview['manifest']['methods'].items():
                body = dict(adapter_id=entry['id'], account_id=account, method=method,
                            scopes=spec.get('default_scopes') or spec['scopes'],
                            accepted_digest=entry['sha256'], accepted_permissions=preview['permission_hash'],
                            desktop_navigation=spec['kind']=='desktop', browser_actions=spec['kind']=='browser')
                ident = post('connectors/connections', body)['id']
                saved = vault.get('connector_connection', ident)
                assert saved['account_id'] == account and saved['method'] == method
                assert saved['grant'] and saved['schedule']['mode'] == 'off' and not saved['verified']
                tasks.add((entry['id'], method))
        listed = client.get('/api/connectors/connections').json()
        assert len(tasks) == len(listed) == 10
        assert {(row['adapter_id'], row['method']) for row in listed} == tasks
        assert not vault.all('secret') and not vault.all('snapshot') and not vault.all('connector_job')
        archive = backup.export_backup(vault, 'synthetic-backup')
    other = Vault(tmp_path/'restored', test_key=b'Z'*32)
    try:
        backup.restore_backup(other, archive, 'synthetic-backup')
        require_current(other)
        assert all(not row['enabled'] and not row['installed'] for row in other.all('connector_package'))
        restored = other.all('connector_connection')
        assert {(row['adapter_id'], row['method']) for row in restored} == tasks
        assert all(row['schedule']['mode']=='off' and not row['verified'] and not row['grant'] for row in restored)
        assert not other.all('connector_blob') and not other.all('secret')
    finally:
        other.db.close()
