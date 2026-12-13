from decimal import Decimal as D
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.backup import export_backup, restore_backup
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault
from backend.licaitong_web import parse_page, snapshot
from tests.test_licaitong_web import page


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'p'*32)


def stock(vault, day=1, quantity='0.3713', account='Test'):
    save_snapshot(vault, Snapshot(source='usmart', account=account,
        as_of=f'2026-10-{day:02d}T00:00:00Z', holdings=[Holding(symbol='SYNTH', name='SYNTH',
        category='stock', quantity=quantity, currency='USD', value='92.44')]))


def getrow(client, symbol='SYNTH'):
    return next(h for h in client.get('/api/dashboard?base=USD').json()['holdings'] if h['symbol']==symbol)


def headers(client):
    return {'X-Folio-Token':client.get('/api/bootstrap').json()['token']}


def test_quick_cost_cannot_replace_a_newer_review_of_the_same_snapshot(vault):
    stock(vault, quantity='10')
    with TestClient(create_app(vault, run_scheduler=False)) as client:
        auth = headers(client)
        first = getrow(client)
        endpoint = '/api/holdings/' + first['id'] + '/cost'
        client.post(endpoint, headers=auth, json={'snapshot_id': first['snapshot_id'], 'cost': '20'}).raise_for_status()
        stock(vault, day=2, quantity='12')
        changed = getrow(client)
        request = {'snapshot_id': changed['snapshot_id'], 'previous_cost_at': changed['pnl_manual']['at']}
        client.post(endpoint, headers=auth, json={**request, 'cost': '24'}).raise_for_status()
        assert client.post(endpoint, headers=auth, json={**request, 'cost': '26'}).status_code == 409
        assert D(getrow(client)['cost']) == 24


def test_manual_amount_survives_sync_quotes_and_classification_then_can_resume(vault):
    parsed = parse_page(page())
    save_snapshot(vault, snapshot(parsed, 'Test', at='2026-10-01T00:00:00Z'))
    vault.put('settings', 'fx', {'rates':{'USD':'1','CNY':'7'},'as_of':'2026-10-01'})
    with TestClient(create_app(vault, run_scheduler=False)) as c:
        auth=headers(c); r=getrow(c,'000002'); path='/api/holdings/'+r['id']+'/profit'
        assert r['pnl_source']=='platform' and r['pnl_amount']=='-50.00'
        assert c.post(path,headers=auth,json={'snapshot_id':r['snapshot_id'],'amount':'64.25'}).status_code==200
        parsed['reported_returns']['000002']['cumulative']='999.00'
        save_snapshot(vault,snapshot(parsed,'Test',at='2026-10-02T00:00:00Z'))
        r=getrow(c,'000002')
        assert r['pnl_amount']=='64.25' and r['pnl_source']=='manual'
        assert abs(D(r['unrealized'])-D('64.25')/7)<D('0.00000001')
        assert D(r['unrealized_percent'])==D('64.25')/(D(r['value'])-D('64.25'))*100
        assert c.post('/api/holdings/'+r['id'],headers=auth,json={'snapshot_id':r['snapshot_id'],'category':'equity_fund','risk':'high','cost_action':'keep'}).status_code==200
        assert getrow(c,'000002')['pnl_amount']=='64.25'
        assert c.post(path,headers=auth,json={'snapshot_id':r['snapshot_id'],'mode':'auto'}).status_code==200
        assert getrow(c,'000002')['pnl_amount']=='999.00'


def test_manual_unit_cost_survives_usmart_snapshots_and_flags_quantity_change(vault):
    stock(vault)
    with TestClient(create_app(vault,run_scheduler=False)) as c:
        auth=headers(c);r=getrow(c)
        assert c.post('/api/holdings/'+r['id']+'/cost',headers=auth,json={'snapshot_id':r['snapshot_id'],'cost':'217.456','cost_mode':'unit'}).status_code==200
        r=getrow(c)
        assert D(r['cost'])==D('80.7414128') and r['unit_cost']=='217.456'
        assert r['pnl_source']=='manual_cost' and not r['pnl_rate_estimated']
        assert D(r['unrealized'])==D('11.6985872')
        stock(vault,2)
        assert getrow(c)['unit_cost']=='217.456' and not getrow(c)['pnl_needs_review']
        stock(vault,3,quantity='0.5')
        r=getrow(c)
        assert r['unit_cost']=='217.456' and D(r['cost'])==D('108.7280')
        assert r['pnl_needs_review']
        stock(vault,3,account='Other')
        other=next(h for h in dashboard(vault)['holdings'] if h['account']!=r['account'])
        assert other['cost'] is None and other['pnl_manual'] is None


def test_manual_gain_zero_missing_fx_and_invalid_rate(vault):
    save_snapshot(vault,snapshot(parse_page(page()),'Test'))
    with TestClient(create_app(vault,run_scheduler=False)) as c:
        auth=headers(c);r=getrow(c,'000002');path='/api/holdings/'+r['id']+'/profit'
        for amount,pct in [('0','0'),('1000',None),('1001',None)]:
            assert c.post(path,headers=auth,json={'snapshot_id':r['snapshot_id'],'amount':amount}).status_code==200
            changed=getrow(c,'000002')
            assert changed['unrealized'] is None  # CNY amount still visible without FX.
            assert changed['pnl_amount']==amount
            assert (D(changed['unrealized_percent']) if changed['unrealized_percent'] is not None else None)==(D(pct) if pct is not None else None)
        before=vault.get('pnl_override',r['id'])
        for body,code in [({'snapshot_id':'stale','amount':'1'},409),({'snapshot_id':r['snapshot_id'],'amount':'NaN'},422),({'snapshot_id':r['snapshot_id'],'amount':None},422)]:
            assert c.post(path,headers=auth,json=body).status_code==code
        assert c.post(path,json={'snapshot_id':r['snapshot_id'],'amount':'1'}).status_code==403
        assert vault.get('pnl_override',r['id'])==before


def test_encrypted_backup_preserves_manual_profit(vault,tmp_path):
    stock(vault)
    with TestClient(create_app(vault,run_scheduler=False)) as c:
        auth=headers(c);r=getrow(c)
        assert c.post('/api/holdings/'+r['id']+'/profit',headers=auth,json={'snapshot_id':r['snapshot_id'],'amount':'-7.25'}).status_code==200
    data=export_backup(vault,'synthetic-password-long')
    restored=Vault(tmp_path/'restored',test_key=b'r'*32)
    restore_backup(restored,data,'synthetic-password-long')
    stock(restored,2)
    assert dashboard(restored)['holdings'][0]['unrealized']=='-7.25'
    assert len(restored.all('pnl_override_history'))==1


def test_unified_profit_is_not_counted_twice(vault):
    save_snapshot(vault,snapshot(parse_page(page()),'Test'))
    state=dashboard(vault,'CNY')
    assert D(state['pnl']['unrealized'])==D('-47.44')
    assert state['cost_pnl']['unrealized'] is None
    assert all(h['cost'] is None for h in state['holdings'])
