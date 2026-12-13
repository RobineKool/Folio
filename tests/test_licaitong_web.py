"""Synthetic assets and credentials only; no network or personal browser profile."""
import copy
import json
import threading
import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app import create_app, Engine
from backend.backup import export_backup, restore_backup
from backend.connectors import SyncError
from backend.cost_review import carry_candidates
from backend.licaitong_browser import ACCOUNT_URL, ASSET_PATH, LoginRequired, allowed_request
from backend.licaitong_web import SOURCE, LicaitongWeb, parse_page, snapshot
from backend.models import Holding, Snapshot, Schedule
from backend.portfolio import dashboard, latest_snapshots, save_snapshot
from backend.vault import Vault


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path, test_key=b'L' * 32)
    v.put('settings', 'general', {'base': 'CNY'})
    yield v
    v.db.close()


def page():
    return {'url': ACCOUNT_URL, 'logged_in': True, 'visible': True, 'identity': '合成**账户',
        'total': '1,234.56', 'yesterday': '+0.30', 'cumulative': '+20.00', 'rows': [
            {'section': 'coin_fund_list', 'lines': ['合成货币基金 000001', '持有资产(元)', '234.56',
                '昨日收益(元)', '0.30', '累计收益(元)', '2.56']},
            {'section': 'etf_fund_list', 'lines': ['合成指数联接A 000002', '资产市值(元)', '1,000.00',
                '昨日浮动盈亏(元)', '0.00', '累计浮动盈亏(元)', '-50.00']}]}


def reader(**kwargs):
    data = page()
    return data, {'cookies': [{'name': 'synthetic', 'value': 'PRIVATE_TEST_SESSION'}], 'origins': []}, parse_page(data)


def ready(service, account_id=None):
    status = service.start(account_id)
    deadline = time.monotonic() + 3
    while status['flow']['state'] == 'waiting' and time.monotonic() < deadline:
        time.sleep(.01)
        status = service.status()
    assert status['flow']['state'] == 'ready'
    return status['flow']['id']


def old_snapshot(vault, at='2026-01-01T00:00:00+00:00'):
    return save_snapshot(vault, Snapshot(source='licaitong', account='微信理财通', as_of=at, method='pdf',
        summary={'account_fingerprint': 'synthetic-fingerprint'}, holdings=[
            Holding(symbol='000002', name='合成指数联接A', currency='CNY', quantity=100, value=900, cost=800)]))


@pytest.mark.parametrize('action', ['close', 'disconnect'])
def test_cancel_background_read_never_rewrites_holdings_or_session(vault, action):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    before, saved = vault.all('snapshot'), vault.get('secret', SOURCE)
    def late_reader(**kwargs):
        assert service.busy and not kwargs['cancel'].is_set()
        with pytest.raises(SyncError):
            service.sync()
        with pytest.raises(SyncError):
            service.start(service.accounts()[0]['id'])
        getattr(service, action)()
        assert kwargs['cancel'].is_set()
        data, storage, parsed = reader()
        storage['cookies'][0]['value'] = 'LATE_TEST_SESSION'
        return data, storage, parsed
    service.reader = late_reader
    with pytest.raises(SyncError):
        service.sync()
    assert vault.all('snapshot') == before
    assert not service.busy
    assert vault.get('secret', SOURCE) == (saved if action == 'close' else None)
    if action == 'close':
        with pytest.raises(SyncError):
            service.sync()


def test_failed_background_read_releases_busy_state(vault):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    def failing_reader(**kwargs):
        raise SyncError('合成读取失败')
    service.reader = failing_reader
    with pytest.raises(SyncError):
        service.sync()
    assert not service.busy and vault.get('secret', SOURCE)
    service.reader = reader
    service.sync()


@pytest.mark.parametrize('url', [
    'https://www.tencentwm.com:invalid/web/v3/account/account.shtml',
    'https://www.tencentwm.com:99999/web/v3/account/account.shtml',
    'https://[broken/web/v3/account/account.shtml',
])
def test_malformed_browser_destinations_fail_closed(url):
    assert not allowed_request(url, 'GET', 'document', login=True)


def test_manual_import_cannot_disguise_unknown_shares_as_web_snapshot(vault):
    previous = snapshot(parse_page(page()), '合成手动账户', at='2026-01-01T00:00:00+00:00')
    saved = save_snapshot(vault, previous)
    before = vault.all('snapshot')
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        token = client.get('/api/bootstrap').json()['token']
        body = previous.model_dump(mode='json')
        body['account_id'] = vault.get('snapshot', saved['id'])['account_id']
        response = client.post('/api/import/manual', json=body, headers={'X-Folio-Token': token})
        assert response.status_code == 400
        assert vault.all('snapshot') == before


def test_parser_preserves_value_unknown_quantity_and_distinct_returns():
    parsed = parse_page(page())
    assert sum(h.value for h in parsed['holdings']) == Decimal('1234.56')
    assert all(h.quantity is None and h.price is None and h.cost is None for h in parsed['holdings'])
    assert parsed['reported_returns']['000002']['cumulative'] == '-50.00'
    assert parsed['page_cumulative'] == '20.00'
    assert 'identity' not in json.dumps(snapshot(parsed, '测试').model_dump(mode='json'))


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(total='1,234.55'),
    lambda d: d.update(rows=[]),
    lambda d: d['rows'].append(copy.deepcopy(d['rows'][0])),
    lambda d: d['rows'][0].update(section='secure_fund_list'),
    lambda d: d['rows'][0]['lines'].__setitem__(2, '-234.56'),
    lambda d: d['rows'][0]['lines'].__setitem__(2, '234.56万'),
    lambda d: d['rows'][0]['lines'].__setitem__(0, '未提供代码'),
    lambda d: d['rows'][0]['lines'].__setitem__(1, '参考市值'),
    lambda d: d['rows'][0]['lines'].append('额外产品信息'),
    lambda d: d.update(visible=False),
    lambda d: d.update(logged_in=False),
    lambda d: d.update(identity=''),
    lambda d: d.update(url='https://www.tencentwm.com.evil.test/web/v3/account/account.shtml'),
    lambda d: d.update(url='https://www.tencentwm.com:8443/web/v3/account/account.shtml'),
])
def test_parser_rejects_incomplete_or_changed_page(mutate):
    data = page()
    mutate(data)
    with pytest.raises(SyncError):
        parse_page(data)


def test_pending_returns_are_unknown_not_zero():
    data = page()
    data.pop('yesterday')
    data.pop('cumulative')
    data['rows'][0]['lines'][4] = '--'
    parsed = parse_page(data)
    assert parsed['page_yesterday'] is None and parsed['page_cumulative'] is None
    assert parsed['reported_returns']['000001']['daily'] is None


def test_unknown_quantity_is_restricted_to_web_snapshots():
    holding = Holding(symbol='A', name='A', currency='CNY', quantity=None, value=5)
    with pytest.raises(ValidationError):
        Holding(symbol='A', name='A', currency='CNY', quantity=None, price=1, value=5)
    with pytest.raises(ValidationError):
        Snapshot(source='manual', account='Test', as_of='2026-01-01T00:00:00+00:00', holdings=[holding])


def test_preview_replaces_same_pdf_account_keeps_classification_and_no_old_cost(vault):
    old_snapshot(vault)
    old = dashboard(vault, 'CNY')['holdings'][0]
    vault.put('override', old['id'], {'category': 'equity_fund', 'risk': 'high', 'snapshot_id': old['snapshot_id'], 'cost': '800'})
    account_id = latest_snapshots(vault)[0]['account_id']
    account = vault.get('account', account_id)
    account['name'] = '已重命名的理财通'
    vault.put('account', account_id, account)
    vault.put('config', 'licaitong_mail', {'expected_account': '微信理财通', 'schedule': Schedule(mode='interval').model_dump()})
    vault.put('adapter_connection', 'synthetic', {'id': 'synthetic', 'account_id': account_id, 'schedule': {'mode': 'daily'}, 'revision': 'old'})
    vault.put('config', SOURCE, {'schedule': Schedule(mode='interval').model_dump()})
    service = LicaitongWeb(vault, reader)
    flow_id = ready(service, account_id)
    assert len(vault.all('snapshot')) == 1 and not vault.get('secret', SOURCE)
    assert 'PRIVATE_TEST_SESSION' not in json.dumps(service.status())
    service.confirm(flow_id)
    assert len(latest_snapshots(vault)) == 1 and len(vault.all('snapshot')) == 2
    assert len(vault.all('account')) == 1 and vault.get('account', account_id)['fingerprint'] == 'synthetic-fingerprint'
    state = dashboard(vault, 'CNY')
    row = next(h for h in state['holdings'] if h['symbol'] == '000002')
    assert row['id'] == old['id'] and row['category'] == 'equity_fund' and row['risk'] == 'high'
    assert row['cost'] is None and row['quantity'] is None and row['unit_cost'] is None
    assert state['gross'] == '1234.56' and state['cost_pnl']['unrealized'] is None
    assert state['pnl']['unrealized'] == '-47.44'
    assert row['account'] == '已重命名的理财通'
    assert not carry_candidates(vault, state['holdings'])
    assert vault.get('config', 'licaitong_mail')['schedule']['mode'] == 'off'
    assert vault.get('adapter_connection', 'synthetic')['schedule']['mode'] == 'off'
    assert vault.get('job', SOURCE)['next_run']
    assert vault.get('secret', SOURCE)['account'] == '微信理财通'
    with pytest.raises(SyncError):
        service.confirm(flow_id)


def test_independent_nav_cannot_revalue_unknown_shares(vault):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    vault.put('market_data', 'cnfund:000002', {'quote': {'price': '999', 'currency': 'CNY',
        'as_of': '2030-01-01T00:00:00+00:00', 'kind': 'nav', 'source': 'synthetic'}})
    state = dashboard(vault, 'CNY')
    assert state['gross'] == '1234.56'
    assert all(h['price'] is None and h['valuation_kind'] == 'web' for h in state['holdings'])


def test_new_account_keeps_pdf_identity_and_backup_excludes_session(vault, tmp_path):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    assert latest_snapshots(vault)[0]['legacy_identity'] == ['licaitong', '微信理财通']
    payload = vault.db.execute("SELECT payload FROM records WHERE kind='secret' AND id=?", (SOURCE,)).fetchone()[0]
    assert b'PRIVATE_TEST_SESSION' not in payload
    restored = Vault(tmp_path / 'restored', test_key=b'B' * 32)
    try:
        restore_backup(restored, export_backup(vault, 'synthetic-passphrase'), 'synthetic-passphrase')
        assert restored.get('secret', SOURCE) is None
        assert dashboard(restored, 'CNY')['gross'] == '1234.56'
        assert restored.get('config', SOURCE)['schedule']['mode'] == 'off'
    finally:
        restored.db.close()


def test_failed_sync_preserves_data_and_expired_login_discards_only_session(vault):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    before = latest_snapshots(vault)
    def invalid(**kwargs):
        broken = page()
        broken['total'] = '0.00'
        return broken, {}, parse_page(broken)
    service.reader = invalid
    with pytest.raises(SyncError): service.sync()
    assert vault.get('secret', SOURCE) and latest_snapshots(vault) == before
    def expired(**kwargs): raise LoginRequired('需要重新扫码')
    service.reader = expired
    with pytest.raises(LoginRequired): service.sync()
    assert not vault.get('secret', SOURCE) and latest_snapshots(vault) == before


def test_refresh_and_disconnect(vault):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    def refresh(**kwargs):
        assert kwargs['storage']['cookies'][0]['value'] == 'PRIVATE_TEST_SESSION'
        data = page()
        data['rows'][0]['lines'][2] = '235.00'
        data['total'] = '1,235.00'
        return data, {'cookies': [], 'origins': []}, parse_page(data)
    service.reader = refresh
    service.sync()
    assert dashboard(vault, 'CNY')['gross'] == '1235.00'
    assert len(vault.all('snapshot')) == 2 and len(latest_snapshots(vault)) == 1
    service.disconnect()
    assert not service.status()['connected']
    assert dashboard(vault, 'CNY')['gross'] == '1235.00'


def test_account_change_requires_reconfirmation(vault):
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    def different(**kwargs):
        data = page()
        data['identity'] = '另一合成账户'
        return data, {}, parse_page(data)
    service.reader = different
    with pytest.raises(LoginRequired): service.sync()
    assert len(vault.all('snapshot')) == 1 and not service.status()['connected']


def test_canceled_late_login_and_expired_preview_never_save(vault):
    release, finished = threading.Event(), threading.Event()
    def delayed(**kwargs):
        release.wait(3)
        finished.set()
        return reader()
    service = LicaitongWeb(vault, delayed)
    flow_id = service.start()['flow']['id']
    service.cancel(flow_id)
    release.set()
    assert finished.wait(3)
    assert not service.busy and not vault.all('snapshot') and not vault.get('secret', SOURCE)
    service.reader = reader
    flow_id = ready(service)
    service.flow['expires'] = 0
    with pytest.raises(SyncError): service.confirm(flow_id)
    assert not service.busy and not vault.all('snapshot')


def test_concurrent_snapshot_prevents_preview_overwrite(vault):
    old_snapshot(vault)
    account_id = latest_snapshots(vault)[0]['account_id']
    service = LicaitongWeb(vault, reader)
    with pytest.raises(SyncError): service.start()
    flow_id = ready(service, account_id)
    old_snapshot(vault, '2026-02-01T00:00:00+00:00')
    with pytest.raises(SyncError, match='已变化'): service.confirm(flow_id)
    assert latest_snapshots(vault)[0]['method'] == 'pdf'
    service.cancel(flow_id)


def test_retired_web_api_keeps_history_and_allows_metadata_disconnect(vault):
    app = create_app(vault, run_scheduler=False)
    service = LicaitongWeb(vault, reader)
    service.confirm(ready(service))
    history = vault.all('snapshot')
    with TestClient(app) as client:
        token = {'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        assert client.post('/api/licaitong-web/start', json={}).status_code == 403
        assert client.get('/api/licaitong-web').status_code == 410
        assert client.post('/api/licaitong-web/start', json={}, headers=token).status_code == 410
        assert client.post('/api/licaitong-web/confirm', json={'flow_id':'old'}, headers=token).status_code == 410
        assert client.post('/api/connections/' + SOURCE, json={'schedule': {'mode': 'interval'}}, headers=token).status_code == 410
        assert SOURCE not in [j['id'] for j in client.get('/api/connections').json()['jobs']]
        assert client.get('/api/dashboard').json()['holdings']
        app.state.engine.active.add('fx')
        try:assert client.delete('/api/licaitong-web', headers=token).status_code == 409
        finally:app.state.engine.active.clear()
        result=client.delete('/api/licaitong-web', headers=token)
        assert result.status_code == 200 and result.json()['history_retained']
        assert not vault.get('secret', SOURCE)
        assert vault.get('config', SOURCE)['schedule']['mode']=='off'
        assert vault.all('snapshot') == history
    service.close()


@pytest.mark.parametrize('url,method,kind,login,expected', [
    (ACCOUNT_URL, 'GET', 'document', False, True),
    ('https://www.tencentwm.com'+ASSET_PATH, 'POST', 'xhr', False, True),
    ('https://www.tencentwm.com/app/v2.0/pc_fund_login_info.cgi', 'POST', 'xhr', False, True),
    ('https://www.tencentwm.com/app/v2.0/pc_fund_query_qr_code_state.cgi', 'POST', 'xhr', True, True),
    ('https://www.tencentwm.com/app/v2.0/pc_fund_query_qr_code_state.cgi', 'POST', 'xhr', False, False),
    ('https://www.tencentwm.com/web/v3/order/draw.shtml', 'GET', 'document', True, False),
    ('https://www.tencentwm.com/fcgi/purchase.fcgi', 'POST', 'xhr', True, False),
    ('https://example.test/collect', 'GET', 'image', True, False),
    (ACCOUNT_URL.replace('https:', 'http:'), 'GET', 'document', True, False),
])
def test_request_scope(url, method, kind, login, expected):
    assert allowed_request(url, method, kind, login=login) is expected
