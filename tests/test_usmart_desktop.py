"""Synthetic accounts only. Never launch a desktop client during the test suite."""
import copy
import threading
import time
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app, Engine
from backend.asset_visibility import change_visibility, VisibilityChange, restore_scopes
from backend.backup import export_backup, restore_backup
from backend.connectors import SyncError
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, latest_snapshots, save_snapshot, holding_id
from backend.profit import save_manual_profit
from backend.usmart_desktop import UsmartDesktop
from backend.adapters.legacy_desktop_data import HEADERS, GROUPS, OTHER_GROUPS, PARTITION, SOURCE, parse_capture, snapshot
from backend.vault import Vault


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path, test_key=b'd' * 32)
    yield v
    v.db.close()


def capture():
    return {'region': 'sg', 'identity': '99990001', 'logged_in': True, 'refreshed': True, 'version': 'V4.5.02',
        'counts': {**dict.fromkeys(OTHER_GROUPS, 0), GROUPS[0]: 1, GROUPS[1]: 1},
        'groups': {GROUPS[0]: {'rows': [], 'empty_confirmed': True, 'reported_count': 1},
            GROUPS[1]: {'headers': HEADERS[:], 'complete': True, 'reported_count': 1, 'rows': [
                {'name': '合成股票', 'cells': ['SYNTH', '0.4', '盘前-4.000', '-9.09%', '+0.100', 'USD', '40.000', '110.000', '100.00']}]} }}


def cash_capture(available='25.50', frozen='0.00'):
    data = capture()
    data.update(version='V4.6.12', cash={'panel': '美股资产', 'currency': 'USD', 'complete': True, 'stable': True,
        'fields': {'净资产': str(D(40) + D(available) + D(frozen)), '股票市值': '40.00', '多头市值': '40.00',
            '空头市值': '0.00', '冻结资金': frozen, '可用现金': available, '可取现金': available}})
    data['counts'][GROUPS[0]] = 0
    data['groups'][GROUPS[0]]['reported_count'] = 0
    return data


def baseline(vault, at='2026-01-01T00:00:00Z', value='35', cash='20'):
    return save_snapshot(vault, Snapshot(source='usmart', account='测试账户', method='pdf', as_of=at,
        holdings=[Holding(symbol='SYNTH', name='合成股票', currency='USD', market='us_stock',
            category='stock', quantity='.3', value=value),
            Holding(symbol='CASH.USD', name='现金', currency='USD', category='cash', quantity=cash, value=cash)],
        liabilities={'USD': '3'}))


def ready(service, account_id=None):
    flow = service.start(account_id)['flow']
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        flow = service.status()['flow']
        if not service.reading:
            break
        time.sleep(.01)
    assert flow['state'] == 'ready', flow
    return flow['id']


def connect(vault, existing=True):
    if existing:
        baseline(vault)
    service = UsmartDesktop(vault, lambda **_: capture())
    account_id = service.accounts()[0]['id'] if existing else None
    service.confirm(ready(service, account_id))
    return service


def test_complete_fractional_table_costs_returns_and_no_identity_in_snapshot():
    p = parse_capture(capture())
    assert p['holdings'][0].cost == D('44')
    assert p['reported_returns']['SYNTH']['cumulative'] == '-4.000'
    assert p['reported_returns']['SYNTH']['percent'] == '-9.09'
    assert '99990001' not in snapshot(p, '测试', 'test-id').model_dump_json()


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(logged_in=False),
    lambda d: d.update(region='hk'),
    lambda d: d.update(identity=''),
    lambda d: d.update(refreshed=False),
    lambda d: d['counts'].update({GROUPS[1]: 2}),
    lambda d: d['counts'].update({GROUPS[0]: 2}),
    lambda d: d['groups'][GROUPS[0]].update(reported_count=0),
    lambda d: d['groups'][GROUPS[1]].update(reported_count=0),
    lambda d: d['groups'][GROUPS[1]].pop('reported_count'),
    lambda d: d['counts'].update({OTHER_GROUPS[0]: 1}),
    lambda d: d['groups'][GROUPS[1]].update(complete=False),
    lambda d: d['groups'][GROUPS[1]]['headers'].reverse(),
    lambda d: d['groups'][GROUPS[0]].update(empty_confirmed=False),
    lambda d: d['groups'][GROUPS[0]].update(copy.deepcopy(d['groups'][GROUPS[1]])),
    lambda d: d['groups'][GROUPS[1]]['rows'][0]['cells'].__setitem__(1, '-1'),
    lambda d: d['groups'][GROUPS[1]]['rows'][0]['cells'].__setitem__(3, '9.09'),
    lambda d: d['groups'][GROUPS[1]]['rows'][0]['cells'].__setitem__(6, '400.00'),
    lambda d: d['groups'][GROUPS[1]]['rows'][0]['cells'].__setitem__(7, '--'),
    lambda d: d['groups'][GROUPS[1]]['rows'][0]['cells'].__setitem__(5, 'SGD'),
])
def test_reject_partial_mixed_stale_or_malformed_capture(mutate):
    data = capture(); mutate(data)
    with pytest.raises(SyncError): parse_capture(data)


def test_empty_account_cannot_clear_existing_holdings():
    data = capture()
    data['counts'] = dict.fromkeys(GROUPS + OTHER_GROUPS, 0)
    data['groups'] = {g: {'rows': [], 'empty_confirmed': True, 'reported_count': 0} for g in GROUPS}
    with pytest.raises(SyncError, match='清空'): parse_capture(data)


def test_regular_and_fractional_are_complete_distinct_groups():
    data = capture()
    data['groups'][GROUPS[0]] = copy.deepcopy(data['groups'][GROUPS[1]])
    data['groups'][GROUPS[0]]['rows'][0]['cells'][0] = 'OTHER'
    data['counts'][GROUPS[0]] = 2
    data['groups'][GROUPS[0]]['reported_count'] = 2
    assert len(parse_capture(data)['holdings']) == 2


def test_zero_fractional_menu_badge_requires_matching_headers_and_full_rows():
    data = capture()
    data['counts'][GROUPS[1]] = 0
    assert len(parse_capture(data)['holdings']) == 1
    data['groups'][GROUPS[1]] = {'rows': [], 'empty_confirmed': True, 'reported_count': 1}
    with pytest.raises(SyncError, match='行数'): parse_capture(data)


@pytest.mark.parametrize('version', ['V4.5.02', 'V4.6.12', ''])
@pytest.mark.parametrize('inclusive', [True, False])
@pytest.mark.parametrize('regular,fractional', [(0, 8), (2, 3), (2, 0)])
def test_stock_count_schema_comes_from_complete_tables_not_version(version, inclusive, regular, fractional):
    data = capture()
    data['version'] = version
    sample = data['groups'][GROUPS[1]]['rows'][0]
    for index, (group, count) in enumerate(zip(GROUPS, (regular, fractional))):
        rows = []
        for n in range(count):
            row = copy.deepcopy(sample)
            row['cells'][0] = 'SYN' + ('R' if index == 0 else 'F') + chr(65 + n)
            rows.append(row)
        reported = regular + fractional if inclusive and index == 0 else count
        data['groups'][group] = {'rows': rows, 'headers': HEADERS[:], 'complete': True,
                                'empty_confirmed': not rows, 'reported_count': reported}
        data['counts'][group] = reported
    assert len(parse_capture(data, scope='stocks')['holdings']) == regular + fractional
    # Losing even one fractional row must still fail under either schema.
    if fractional:
        data['groups'][GROUPS[1]]['rows'].pop()
        with pytest.raises(SyncError, match='行数'):
            parse_capture(data, scope='stocks')


@pytest.mark.parametrize('menu_fractional', [0, 1])
def test_v4612_inclusive_counts_sync_and_reject_partial_without_overwriting(vault, menu_fractional):
    service = connect(vault)
    data = capture()
    data['version'] = 'V4.6.12'
    data['counts'][GROUPS[1]] = menu_fractional
    service.reader = lambda **_: copy.deepcopy(data)
    assert '已更新 1 项美股' in service.sync()
    current, snapshots = vault.all('current'), vault.all('snapshot')
    assert next(h for h in dashboard(vault)['holdings'] if h['category'] == 'cash')['value'] == '20'
    data['groups'][GROUPS[1]].update(rows=[], empty_confirmed=True)
    with pytest.raises(SyncError, match='行数'):
        service.sync()
    assert vault.all('current') == current and vault.all('snapshot') == snapshots


def test_desktop_does_not_carry_a_statements_rounding_adjustment(vault):
    baseline(vault)
    old = latest_snapshots(vault)[0]
    revised = Snapshot.model_validate({**old, 'as_of': '2026-01-02T00:00:00Z',
        'holdings': [*old['holdings'], {'symbol': 'ROUNDING.USD', 'name': '舍入差额',
            'currency': 'USD', 'category': 'other', 'quantity': '1', 'value': '-.01'}]})
    save_snapshot(vault, revised)
    service = UsmartDesktop(vault, lambda **_: capture())
    service.confirm(ready(service, service.accounts()[0]['id']))
    assert D(dashboard(vault)['gross']) == 60
    assert all(not h['symbol'].startswith('ROUNDING.') for h in dashboard(vault)['holdings'])


@pytest.mark.parametrize('problem', ['locked', 'minimized', 'dialog', 'network', 'wrong_region', 'logged_out'])
def test_reader_rejects_blocked_client_before_any_action(monkeypatch, problem):
    from types import SimpleNamespace
    from backend import usmart_desktop_reader as module
    r = object.__new__(module.Reader)
    r.window = SimpleNamespace(NativeWindowHandle=1)
    r.auto = SimpleNamespace(IsIconic=lambda _: problem == 'minimized')
    monkeypatch.setattr(module, 'foreground_window', lambda: 1)
    monkeypatch.setattr(module, 'unlocked', lambda: problem != 'locked')
    names = ['盈立号: 99990001']
    if problem != 'logged_out': names.append('退出登录')
    if problem == 'dialog': names.append('dialog')
    if problem == 'network': names.append('当前所选接入点不可用，请重新选择')
    nodes = [SimpleNamespace(Name=n, ControlTypeName='TextControl') for n in names]
    region = 'hk' if problem == 'wrong_region' else 'sg'
    nodes.append(SimpleNamespace(Name='uSMART', ControlTypeName='DocumentControl',
        GetLegacyIAccessiblePattern=lambda: SimpleNamespace(Value=f'file:///renderer/{region}.html#/personal')))
    r.nodes = lambda: nodes
    with pytest.raises(SyncError): r.action(lambda _: True)


def test_desktop_replaces_stocks_preserves_cash_date_and_no_independent_quote(vault):
    service = connect(vault)
    vault.put('market_data', 'us_stock:SYNTH', {'quote': {'price': '999', 'currency': 'USD',
        'as_of': '2099-01-01T00:00:00Z', 'kind': 'quote', 'source': 'synthetic'}})
    state = dashboard(vault)
    assert D(state['gross']) == 60 and D(state['net']) == 57
    stocks = [h for h in state['holdings'] if h['symbol'] == 'SYNTH']
    assert len(stocks) == 1
    row = stocks[0]
    assert row['value'] == '40.000' and row['cost'] == '44.0000'
    assert row['pnl_amount'] == '-4.000' and row['unrealized_percent'] == '-9.09'
    assert not row['pnl_rate_estimated'] and '盈立 SG' in row['pnl_note']
    assert next(h for h in state['holdings'] if h['category'] == 'cash')['as_of'].startswith('2026-01-01')
    assert len(vault.all('current')) == 2
    baseline(vault, at='2026-02-01T00:00:00Z', value='30', cash='21')
    assert D(dashboard(vault)['gross']) == 61
    baseline(vault, at='2099-01-01T00:00:00Z', value='30', cash='22')
    assert all(s['method'] == 'pdf' for s in latest_snapshots(vault))
    service.close()


@pytest.mark.parametrize('mode,amount', [('amount', '7.5'), ('unit_cost', '120'), ('total_cost', '45')])
def test_manual_values_follow_same_row_across_desktop_and_statement(vault, mode, amount):
    baseline(vault)
    original = next(h for h in dashboard(vault)['holdings'] if h['symbol'] == 'SYNTH')
    save_manual_profit(vault, original, mode, amount)
    service = UsmartDesktop(vault, lambda **_: capture())
    service.confirm(ready(service, service.accounts()[0]['id']))
    row = next(h for h in dashboard(vault)['holdings'] if h['symbol'] == 'SYNTH')
    assert row['id'] == original['id'] and row['pnl_needs_review']
    assert D(row['pnl_amount']) == {'amount': D('7.5'), 'unit_cost': D('-8'), 'total_cost': D('-5')}[mode]
    service.sync()
    row2 = next(h for h in dashboard(vault)['holdings'] if h['symbol'] == 'SYNTH')
    assert row2['pnl_amount'] == row['pnl_amount'] and row2['pnl_manual'] == row['pnl_manual']
    baseline(vault, at='2099-01-01T00:00:00Z')
    assert next(h for h in dashboard(vault)['holdings'] if h['symbol'] == 'SYNTH')['pnl_manual'] == row['pnl_manual']


def test_partition_row_identity_for_nonlegacy_account():
    base = {'source': 'usmart', 'account_id': 'adapter-account', 'partition_id': 'holdings'}
    desktop = {**base, 'partition_id': PARTITION, 'method': 'desktop', 'connection_id': SOURCE}
    holding = {'symbol': 'SYNTH', 'market': 'us_stock'}
    assert holding_id(base, holding) == holding_id(desktop, holding)


def test_wrong_account_failed_and_concurrent_sync_do_not_save(vault):
    service = connect(vault)
    before = vault.all('snapshot')
    def changed(**_):
        data = capture(); data['identity'] = '99990002'; return data
    service.reader = changed
    with pytest.raises(SyncError, match='切换账户'): service.sync()
    assert vault.all('snapshot') == before
    def concurrent(**_):
        baseline(vault, at='2026-02-01T00:00:00Z'); return capture()
    service.reader = concurrent
    with pytest.raises(SyncError, match='持仓已变化'): service.sync()
    assert len(vault.all('snapshot')) == len(before) + 1


def test_preview_requires_explicit_target_and_current_version(vault):
    baseline(vault)
    service = UsmartDesktop(vault, lambda **_: capture())
    with pytest.raises(SyncError): service.start()
    flow = ready(service, service.accounts()[0]['id'])
    baseline(vault, at='2026-02-01T00:00:00Z')
    with pytest.raises(SyncError, match='已变化'): service.confirm(flow)
    service.cancel(flow)
    flow = ready(service, service.accounts()[0]['id'])
    service.flow['expires'] = 0
    with pytest.raises(SyncError): service.confirm(flow)
    assert not vault.get('secret', SOURCE)


def test_cancel_late_capture_cannot_write(vault):
    release = threading.Event()
    def delayed(**_): release.wait(3); return capture()
    service = UsmartDesktop(vault, delayed)
    flow = service.start()['flow']['id']
    service.cancel(flow)
    assert service.busy  # Worker still owns the desktop, so no second reader.
    release.set()
    deadline = time.monotonic() + 3
    while service.reading and time.monotonic() < deadline: time.sleep(.01)
    assert not service.busy and not vault.all('snapshot')


def test_portable_backup_contains_holdings_but_not_binding(vault, tmp_path):
    service = connect(vault, existing=False)
    assert '现金请通过现金任务或结单更新' in latest_snapshots(vault)[0]['warnings'][0]
    restored = Vault(tmp_path / 'restored', test_key=b'r' * 32)
    try:
        restore_backup(restored, export_backup(vault, 'synthetic-long-password'), 'synthetic-long-password')
        assert not restored.get('secret', SOURCE)
        assert restored.get('config', SOURCE)['schedule']['mode'] == 'off'
        assert D(dashboard(restored)['gross']) == 40
    finally:
        restored.db.close()
    service.disconnect()
    assert not service.status()['connected'] and D(dashboard(vault)['gross']) == 40


def test_hidden_stock_stays_hidden_on_scheduled_sync_and_only_scope_restored(vault):
    service = connect(vault)
    change_visibility(vault, VisibilityChange(action='remove', platforms=['usmart']))
    service.sync()
    assert not dashboard(vault)['holdings']
    restore_scopes(vault, [s for s in latest_snapshots(vault) if s.get('connection_id') == SOURCE])
    state = dashboard(vault)
    assert [h['symbol'] for h in state['holdings']] == ['SYNTH'] and D(state['liabilities']) == 0
    # Complete future statement resumes the baseline, but keeps cash hidden.
    baseline(vault, at='2099-01-01T00:00:00Z')
    assert [h['symbol'] for h in dashboard(vault)['holdings']] == ['SYNTH']


def test_retired_desktop_api_keeps_history_and_allows_metadata_disconnect(vault):
    app = create_app(vault, run_scheduler=False)
    service = UsmartDesktop(vault, reader=lambda **_: capture())
    service.confirm(ready(service))
    history = vault.all('snapshot')
    with TestClient(app) as client:
        token = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        assert client.post('/api/usmart-desktop/start', json={}).status_code == 403
        assert client.get('/api/usmart-desktop').status_code == 410
        assert client.post('/api/usmart-desktop/start', json={}, headers=token).status_code == 410
        assert client.post('/api/usmart-desktop/confirm', json={'flow_id':'old'}, headers=token).status_code == 410
        assert client.post('/api/connections/' + SOURCE, json={'schedule': {'mode': 'daily'}}, headers=token).status_code == 410
        assert SOURCE not in [j['id'] for j in client.get('/api/connections').json()['jobs']]
        assert client.get('/api/dashboard').json()['holdings']
        app.state.engine.active.add('fx')
        try:assert client.delete('/api/usmart-desktop', headers=token).status_code == 409
        finally:app.state.engine.active.clear()
        result=client.delete('/api/usmart-desktop', headers=token)
        assert result.status_code == 200 and result.json()['history_retained']
        assert not vault.get('secret', SOURCE)
        assert vault.get('config', SOURCE)['schedule']['mode']=='off'
        assert vault.all('snapshot') == history
    service.close()


@pytest.mark.parametrize('available,frozen,total', [('25.50', '0.00', '25.50'), ('20.25', '5.25', '25.50'), ('0', '0', '0')])
def test_cash_coverage_and_separate_v4612_counts(available, frozen, total):
    data = cash_capture(available, frozen)
    parsed = parse_capture(data)
    cash = parsed['holdings'][-1]
    assert cash.symbol == 'CASH.USD' and cash.value == D(total) and cash.quantity == D(total)
    assert parsed['stock_total'] == '40.000' and D(parsed['total']) == 40 + D(total)
    assert list(parsed['reported_returns']) == ['SYNTH']
    snap = snapshot(parsed, '合成', 'synthetic-account')
    assert snap.summary['coverage'] == 'us_stocks_usd_cash'
    assert snap.summary['cash']['available'] == available
    assert '99990001' not in snap.model_dump_json()


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(cash=None),
    lambda d: d['cash'].update(panel='美股碎股资产'),
    lambda d: d['cash'].update(currency='SGD'),
    lambda d: d['cash'].update(complete=False),
    lambda d: d['cash'].update(stable=False),
    lambda d: d['cash']['fields'].pop('可用现金'),
    lambda d: d['cash']['fields'].update(可用现金='--'),
    lambda d: d['cash']['fields'].update(可用现金='-1.00'),
    lambda d: d['cash']['fields'].update(冻结资金='-1'),
    lambda d: d['cash']['fields'].update(净资产='60'),
    lambda d: d['cash']['fields'].update(空头市值='1'),
    lambda d: d['cash']['fields'].update(多头市值='50'),
    lambda d: d['counts'].update({GROUPS[1]: 0}),
    lambda d: d['groups'][GROUPS[0]].update(reported_count=1),
])
def test_legacy_combined_capture_still_validates_cash_and_stock_counts(mutate):
    data = cash_capture(); mutate(data)
    with pytest.raises(SyncError): parse_capture(data)


def test_desktop_cash_replaces_only_same_accounts_usd_cash_and_restores_statement(vault):
    baseline(vault)
    old = latest_snapshots(vault)[0]
    save_snapshot(vault, Snapshot.model_validate({**old, 'as_of': '2026-01-02T00:00:00Z', 'holdings': [*old['holdings'],
        Holding(symbol='CASH.SGD', name='新元现金', currency='SGD', category='cash', quantity='7', value='7').model_dump()]}))
    save_snapshot(vault, Snapshot(source='usmart', account='另一个合成账户', method='pdf', as_of='2026-01-01T00:00:00Z',
        holdings=[Holding(symbol='CASH.USD', name='现金', currency='USD', category='cash', quantity='90', value='90')]))
    service = UsmartDesktop(vault, lambda **_: cash_capture(), scope='cash')
    service.confirm(ready(service, old['account_id']))
    composed = latest_snapshots(vault)
    ours = [s for s in composed if s['account_id'] == old['account_id']]
    usd = [h for s in ours for h in s['holdings'] if h['category'] == 'cash' and h['currency'] == 'USD']
    assert len(usd) == 1 and D(usd[0]['value']) == D('25.50')
    assert any(h['currency'] == 'SGD' for s in ours for h in s['holdings'])
    assert sum(D(s.get('liabilities', {}).get('USD', 0)) for s in ours) == 3
    assert any(h['value'] == '90' for s in composed if s['account_id'] != old['account_id'] for h in s['holdings'])
    # A verified zero must replace the old balance, not fall back to the PDF.
    service.reader = lambda **_: cash_capture('0', '0')
    service.sync()
    usd = [h for s in latest_snapshots(vault) if s['account_id'] == old['account_id'] for h in s['holdings'] if h['category'] == 'cash' and h['currency'] == 'USD']
    assert len(usd) == 1 and D(usd[0]['value']) == 0
    baseline(vault, at='2099-01-01T00:00:00Z', cash='30')
    assert all(s['method'] == 'pdf' for s in latest_snapshots(vault))


def test_cash_preview_is_not_saved_until_confirm_and_cash_has_no_stock_pnl(vault):
    service = UsmartDesktop(vault, lambda **_: cash_capture(), scope='cash')
    flow = ready(service)
    assert not vault.all('snapshot')
    assert service.status()['flow']['preview']['snapshot']['summary']['cash']['total'] == '25.50'
    service.confirm(flow)
    state = dashboard(vault)
    assert D(state['gross']) == D('25.50')
    row = next(h for h in state['holdings'] if h['category'] == 'cash')
    assert row['symbol'] == 'CASH.USD' and not row.get('reported_returns')
    assert '其他资产请另行同步或导入结单' in latest_snapshots(vault)[0]['warnings'][0]
