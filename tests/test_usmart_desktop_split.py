"""Independent desktop tasks and immutable legacy coverage; synthetic data only."""
import copy
from decimal import Decimal as D

import pytest

from backend.backup import export_backup, restore_backup
from backend.source_errors import SyncError
from backend.import_management import RemovalTarget, RemovalBody, removal_plan, remove_imports
from backend.portfolio import latest_snapshots, save_snapshot, dashboard
from backend.usmart_desktop import UsmartDesktop
from backend.adapters.legacy_desktop_data import SOURCE, CASH_SOURCE, PARTITION, CASH_PARTITION, LEGACY_PARTITION, parse_capture, snapshot
from backend.vault import Vault
from tests.test_usmart_desktop import vault, capture, cash_capture, baseline, ready
from tests.test_adapter_native_gates import local, install


def tasks(vault):
    # These independent helpers create old-format history only. Current Engine
    # does not own or execute either reader.
    stocks = UsmartDesktop(vault, reader=lambda **_: capture())
    cash = UsmartDesktop(vault, reader=lambda **_: cash_capture(), scope='cash', lock=stocks.lock)
    stocks.peer, cash.peer = cash, stocks
    return stocks, cash


def amounts(vault):
    return {h['symbol']: D(h['value']) for s in latest_snapshots(vault) for h in s['holdings']}


def test_cash_reader_scope_has_no_dependency_on_stock_tables_or_counts(vault):
    stocks, cash = tasks(vault)
    data = cash_capture()
    data.pop('groups'); data.pop('counts')
    seen = []
    cash.reader = lambda **kw: (seen.append(kw['scope']), data)[1]
    cash.confirm(ready(cash))
    account = cash.status()['account_id']
    assert amounts(vault) == {'CASH.USD': D('25.50')}
    assert seen == ['cash'] and not stocks.status()['connected']
    stocks.reader = lambda **kw: (seen.append(kw['scope']), {**capture(), 'cash': None})[1]
    stocks.confirm(ready(stocks, account))
    assert amounts(vault) == {'SYNTH': D(40), 'CASH.USD': D('25.50')}
    assert seen == ['cash', 'stocks']
    assert len(vault.all('account')) == 1


def test_failure_and_disconnect_of_one_task_preserves_peer(vault):
    stocks, cash = tasks(vault)
    stocks.confirm(ready(stocks))
    account = stocks.status()['account_id']
    cash.confirm(ready(cash, account))
    original = vault.all('snapshot')
    bad = cash_capture(); bad['cash']['fields']['可用现金'] = '--'
    cash.reader = lambda **_: bad
    with pytest.raises(SyncError):cash.sync()
    assert vault.get('job', SOURCE)['status'] == 'success'
    assert vault.all('snapshot') == original
    stocks.sync()
    assert vault.get('job', SOURCE)['status'] == 'success'
    assert amounts(vault)['CASH.USD'] == D('25.50')
    cash.disconnect()
    assert stocks.status()['connected'] and not cash.status()['connected']
    assert amounts(vault)['CASH.USD'] == D('25.50')


def test_legacy_combined_cash_survives_new_stock_reads_and_new_pdf_wins_per_scope(vault):
    baseline(vault)
    account = latest_snapshots(vault)[0]['account_id']
    record = vault.get('account', account)
    record['partitions'].extend([LEGACY_PARTITION, PARTITION, CASH_PARTITION])
    vault.put('account', account, record)
    old = snapshot(parse_capture(cash_capture()), '测试账户', account, at='2026-01-02T00:00:00Z')
    assert old.partition_id == LEGACY_PARTITION
    legacy = save_snapshot(vault, old)
    saved_legacy = copy.deepcopy(vault.get('snapshot', legacy['id']))
    save_snapshot(vault, snapshot(parse_capture(capture(), scope='stocks'), '测试账户', account, at='2026-01-03T00:00:00Z'))
    assert amounts(vault) == {'SYNTH': D(40), 'CASH.USD': D('25.50')}
    assert sum(h['symbol'] == 'CASH.USD' for s in latest_snapshots(vault) for h in s['holdings']) == 1
    assert vault.get('snapshot', legacy['id']) == saved_legacy  # No rewritten history or invented read time.
    # A statement newer than cash but older than stocks replaces cash only.
    baseline(vault, at='2026-01-02T12:00:00Z', value='38', cash='30')
    assert amounts(vault) == {'SYNTH': D(40), 'CASH.USD': D(30)}
    save_snapshot(vault, snapshot(parse_capture(cash_capture('0'), scope='cash'), '测试账户', account, at='2026-01-04T00:00:00Z'))
    assert amounts(vault) == {'SYNTH': D(40), 'CASH.USD': D(0)}
    baseline(vault, at='2026-01-05T00:00:00Z', value='50', cash='35')
    assert amounts(vault) == {'SYNTH': D(50), 'CASH.USD': D(35)}


@pytest.mark.parametrize('cash_first', [True, False])
def test_legacy_history_helpers_share_client_lock_without_host_dispatch(vault, cash_first):
    stocks, cash = tasks(vault)
    first, second = (cash, stocks) if cash_first else (stocks, cash)
    first.confirm(ready(first)); account = first.status()['account_id']
    second.confirm(ready(second, account))
    before = vault.all('snapshot')
    flow = ready(first, account)
    with pytest.raises(SyncError):second.start(account)
    with pytest.raises(SyncError):second.sync()
    assert vault.all('snapshot') == before
    first.cancel(flow)
    second.sync()
    assert amounts(vault)['CASH.USD'] == D('25.50')


def test_same_local_account_cannot_bind_different_broker_identities(vault):
    stocks, cash = tasks(vault)
    stocks.confirm(ready(stocks))
    data = cash_capture(); data['identity'] = '99990002'
    cash.reader = lambda **_: data
    flow = ready(cash, stocks.status()['account_id'])
    before = vault.all('snapshot')
    with pytest.raises(SyncError, match='另一盈立账户'): cash.confirm(flow)
    assert vault.all('snapshot') == before and not cash.status()['connected']


@pytest.mark.parametrize('source', [SOURCE, CASH_SOURCE])
def test_removal_clears_only_selected_task_and_keeps_other_binding_and_amount(vault, source):
    stocks, cash = tasks(vault)
    baseline(vault)
    account = stocks.accounts()[0]['id']
    stocks.confirm(ready(stocks, account)); cash.confirm(ready(cash, account))
    target = RemovalTarget(desktop=True) if source == SOURCE else RemovalTarget(builtin=CASH_SOURCE)
    plan = removal_plan(vault, target)[0]
    assert plan['paused_jobs'] == [source]
    remove_imports(vault, RemovalBody(**target.model_dump(), revision=plan['revision']))
    assert not vault.get('secret', source)
    assert vault.get('secret', CASH_SOURCE if source == SOURCE else SOURCE)
    assert amounts(vault) == ({'SYNTH': D(35), 'CASH.USD': D('25.50')} if source == SOURCE else {'SYNTH': D(40), 'CASH.USD': D(20)})


def test_retired_cash_api_keeps_old_plans_until_explicit_package_cleanup(local):
    vault, engine, client = local
    install(engine, 'org.folio.usmart')
    stocks, cash = tasks(vault)
    try:
        stocks.confirm(ready(stocks))
        cash.confirm(ready(cash, stocks.status()['account_id']))
        before = vault.all('snapshot')
        for source, minutes in [(SOURCE, 30), (CASH_SOURCE, 60)]:
            vault.put('config', source, {'schedule': {'mode': 'interval', 'minutes': minutes}})
            assert client.post('/api/connections/' + source, json={'schedule': {'mode': 'interval', 'minutes': minutes}}).status_code == 410
            assert vault.get('config', source)['schedule']['minutes'] == minutes
        assert client.post('/api/usmart-desktop-cash/confirm', json={'flow_id': 'old', 'confirmed_account_and_scope': True}).status_code == 410
        assert [job['id'] for job in client.get('/api/connections').json()['jobs']] == ['fx']
        engine.adapters.registry.change('org.folio.usmart', 'uninstall', vault.get('adapter', 'org.folio.usmart')['revision'])
        for source in (SOURCE, CASH_SOURCE):
            assert not vault.get('secret', source)
            assert vault.get('config', source)['schedule']['mode'] == 'off'
        assert vault.all('snapshot') == before
        assert amounts(vault)['CASH.USD'] == D('25.50')
    finally:
        stocks.close();cash.close()


def test_backup_preserves_both_scopes_but_no_bindings_or_active_plans(vault, tmp_path):
    stocks, cash = tasks(vault)
    stocks.confirm(ready(stocks)); cash.confirm(ready(cash, stocks.status()['account_id']))
    for source in (SOURCE, CASH_SOURCE):
        vault.put('config', source, {'schedule': {'mode': 'interval', 'minutes': 30}})
    restored = Vault(tmp_path / 'restored-split', test_key=b'r' * 32)
    try:
        restore_backup(restored, export_backup(vault, 'synthetic-password'), 'synthetic-password')
        assert amounts(restored) == amounts(vault)
        for source in (SOURCE, CASH_SOURCE):
            assert not restored.get('secret', source)
            assert restored.get('config', source)['schedule']['mode'] == 'off'
    finally:
        restored.db.close()
