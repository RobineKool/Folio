from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path, test_key=b'p'*32)


def add(vault, **kwargs):
    values = dict(symbol='TEST', name='Test', category='stock', quantity='2', currency='USD', value='120', cost='100')
    values.update(kwargs)
    save_snapshot(vault, Snapshot(source='manual', account='test', as_of='2026-09-24T00:00:00Z', holdings=[Holding(**values)]))


@pytest.mark.parametrize('cost,value,gain,pct', [('100','120','20','20'),('100','80','-20','-20'),('100','100','0','0'),('0','120','120',None),(None,'120',None,None),('100',None,None,None)])
def test_per_holding_pnl_and_zero_unknown_cost(vault,cost,value,gain,pct):
    add(vault,cost=cost,value=value)
    row = dashboard(vault)['holdings'][0]
    assert row['unrealized'] == gain
    assert (Decimal(row['unrealized_percent']) if row['unrealized_percent'] is not None else None) == (Decimal(pct) if pct is not None else None)
    assert row['cost_source'] == ('unknown' if cost is None else 'imported')
    assert row['unit_cost'] == (str(Decimal(cost)/2) if cost is not None else None)


def test_pnl_currency_and_missing_fx(vault):
    add(vault)
    assert dashboard(vault,'CNY')['holdings'][0]['unrealized_percent'] is None
    vault.put('settings','fx',{'rates':{'USD':'1','CNY':'7'},'as_of':'2026-09-24'})
    row=dashboard(vault,'CNY')['holdings'][0]
    assert row['base_cost']=='700' and row['unrealized']=='140'
    assert Decimal(row['unrealized_percent'])==20 and row['cost']=='100'


def test_unit_cost_entry_uses_exact_quantity_and_snapshot_guard(vault):
    add(vault,quantity='0.00345678',cost=None)
    with TestClient(create_app(vault,run_scheduler=False)) as client:
        headers={'X-Folio-Token':client.get('/api/bootstrap').json()['token']}
        row=client.get('/api/dashboard').json()['holdings'][0]
        body={'snapshot_id':row['snapshot_id'],'category':'crypto','risk':'high','cost':'65000.123456','cost_mode':'unit'}
        assert client.post('/api/holdings/'+row['id'],headers=headers,json=body).status_code==200
        result=client.get('/api/dashboard').json()['holdings'][0]
        assert Decimal(result['cost'])==Decimal('65000.123456')*Decimal('0.00345678')
        assert result['unit_cost']=='65000.123456' and result['cost_source']=='manual'
        body['snapshot_id']='outdated'
        assert client.post('/api/holdings/'+row['id'],headers=headers,json=body).status_code==409
        assert client.get('/api/dashboard').json()['holdings'][0]['cost']==result['cost']
