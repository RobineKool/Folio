"""Explicit choices for exact duplicate legacy tasks, never for source identity."""
from copy import deepcopy
import json

import pytest

from backend.backup import export_backup,restore_backup
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.migration_binance import TASKS
from backend.identities import stable
from backend.models import Schedule,Snapshot
from backend.portfolio import save_snapshot,dashboard
from backend.vault import Vault
from tests.test_connector_migration_choices import conflicting,stored
from tests.test_connector_v3_binance_migration import legacy,inspect,authorize,old_package
from tests.test_connector_v3_binance import installed,api,fast_wasm


def old_connection(v,account,key,scope='spot',partition='holdings'):
    value=dict(id=key,adapter_id='org.folio.binance',account_id=account,partition_id=partition,kind='api',
        parameters={'wallet':scope},schedule=Schedule(mode='daily',times=['09:00'],timezone='Asia/Hong_Kong').model_dump())
    v.put('adapter_connection',key,value)
    v.put('secret','adapter:'+key,{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'})
    v.put('adapter_job',key,dict(status='success',last_success='2026-09-09T03:00:00Z'))
    return value


@pytest.fixture
def duplicate(legacy):
    service,_,_,_=legacy;v=service.vault
    account=next(a['id'] for a in v.all('account') if a.get('legacy_source')=='binance_spot')
    # "none" is a legitimate legacy ID and must not alias the skip option.
    for key in ('old-spot-overlap','none'):old_connection(v,account,key)
    return legacy,account


def choose(issue,key):
    if key=='skip':return 'none'
    prefix='原生任务' if key=='native' else '旧适配包连接 '+key[:8]
    return next(option['id'] for option in issue['options'] if option['label'].startswith(prefix))


@pytest.mark.parametrize('selection',['skip','native','old-spot-overlap','none'])
def test_duplicate_tasks_require_a_choice_and_only_selected_configuration_gets_a_paused_connection(duplicate,selection):
    legacy,account=duplicate;service,_,_,_=legacy;v=service.vault
    before=stored(v);snapshots=deepcopy(v.all('snapshot'));financial=dashboard(v)
    old={c['id']:c for c in v.all('adapter_connection')};p=inspect(legacy)
    issue=p['migration']['issues'][0]
    assert issue['id'].startswith('task_') and not p['migration']['ready']
    assert len(issue['options'])==4 and any('09:00' in o['description'] and '最近成功' in o['description'] for o in issue['options'])
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    selected=choose(issue,selection);assert selected!='none' or selection=='skip'
    review=service.resolve_migration(p['preview_id'],{issue['id']:selected})
    assert review['migration']['ready'] and review['migration']['deferred_tasks']==(3 if selection=='skip' else 2)
    assert review['migration']['scheduled']==7 and stored(v)==before
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    canonical=next(a for a in v.all('account') if not a.get('connector_account_alias'))
    expected=(None if selection=='skip' else stable('connector-migration','org.folio.binance','binance_spot',account)
        if selection=='native' else selection)
    links=service.connections();spot=[c for c in links if c['method']=='api' and c['scopes']==['spot']]
    assert [c['id'] for c in spot]==([] if expected is None else [expected])
    assert len(links)==review['migration']['connections']==(3 if selection=='skip' else 4)
    deferred=canonical['connector_migration_task_history']
    assert len(deferred)==review['migration']['deferred_tasks']
    assert expected not in {entry['connection']['id'] for entry in deferred}
    for entry in deferred:
        c=entry['connection']
        if c['id'] in old:assert c['pending_schedule']==old[c['id']]['schedule'] and entry['last_success']=='2026-09-09T03:00:00Z'
    assert 'SYNTHETIC' not in json.dumps(canonical)
    assert all(not c['verified'] and not c['authorized'] and not c['credentials']['api'] and c['schedule']['mode']=='off' for c in links)
    assert not v.all('adapter_connection') and not v.all('adapter_job')
    assert not any(v.get('secret','adapter:'+key) for key in old)
    assert all(v.get('config',source)['schedule']['mode']=='off' for source in ('binance_spot','binance_earn','binance_funding','binance_stocks','binance_costs'))
    for original in snapshots:
        current=v.get('snapshot',original['id'])
        for field in ('holdings','account_id','partition_id','as_of'):assert current[field]==original[field]
    after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after.get(field)==financial.get(field)


def test_retained_legacy_connection_can_only_resume_after_new_authorization_and_real_wasm_preview(duplicate,api):
    legacy,_=duplicate;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:choose(issue,'old-spot-overlap')})
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    c=next(c for c in service.connections() if c['id']=='old-spot-overlap')
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        service.schedule(c['id'],Schedule.model_validate(c['pending_schedule']),c['revision'])
    authorize(service,c);service.commit(service.preview(c['id'])['preview_id'])
    current=service.connection(c['id']);assert current['verified'] and current['schedule']['mode']=='off'
    service.schedule(c['id'],Schedule.model_validate(current['pending_schedule']),current['revision'])
    assert service.connection(c['id'])['schedule']['times']==['09:00']
    assert len([c for c in service.connections() if c['method']=='api' and c['scopes']==['spot']])==1


@pytest.mark.parametrize('change',['schedule','credentials','last-success'])
def test_changes_to_a_duplicate_source_invalidate_both_review_and_install(duplicate,change):
    legacy,_=duplicate;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:choose(issue,'native')})
    if change=='schedule':
        c=v.get('adapter_connection','old-spot-overlap');c['schedule']['times']=['10:00'];v.put('adapter_connection',c['id'],c)
    elif change=='credentials':v.put('secret','adapter:old-spot-overlap',{'api_key':'OTHER','api_secret':'OTHER'})
    else:v.put('adapter_job','old-spot-overlap',dict(status='success',last_success='2026-09-10T03:00:00Z'))
    before=stored(v)
    with pytest.raises(ConnectorError,match='CONFLICT'):service.resolve_migration(review['preview_id'],{issue['id']:'none'})
    with pytest.raises(ConnectorError,match='CONFLICT'):
        service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    assert stored(v)==before


@pytest.mark.parametrize('kind',['snapshot','account','connector_connection','secret','connector_package'])
def test_task_selection_and_archiving_share_the_install_rollback(duplicate,monkeypatch,kind):
    legacy,_=duplicate;service,_,_,registry=legacy;v=service.vault;p=inspect(legacy);issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:choose(issue,'native')})
    before=stored(v);put=v.put
    def interrupt(record_kind,ident,value):
        if record_kind==kind:raise RuntimeError('Synthetic task archive interruption')
        return put(record_kind,ident,value)
    monkeypatch.setattr(v,'put',interrupt)
    with pytest.raises(RuntimeError):service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    assert stored(v)==before and LegacyAdapterMetadata(v).export('org.folio.binance')


def test_task_and_manual_setting_conflicts_must_both_be_resolved(conflicting):
    legacy,_=conflicting;service,_,_,_=legacy;v=service.vault
    account=next(a['id'] for a in v.all('account') if a.get('legacy_source')=='binance_funding')
    old_connection(v,account,'duplicate-funding','funding')
    before=stored(v);p=inspect(legacy)
    task=next(i for i in p['migration']['issues'] if i['id'].startswith('task_'))
    manual=next(i for i in p['migration']['issues'] if i['id'].startswith('manual_'))
    partial=service.resolve_migration(p['preview_id'],{task['id']:'none'})
    assert not partial['migration']['ready'] and partial['migration']['deferred_tasks']==2
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(partial['preview_id'],partial['digest'],partial['permission_hash'],migrate_legacy=True)
    final=service.resolve_migration(partial['preview_id'],{task['id']:'none',manual['id']:'fresh'})
    assert final['migration']['ready'] and stored(v)==before
    service.install(final['preview_id'],final['digest'],final['permission_hash'],migrate_legacy=True)
    assert not any(c['method']=='api' and c['scopes']==['funding'] for c in service.connections())
    assert not next(a for a in v.all('account') if not a.get('connector_account_alias'))['connector_holding_ids_by_partition']['funding'].get('us_stock:AAPL')


def test_omitting_all_duplicate_tasks_drops_unreferenced_credentials_but_portable_history_remains(installed,tmp_path):
    service,key,files=installed;v=service.vault;old_package(service,key)
    v.put('account','old',dict(id='old',name='Synthetic old owner',platform_id='binance',partitions=['holdings','old_spot']))
    save_snapshot(v,Snapshot(source='binance_spot',platform_id='binance',account_id='old',account='Synthetic old owner',
        as_of='2026-09-08T00:00:00Z',holdings=[dict(symbol='BTC',name='Synthetic',currency='USD',quantity='1')]))
    for ident in ('one','two'):old_connection(v,'old',ident,partition='old_spot')
    p=inspect((service,key,files,None));issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:'none'})
    assert review['migration']['connections']==0 and review['migration']['deferred_tasks']==2
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    assert not service.connections() and not v.all('secret')
    history=v.get('account','old')['connector_migration_task_history']
    assert {entry['connection']['id'] for entry in history}=={'one','two'}
    assert all(entry['legacy_partition_id']=='old_spot' and entry['legacy_parameters']=={'wallet':'spot'} for entry in history)
    restored=Vault(tmp_path/'portable-task-history',test_key=b'T'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-task-password'),'synthetic-task-password')
        assert restored.get('account','old')['connector_migration_task_history']==history
        assert not restored.all('connector_connection') and not restored.all('secret')
        assert dashboard(restored)['gross']==dashboard(v)['gross']
    finally:restored.db.close()


def test_same_name_and_scope_on_a_distinct_old_credential_family_are_not_deduplicated(duplicate):
    from backend.adapters.package import digest
    legacy,_=duplicate;service,_,_,_=legacy;v=service.vault
    name=next(a['name'] for a in v.all('account') if a.get('legacy_source')=='binance_spot')
    v.put('account','separate-family',dict(id='separate-family',name=name,platform_id='binance',partitions=['holdings'],
        fingerprint=digest(('binance:'+digest(b'OTHER-SYNTHETIC-KEY')).encode())))
    old_connection(v,'separate-family','separate-spot')
    v.put('secret','adapter:separate-spot',{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'})
    p=inspect(legacy);relations={i['id']:'own' for i in p['migration']['issues'] if i['id'].startswith('family_')}
    assert relations
    p=service.resolve_migration(p['preview_id'],relations)
    issue=next(i for i in p['migration']['issues'] if i['id'].startswith('task_'))
    assert not any('separate' in option['label'] for option in issue['options'])
    review=service.resolve_migration(p['preview_id'],{**relations,issue['id']:choose(issue,'native')})
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    assert {c['account_id'] for c in service.connections() if c['method']=='api' and c['scopes']==['spot']}=={
        'separate-family',next(a['id'] for a in v.all('account') if not a.get('connector_account_alias') and a['id']!='separate-family')}
    assert v.get('account','separate-family').get('connector_account_alias') is None


@pytest.mark.parametrize('reserved',TASKS)
def test_legacy_connection_id_cannot_impersonate_a_native_task_credential_or_job(legacy,reserved):
    service,_,_,_=legacy;v=service.vault
    account=next(a['id'] for a in v.all('account') if a.get('legacy_source')=='binance_spot')
    old_connection(v,account,reserved);before=stored(v)
    with pytest.raises(ConnectorError,match='MIGRATION'):inspect(legacy)
    assert stored(v)==before


def test_install_cleanup_preserves_another_platforms_referenced_credential_archive(duplicate):
    legacy,_=duplicate;service,_,_,_=legacy;v=service.vault
    v.put('secret','connector-migration:another.platform',{'synthetic':'retained separately'})
    v.put('connector_connection','foreign',dict(id='foreign',adapter_id='another.platform',migration_credential_ref='connector-migration:another.platform'))
    p=inspect(legacy);issue=p['migration']['issues'][0]
    review=service.resolve_migration(p['preview_id'],{issue['id']:'none'})
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    assert v.get('secret','connector-migration:another.platform')=={'synthetic':'retained separately'}
