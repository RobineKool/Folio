import pytest
from backend.vault import Vault
from backend.backup import export_backup, preview_backup, restore_backup
from backend.models import Snapshot
from backend.portfolio import save_snapshot, dashboard


def test_encrypted_backup_roundtrip_excludes_secrets(tmp_path):
    original=Vault(tmp_path/'one',test_key=b'1'*32)
    target=Vault(tmp_path/'two',test_key=b'2'*32)
    original.put('secret','binance',{'api_key':'do-not-export','api_secret':'even-encrypted-backup-excludes-this'})
    save_snapshot(original,Snapshot(source='manual',account='Synthetic',as_of='2026-09-01T00:00:00+08:00',holdings=[{'symbol':'A','name':'Private Example','currency':'USD','quantity':1,'value':100}]))
    original.put('config','fx',{'schedule':{'mode':'daily','minutes':30,'times':['09:00'],'timezone':'Asia/Hong_Kong','catch_up':True}})
    data=export_backup(original,'my-test-backup-password')
    assert b'Private Example' not in data
    assert b'do-not-export' not in data
    result=restore_backup(target,data,'my-test-backup-password')
    assert result['restored']==4  # Snapshot, schedule and the stable platform/account directory.
    assert dashboard(target)['net']=='100'
    assert target.get('secret','binance') is None
    assert target.get('config','fx')['schedule']['mode']=='off'
    assert restore_backup(target,data,'my-test-backup-password')['restored']==0


def test_backup_authentication_and_no_partial_restore(tmp_path):
    original=Vault(tmp_path/'one',test_key=b'1'*32)
    target=Vault(tmp_path/'two',test_key=b'2'*32)
    original.put('settings','general',{'base':'USD'})
    data=export_backup(original,'my-test-backup-password')
    for content,password in [(data,'wrong-long-password'),(data[:-1]+bytes([data[-1]^1]),'my-test-backup-password')]:
        with pytest.raises(ValueError):restore_backup(target,content,password)
        assert target.all('settings')==[]


def records(vault):
    return sorted(vault.db.execute('SELECT kind,id,payload FROM records').fetchall())


def test_preview_counts_what_restore_adds_without_writing(tmp_path):
    original=Vault(tmp_path/'one',test_key=b'1'*32)
    target=Vault(tmp_path/'two',test_key=b'2'*32)
    for day in ('2026-09-01','2026-09-03'):
        save_snapshot(original,Snapshot(source='manual',account='Synthetic',as_of=day+'T00:00:00+08:00',holdings=[{'symbol':'A','name':'Example','currency':'USD','quantity':1,'value':100}]))
    original.put('config','fx',{'schedule':{'mode':'daily','minutes':30,'times':['09:00'],'timezone':'Asia/Hong_Kong','catch_up':True}})
    data=export_backup(original,'my-test-backup-password')
    before=records(target)
    preview=preview_backup(target,data,'my-test-backup-password')
    assert records(target)==before
    assert preview['keep']==0
    assert preview['kinds']['snapshot']=={'add':len(original.all('snapshot')),'keep':0}
    assert preview['kinds']['config']=={'add':1,'keep':0}
    assert preview['latest_as_of'].startswith('2026-09-03')
    result=restore_backup(target,data,'my-test-backup-password')
    assert result['restored']==preview['add']
    again=preview_backup(target,data,'my-test-backup-password')
    assert again['add']==0 and again['keep']==result['restored']+result['skipped']


def test_preview_rejects_wrong_password_and_foreign_files(tmp_path):
    original=Vault(tmp_path/'one',test_key=b'1'*32)
    target=Vault(tmp_path/'two',test_key=b'2'*32)
    original.put('settings','general',{'base':'USD'})
    data=export_backup(original,'my-test-backup-password')
    for content,password in [(data,'wrong-long-password'),(b'not a folio backup','my-test-backup-password')]:
        with pytest.raises(ValueError):preview_backup(target,content,password)
    assert target.all('settings')==[]


def test_preview_endpoint_requires_token_and_keeps_vault_unchanged(tmp_path):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    original=Vault(tmp_path/'one',test_key=b'1'*32)
    original.put('settings','general',{'base':'USD'})
    data=export_backup(original,'my-test-backup-password')
    target=Vault(tmp_path/'two',test_key=b'2'*32)
    with TestClient(create_app(target,run_scheduler=False)) as client:
        send=lambda password:client.post('/api/backup/preview',files={'file':('backup.folio',data)},data={'password':password})
        assert send('my-test-backup-password').status_code in (401,403)
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        before=records(target)
        response=send('my-test-backup-password')
        assert response.status_code==200
        assert set(response.json())=={'add','keep','kinds','latest_as_of'} and 'settings' in response.json()['kinds']
        assert send('wrong-long-password').status_code==400
        assert records(target)==before
