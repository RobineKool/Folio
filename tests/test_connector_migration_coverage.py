"""Host-owned historical associations never claim complete acquisition proof."""
from copy import deepcopy
from datetime import datetime,timezone

import pytest
from pydantic import ValidationError

from backend.connector_v3.coverage import compose
from backend.connector_v3.schema import Batch


def inventory(ident,account,day,holdings,*,partial=False,order=2,group='primary'):
    rows=[dict(market='shares',symbol=symbol,quantity='1',currency='USD',value=value) for symbol,value in holdings]
    return dict(id=ident,platform_id='third.party',account_id=account,as_of=f'2026-10-{day:02d}T00:00:00Z',
        fetched_at=f'2026-10-{day:02d}T01:00:00Z',holdings=rows,liabilities={},adapter={'protocol':3},
        summary={'coverage_account_id':group,'coverage_order':order,'partial_coverage':['shares'] if partial else [],
            'coverage_units':{'shares':{'holdings':list(range(len(rows))),'liabilities':[]}}})


def positions(snapshots):
    return {(snapshot['id'],holding['symbol']) for snapshot in snapshots for holding in snapshot['holdings']}


def test_historical_partial_inventory_preserves_other_assets_and_does_not_turn_absence_into_zero():
    prior=inventory('prior','old-one',1,[('A','10'),('B','20')],partial=True)
    later=inventory('later','old-two',2,[('A','30')],partial=True)
    empty=inventory('partial-empty','old-three',3,[],partial=True)
    original=deepcopy([prior,later,empty])
    assert positions(compose([prior,later,empty]))=={('later','A'),('prior','B')}
    assert [prior,later,empty]==original


@pytest.mark.parametrize('empty',[False,True])
def test_new_complete_scope_supersedes_all_associated_historical_accounts_including_complete_empty(empty):
    old=[inventory('prior','old-one',1,[('A','10'),('B','20')],partial=True),
        inventory('later','old-two',2,[('A','30')],partial=True)]
    current=inventory('complete','primary',3,[] if empty else [('A','40')])
    other=inventory('other','unrelated',4,[('A','100')],group='unrelated')
    result=compose([*old,current,other],keep_empty=True)
    assert positions(result)==({('complete','A'),('other','A')} if not empty else {('other','A')})
    assert any(snapshot['id']=='complete' for snapshot in result)  # Complete empty evidence must remain addressable.


def test_later_partial_asset_can_replace_one_older_complete_row_without_discarding_the_rest():
    complete=inventory('complete','primary',1,[('A','10'),('B','20')])
    later=inventory('later','old-one',2,[('A','30')],partial=True)
    assert positions(compose([complete,later]))=={('later','A'),('complete','B')}


def test_historical_tie_preference_and_normalized_source_code_are_host_metadata():
    one=inventory('preferred','old-one',1,[('SOURCE_A','10')],partial=True,order=1)
    one['summary']['coverage_keys']={'0':'shares:A'}
    two=inventory('second','old-two',1,[('A','20')],partial=True,order=0)
    two['fetched_at']='2026-10-01T02:00:00Z'
    assert positions(compose([one,two]))=={('preferred','SOURCE_A')}
    normal=inventory('normal','primary',1,[('A','30')])
    assert positions(compose([one,two,normal]))=={('normal','A')}


@pytest.mark.parametrize('field,value',[('coverage_account_id','victim'),('partial_coverage',['shares']),
    ('coverage_order',100),('coverage_keys',{'0':'shares:VICTIM'}),('migration_connection_id','other-task'),
    ('migration_archive_only',True),('migration_source_account_id','victim')])
def test_guest_batches_cannot_supply_local_account_associations_or_historical_coverage_flags(field,value):
    batch=dict(scope='holdings',kind='quantity',as_of=datetime.now(timezone.utc),timestamp_kind='retrieved',holdings=[],
        evidence=['synthetic'],empty_evidence='synthetic',**{field:value})
    with pytest.raises(ValidationError):Batch.model_validate(batch)


def test_new_assets_do_not_inherit_another_wallets_legacy_row_id(tmp_path):
    from backend.vault import Vault
    from backend.models import Snapshot
    from backend.portfolio import save_snapshot,holding_id
    vault=Vault(tmp_path,test_key=b'I'*32)
    try:
        vault.put('account','primary',{'id':'primary','platform_id':'third.party','name':'Synthetic','partitions':['spot','earn'],
            'legacy_source':'old_spot','legacy_account':'Old',
            'connector_holding_ids_by_partition':{'spot':{'crypto:KNOWN':'spot-known'},'earn':{'crypto:KNOWN':'earn-known'}}})
        identifiers={}
        for scope in ('spot','earn'):
            result=save_snapshot(vault,Snapshot(source='custom.third.party',platform_id='third.party',account_id='primary',account='primary',
                partition_id=scope,as_of='2026-10-01T00:00:00Z',method='connector',adapter={'protocol':3},summary={'identity_partition':scope},
                holdings=[dict(market='crypto',symbol=asset,name=asset,category='crypto',currency='USD',quantity='1') for asset in ('KNOWN','NEW')]))
            snapshot=vault.get('snapshot',result['id'])
            identifiers[scope]={holding['symbol']:holding_id(snapshot,holding) for holding in snapshot['holdings']}
            assert 'legacy_identity' not in snapshot
        assert identifiers['spot']['KNOWN']=='spot-known' and identifiers['earn']['KNOWN']=='earn-known'
        assert identifiers['spot']['NEW']!=identifiers['earn']['NEW']
    finally:vault.db.close()
