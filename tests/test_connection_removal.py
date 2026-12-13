"""Connection-wide cleanup is exercised with isolated synthetic credentials only."""
import pytest

from backend.models import Snapshot, Holding, Schedule
from backend.portfolio import save_snapshot, dashboard
from backend.identities import stable
from tests.test_import_management import setup, history, preview, remove
from backend.legacy_connectors import LegacyConnectorRetired
from tests.test_bybit_accounts import installed


def snapshot(vault, source, method='api', connection=None, account='合成账户', partition='holdings', at='2026-01-01T00:00:00Z'):
    account_id = stable('test-account', account, source) if connection else None
    if account_id and not vault.get('account', account_id):
        vault.put('account', account_id, {'id': account_id, 'name': account, 'platform_id': 'synthetic',
            'partitions': ['holdings', 'fund', 'unified', 'earn_flexible', 'earn_onchain'], 'fingerprint': 'synthetic-identity'})
    snap = Snapshot(source=source, method=method, connection_id=connection, account=account,
        account_id=account_id, platform_id='synthetic' if account_id else None, partition_id=partition, as_of=at,
        holdings=[Holding(symbol='SYNTH', name='合成资产', currency='USD', quantity='2', value='10')])
    return save_snapshot(vault, snap)['id']


def adapter_connection(vault, key, account_id, **updates):
    row = {'id': key, 'account_id': account_id, 'adapter_id': 'org.folio.bybit.accounts',
        'kind': 'api', 'partition_id': 'fund', 'partition_map': {'fund': 'fund'},
        'revision': 'synthetic-revision', 'verified': True, 'schedule': Schedule(mode='interval').model_dump(), **updates}
    vault.put('adapter_connection', key, row)
    vault.put('secret', 'adapter:' + key, {'api_key': 'SYNTHETIC-PRIVATE-KEY-' + key, 'api_secret': 'SYNTHETIC-SECRET'})
    vault.put('adapter_job', key, {'status': 'success'})
    return row


def test_binance_removes_all_builtin_wallets_credentials_and_costs_but_preserves_manual_and_adapters(setup):
    vault, _, client = setup
    manual = snapshot(vault, 'binance_stocks', method='manual', account='币安真实美股')
    baseline = vault.get('snapshot', manual)
    vault.put('baseline', 'stocks', baseline)
    ids = [snapshot(vault, source, method='reconstructed' if source.endswith('stocks') else 'api', at='2026-02-01T00:00:00Z')
        for source in ('binance_spot', 'binance_earn', 'binance_funding', 'binance_stocks')]
    adapter = snapshot(vault, 'binance_spot', connection='separate', account='独立 API 账户')
    adapter_connection(vault, 'separate', vault.get('snapshot', adapter)['account_id'], adapter_id='org.folio.binance')
    vault.put('secret', 'binance', {'api_key': 'SYNTHETIC-NATIVE-KEY', 'api_secret': 'SYNTHETIC-NATIVE-SECRET'})
    mail = {'auth_code': 'SYNTHETIC-SHARED-MAIL'}
    vault.put('secret', 'mail', mail)
    sources = ('binance_spot', 'binance_earn', 'binance_funding', 'binance_stocks', 'binance_costs')
    for source in sources:
        vault.put('config', source, {'schedule': Schedule(mode='interval').model_dump()})
        vault.put('job', source, {'status': 'success'})
        vault.put('import_run', source, {'connection_id': source})
    vault.put('cost_report', 'binance', {'snapshot_ids': ids[:3]})
    vault.put('cost_report_history', 'old-review', {'snapshot_ids': ids[:3]})
    vault.put('cost_basis_history', 'old-basis', {'previous': None, 'next': {'snapshot_ids': ids[:3]}})
    plan = preview(client, builtin='binance')
    assert plan['count'] == 4
    assert plan['disconnect'] and '币安' in plan['connection_name']
    remove(client, builtin='binance')
    assert {s['id'] for s in vault.all('snapshot')} == {manual, adapter}
    assert vault.get('baseline', 'stocks') == baseline
    assert vault.get('secret', 'binance') is None
    assert vault.get('secret', 'mail') == mail
    assert vault.get('secret', 'adapter:separate') and vault.get('adapter_connection', 'separate')
    for source in sources:
        assert vault.get('config', source) is None and vault.get('job', source) is None
        assert vault.get('import_run', source) is None
    for kind in ('cost_report', 'cost_report_history', 'cost_basis_history'):
        assert not vault.all(kind)
    assert not any(g['target'] == {'builtin': 'binance'} for g in client.get('/api/imports').json()['connections'])


def test_binance_cleanup_after_single_import_removal_also_clears_orphan_cost_evidence(setup):
    vault, _, client = setup
    ident = snapshot(vault, 'binance_spot')
    vault.put('cost_report', 'binance', {'snapshot_ids': [ident]})
    remove(client, snapshot_id=ident)
    assert vault.get('cost_report', 'binance')
    remove(client, builtin='binance')
    assert vault.get('cost_report', 'binance') is None


def test_licaitong_bulk_cleanup_restores_certificate_and_preserves_shared_mail(setup, history):
    from tests.test_licaitong_web import page, ready
    from backend.licaitong_web import parse_page
    vault, engine, client = setup
    proof = snapshot(vault, 'licaitong', method='certificate', account='微信理财通')
    before = dashboard(vault)['holdings']
    service = history.web
    data = page()
    service.reader = lambda **_: (data, {'cookies': [{'value': 'SYNTHETIC-WEB-COOKIE'}], 'origins': []}, parse_page(data))
    service.confirm(ready(service, service.accounts()[0]['id']))
    service.sync()
    vault.put('secret', 'mail', {'auth_code': 'SYNTHETIC-MAIL'})
    vault.put('config', 'licaitong_mail', {'expected_account': '微信理财通', 'schedule': Schedule().model_dump()})
    vault.put('secret', 'microsoft', {'refresh_token': 'SYNTHETIC-TOKEN'})
    plan = preview(client, builtin='licaitong_web')
    assert plan['count'] == 2 and [s['id'] for s in plan['remaining']] == [proof]
    assert 'SYNTHETIC-WEB-COOKIE' not in str(plan)
    remove(client, builtin='licaitong_web')
    assert dashboard(vault)['holdings'] == before
    assert vault.get('secret', 'licaitong_web') is None
    assert vault.get('config', 'licaitong_web') is None
    assert vault.get('secret', 'mail') and vault.get('secret', 'microsoft')
    assert vault.get('config', 'licaitong_mail')


def test_bybit_removes_historical_deselected_scopes_but_keeps_other_connection_and_files(setup):
    vault, _, client = setup
    source = 'custom.org.folio.bybit.accounts'
    ids = [snapshot(vault, source, method='adapter', connection='bybit-main', partition=scope)
           for scope in ('fund', 'unified', 'earn_flexible', 'earn_onchain')]
    account_id = vault.get('snapshot', ids[0])['account_id']
    # Only FUND is selected now; all four historical scopes must be removed.
    adapter_connection(vault, 'bybit-main', account_id)
    other = snapshot(vault, source, method='adapter', connection='bybit-other', account='另一个 Bybit 账户', partition='fund')
    adapter_connection(vault, 'bybit-other', vault.get('snapshot', other)['account_id'])
    original = vault.get('snapshot', ids[0])
    file = save_snapshot(vault, Snapshot.model_validate({**original, 'connection_id': None,
        'as_of': '2025-01-01T00:00:00Z', 'source_hash': 'synthetic-file'}))['id']
    vault.put('adapter', 'org.folio.bybit.accounts', {'id': 'org.folio.bybit.accounts', 'manifest': {'name': 'Bybit 合成包'}})
    vault.put('adapter_document', 'document-main', {'id': 'document-main', 'snapshot_id': ids[0]})
    vault.put('import_run', 'main-run', {'connection_id': 'bybit-main'})
    vault.put('import_run', 'other-run', {'connection_id': 'bybit-other'})
    vault.put('import_gap', 'main-gap', {'connection_id': 'bybit-main'})
    plan = preview(client, connection_id='bybit-main')
    assert plan['count'] == 4 and 'Bybit' in plan['connection_name']
    assert [s['id'] for s in plan['remaining']] == [file]
    remove(client, connection_id='bybit-main')
    assert {s['id'] for s in vault.all('snapshot')} == {file, other}
    assert vault.get('adapter', 'org.folio.bybit.accounts')
    for kind, key in [('adapter_connection', 'bybit-main'), ('secret', 'adapter:bybit-main'), ('adapter_job', 'bybit-main'),
                      ('adapter_document', 'document-main'), ('import_run', 'main-run'), ('import_gap', 'main-gap')]:
        assert vault.get(kind, key) is None, kind
    assert vault.get('adapter_connection', 'bybit-other') and vault.get('secret', 'adapter:bybit-other')
    assert vault.get('import_run', 'other-run')
    assert vault.get('account', account_id)['fingerprint'] == 'synthetic-identity'


def test_empty_adapter_account_releases_imported_identity_and_allows_reconfiguration(setup):
    vault, _, client = setup
    ident = snapshot(vault, 'custom.org.folio.bybit.accounts', connection='bybit-main', partition='fund')
    account_id = vault.get('snapshot', ident)['account_id']
    adapter_connection(vault, 'bybit-main', account_id)
    remove(client, connection_id='bybit-main')
    assert not vault.all('snapshot')
    assert vault.get('account', account_id)['name'] == '合成账户'
    assert 'fingerprint' not in vault.get('account', account_id)


@pytest.mark.parametrize('target', [{'builtin': 'binance'}, {'builtin': 'licaitong_web'}, {'connection_id': 'bybit-empty'}])
def test_credential_only_connections_can_be_deleted_and_credential_changes_invalidate_preview(setup, target):
    vault, _, client = setup
    if target.get('connection_id'):
        vault.put('account', 'empty', {'id': 'empty', 'name': '空账户', 'platform_id': 'synthetic', 'partitions': ['fund']})
        adapter_connection(vault, 'bybit-empty', 'empty')
        secret_key = 'adapter:bybit-empty'
    else:
        secret_key = target['builtin']
        vault.put('secret', secret_key, {'api_key': 'SYNTHETIC-KEY', 'account_id': 'empty'} if secret_key == 'binance' else {'storage': {}, 'account': '空账户', 'account_id': 'empty'})
    plan = preview(client, **target)
    assert plan['count'] == 0
    old = vault.get('secret', secret_key)
    vault.put('secret', secret_key, {**old, 'revision': 'changed-only-credential'})
    response = client.post('/api/imports/remove', json={**target, 'revision': plan['revision']})
    assert response.status_code == 409 and vault.get('secret', secret_key)
    remove(client, **target)
    assert vault.get('secret', secret_key) is None


def test_disconnected_and_missing_adapter_connections_remain_manageable(setup):
    vault, _, client = setup
    ident = snapshot(vault, 'custom.org.folio.bybit.accounts', connection='old-connection', partition='fund')
    groups = client.get('/api/imports').json()['connections']
    group = next(g for g in groups if g['target'] == {'connection_id': 'old-connection'})
    assert not group['connected'] and group['count'] == 1
    remove(client, connection_id='old-connection')
    assert vault.get('snapshot', ident) is None
    assert vault.get('config', 'old-connection') is None
    assert vault.get('job', 'old-connection') is None


def test_binance_cleanup_waits_for_market_and_adapter_cleanup_waits_for_acquisition(setup):
    vault, engine, client = setup
    snapshot(vault, 'binance_spot')
    plan = preview(client, builtin='binance')
    engine.market.running = True
    try:
        response = client.post('/api/imports/remove', json={'builtin': 'binance', 'revision': plan['revision']})
        assert response.status_code == 409 and vault.all('snapshot')
    finally:
        engine.market.running = False


def test_bulk_failure_rolls_back_credentials_connection_and_data(setup, monkeypatch):
    vault, _, client = setup
    ident = snapshot(vault, 'custom.org.folio.bybit.accounts', connection='bybit-main', partition='fund')
    adapter_connection(vault, 'bybit-main', vault.get('snapshot', ident)['account_id'])
    plan = preview(client, connection_id='bybit-main')
    before = vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    def fail(*args): raise RuntimeError('synthetic failure')
    monkeypatch.setattr('backend.import_management.record_observation', fail)
    with pytest.raises(RuntimeError):
        client.post('/api/imports/remove', json={'connection_id': 'bybit-main', 'revision': plan['revision']})
    assert vault.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall() == before


def test_cannot_mix_or_spoof_builtin_and_adapter_targets(setup):
    _, _, client = setup
    for target in ({'desktop': True, 'builtin': 'binance'}, {'connection_id': 'binance'},
                   {'builtin': 'unknown'}, {'snapshot_id': 'test', 'connection_id': 'test'}):
        assert client.post('/api/imports/removal-preview', json=target).status_code == 422
    assert client.post('/api/imports/removal-preview', json={'connection_id': 'nonexistent'}).status_code == 404


def test_bybit_package_cleanup_rejects_old_preview_and_can_import_again(installed):
    from backend.adapters.package import AdapterError
    from backend.adapters.schema import ConnectionBody
    from backend.import_management import RemovalTarget, RemovalBody, removal_plan, remove_imports
    from tests.test_bybit_accounts import configure, policy
    service, connection, _, install = installed
    vault = service.vault
    install(True)
    mapping = {s: s for s in policy()['scopes']}
    configure(service, connection, mapping)
    service.commit(service.preview_api(connection['id'])['preview_id'])
    service.run(connection['id'])
    assert len(vault.all('current')) == 4
    configure(service, connection, {'fund': 'fund'})
    pending = service.preview_api(connection['id'])
    target = RemovalTarget(connection_id=connection['id'])
    with vault.transaction():
        plan = removal_plan(vault, target)[0]
        assert plan['count'] >= 5
        remove_imports(vault, RemovalBody(**target.model_dump(), revision=plan['revision']))
    assert not vault.all('snapshot') and not vault.all('current') and not vault.all('adapter_document')
    assert not service.run(connection['id'], scheduled=True)
    with pytest.raises(AdapterError, match='连接或账户已变化'):
        service.commit(pending['preview_id'])
    assert not vault.all('snapshot')
    new = service.configure(ConnectionBody(adapter_id=connection['adapter_id'], account_id=connection['account_id'],
                                          kind='api', partition_map=mapping))
    vault.put('secret', 'adapter:' + new['id'], {'api_key': 'synthetic', 'api_secret': 'synthetic'})
    service.commit(service.preview_api(new['id'])['preview_id'])
    assert len(vault.all('current')) == 4


def test_removing_last_manual_baseline_does_not_promote_api_reconstruction(setup):
    vault, _, client = setup
    ident = snapshot(vault, 'binance_stocks', method='manual')
    vault.put('baseline', 'stocks', vault.get('snapshot', ident))
    api = snapshot(vault, 'binance_stocks', method='reconstructed', at='2026-02-01T00:00:00Z')
    remove(client, snapshot_id=ident)
    assert vault.get('baseline', 'stocks') is None
    assert vault.get('snapshot', api)


def test_single_binance_wallet_removal_pauses_cost_job_that_can_refresh_it(setup):
    vault, engine, client = setup
    ident = snapshot(vault, 'binance_spot')
    vault.put('config', 'binance_costs', {'schedule': Schedule(mode='interval').model_dump()})
    remove(client, snapshot_id=ident)
    assert vault.get('config', 'binance_costs')['schedule']['mode'] == 'off'
    with pytest.raises(LegacyConnectorRetired):engine.trigger('binance_costs', scheduled=True)


def test_adapter_cleanup_also_pauses_native_jobs_for_the_same_account_partition(setup):
    vault, _, client = setup
    native = snapshot(vault, 'binance_spot')
    original = vault.get('snapshot', native)
    adapter_connection(vault, 'shared-account', original['account_id'], adapter_id='org.folio.binance')
    save_snapshot(vault, Snapshot.model_validate({**original, 'connection_id': 'shared-account',
        'source_hash': 'synthetic-adapter', 'as_of': '2026-02-01T00:00:00Z'}))
    for source in ('binance_spot', 'binance_costs'):
        vault.put('config', source, {'schedule': Schedule(mode='interval').model_dump()})
    vault.put('secret', 'binance', {'api_key': 'SYNTHETIC-KEY', 'api_secret': 'SYNTHETIC-SECRET'})
    remove(client, connection_id='shared-account')
    assert vault.get('snapshot', native) and vault.get('secret', 'binance')
    for source in ('binance_spot', 'binance_costs'):
        assert vault.get('config', source)['schedule']['mode'] == 'off'
