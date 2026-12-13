"""Migrated import ownership and cleanup use only synthetic encrypted vaults."""
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.backup import export_backup,restore_backup
from backend.connection_removal import connection_targets
from backend.connector_v3.history import connection_owner
from backend.import_management import RemovalTarget,RemovalBody,removal_plan,remove_imports
from backend.models import Schedule
from backend.portfolio import dashboard,holding_id
from backend.vault import Vault
from tests.test_connector_v3_binance_migration import legacy,inspect,install,authorize
from tests.test_connector_v3_binance import installed,api,fast_wasm
from tests.test_connector_migration_tasks import duplicate,choose


def clear(v,target):
    plan=removal_plan(v,RemovalTarget(**target))[0]
    with v.transaction():result=remove_imports(v,RemovalBody(**target,revision=plan['revision']))
    return plan,result


def link(service,scope):return next(c for c in service.connections() if c['kind']=='api' and c['scopes']==[scope])


@pytest.mark.parametrize('scope',['spot','earn','funding','stocks'])
def test_new_connection_clear_includes_its_native_history_and_pauses_shared_coverage_only(legacy,scope):
    service,_,_,_=legacy;v=service.vault;before=deepcopy(v.all('snapshot'));install(legacy)
    c=link(service,scope);owned=[s for s in v.all('snapshot') if s['source']=='binance_'+scope]
    assert len(owned)==1 and connection_owner(owned[0])==c['id']
    assert owned[0].get('connection_id')==next(s for s in before if s['id']==owned[0]['id']).get('connection_id')
    for other in service.connections():
        record=v.get('connector_connection',other['id']);record.update(verified=True,schedule=Schedule(mode='interval').model_dump())
        v.put('connector_connection',record['id'],record)
    targets=connection_targets(v,v.all('snapshot'))
    assert not any(t['target']=={'builtin':'binance'} for t in targets)
    preview=removal_plan(v,RemovalTarget(connection_id=c['id']))[0]
    assert ('真实美股' if scope=='stocks' else {'spot':'现货钱包','funding':'资金钱包','earn':'Simple Earn'}[scope]) in preview['connection_name']
    assert preview['count']==1 and any('迁移' in note for note in preview['connection_notes'])
    assert any('平台共用的旧成本记录和股票基线保留' in note for note in preview['connection_notes'])
    assert all(other['method']!='costs' for other in service.connections())
    # The old mixed funding wallet also included equities.
    affected={'funding','stocks'} if scope=='funding' else {scope}
    for other in service.connections():
        expected=bool(set(other['scopes'])&affected)
        assert (other['id'] in preview['paused_jobs'])==expected
    plan,result=clear(v,{'connection_id':c['id']})
    assert result['removed']==1 and v.get('connector_connection',c['id']) is None
    assert {s['id'] for s in v.all('snapshot')}=={s['id'] for s in before}-{owned[0]['id']}
    for other in service.connections():
        assert (other['schedule']['mode']=='off')==(other['id'] in plan['paused_jobs'])
    assert not any(s['source']=='binance_'+scope for s in v.all('snapshot'))
    for account in v.all('account'):
        if account.get('connector_account_alias'):assert v.get('account',account['connector_account_alias'])


def test_after_actual_new_wasm_import_clear_cannot_resurrect_mapped_native_holdings(legacy,api):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'spot')
    authorize(service,c);service.commit(service.preview(c['id'])['preview_id'])
    assert len([s for s in v.all('snapshot') if connection_owner(s)==c['id']])==2
    plan,result=clear(v,{'connection_id':c['id']})
    assert plan['count']==result['removed']==2
    assert not any(connection_owner(s)==c['id'] for s in v.all('snapshot'))
    assert not any(h['source']=='binance_spot' or h.get('connection_id')==c['id'] for h in dashboard(v)['holdings'])


@pytest.mark.parametrize('selection',['skip','native','old-spot-overlap'])
def test_duplicate_choice_owns_all_same_scope_history_or_leaves_it_unassigned(duplicate,selection):
    legacy,_=duplicate;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:choose(issue,selection)})
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    original=next(s for s in v.all('snapshot') if s['source']=='binance_spot')
    if selection=='skip':
        assert connection_owner(original) is None
        assert not any(t['target']=={'builtin':'binance'} for t in connection_targets(v,v.all('snapshot')))
        clear(v,{'connection_id':link(service,'earn')['id']})
        assert v.get('snapshot',original['id'])
        assert any(a.get('connector_migration_task_history') for a in v.all('account'))
    else:
        c=link(service,'spot');assert connection_owner(original)==c['id']
        clear(v,{'connection_id':c['id']})
        assert not v.get('snapshot',original['id'])
        assert any(a.get('connector_migration_task_history') for a in v.all('account'))


def test_retracting_one_migrated_import_pauses_new_connections_without_recreating_native_config(legacy):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    snapshot=next(s for s in v.all('snapshot') if s['source']=='binance_funding')
    for source in ('binance_spot','binance_earn','binance_funding','binance_stocks','binance_costs'):
        v.delete('config',source);v.delete('job',source)
    plan,_=clear(v,{'snapshot_id':snapshot['id']})
    assert link(service,'funding')['id'] in plan['paused_jobs'] and link(service,'stocks')['id'] in plan['paused_jobs']
    assert not v.all('config') and not v.all('job')


@pytest.mark.parametrize('change',['owner','alias','plan','manual','sibling-account'])
def test_cleanup_preview_conflicts_on_migration_ownership_or_related_state_change(legacy,change):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'spot')
    target=RemovalTarget(connection_id=c['id']);p=removal_plan(v,target)[0]
    snapshot=next(s for s in v.all('snapshot') if s['source']=='binance_spot')
    if change=='owner':snapshot['summary']['migration_connection_id']=None;v.put('snapshot',snapshot['id'],snapshot)
    elif change=='alias':
        a=v.get('account',c['account_id']);a['name']='Changed';v.put('account',a['id'],a)
    elif change=='plan':
        r=v.get('connector_connection',c['id'])
        r['schedule']=Schedule(mode='daily',times=['10:00']).model_dump();v.put('connector_connection',r['id'],r)
    elif change=='sibling-account':
        a=next(a for a in v.all('account') if a.get('connector_account_alias')==c['account_id'])
        a['name']='Changed history account';v.put('account',a['id'],a)
    else:
        ident=holding_id(snapshot,snapshot['holdings'][0]);v.put('pnl_override',ident,{'mode':'amount','amount':'9','currency':'USD'})
    before=v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    with pytest.raises(HTTPException) as exc:
        with v.transaction():remove_imports(v,RemovalBody(connection_id=c['id'],revision=p['revision']))
    assert exc.value.status_code==409 and v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()==before


def test_portable_restore_keeps_historical_ownership_but_never_grants_a_task(legacy,tmp_path):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'funding')
    restored=Vault(tmp_path/'restored',test_key=b'R'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-owned-history'),'synthetic-owned-history')
        assert next(s for s in restored.all('snapshot') if s['source']=='binance_funding')['summary']['migration_connection_id']==c['id']
        p,_=clear(restored,{'connection_id':c['id']})
        assert p['count']==1 and not any(s['source']=='binance_funding' for s in restored.all('snapshot'))
        assert all(not c.get('grant') and not c['verified'] and c['schedule']['mode']=='off' for c in restored.all('connector_connection'))
        assert not restored.all('secret')
    finally:restored.db.close()


@pytest.mark.parametrize('conflict',['platform','account'])
def test_forged_cross_platform_or_account_cleanup_owner_is_rejected(legacy,conflict):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'spot')
    other=next(s for s in v.all('snapshot') if s['source']=='binance_earn')
    other['summary']['migration_connection_id']=c['id']
    if conflict=='platform':other['platform_id']='third.party'
    else:other['summary']['coverage_account_id']='different-owner'
    v.put('snapshot',other['id'],other);before=v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    with pytest.raises(HTTPException) as exc:removal_plan(v,RemovalTarget(connection_id=c['id']))
    assert exc.value.status_code==409 and v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()==before


def test_http_cleanup_keeps_bootstrap_protection_and_all_writes_atomic(legacy,monkeypatch):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'spot')
    with TestClient(create_app(v,run_scheduler=False,connectors_v3=True)) as client:
        body={'connection_id':c['id']}
        assert client.post('/api/imports/removal-preview',json=body).status_code==401
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        response=client.post('/api/imports/removal-preview',json=body);assert response.status_code==200
        assert response.json()['count']==1 and 'SYNTHETIC-SECRET' not in response.text
        before=v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
        monkeypatch.setattr('backend.import_management.record_observation',lambda *_:(_ for _ in ()).throw(RuntimeError('Synthetic rollback')))
        with pytest.raises(RuntimeError):client.post('/api/imports/remove',json={**body,'revision':response.json()['revision']})
        assert v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()==before


def test_orphan_mapped_history_is_still_listed_and_uses_connector_cleanup(legacy):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'spot')
    v.delete('connector_connection',c['id']);v.delete('connector_job',c['id'])
    v.put('connector_cost_report',c['id'],{'id':'synthetic-orphan-report','connection_id':c['id']})
    targets=connection_targets(v,v.all('snapshot'))
    target=next(t for t in targets if t['target']=={'connection_id':c['id']})
    assert target['count']==1 and not target['connected']
    plan,_=clear(v,{'connection_id':c['id']})
    assert plan['count']==1 and not v.get('connector_cost_report',c['id'])


def test_platform_cleanup_of_mapped_history_is_available_after_skip_and_keeps_other_platform(duplicate):
    from backend.models import Snapshot
    from backend.portfolio import save_snapshot
    legacy,_=duplicate;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:'none'})
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    other=save_snapshot(v,Snapshot(source='manual',account='Other platform',as_of='2026-09-08T00:00:00Z',
        holdings=[dict(symbol='CASH',name='Synthetic cash',currency='USD',quantity='2',price='1')]))['id']
    p,_=clear(v,{'adapter_id':'org.folio.binance'})
    assert p['count']==4 and {s['id'] for s in v.all('snapshot')}=={other}
    assert not any(a['platform_id']=='org.folio.binance' for a in v.all('account'))
    assert not any(c['adapter_id']=='org.folio.binance' for c in v.all('connector_connection'))
    assert v.get('connector_package','org.folio.binance')['installed']
    assert not v.all('cost_binance_basis') and not v.all('cost_basis_history') and not v.all('cost_report') and not v.all('cost_report_history')
    assert not v.all('baseline') and not v.all('config') and not v.all('job')
    assert not v.get('meta','connector-migration:org.folio.binance')
    assert not v.get('platform','org.folio.binance').get('connector_migration_retained_records')


def test_portable_platform_cleanup_clears_retired_cost_records_without_an_installed_package(legacy,tmp_path):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    target=Vault(tmp_path/'retired-cleanup',test_key=b'C'*32)
    try:
        restore_backup(target,export_backup(v,'synthetic-retired-records'),'synthetic-retired-records')
        assert target.all('cost_report') and target.all('baseline')
        plan,_=clear(target,{'adapter_id':'org.folio.binance'})
        assert plan['local_data']['history']>0
        for kind in ('snapshot','account','cost_binance_basis','cost_basis_history','cost_report','cost_report_history','baseline','config','job'):
            assert not target.all(kind),kind
        assert target.get('connector_package','org.folio.binance') and not target.all('secret')
    finally:target.db.close()


def test_retired_cost_record_change_invalidates_a_platform_cleanup_preview(legacy):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    plan=removal_plan(v,RemovalTarget(adapter_id='org.folio.binance'))[0]
    row=v.get('cost_report','binance');row['rows'][0]['reason']='Changed later';v.put('cost_report','binance',row)
    before=v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    with pytest.raises(HTTPException) as exc:
        with v.transaction():remove_imports(v,RemovalBody(adapter_id='org.folio.binance',revision=plan['revision']))
    assert exc.value.status_code==409 and v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()==before
    from backend.adapter_cleanup import cleanup_scope
    status=cleanup_scope(v,'org.folio.binance',v.all('snapshot'))['local_data']
    assert status['has_data'] and status['migration_history_review_required']
    with TestClient(create_app(v,run_scheduler=False,connectors_v3=True)) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        assert client.get('/api/adapters').status_code==200


@pytest.mark.parametrize('refs',[None,{},['bad'],[{}],
    [{'kind':['config'],'id':'other','digest':'0'*64}],
    [{'kind':'secret','id':'private','digest':'0'*64}],
    [{'kind':'config','id':[],'digest':'0'*64}],
    [{'kind':'config','id':'other','digest':'invalid'}]])
def test_malformed_portable_retention_cannot_select_private_or_unbounded_records(tmp_path,refs):
    from backend.connector_v3.history import retained_records
    v=Vault(tmp_path/'invalid-retention',test_key=b'N'*32)
    try:
        v.put('secret','private',{'synthetic':'private'});before=v.db.execute('SELECT * FROM records').fetchall()
        with pytest.raises(ValueError):retained_records(v,{'id':'third.party','connector_migration_retained_records':refs})
        assert v.db.execute('SELECT * FROM records').fetchall()==before
    finally:v.db.close()


def test_a_retention_reference_cannot_take_over_another_platforms_config_even_with_the_right_digest(tmp_path):
    from backend.connector_v3.history import retained_records,retain_records
    v=Vault(tmp_path/'foreign-retention',test_key=b'N'*32)
    try:
        v.put('config','other-task',{'migrated_to':'different.platform','schedule':Schedule().model_dump()})
        refs=retain_records(v,[('config','other-task')])
        with pytest.raises(ValueError):retained_records(v,{'id':'third.party','connector_migration_retained_records':refs})
        assert v.get('config','other-task')['migrated_to']=='different.platform'
    finally:v.db.close()


def test_account_directory_marks_retained_and_complete_empty_imports_as_imported(legacy,api):
    service,_,_,_=legacy;v=service.vault;install(legacy)
    with TestClient(create_app(v,run_scheduler=False,connectors_v3=True)) as client:
        client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
        accounts=client.get('/api/accounts').json()
        assert all(a['has_imports'] and a['last_import_at'] for a in accounts)
        funding=link(service,'funding');authorize(service,funding);api[0]['funding']=[]
        service.commit(service.preview(funding['id'])['preview_id'])
        accounts=client.get('/api/accounts').json()
        assert all(a['has_imports'] and a['last_import_at'] for a in accounts)
        empty=next(s for s in v.all('snapshot') if s.get('connection_id')==funding['id'] and not s['holdings'])
        assert next(a for a in accounts if a['id']==funding['account_id'])['last_import_at']==empty['fetched_at']


@pytest.mark.parametrize('refs',[None,1,{},'invalid'])
def test_invalid_retained_platform_metadata_does_not_break_an_independent_connection_preview(legacy,refs):
    service,_,_,_=legacy;v=service.vault;install(legacy);c=link(service,'spot')
    platform=v.get('platform','org.folio.binance');platform['connector_migration_retained_records']=refs
    v.put('platform',platform['id'],platform);before=v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()
    p=removal_plan(v,RemovalTarget(connection_id=c['id']))[0]
    assert p['count']==1 and v.db.execute('SELECT * FROM records ORDER BY kind,id').fetchall()==before
