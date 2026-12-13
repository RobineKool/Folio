from decimal import Decimal
import pytest
from fastapi.testclient import TestClient
from backend.app import create_app, Engine
from backend.asset_visibility import VisibilityChange, change_visibility, inventory, restore_import, restore_scopes
from backend.models import Holding, Snapshot
from backend.portfolio import save_snapshot, dashboard, latest_snapshots
from backend.vault import Vault


@pytest.fixture
def vault(tmp_path):
    v = Vault(tmp_path, test_key=b'V' * 32)
    yield v
    v.db.close()


def snap(day=1, source='manual', account='Test', holdings=None, **kwargs):
    return Snapshot(source=source, account=account, as_of=f'2026-09-{day:02d}T00:00:00+00:00',
        holdings=holdings or [Holding(symbol='A', name='Asset A', currency='USD', quantity=1, value=100, cost=80, category='stock'),
                             Holding(symbol='B', name='Asset B', currency='USD', quantity=2, value=50)], **kwargs)


def remove_first(vault):
    row = dashboard(vault)['holdings'][0]
    change_visibility(vault, VisibilityChange(action='remove', holdings=[{'id': row['id'], 'snapshot_id': row['snapshot_id']}]))
    return row


def test_remove_persists_across_sync_without_mutating_snapshots_or_costs(vault):
    save_snapshot(vault, snap())
    row = remove_first(vault)
    assert dashboard(vault)['gross'] == '50'
    assert dashboard(vault)['pnl']['unrealized'] is None
    assert len(latest_snapshots(vault)[0]['holdings']) == 2
    save_snapshot(vault, snap(day=2))
    assert [h['symbol'] for h in dashboard(vault)['holdings']] == ['B']
    assert inventory(vault)[0]['holdings'][0]['removed']
    current = latest_snapshots(vault)[0]
    change_visibility(vault, VisibilityChange(action='restore', holdings=[{'id': row['id'], 'snapshot_id': current['id']}]))
    assert dashboard(vault)['gross'] == '150'
    assert len(vault.all('snapshot')) == 2


def test_platform_removes_all_accounts_and_debt_but_not_other_platforms(vault):
    save_snapshot(vault, snap(liabilities={'USD':20}))
    save_snapshot(vault, snap(account='Second'))
    save_snapshot(vault, snap(source='usmart',account='Broker'))
    change_visibility(vault, VisibilityChange(action='remove', platforms=['manual']))
    state = dashboard(vault)
    assert state['gross'] == '150' and state['liabilities'] == '0'
    assert len(state['sources']) == 1
    change_visibility(vault, VisibilityChange(action='restore', platforms=['manual']))
    assert dashboard(vault)['net'] == '430'


def test_old_import_does_not_restore_and_current_duplicate_can_restore(vault):
    save_snapshot(vault, snap(day=2))
    remove_first(vault)
    restore_import(vault, save_snapshot(vault, snap(day=1)))
    assert dashboard(vault)['gross'] == '50'
    restore_import(vault, save_snapshot(vault, snap(day=2)))
    assert dashboard(vault)['gross'] == '150'


def test_restore_does_not_undo_removal_during_sync(vault):
    save_snapshot(vault, snap())
    remove_first(vault)
    restore_scopes(vault, latest_snapshots(vault), before='2020-01-01T00:00:00+00:00')
    assert dashboard(vault)['gross'] == '50'
    restore_scopes(vault, latest_snapshots(vault))
    assert dashboard(vault)['gross'] == '150'


def test_api_rejects_stale_selection_atomically_and_requires_token(vault):
    app = create_app(vault,run_scheduler=False)
    save_snapshot(vault, snap())
    rows=dashboard(vault)['holdings']
    with TestClient(app) as client:
        headers={'X-Folio-Token': client.get('/api/bootstrap').json()['token']}
        body={'action':'remove','holdings':[{'id':r['id'],'snapshot_id':r['snapshot_id']} for r in rows]}
        assert client.post('/api/assets/visibility',json=body).status_code==403
        save_snapshot(vault,snap(day=2))
        assert client.post('/api/assets/visibility',json=body,headers=headers).status_code==409
        assert dashboard(vault)['gross']=='150'
        assert client.post('/api/assets/visibility',json={'action':'remove','platforms':['manual']},headers=headers).status_code==200
        assert dashboard(vault)['gross']=='0'
        assert client.get('/api/assets/manage').json()[0]['removed']


def test_removed_earn_does_not_resurrect_its_receipt(vault):
    summary={'connection_ref':'synthetic','flexible_amounts':{'BTC':'1'}}
    save_snapshot(vault,snap(source='binance_spot',account='Binance',method='api',summary=summary,
        holdings=[Holding(symbol='LDBTC',name='Receipt',currency='USD',quantity=1,value=100)]))
    save_snapshot(vault,snap(source='binance_earn',account='Binance',method='api',summary=summary,
        holdings=[Holding(symbol='BTC',name='Bitcoin',currency='USD',quantity=1,value=100)]))
    row=next(h for h in dashboard(vault)['holdings'] if h['symbol']=='BTC')
    change_visibility(vault,VisibilityChange(action='remove',holdings=[{'id':row['id'],'snapshot_id':row['snapshot_id']}]))
    assert dashboard(vault)['gross']=='0'
    assert dashboard(vault)['holdings'][0]['hidden_by_default']


def test_partial_restore_from_platform_keeps_other_assets_and_debt_out(vault):
    save_snapshot(vault,snap(liabilities={'USD':20}))
    change_visibility(vault,VisibilityChange(action='remove',platforms=['manual']))
    scope=inventory(vault)[0]
    change_visibility(vault,VisibilityChange(action='restore',holdings=[{'id':scope['holdings'][0]['id'],'snapshot_id':scope['snapshot_id']}]))
    assert dashboard(vault)['gross']=='100'
    assert dashboard(vault)['liabilities']=='0'


def test_retired_mail_entry_preserves_hidden_holdings_and_history(vault):
    from backend.legacy_connectors import LegacyConnectorRetired
    engine=Engine(vault)
    save_snapshot(vault,snap(source='usmart',account='Verified'))
    remove_first(vault)
    history=vault.all('snapshot');exclusions=vault.all('asset_exclusion')
    for manual in (False,True):
        with pytest.raises(LegacyConnectorRetired):engine.run('usmart_mail',manual=manual)
        assert dashboard(vault)['gross']=='50'
        assert vault.all('snapshot')==history and vault.all('asset_exclusion')==exclusions


def test_backup_preserves_exclusions(vault,tmp_path):
    from backend.backup import export_backup,restore_backup
    save_snapshot(vault,snap())
    remove_first(vault)
    data=export_backup(vault,'synthetic-passphrase')
    other=Vault(tmp_path/'restored',test_key=b'R'*32)
    try:
        restore_backup(other,data,'synthetic-passphrase')
        assert dashboard(other)['gross']=='50'
        change_visibility(other,VisibilityChange(action='restore',platforms=['manual']))
        assert dashboard(other)['gross']=='150'
    finally:other.db.close()
