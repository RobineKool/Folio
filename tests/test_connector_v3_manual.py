"""Ordinary manual/CSV entries and signed source scopes share one current view."""
import copy
from decimal import Decimal

from fastapi.testclient import TestClient
import pytest

from backend.app import create_app
from backend.backup import export_backup, restore_backup
from backend.portfolio import latest_snapshots, save_snapshot, holding_id
from backend.vault import Vault
from backend.connector_v3.service import ConnectionBody
from tests.test_connector_v3_coverage import connection, desktop_snapshot
from tests.test_connector_v3_usmart_statement import installed, package, fast_wasm, pdf, statement_text


@pytest.fixture
def web(installed):
    service, _, _ = installed
    with TestClient(create_app(service.vault, run_scheduler=False)) as client:
        client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
        yield client


def manual(client, installed, *, partition='desktop_usd_cash', holdings=None, at='2026-09-10T00:00:00Z'):
    _, account, _ = installed
    return client.post('/api/import/manual', json={'source': 'manual', 'account': 'ignored display name',
        'account_id': account, 'partition_id': partition, 'as_of': at,
        'holdings': holdings if holdings is not None else [dict(symbol='CASH.USD',name='Synthetic cash',
            category='cash',currency='USD',quantity='25',price='1')]})


def commit(client, preview):
    assert preview.status_code == 200, preview.text
    return client.post('/api/import/commit/' + preview.json()['preview_id'], json={})


def test_manual_cash_replaces_only_its_declared_unit_and_later_statement_can_refresh(installed, web):
    service, _, _ = installed
    key = connection(installed, 'file')
    service.commit(service.preview(key, data=pdf(statement_text()))['preview_id'])
    original = copy.deepcopy(service.vault.all('snapshot'))
    preview = manual(web, installed)
    assert preview.json()['snapshot']['summary']['manual_coverage']['label'] == '美元现金'
    assert '完整持仓' in preview.json()['snapshot']['warnings'][-1]
    assert service.vault.all('snapshot') == original
    assert commit(web, preview).status_code == 200
    rows = latest_snapshots(service.vault)
    assert {h['symbol'] for s in rows for h in s['holdings']} == {'AAA','BBB','ROUNDING.USD','CASH.USD'}
    assert sum(Decimal(h['value']) for s in rows for h in s['holdings']) == Decimal('125.01')
    assert all(service.vault.get('snapshot', s['id']) == s for s in original)
    service.commit(service.preview(key, data=pdf(statement_text().replace('2026-09-08','2026-09-11')))['preview_id'])
    assert len(latest_snapshots(service.vault)) == 1
    assert latest_snapshots(service.vault)[0]['summary']['totals'] == {'USD':'150.01'}


def test_csv_initial_scope_preserves_alias_ids_and_survives_missing_package_restore(installed, web, tmp_path):
    service, account, _ = installed
    data = b'symbol,name,category,currency,quantity,value\nAAA,Synthetic,stock,USD,1,80\n'
    result = web.post('/api/import/csv', files={'file':('synthetic.csv',data,'text/csv')}, data={
        'source':'manual','account':'ignored','account_id':account,'partition_id':'desktop_us_equities',
        'as_of':'2026-09-10T00:00:00Z'})
    assert commit(web,result).status_code == 200
    manual_snapshot = latest_snapshots(service.vault)[0]
    assert manual_snapshot['method']=='manual' and manual_snapshot['adapter'] is None
    assert manual_snapshot['holdings'][0]['market']=='us_stock'
    assert not service.connections()
    assert not service.vault.all('secret')
    next_snapshot = desktop_snapshot(installed,'desktop_us_equities',as_of='2026-09-11T00:00:00Z',symbol='AAA')
    assert holding_id(manual_snapshot,manual_snapshot['holdings'][0]) == holding_id(
        next_snapshot.model_dump(mode='json'),next_snapshot.holdings[0].model_dump(mode='json'))
    save_snapshot(service.vault,next_snapshot)
    restored = Vault(tmp_path/'restore',test_key=b'r'*32)
    try:
        restore_backup(restored,export_backup(service.vault,'synthetic-manual-password'),'synthetic-manual-password')
        assert not restored.all('connector_blob')
        assert len(latest_snapshots(restored))==1
        assert latest_snapshots(restored)[0]['holdings'][0]['value']=='80'
    finally:
        restored.db.close()


def test_empty_manual_scope_clears_only_cash_and_can_be_resynced(installed, web):
    service, _, _ = installed
    key=connection(installed,'file')
    service.commit(service.preview(key,data=pdf(statement_text()))['preview_id'])
    assert commit(web,manual(web,installed,holdings=[])).status_code==200
    assert {h['symbol'] for s in latest_snapshots(service.vault) for h in s['holdings']}=={'AAA','BBB','ROUNDING.USD'}
    service.commit(service.preview(key,data=pdf(statement_text().replace('2026-09-08','2026-09-11')))['preview_id'])
    assert any(h['symbol']=='CASH.USD' for s in latest_snapshots(service.vault) for h in s['holdings'])


def test_manual_preview_is_rechecked_after_connection_mapping_change(installed, web):
    service, _, _=installed
    result=manual(web,installed)
    key=connection(installed,'file')
    # A later mapping can make this physical partition a different scope.
    c=service.connection(key)
    c['partition_map']={'holdings':'desktop_usd_cash'}
    service.vault.put('connector_connection',key,c)
    before=service.vault.all('snapshot')
    response=commit(web,result)
    assert response.status_code==409
    assert '持仓范围已变化' in response.json()['detail']
    assert service.vault.all('snapshot')==before


def test_manual_entry_retains_partition_specific_migration_holding_id(installed, web):
    service, account, _=installed
    metadata=service.vault.get('account',account)
    metadata.update(legacy_source='usmart',legacy_account='synthetic legacy',
        connector_holding_ids_by_partition={'holdings':{'us_stock:AAA':'retained-cost-id'}})
    service.vault.put('account',account,metadata)
    preview=manual(web,installed,partition='desktop_us_equities',holdings=[dict(
        symbol='AAA',name='Synthetic stock',category='stock',currency='USD',quantity='1',value='80')])
    assert commit(web,preview).status_code==200
    snap=latest_snapshots(service.vault)[0]
    assert holding_id(snap,snap['holdings'][0])=='retained-cost-id'
    assert snap['method']=='manual' and snap['adapter'] is None
    assert 'legacy_identity' not in snap


def test_uninstall_after_manual_preview_preserves_history_and_requires_package_again(installed, web):
    service, _, record=installed
    assert commit(web,manual(web,installed,at='2026-09-09T00:00:00Z')).status_code==200
    pending=manual(web,installed)
    original=copy.deepcopy(service.vault.all('snapshot'))
    current=copy.deepcopy(latest_snapshots(service.vault))
    metadata=service.vault.get('connector_package',record['id'])
    service.action(record['id'],'uninstall',metadata['revision'])
    response=commit(web,pending)
    assert response.status_code==400 and 'CONNECTOR_NOT_FOUND' in response.text
    assert service.vault.all('snapshot')==original
    assert latest_snapshots(service.vault)==current
    assert manual(web,installed).status_code==400


def test_manual_entry_does_not_reclassify_older_unidentified_history(installed, web):
    service, _, _=installed
    snap=desktop_snapshot(installed,'desktop_usd_cash',as_of='2026-09-01T00:00:00Z')
    snap.adapter=None;snap.method='manual';snap.summary={}
    save_snapshot(service.vault,snap)
    original=copy.deepcopy(service.vault.all('snapshot'))
    result=manual(web,installed)
    assert commit(web,result).status_code==200
    assert service.vault.get('snapshot',original[0]['id'])==original[0]
    assert not original[0]['summary']


def test_account_display_uses_local_platform_name_and_signed_scope_labels_without_rewriting_account(installed, web):
    service, account, record=installed
    original=copy.deepcopy(service.vault.get('account',account))
    platform=service.vault.get('platform',record['id'])
    platform['name']='合成重命名平台'
    service.vault.put('platform',record['id'],platform)
    result=next(a for a in web.get('/api/accounts').json() if a['id']==account)
    assert result['platform_name']=='合成重命名平台'
    assert result['partition_labels']=={'desktop_us_equities':'美股及碎股',
        'desktop_usd_cash':'美元现金','holdings':'日结单完整资产'}
    assert service.vault.get('account',account)==original


def test_mapped_partition_display_is_account_specific_and_survives_missing_package(installed, web):
    service, account, record=installed
    other=service.create_account(record['id'],'另一合成账户')['id']
    for target,scope,method in ((account,'desktop_usd_cash','desktop_cash'),(other,'desktop_us_equities','desktop_stocks')):
        metadata=service.vault.get('account',target)
        metadata['partitions'].append('local_head')
        service.vault.put('account',target,metadata)
        service.configure(ConnectionBody(adapter_id=record['id'],account_id=target,method=method,scopes=[scope],
            partition_map={scope:'local_head'},desktop_navigation=True,
            accepted_digest=record['active'],accepted_permissions=record['permissions']))
    def labels():return {a['id']:a['partition_labels']['local_head'] for a in web.get('/api/accounts').json()}
    assert labels()=={account:'美元现金',other:'美股及碎股'}
    metadata=service.vault.get('connector_package',record['id'])
    service.action(record['id'],'uninstall',metadata['revision'])
    assert not service.vault.all('connector_blob')
    assert labels()=={account:'美元现金',other:'美股及碎股'}
