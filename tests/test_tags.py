"""Synthetic taxonomy and cost scenarios; no personal portfolio data."""
from copy import deepcopy
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.backup import export_backup, restore_backup
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.tags import Catalog
from backend.vault import Vault


def snap(source='dev.broker', day=1, quantity='2'):
    return Snapshot(source='custom.'+source, platform_id=source, account_id=source+'-account', method='connector', adapter={'protocol':3,'id':source}, account='test-account', as_of=f'2026-09-{day:02d}T00:00:00+08:00',
                    holdings=[Holding(symbol='MSFT', name='Test', category='stock', currency='USD', quantity=quantity, price='100', cost='150')])


@pytest.fixture
def api(tmp_path):
    v = Vault(tmp_path / 'original', test_key=b't' * 32)
    save_snapshot(v, snap())
    with TestClient(create_app(v, run_scheduler=False)) as c:
        headers = {'X-Folio-Token': c.get('/api/bootstrap').json()['token']}
        yield c, v, headers
    v.db.close()


def change(api, action, **kwargs):
    c, _, headers = api
    return c.post('/api/tags', json={'version': c.get('/api/tags').json()['version'], 'action': action, **kwargs}, headers=headers)


def setup_tags(api):
    result = change(api, 'create_group', name='Strategy', color='blue')
    assert result.status_code == 200
    group = result.json()['groups'][0]
    result = change(api, 'create_tag', group_id=group['id'], name='Long term')
    assert result.status_code == 200
    return result.json()['groups'][0]


def assign(api, row, ids, version=None):
    c, _, headers = api
    return c.post('/api/holdings/'+row['id']+'/tags', json={'version': version or c.get('/api/tags').json()['version'], 'tag_ids': ids}, headers=headers)


def test_tags_shared_across_platforms_survive_sync_without_financial_changes(api):
    c, v, _ = api
    g = setup_tags(api); tag = g['tags'][0]
    save_snapshot(v, snap('dev.exchange'))
    before = dashboard(v)
    assert assign(api, before['holdings'][0], [tag['id']]).status_code == 200
    after = dashboard(v)
    assert all(h['custom_tags'][0]['name'] == 'Long term' for h in after['holdings'])
    response = c.get('/api/dashboard').json()
    assert response['tag_catalog'] == c.get('/api/tags').json()
    assert response['holdings'][0]['custom_tags'] == after['holdings'][0]['custom_tags']
    for k in ('gross', 'net', 'pnl'):
        assert before[k] == after[k]
    assert not v.all('override')
    save_snapshot(v, snap(day=2, quantity='3'))
    assert all(h['custom_tags'][0]['id'] == tag['id'] for h in dashboard(v)['holdings'])
    assert c.get('/api/tags').json()['usage'][tag['id']] == 1


def test_edit_delete_and_clear_keep_references_consistent(api):
    c, v, _ = api; g = setup_tags(api); t = g['tags'][0]
    row = dashboard(v)['holdings'][0]
    assign(api, row, [t['id']])
    assert change(api, 'update_group', group_id=g['id'], name='Goals', color='violet').status_code == 200
    assert change(api, 'update_tag', group_id=g['id'], tag_id=t['id'], name='Retirement').status_code == 200
    current = dashboard(v)['holdings'][0]['custom_tags'][0]
    assert (current['group_name'], current['color'], current['name']) == ('Goals', 'violet', 'Retirement')
    assert assign(api, row, []).status_code == 200
    assert dashboard(v)['holdings'][0]['custom_tags'] == []
    assign(api, row, [t['id']])
    assert change(api, 'delete_tag', group_id=g['id'], tag_id=t['id']).status_code == 200
    assert dashboard(v)['holdings'][0]['custom_tags'] == []
    change(api, 'create_tag', group_id=g['id'], name='New')
    t = c.get('/api/tags').json()['groups'][0]['tags'][0]
    assign(api, row, [t['id']])
    assert change(api, 'delete_group', group_id=g['id']).status_code == 200
    assert c.get('/api/tags').json()['groups'] == []
    assert v.get('tag_catalog', 'main')['assignments'] == {}
    assert dashboard(v)['gross'] == '200'


def test_validation_conflicts_and_csrf_do_not_modify_catalog(api):
    c, v, headers = api; g = setup_tags(api)
    before = deepcopy(v.get('tag_catalog', 'main'))
    for name in (' ', 'Strategy', ' strategy '):
        assert change(api, 'create_group', name=name).status_code == 400
    assert change(api, 'create_tag', group_id=g['id'], name='long TERM').status_code == 400
    assert change(api, 'update_group', group_id=g['id'], name='Test', color='url(invalid)').status_code == 422
    assert c.post('/api/tags', json={'version':'initial', 'action':'create_group', 'name':'stale'}, headers=headers).status_code == 409
    assert c.post('/api/tags', json={'version':before['version'], 'action':'create_group', 'name':'csrf'}).status_code == 403
    row = dashboard(v)['holdings'][0]
    assert assign(api, row, ['0'*32]).status_code == 409
    assert assign(api, row, [g['tags'][0]['id']]*2).status_code == 409
    assert assign(api, row, [], version='initial').status_code == 409
    assert assign(api, {'id':'missing'}, []).status_code == 409
    assert v.get('tag_catalog', 'main') == before


def test_taxonomy_encrypted_backup_roundtrip_and_merge_preserves_existing(api, tmp_path):
    c, v, _ = api; g = setup_tags(api)
    assign(api, dashboard(v)['holdings'][0], [g['tags'][0]['id']])
    exported = export_backup(v, 'synthetic-long-password')
    restored = Vault(tmp_path / 'restored', test_key=b'r'*32)
    restore_backup(restored, exported, 'synthetic-long-password')
    assert restored.get('tag_catalog', 'main') == v.get('tag_catalog', 'main')
    assert dashboard(restored)['holdings'][0]['custom_tags'][0]['name'] == 'Long term'
    saved = v.get('tag_catalog', 'main');saved['groups'][0]['name'] = 'Local wins'
    restored.put('tag_catalog', 'main', saved)
    restore_backup(restored, exported, 'synthetic-long-password')
    assert restored.get('tag_catalog', 'main')['groups'][0]['name'] == 'Local wins'
    for data in (exported, (tmp_path / 'original' / 'portfolio.sqlite3').read_bytes()):
        assert b'Long term' not in data
    malformed = deepcopy(saved);malformed['assignments']['us:MSFT'] = ['nonexistent']
    with pytest.raises(ValueError):Catalog.model_validate(malformed)
    restored.db.close()


def test_cost_shortcut_preserves_classifications_tags_and_rejects_stale(api):
    c, v, headers = api; g = setup_tags(api)
    row = dashboard(v)['holdings'][0]
    v.put('override',row['id'], {'snapshot_id':row['snapshot_id'],'category':'stock','risk':'low','risk_mode':'manual','cost':'150','exposure':'other','liquidity':'investment'})
    assign(api,row,[g['tags'][0]['id']])
    before = dashboard(v)['holdings'][0]
    path = '/api/holdings/'+row['id']+'/cost'
    r=c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'60.123456789','cost_mode':'unit'},headers=headers)
    assert r.status_code == 200
    after=dashboard(v)['holdings'][0]
    assert Decimal(after['cost']) == Decimal('120.246913578')
    assert Decimal(after['unrealized']) == Decimal('79.753086422')
    for key in ('category','risk','risk_mode','exposure','liquidity','quantity','custom_tags'):
        assert before[key] == after[key]
    assert len(v.all('override_history')) == 1
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'9'*35,'cost_mode':'unit'},headers=headers).status_code == 400
    assert dashboard(v)['holdings'][0]['cost'] == after['cost']
    assert len(v.all('override_history')) == 1
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'-1'},headers=headers).status_code == 422
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'NaN'},headers=headers).status_code == 422
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'0'}).status_code == 403
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'0'},headers=headers).status_code == 200
    assert dashboard(v)['holdings'][0]['cost'] == '0'
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':None},headers=headers).status_code == 200
    assert dashboard(v)['holdings'][0]['cost'] is None
    save_snapshot(v,snap(day=2))
    assert c.post(path,json={'snapshot_id':row['snapshot_id'],'cost':'1'},headers=headers).status_code == 409


def test_cash_and_rounding_cannot_get_costs_or_rounding_tags(api):
    c,v,headers=api
    s=Snapshot(source='custom.dev.broker',platform_id='dev.broker',account_id='cash-account',method='connector',adapter={'id':'dev.broker','protocol':3},summary={'asset_table':{'adjustments':['ROUNDING.USD']}},account='cash',as_of='2026-09-01T00:00:00+08:00',holdings=[Holding(symbol='CASH.USD',name='Cash',category='cash',quantity=10,currency='USD'),Holding(symbol='ROUNDING.USD',name='Rounding',quantity=1,currency='USD',value='0.01')])
    save_snapshot(v,s)
    rows=[h for h in dashboard(v)['holdings'] if h['source']=='custom.dev.broker' and h['account']=='cash']
    assert {h['symbol'] for h in rows}=={'CASH.USD','ROUNDING.USD'}
    for h in rows:
        assert c.post('/api/holdings/'+h['id']+'/cost',json={'snapshot_id':h['snapshot_id'],'cost':'1'},headers=headers).status_code==400
        if h['symbol']=='ROUNDING.USD':
            assert h['row_kind']=='adjustment'
            assert assign(api,h,[]).status_code==409
