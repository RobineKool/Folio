"""Legacy financial references survive without granting new-protocol authority."""
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import subprocess
import sys

import pytest

from backend.backup import export_backup, restore_backup
from tests.fixtures.legacy_binance_costs import applied_costs, store_basis
from backend.connector_v3.migration_binance_costs import decode
from backend.historical_costs import applied_costs as project
from backend.portfolio import dashboard, latest_snapshots
from backend.profit import save_manual_profit
from backend.vault import Vault
from tests.test_cost_automation import pool


@pytest.fixture
def historical(tmp_path):
    vault = Vault(tmp_path/'source', test_key=b'H'*32)
    report = pool(vault)
    store_basis(vault, report, 'AAA', '80', 'manual_pool')
    yield vault, report
    vault.db.close()


def state(vault):
    return vault.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()


def test_decode_preserves_all_ids_and_original_encrypted_financial_records(historical, monkeypatch):
    vault, report = historical
    snapshots = latest_snapshots(vault)
    before = state(vault)
    records = vault.all('cost_binance_basis')
    original = deepcopy((records, snapshots))
    def forbidden(*args, **kwargs):
        raise AssertionError('Historical display must not acquire or reconstruct new evidence')
    monkeypatch.setattr('backend.connectors.Binance.__init__', forbidden)
    monkeypatch.setattr('backend.pooled_costs.reconstruct', forbidden)
    decoded = decode(records, snapshots)
    assert len(decoded) == 1
    assert decoded[0].reference == report['connection']+':AAA'
    assert {member.snapshot_id for member in decoded[0].members} == set(report['snapshot_ids'])
    assert len({member.account_id for member in decoded[0].members}) == 3
    assert {member.account_id for member in decoded[0].members} == {snapshot['account_id'] for snapshot in snapshots}
    values = project(decoded, snapshots)
    assert sum(Fraction(row['cost']) for row in values.values()) == 80
    assert {snapshot['source']: Decimal(values[snapshot['id'], '', 'AAA']['cost']) for snapshot in snapshots} == {
        'binance_spot': Decimal('20'), 'binance_earn': Decimal('40'), 'binance_funding': Decimal('20')}
    assert (records, snapshots) == original
    assert state(vault) == before
    assert not vault.all('connector_cost_basis') and not vault.all('connector_cost_report')
    assert not vault.all('connector_connection')


@pytest.mark.parametrize('change', ['other-credential', 'missing', 'same-source', 'unknown-quantity',
    'missing-account', 'missing-platform', 'duplicate-market'])
def test_legacy_missing_or_ambiguous_members_are_not_reinterpreted_as_empty(historical, change):
    vault, _ = historical
    snapshots = deepcopy(latest_snapshots(vault))
    if change == 'other-credential':
        snapshots[0]['summary']['connection_ref'] = 'b'*64
    elif change == 'missing':
        snapshots.pop()
    elif change == 'same-source':
        snapshots[0]['source'] = snapshots[1]['source']
    elif change == 'unknown-quantity':
        snapshots[0]['holdings'][0]['quantity'] = None
    elif change.startswith('missing-'):
        snapshots[0].pop({'missing-account': 'account_id', 'missing-platform': 'platform_id'}[change])
    else:
        snapshots[0]['holdings'].append({**snapshots[0]['holdings'][0], 'market': 'different'})
    assert decode(vault.all('cost_binance_basis'), snapshots) == []
    assert applied_costs(vault, snapshots) == {}


@pytest.mark.parametrize('changed', [False, True])
def test_later_same_quantity_snapshot_never_carries_archived_cost_or_changes_previous_basis(historical, changed):
    from backend.models import Snapshot
    from backend.portfolio import save_snapshot
    vault, _ = historical
    original = deepcopy(vault.all('cost_binance_basis'))
    previous = deepcopy(latest_snapshots(vault)[0])
    previous['as_of'] = '2026-09-09T00:00:00Z'
    if changed:
        previous['holdings'][0]['quantity'] = '2'
    save_snapshot(vault, Snapshot.model_validate(previous))
    assert applied_costs(vault, latest_snapshots(vault)) == {}
    assert all(row['cost'] is None for row in dashboard(vault)['holdings'])
    assert vault.all('cost_binance_basis') == original
    assert not vault.all('connector_cost_basis') and not vault.all('connector_cost_report')


def test_dashboard_retains_currency_fx_manual_priority_and_history_after_new_protocol_exists(historical):
    vault, _ = historical
    before = dashboard(vault)
    assert Decimal(before['pnl']['unrealized']) == 48  # USD 120 minus USDT 80 at 0.9.
    row = next(row for row in before['holdings'] if row['source'] == 'binance_spot')
    save_manual_profit(vault, row, 'total_cost', '5')
    financials = deepcopy(vault.all('cost_binance_basis'))
    from backend.connector_v3.packages.binance.generate import build
    vault.put('connector_package', 'org.folio.binance', {'id':'org.folio.binance','manifest':build().model_dump(mode='json'),
        'installed': True, 'enabled': True})
    after = dashboard(vault)
    assert {row['id'] for row in before['holdings']} == {row['id'] for row in after['holdings']}
    costs = {row['source']: (Decimal(row['cost']), row['cost_currency'], row['cost_source']) for row in after['holdings']}
    assert costs['binance_spot'] == (Decimal('5'), 'USD', 'manual')
    assert costs['binance_earn'] == (Decimal('40'), 'USDT', 'binance_ledger')
    assert costs['binance_funding'] == (Decimal('20'), 'USDT', 'binance_ledger')
    assert vault.all('cost_binance_basis') == financials
    assert not vault.all('connector_cost_basis') and not vault.all('connector_cost_report')


def test_backup_restores_original_reports_and_basis_without_live_credentials_or_execution_authority(historical, tmp_path):
    vault, report = historical
    vault.put('secret', 'binance', {'api_key': 'SYNTHETIC-KEY', 'api_secret': 'SYNTHETIC-SECRET'})
    vault.put('config', 'binance_costs', {'schedule': {'mode': 'interval', 'minutes': 60}})
    source = deepcopy({kind: vault.all(kind) for kind in ('snapshot', 'account', 'cost_report', 'cost_report_history',
        'cost_binance_basis', 'cost_basis_history')})
    restored = Vault(tmp_path/'restored', test_key=b'R'*32)
    try:
        data = export_backup(vault, 'synthetic-history-password')
        restore_backup(restored, data, 'synthetic-history-password')
        assert {kind: restored.all(kind) for kind in source} == source
        result = applied_costs(restored, latest_snapshots(restored))
        assert sum(Fraction(row['cost']) for row in result.values()) == 80
        assert set(snapshot for snapshot, _ in result) == set(report['snapshot_ids'])
        assert not restored.all('secret')
        assert restored.get('config', 'binance_costs')['schedule']['mode'] == 'off'
        assert not restored.all('connector_cost_basis') and not restored.all('connector_cost_report')
    finally:
        restored.db.close()


def test_history_dashboard_and_backup_work_with_the_legacy_execution_module_unavailable(tmp_path):
    # A fresh interpreter prevents an earlier test import masking a dependency.
    script = '''
import importlib.abc
import sys
from pathlib import Path
from decimal import Decimal
retired_modules={'backend.adapters.auth','backend.adapters.gateway','backend.adapters.imports_v2','backend.adapters.legacy_network',
    'backend.adapters.legacy_desktop_data','backend.adapters.legacy_mail','backend.adapters.legacy_statement_costs',
    'backend.adapters.mail','backend.adapters.official','backend.adapters.policies','backend.adapters.registry',
    'backend.adapters.runtime','backend.adapters.service','backend.adapters.simulate','backend.binance_costs',
    'backend.connectors','backend.licaitong','backend.licaitong_browser','backend.licaitong_web',
    'backend.usmart','backend.usmart_desktop','backend.usmart_desktop_reader'}
class NoLegacyExecution(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in retired_modules:
            raise ImportError('Legacy execution deliberately unavailable')
sys.meta_path.insert(0, NoLegacyExecution())
from backend.vault import Vault
from backend.models import Snapshot
from backend.portfolio import save_snapshot, dashboard
from backend.backup import export_backup, restore_backup
from backend.app import create_app
from fastapi.testclient import TestClient
root = Path(sys.argv[1])
vault = Vault(root/'source', test_key=b'H'*32)
target = Vault(root/'target', test_key=b'R'*32)
try:
    refs = []
    for source, quantity in [('binance_spot','1'), ('binance_earn','2'), ('binance_funding','1')]:
        refs.append(save_snapshot(vault, Snapshot(source=source, account='Synthetic', method='api',
            as_of='2026-09-08T00:00:00Z', summary={'connection_ref':'a'*64,'usdt_usd':'0.9'},
            holdings=[dict(symbol='AAA',name='Synthetic',category='crypto',currency='USD',quantity=quantity,price='30')]))['id'])
    vault.put('cost_binance_basis','a'*64+':AAA', dict(connection='a'*64, asset='AAA', quantity='4', cost='80',
        through=100, snapshot_ids=refs, origin='manual_pool', at='2026-09-08T00:00:00Z'))
    vault.put('cost_report','binance',dict(id='legacy-report',connection='a'*64,start=0,through=100,
        at='2026-09-08T00:00:00Z',snapshot_ids=refs,pairs=['AAAUSDT'],flows=[],
        rows=[dict(asset='AAA',candidate_cost='80',quantity='4',reconstructed_quantity='4',continued=False,
            currency='USDT',trades=1,rewards='0',fees={},reason='Synthetic historical report')]))
    with TestClient(create_app(vault,run_scheduler=False)) as client:
        assert client.get('/api/bootstrap').status_code==200
        response=client.get('/api/costs')
        assert response.status_code==200,response.text
        report=response.json()
        assert report['binance_available'] is False and report['binance']['stale']
        assert report['binance']['rows'][0]['applied_cost']=='80'
        assert client.get('/api/adapters').status_code==200
        policies=client.get('/api/adapters/policies')
        assert policies.status_code==200,policies.text
        for policy in policies.json():
            assert client.get('/api/adapters/policies/'+policy['digest']+'/export').status_code==200
    assert Decimal(dashboard(vault)['pnl']['unrealized']) == 48
    restore_backup(target, export_backup(vault, 'synthetic-long-password'), 'synthetic-long-password')
    assert Decimal(dashboard(target)['pnl']['unrealized']) == 48
    assert target.all('cost_binance_basis') == vault.all('cost_binance_basis')
    assert not retired_modules.intersection(sys.modules)
finally:
    vault.db.close()
    target.db.close()
'''
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path/'without-legacy')],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout+result.stderr
