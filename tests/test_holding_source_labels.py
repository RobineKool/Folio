"""Same instrument in distinct inventories stays distinct and readable."""
from backend.identities import partition_label
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.vault import Vault


def test_source_labels_do_not_merge_balances_or_change_holding_identity(tmp_path):
    vault = Vault(tmp_path, test_key=b'L' * 32)
    platform = 'example.inventory'
    manifest = {'scopes': {'fund': {'label': '资金账户'}, 'earn': {'label': '活期理财'}}}
    vault.put('connector_package', platform, {'id': platform, 'manifest': manifest})
    vault.put('account', 'local', {'id': 'local', 'platform_id': platform, 'name': '我的测试账户', 'partitions': ['fund', 'earn']})
    try:
        for scope, amount in [('fund', '10'), ('earn', '20')]:
            save_snapshot(vault, Snapshot(source='custom.' + platform, platform_id=platform, account_id='local',
                account='opaque-source-id', partition_id=scope, method='connector', as_of='2026-10-28T00:00:00Z',
                holdings=[Holding(symbol='USDT', name='USDT', category='stablecoin', currency='USD', quantity=amount, value=amount)],
                summary={'connector_scope': scope}))
        first = dashboard(vault)
        assert first['gross'] == '30'
        assert len(first['holdings']) == 2
        assert {h['partition_label'] for h in first['holdings']} == {'资金账户', '活期理财'}
        assert {h['account'] for h in first['holdings']} == {'我的测试账户'}
        assert {h['account_id'] for h in first['holdings']} == {'local'}
        assert {h['partition_id'] for h in first['holdings']} == {'fund', 'earn'}
        assert len({h['id'] for h in first['holdings']}) == 2
        manifest['scopes']['fund']['label'] = '资金钱包（改名）'
        vault.put('connector_package', platform, {'id': platform, 'manifest': manifest})
        later = dashboard(vault)
        assert {h['id'] for h in first['holdings']} == {h['id'] for h in later['holdings']}
        assert later['gross'] == first['gross']
    finally:
        vault.db.close()


def test_saved_source_and_manual_labels_survive_package_uninstall_and_partition_mapping():
    snap = {'partition_id': 'physical-wallet-1', 'summary': {'connector_scope': 'fund', 'connector_scope_label': '资金账户'}}
    assert partition_label(snap, {}) == '资金账户'
    assert partition_label({'partition_id': 'cash-1', 'summary': {'manual_coverage': {'label': '美元现金'}}}, {}) == '美元现金'
    assert partition_label({'partition_id': 'holdings'}, {}) == '完整持仓'
    assert partition_label({'partition_id': 'legacy-wallet'}, {}) == 'legacy-wallet'
