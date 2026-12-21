"""Run with python -m pytest -q -s tests/check_signed_methods.py.

Replay signed shipping bytes, including the baseline workflow that requires a
real temporary ledger. All account credentials, prices and fills are synthetic.
"""
from collections import Counter
from pathlib import Path

from backend.adapters.package import read_json
from backend.adapters.schema import APP_VERSION
from backend.connector_v3.baselines import BaselineBody
from backend.connector_v3.package import inspect_package, permission_digest
from backend.connector_v3.service import ConnectorService, ConnectionBody
from backend.connector_v3.tooling import test_package as replay
from backend.portfolio import dashboard
from backend.vault import Vault
from tests.test_connector_v3_binance import api
from tests.test_connector_v3_binance_stocks import stocks


ROOT = Path(__file__).resolve().parents[1]
HISTORY = ('org.folio.binance', 'stock_history')


def test_signed_method_samples():
    record = read_json((ROOT / 'packaging/connector-release.json').read_bytes())
    covered, declared = set(), set()
    assert record['host_version'] == APP_VERSION
    for row in record['packages']:
        package = inspect_package((ROOT / row['path']).read_bytes(), host_version=APP_VERSION)
        manifest, files = package.contents()
        assert package.digest == row['sha256'] and permission_digest(manifest) == row['permission_hash']
        declared.update((manifest.id, method) for method in manifest.methods)
        outcomes = replay(package)
        assert len(outcomes) == row['samples']
        for name in manifest.tests:
            case = read_json(files[name])
            if 'expected' in case:
                covered.add((manifest.id, case['context']['method']))
        print(manifest.id, manifest.version, list(manifest.methods),
              dict(Counter(c['outcome'] for c in outcomes.values())), flush=True)
    assert declared - covered == {HISTORY}
    assert len(declared) == 10


def test_signed_baseline_and_activity(tmp_path, stocks):
    ident, method = HISTORY
    vault = Vault(tmp_path / 'ledger', test_key=b'S' * 32)
    service = ConnectorService(vault, enabled=True)
    try:
        raw = (ROOT / 'backend/adapters/bundled' / (ident + '.folio-adapter')).read_bytes()
        p = service.inspect(raw)
        service.install(p['preview_id'], p['digest'], p['permission_hash'])
        account = service.create_account(ident, '合成成交重建')['id']
        connection = service.configure(ConnectionBody(
            account_id=account, adapter_id=ident, method=method, scopes=['stocks'],
            accepted_digest=p['digest'], accepted_permissions=p['permission_hash']))['id']
        service.credentials(connection, {'api': {'api_key': 'SYNTHETIC-KEY', 'api_secret': 'SYNTHETIC-SECRET'}})
        service.save_baseline(connection, BaselineBody(
            **stocks[3], connection_revision=service.connection(connection)['revision']))
        for _ in range(2):
            proposal = service.preview(connection)
            snap, = proposal['snapshots']
            table = snap['summary']['asset_table']
            assert table['acquisition'] == 'baseline_and_activity' and table['method'] == method
            assert table['complete'] and table['mode'] == 'full'
            assert snap['adapter']['digest'] == p['digest']
            service.commit(proposal['preview_id'])
            rows = dashboard(vault)['holdings']
            assert len(rows) == 3 and len(vault.all('current')) == 1
            assert {h['symbol']: h['quantity'] for h in rows} == {'AAPL': '1.1', 'MSFT': '2', 'SPY': '3'}
        print(ident, method, 'verified twice, one current inventory', flush=True)
    finally:
        service.close()
        vault.db.close()
