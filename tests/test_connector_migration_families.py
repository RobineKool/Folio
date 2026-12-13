"""Explicit ownership of ambiguous native configuration; synthetic keys only."""
from copy import deepcopy
import hashlib
import json

import pytest

from backend.adapters.package import digest
from backend.backup import export_backup,restore_backup
from backend.connector_v3.errors import ConnectorError
from backend.import_management import RemovalTarget,RemovalBody,removal_plan,remove_imports
from backend.portfolio import dashboard,holding_id
from backend.vault import Vault
from tests.test_connector_v3_binance import installed,api,fast_wasm
from tests.test_connector_v3_binance_migration import legacy,inspect,authorize
from tests.test_connector_migration_choices import conflicting,stored
from tests.test_connector_migration_tasks import old_connection


def account(v,source):return next(a for a in v.all('account') if a.get('legacy_source')=='binance_'+source)
def account_option(ident,prefix='account_'):return prefix+digest(ident.encode())[:32]


@pytest.fixture
def families(conflicting):
    legacy,old_id=conflicting;service,_,_,_=legacy;v=service.vault
    snapshot=next(s for s in v.all('snapshot') if s['source']=='binance_earn')
    snapshot['summary']['connection_ref']=hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest()
    v.put('snapshot',snapshot['id'],snapshot)
    v.delete('meta','indexed')
    return legacy,old_id


def parents(legacy,*,history='spot'):
    service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    values={}
    for issue in p['migration']['issues']:
        if issue['id'].startswith('account_'):
            values[issue['id']]='own' if history=='own' else account_option(account(v,history)['id'],'family_')
        elif issue['id'].startswith('family_'):values[issue['id']]='own'
        else:raise AssertionError('Unexpected task mapping')
    return service.resolve_migration(p['preview_id'],values),values


def finish(service,p,values):
    remaining={issue['id']:'fresh' if issue['id'].startswith('manual_') else issue['options'][-1]['id']
        for issue in p['migration']['issues'] if not issue.get('reset_review')}
    review=service.resolve_migration(p['preview_id'],{**values,**remaining}) if remaining else p
    assert review['migration']['ready']
    service.install(review['preview_id'],review['digest'],review['permission_hash'],migrate_legacy=True)
    return review


def test_parent_mapping_is_readonly_and_discloses_children_only_after_all_ownership_choices(families):
    legacy,_=families;service,_,_,_=legacy;v=service.vault;before=stored(v);p=inspect(legacy)
    assert not p['migration']['ready'] and p['migration']['pending_mappings']==2
    assert all(i['reset_review'] for i in p['migration']['issues'])
    assert not any(i['id'].startswith('manual_') for i in p['migration']['issues'])
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    first=next(i for i in p['migration']['issues'] if i['id'].startswith('account_'))
    partial=service.resolve_migration(p['preview_id'],{first['id']:account_option(account(v,'spot')['id'],'family_')})
    assert partial['migration']['pending_mappings']==1 and not partial['migration']['ready']
    assert not any(i['id'].startswith('manual_') for i in partial['migration']['issues'])
    p,values=parents(legacy)
    assert not p['migration']['ready'] and p['migration']['pending_mappings']==0
    assert any(i['id'].startswith('manual_') for i in p['migration']['issues'])
    assert stored(v)==before and not list(v.directory.glob('before-schema-connector3-*.sqlite3'))
    text=json.dumps(p)
    assert 'SYNTHETIC-KEY' not in text and 'SYNTHETIC-SECRET' not in text and hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest() not in text
    assert not any(i['id'].startswith('native_') for i in p['migration']['issues'])


def test_distinct_native_credential_families_stay_separate_without_reactivating_costs(families):
    legacy,old_id=families;service,_,_,_=legacy;v=service.vault
    original=deepcopy(v.all('snapshot'));before=dashboard(v)
    assert before['cost_pnl']['unrealized'] is None  # Changed credential references invalidate the original shared pool.
    source_accounts={s:account(v,s)['id'] for s in ('spot','earn','funding','stocks')}
    p,values=parents(legacy);review=finish(service,p,values)
    spot=v.get('account',source_accounts['spot']);earn=v.get('account',source_accounts['earn'])
    assert not spot.get('connector_account_alias') and not earn.get('connector_account_alias')
    assert v.get('account',source_accounts['funding'])['connector_account_alias']==spot['id']
    assert v.get('account',source_accounts['stocks'])['connector_account_alias']==spot['id']
    assert spot['connector_credential_constraints']['uid']!=earn['connector_credential_constraints']['uid']
    connections=service.connections()
    assert len(connections)==4 and all(c['method']!='costs' for c in connections)
    assert review['migration']['scheduled']==5
    assert all(not c['verified'] and not c['authorized'] and c['schedule']['mode']=='off' for c in connections)
    for old in original:
        row=v.get('snapshot',old['id'])
        for field in ('account_id','partition_id','holdings','as_of','connection_id'):assert row.get(field)==old.get(field)
        assert [holding_id(row,h) for h in row['holdings']]==[holding_id(old,h) for h in old['holdings']]
    after=dashboard(v)
    for field in ('gross','net','liabilities','pnl','cost_pnl'):assert after[field]==before[field]
    assert v.get('pnl_override',old_id)['amount']=='5'
    archive=v.get('platform','org.folio.binance').get('connector_migration_task_history',[])
    assert not archive
    assert v.get('config','binance_costs')['schedule']['mode']=='off'


def test_real_wasm_uses_the_selected_family_and_other_old_family_key_is_rejected(families,api):
    legacy,_=families;service,_,_,_=legacy;v=service.vault;p,values=parents(legacy);finish(service,p,values)
    spot=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    earn=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['earn'])
    with pytest.raises(ConnectorError,match='IDENTITY'):authorize(service,earn)
    assert not v.get('secret','connector:'+earn['id'])
    retained={s['id']:s for s in v.all('snapshot') if s['source']=='binance_earn'}
    authorize(service,spot);service.commit(service.preview(spot['id'])['preview_id'])
    assert all(v.get('snapshot',ident)==row for ident,row in retained.items())
    assert v.get('account',spot['account_id'])['connector_identities']['uid']
    assert not v.get('account',earn['account_id']).get('connector_identities')


def test_unknown_stock_history_can_explicitly_remain_a_separate_account(families):
    legacy,_=families;service,_,_,_=legacy;v=service.vault;stock=account(v,'stocks')['id']
    p,values=parents(legacy,history='own');finish(service,p,values)
    row=v.get('account',stock)
    assert not row.get('connector_account_alias') and not row.get('connector_credential_constraints')
    assert next(c for c in service.connections() if c['scopes']==['stocks'])['account_id']==stock
    assert any(i['selected']=='own' for i in v.get('meta','connector-migration:org.folio.binance')['issues'])


@pytest.mark.parametrize('change',['key','snapshot','config','manual'])
def test_parent_decisions_are_invalidated_by_old_state_changes(families,change):
    legacy,old_id=families;service,_,_,_=legacy;v=service.vault;p,values=parents(legacy)
    if change=='key':v.put('secret','binance',{'api_key':'CHANGED','api_secret':'CHANGED'})
    elif change=='snapshot':
        row=v.all('snapshot')[0];row['warnings'].append('changed');v.put('snapshot',row['id'],row)
    elif change=='config':
        row=v.get('config','binance_costs');row['schedule']['minutes']=55;v.put('config','binance_costs',row)
    else:
        row=v.get('pnl_override',old_id);row['amount']='6';v.put('pnl_override',old_id,row)
    before=stored(v)
    with pytest.raises(ConnectorError,match='CONFLICT'):service.resolve_migration(p['preview_id'],values)
    with pytest.raises(ConnectorError,match='CONFLICT'):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert stored(v)==before


def test_changing_a_parent_cannot_reuse_approved_child_choices(families):
    legacy,_=families;service,_,_,_=legacy;v=service.vault;p,values=parents(legacy)
    manual=next(i for i in p['migration']['issues'] if i['id'].startswith('manual_'))
    ready=service.resolve_migration(p['preview_id'],{**values,manual['id']:'fresh'})
    parent=next(i for i in ready['migration']['issues'] if i['id'].startswith('family_'))
    replacement={**values,parent['id']:next(o['id'] for o in parent['options'] if o['id']!='own')};before=stored(v)
    with pytest.raises(ConnectorError,match='INPUT'):
        service.resolve_migration(ready['preview_id'],{**replacement,manual['id']:'fresh'})
    pending=service.resolve_migration(ready['preview_id'],replacement)
    assert not pending['migration']['ready'] and next(i for i in pending['migration']['issues'] if i['id']==manual['id'])['selected'] is None
    assert stored(v)==before


@pytest.mark.parametrize('kind',['account','snapshot','connector_connection','platform','secret','connector_package'])
def test_multi_family_install_and_platform_task_archive_share_atomic_rollback(families,monkeypatch,kind):
    legacy,_=families;service,_,_,_=legacy;v=service.vault;p,values=parents(legacy)
    children={i['id']:'fresh' for i in p['migration']['issues'] if i['id'].startswith('manual_')}
    approved=service.resolve_migration(p['preview_id'],{**values,**children});before=stored(v);put=v.put
    def interrupted(record_kind,ident,value):
        if record_kind==kind:raise RuntimeError('Synthetic ownership interruption')
        return put(record_kind,ident,value)
    monkeypatch.setattr(v,'put',interrupted)
    with pytest.raises(RuntimeError):service.install(approved['preview_id'],approved['digest'],approved['permission_hash'],migrate_legacy=True)
    assert stored(v)==before and approved['preview_id'] in service.previews


def test_duplicate_native_accounts_require_one_global_task_destination_and_can_all_be_left_for_later(legacy,tmp_path):
    service,_,_,_=legacy;v=service.vault;spot=account(v,'spot')
    clone={**spot,'id':'another-native-spot','name':'Another old Spot'};v.put('account',clone['id'],clone)
    p=inspect(legacy);issue=p['migration']['issues'][0]
    assert len(p['migration']['issues'])==1 and issue['reset_review']
    approved=service.resolve_migration(p['preview_id'],{issue['id']:'none'})
    service.install(approved['preview_id'],approved['digest'],approved['permission_hash'],migrate_legacy=True)
    assert not any(c['method']=='api' and c['scopes']==['spot'] for c in service.connections())
    assert v.get('platform','org.folio.binance')['connector_migration_task_history'][0]['connection']['migration_source']=='binance_spot'
    restored=Vault(tmp_path/'portable-families',test_key=b'F'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-families-password'),'synthetic-families-password')
        assert restored.get('platform','org.folio.binance')['connector_migration_task_history']==v.get('platform','org.folio.binance')['connector_migration_task_history']
        plan=removal_plan(restored,RemovalTarget(adapter_id='org.folio.binance'))[0]
        with restored.transaction():remove_imports(restored,RemovalBody(adapter_id='org.folio.binance',revision=plan['revision']))
        assert not restored.get('platform','org.folio.binance').get('connector_migration_task_history')
        assert not restored.all('snapshot') and not restored.all('account') and not restored.all('secret')
    finally:restored.db.close()


def test_a_platform_with_only_unassigned_global_task_history_remains_clearable(tmp_path):
    from backend.adapter_cleanup import cleanup_scope
    v=Vault(tmp_path/'history-only',test_key=b'G'*32)
    try:
        v.put('platform','third.party',dict(id='third.party',name='Synthetic',connector_migration_task_history=[dict(
            connection=dict(id='old-global',migration_source='source',account_id=None,method='read',scopes=['holdings'],
                pending_schedule={'mode':'off'}))]))
        scope=cleanup_scope(v,'third.party',[])
        assert scope['local_data']['history']==1 and scope['local_data']['has_data']
        plan=removal_plan(v,RemovalTarget(adapter_id='third.party'))[0]
        with v.transaction():remove_imports(v,RemovalBody(adapter_id='third.party',revision=plan['revision']))
        assert not v.get('platform','third.party').get('connector_migration_task_history')
        assert not cleanup_scope(v,'third.party',[])['local_data']['has_data']
    finally:v.db.close()


@pytest.mark.parametrize('destination',['original','clone'])
def test_native_global_task_is_not_copied_to_multiple_historical_accounts(legacy,destination):
    service,_,_,_=legacy;v=service.vault;spot=account(v,'spot')
    clone={**spot,'id':'another-native-spot','name':'Another old Spot'};v.put('account',clone['id'],clone)
    p=inspect(legacy);issue=p['migration']['issues'][0]
    chosen=spot['id'] if destination=='original' else clone['id']
    approved=service.resolve_migration(p['preview_id'],{issue['id']:account_option(chosen)})
    service.install(approved['preview_id'],approved['digest'],approved['permission_hash'],migrate_legacy=True)
    tasks=[c for c in service.connections() if c['method']=='api' and c['scopes']==['spot']]
    assert len(tasks)==1 and tasks[0]['migration_account_id']==chosen
    assert tasks[0]['pending_schedule']['minutes']==30 and tasks[0]['schedule']['mode']=='off'
    assert approved['migration']['scheduled']==5 and not tasks[0]['authorized'] and not tasks[0]['verified']
    assert all(s['summary']['migration_connection_id']==tasks[0]['id'] for s in v.all('snapshot') if s['source']=='binance_spot')


def test_duplicate_task_choices_are_exposed_after_ownership_review_and_reset_with_a_parent(families):
    legacy,_=families;service,_,_,_=legacy;v=service.vault
    old_connection(v,account(v,'funding')['id'],'old-funding','funding')
    initial=inspect(legacy)
    assert not any(i['id'].startswith('task_') for i in initial['migration']['issues'])
    p,values=parents(legacy)
    task=next(i for i in p['migration']['issues'] if i['id'].startswith('task_'))
    manual=next(i for i in p['migration']['issues'] if i['id'].startswith('manual_'))
    approved=service.resolve_migration(p['preview_id'],{**values,task['id']:'none',manual['id']:'fresh'})
    assert approved['migration']['ready']
    family=next(i for i in p['migration']['issues'] if i['id'].startswith('family_'))
    changed={**values,family['id']:next(o['id'] for o in family['options'] if o['id']!='own')}
    before=stored(v)
    with pytest.raises(ConnectorError,match='INPUT'):
        service.resolve_migration(approved['preview_id'],{**changed,task['id']:'none',manual['id']:'fresh'})
    updated=service.resolve_migration(approved['preview_id'],changed)
    assert not updated['migration']['ready']
    assert all(i['selected'] is None for i in updated['migration']['issues'] if not i.get('reset_review'))
    assert stored(v)==before


@pytest.mark.parametrize('invalid',['foreign-issue','foreign-option','raw-key','wrong-parent-option'])
def test_parent_review_rejects_unoffered_values_without_writes_or_consuming_the_preview(families,invalid):
    legacy,_=families;service,_,_,_=legacy;v=service.vault;p=inspect(legacy);issues=p['migration']['issues']
    key=issues[0]['id'];option=issues[0]['options'][0]['id']
    choices={'foreign':option} if invalid=='foreign-issue' else {key:'not-offered' if invalid=='foreign-option'
        else 'SYNTHETIC-KEY' if invalid=='raw-key' else issues[1]['options'][-1]['id']}
    before=stored(v)
    with pytest.raises(ConnectorError,match='INPUT'):service.resolve_migration(p['preview_id'],choices)
    assert stored(v)==before and p['preview_id'] in service.previews


@pytest.mark.parametrize('destination',['none','spot','funding'])
def test_configured_global_task_without_import_history_requires_an_explicit_destination(legacy,destination):
    service,_,_,_=legacy;v=service.vault;earn=account(v,'earn')
    for s in v.all('snapshot'):
        if s['account_id']==earn['id']:v.delete('snapshot',s['id'])
    v.delete('account',earn['id']);v.delete('meta','indexed')
    p=inspect(legacy);issues=p['migration']['issues']
    assert len(issues)==1 and p['migration']['pending_mappings']==1
    assert any('尚无对应范围' in issue['description'] for issue in issues)
    key='none' if destination=='none' else account_option(account(v,destination)['id'])
    # Only the missing Earn wallet needs a destination.
    approved=service.resolve_migration(p['preview_id'],{issue['id']:key for issue in issues})
    service.install(approved['preview_id'],approved['digest'],approved['permission_hash'],migrate_legacy=True)
    selected=[c for c in service.connections() if c['migration_source'] in ('binance_earn','binance_costs')]
    assert len(selected)==(0 if destination=='none' else 1)
    assert all(c['migration_source']=='binance_earn' for c in selected)
    assert approved['migration']['scheduled']==5
    archive=v.get('platform','org.folio.binance').get('connector_migration_task_history',[])
    assert len(archive)==(1 if destination=='none' else 0)
    assert all(not c['verified'] and not c['authorized'] and c['schedule']['mode']=='off' for c in service.connections())
    assert v.get('config','binance_earn')['schedule']['mode']=='off'
    assert len(v.all('snapshot'))==3
