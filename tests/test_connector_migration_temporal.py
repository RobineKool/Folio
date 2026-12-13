"""Historical credential epochs retain provenance without becoming current assets."""
from copy import deepcopy
import hashlib
from decimal import Decimal

import pytest

from backend.adapters.package import digest
from backend.connector_v3.errors import ConnectorError
from backend.models import Snapshot
from backend.portfolio import save_snapshot,dashboard,holding_id,latest_snapshots
from backend.import_management import RemovalTarget,RemovalBody,removal_plan,remove_imports
from backend.backup import export_backup,restore_backup
from backend.vault import Vault
from tests.test_connector_v3_binance import installed,fast_wasm,api
from tests.test_connector_v3_binance_migration import legacy,inspect,authorize
from tests.test_connector_migration_partition_audit import dual_api
from backend.connector_v3.service import ConnectionBody


@pytest.fixture
def rotated(legacy):
    service,_,_,_=legacy;v=service.vault
    old=next(s for s in v.all('snapshot') if s['source']=='binance_spot')
    save_snapshot(v,Snapshot(source=old['source'],account=old['account'],method='api',as_of='2026-09-10T00:00:00Z',
        holdings=[dict(symbol='BTC',name='Synthetic later owner',category='crypto',currency='USD',quantity='4',price='30')],
        summary={'connection_ref':hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest()}))
    return legacy,old


def review(rotated,merge=False):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault;p=inspect(legacy)
    current=next(a['target'] for a in p['migration']['partition_associations'] if a['id']==old['account_id'] and not a.get('history_only'))
    # Keep the existing Earn/Funding source separate; leave the global cost plan
    # at platform history to avoid suggesting three wallets share a new UID.
    choices={}
    for issue in p['migration']['issues']:
        ident=issue['id']
        if ident.startswith('split_'):choices[ident]='merge' if merge else 'split'
        elif ident.startswith('family_'):choices[ident]='own'
        elif ident.startswith('account_'):choices[ident]='own'
        elif '成本' in issue['label']:choices[ident]='none'
        else:choices[ident]='account_'+digest(current.encode())[:32]
    p=service.resolve_migration(p['preview_id'],choices)
    children={i['id']:'fresh' if i['id'].startswith('manual_') else i['options'][-1]['id'] for i in p['migration']['issues'] if not i.get('reset_review')}
    if children:p=service.resolve_migration(p['preview_id'],{**choices,**children})
    assert p['migration']['ready']
    return p


@pytest.mark.parametrize('merge',[False,True])
def test_temporal_mapping_keeps_original_values_and_current_totals_without_creating_a_task_for_each_old_key(rotated,merge):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault;original=deepcopy(v.all('snapshot'));before=dashboard(v)
    preview=review(rotated,merge)
    assert preview['migration']['archived_snapshots']==1
    assert len([a for a in preview['migration']['partition_associations'] if a['id']==old['account_id']])==2
    service.install(preview['preview_id'],preview['digest'],preview['permission_hash'],migrate_legacy=True)
    archived=v.get('snapshot',old['id']);assert archived['summary']['migration_archive_only']
    later=next(s for s in v.all('snapshot') if s['source']=='binance_spot' and s['id']!=old['id'])
    assert (archived['summary']['coverage_account_id']==later['summary']['coverage_account_id']) is merge
    assert old['id'] not in {s['id'] for s in latest_snapshots(v)}
    assert len([c for c in service.connections() if c['method']=='api' and c['scopes']==['spot']])==1
    for prior in original:
        saved=v.get('snapshot',prior['id'])
        for field in ('account_id','partition_id','holdings','as_of','connection_id'):assert saved.get(field)==prior.get(field)
        assert [holding_id(saved,h) for h in saved['holdings']]==[holding_id(prior,h) for h in prior['holdings']]
    after=dashboard(v)
    # Choosing to separate unknown stocks can change its independent overlap;
    # crypto quantities and the physically overwritten Spot head remain stable.
    before_crypto=[h for h in before['holdings'] if h['category']=='crypto']
    after_crypto=[h for h in after['holdings'] if h['category']=='crypto']
    assert sum(Decimal(h['value'] or 0) for h in after_crypto)==sum(Decimal(h['value'] or 0) for h in before_crypto)


def test_clearing_the_current_key_cannot_resurrect_a_different_keys_archived_balance(rotated):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault;p=review(rotated)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    spot=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    plan=removal_plan(v,RemovalTarget(connection_id=spot['id']))[0]
    with v.transaction():remove_imports(v,RemovalBody(connection_id=spot['id'],revision=plan['revision']))
    assert v.get('snapshot',old['id']) and old['id'] not in {s['id'] for s in latest_snapshots(v,include_empty=True)}
    assert all(s['source']!='binance_spot' for s in latest_snapshots(v,include_empty=True))


def test_old_reference_changes_still_invalidate_temporal_review(rotated):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault;p=review(rotated)
    saved=v.get('snapshot',old['id']);saved['summary']['connection_ref']='d'*64;v.put('snapshot',old['id'],saved)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    with pytest.raises(ConnectorError,match='CONFLICT'):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before


def test_temporal_provenance_and_archive_status_survive_backup_without_credentials(rotated,tmp_path):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault;p=review(rotated)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    restored=Vault(tmp_path/'temporal-portable',test_key=b'T'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-temporal-password'),'synthetic-temporal-password')
        assert restored.get('snapshot',old['id'])['summary']['migration_archive_only']
        assert old['id'] not in {s['id'] for s in latest_snapshots(restored,include_empty=True)}
        assert not restored.all('secret') and not restored.all('connector_blob')
    finally:restored.db.close()


@pytest.mark.parametrize('link',[False,True])
def test_missing_reference_on_an_imported_partition_is_not_assumed_to_match_the_account_wide_fingerprint(rotated,link):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault
    account=v.get('account',old['account_id']);account['partitions'].append('unidentified')
    account['fingerprint']=digest(('binance:'+hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest()).encode())
    v.put('account',account['id'],account)
    unknown=save_snapshot(v,Snapshot(source=old['source'],account=old['account'],account_id=account['id'],platform_id='binance',
        partition_id='unidentified',method='api',as_of='2026-09-10T00:00:00Z',
        holdings=[dict(symbol='BTC',name='Unidentified local history',category='crypto',currency='USD',quantity='2',price='30')]))['id']
    p=inspect(legacy)
    entry=next(a for a in p['migration']['partition_associations'] if a['partitions']==['unidentified'])
    issue=next(i for i in p['migration']['issues'] if i['id']=='account_'+digest(entry['target'].encode())[:32])
    assert not p['migration']['ready'] and '历史归属' in issue['label']
    identified=next(a['target'] for a in p['migration']['partition_associations'] if a['partitions']==['holdings'] and not a['history_only'])
    choices={i['id']:'split' if i['id'].startswith('split_') else 'own' if i['id'].startswith(('family_','account_')) else
        'none' if '成本' in i['label'] else 'account_'+digest(identified.encode())[:32] for i in p['migration']['issues']}
    if link:choices[issue['id']]='family_'+digest(identified.encode())[:32]
    p=service.resolve_migration(p['preview_id'],choices)
    children={i['id']:'fresh' if i['id'].startswith('manual_') else i['options'][-1]['id'] for i in p['migration']['issues'] if not i.get('reset_review')}
    if children:p=service.resolve_migration(p['preview_id'],{**choices,**children})
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    saved=v.get('snapshot',unknown);current=next(s for s in v.all('snapshot') if s['source']==old['source'] and s['partition_id']=='holdings' and s['id']!=old['id'])
    assert (saved['summary']['coverage_account_id']==current['summary']['coverage_account_id']) is link
    assert not saved['summary'].get('migration_archive_only')


@pytest.mark.parametrize('bad',[False,'invalid',{'unexpected':'reference'}])
def test_malformed_older_reference_is_rejected_readonly_instead_of_silently_reassigned(rotated,bad):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault
    row=v.get('snapshot',old['id']);row['summary']['connection_ref']=bad;v.put('snapshot',old['id'],row)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
    with pytest.raises(ConnectorError,match='MIGRATION'):inspect(legacy)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before


def test_actual_wasm_after_rotation_uses_the_current_key_and_keeps_older_source_archived(rotated,dual_api):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault;p=review(rotated)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    spot=next(c for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    with pytest.raises(ConnectorError,match='IDENTITY'):authorize(service,spot)
    spot=service.connection(spot['id']);package=v.get('connector_package',spot['adapter_id'])
    service.configure(ConnectionBody(adapter_id=spot['adapter_id'],account_id=spot['account_id'],method='api',scopes=['spot'],
        accepted_digest=package['active'],accepted_permissions=package['permissions'],expected_revision=spot['revision']),spot['id'])
    service.credentials(spot['id'],{'api':{'api_key':'OTHER-SYNTHETIC-KEY','api_secret':'OTHER-SYNTHETIC-SECRET'}})
    history=deepcopy(v.get('snapshot',old['id']))
    service.commit(service.preview(spot['id'])['preview_id'])
    assert service.connection(spot['id'])['verified'] and service.connection(spot['id'])['schedule']['mode']=='off'
    assert v.get('snapshot',old['id'])==history and old['id'] not in {s['id'] for s in latest_snapshots(v,include_empty=True)}


def test_history_periods_compare_actual_instants_across_timezone_offsets(rotated):
    legacy,old=rotated;service,_,_,_=legacy;v=service.vault
    for at in ('2026-09-07T20:00:00Z','2026-09-08T03:00:00+08:00'):
        save_snapshot(v,Snapshot(source=old['source'],account=old['account'],method='api',as_of=at,
            holdings=[dict(symbol='BTC',name='Synthetic timezone history',category='crypto',currency='USD',quantity='1',price='30')],
            summary=old['summary']))
    p=inspect(legacy);history=next(e for e in p['migration']['partition_associations'] if e['history_only'])
    assert history['first_as_of']=='2026-09-08T03:00:00+08:00'
    assert history['last_as_of']==old['as_of']
