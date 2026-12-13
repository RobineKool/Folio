"""Normal timeline reads do not depend on installed packages or live sources."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.sync_history import recent_events
from backend.vault import Vault


def test_timeline_merges_current_runs_and_host_events_before_limiting(tmp_path):
    vault = Vault(tmp_path, test_key=b'h' * 32)
    try:
        start = datetime(2026, 10, 1, tzinfo=timezone.utc)
        # Restore order differs from source time: the newest event is inserted first.
        for number in reversed(range(40)):
            vault.put('import_run', str(number), {
                'id': str(number), 'connection_id': 'synthetic-link',
                'adapter': {'id': 'dev.synthetic.statement', 'version': '2.0.0', 'protocol': 3},
                'display_name': '合成平台 · 原账户名称 · 完整文件',
                'at': (start + timedelta(minutes=number)).isoformat(),
                'status': 'success', 'message': '已核对并保存。'})
        vault.put('event', 'fx', {'source': 'fx', 'at': (start + timedelta(hours=1)).isoformat(),
                                  'status': 'success', 'message': '参考汇率已更新。'})
        vault.put('import_run', 'old', {'id':'old','adapter':{'protocol':2,'id':'legacy','version':'1.0',
                  'policy':{'version':'1.2'}},'connection_id':'original','at':start.isoformat(),
                  'message':'旧记录','status':'success'})
        legacy = next(event for event in recent_events(vault, limit=50) if event.get('source')=='legacy')
        assert legacy['policy_version']=='1.2' and legacy['version']=='1.0'
        events = recent_events(vault)
        assert len(events) == 30
        assert events[0]['source'] == 'fx'
        assert [event['id'] for event in events[1:]] == ['connector:' + str(n) for n in reversed(range(11, 40))]
        assert events[1]['name'] == '合成平台 · 原账户名称 · 完整文件'
        assert events[1]['version'] == '2.0.0'
        assert not vault.all('connector_package')
        with TestClient(create_app(vault, run_scheduler=False)) as client:
            client.headers['X-Folio-Token'] = client.get('/api/bootstrap').json()['token']
            assert client.get('/api/dashboard').json()['events'] == events
    finally:
        vault.db.close()


def test_preexisting_runs_keep_a_fallback_after_connection_removal_and_cancel_is_not_failure(tmp_path):
    vault = Vault(tmp_path, test_key=b'h' * 32)
    try:
        original = {'id': 'cancelled', 'connection_id': 'synthetic-link',
                    'adapter': {'id': 'dev.synthetic.statement', 'version': '2.0.0', 'protocol': 3},
                    'at': '2026-10-01T00:00:00+00:00', 'status': 'error',
                    'code': 'CANCELLED', 'message': '读取已取消，原持仓保留。'}
        vault.put('import_run', original['id'], original)
        event = recent_events(vault)[0]
        assert event['name'] == 'dev.synthetic.statement · 连接 syntheti'
        assert event['status'] == 'cancelled' and event['code'] == 'CANCELLED'
        assert vault.get('import_run', original['id']) == original
        assert not vault.all('connector_connection')
    finally:
        vault.db.close()
