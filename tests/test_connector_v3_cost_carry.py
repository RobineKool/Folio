"""Synthetic cost continuation boundaries; no automatic propagation of basis."""
import copy

import pytest

from backend.connector_v3.cost_carry import POLICY,describe
from backend.cost_review import carry_candidates
from backend.portfolio import holding_id
from backend.vault import Vault


def snapshot(key,day,quantity='2',**patch):
    value={'id':key,'source':'custom.dev.example.certificate','platform_id':'dev.example.certificate',
        'account_id':'account-1','account':'account-1','partition_id':'holdings','connection_id':'file-connection',
        'method':'connector','as_of':f'2026-09-{day:02}T10:00:00+08:00','fetched_at':f'2026-09-{day:02}T11:00:00+08:00',
        'adapter':{'protocol':3},'summary':{'provider':'合成证明','cost_carry':POLICY,'identity_partition':'holdings',
            'account_fingerprint':'synthetic-binding','coverage_units':{'funds':{'holdings':[0],'liabilities':[]}}},
        'holdings':[{'symbol':'000001','market':'cn_fund','name':'合成基金','currency':'CNY','quantity':quantity,'value':'100','cost':None}]}
    value.update(patch);return value


@pytest.fixture
def state(tmp_path):
    vault=Vault(tmp_path,test_key=b'C'*32)
    previous=snapshot('previous',1);current=snapshot('current',3,connection_id='mail-connection')
    previous['holdings'][0]['cost']='80'
    for snap in (previous,current):vault.put('snapshot',snap['id'],snap)
    row={'id':holding_id(current,current['holdings'][0]),'snapshot_id':'current','source':current['source'],
        'account':'renamed local account','as_of':current['as_of'],'excluded':False,**current['holdings'][0]}
    yield vault,previous,current,row
    vault.db.close()


def test_manual_proposal_uses_bound_account_and_stable_holding_identity(state):
    vault,_,_,row=state
    candidate=carry_candidates(vault,[row])[0]
    assert candidate['cost']=='80' and candidate['account']=='renamed local account' and row['cost'] is None


@pytest.mark.parametrize('change',['quantity','unknown','empty','removed','fingerprint','same_time','same_time_revision'])
def test_intervening_snapshot_is_never_skipped_to_reach_an_older_convenient_baseline(state,change):
    vault,_,current,row=state;middle=snapshot('middle',2)
    if change=='quantity':middle['holdings'][0]['quantity']='3'
    elif change=='unknown':middle['holdings'][0]['quantity']=None;middle['summary'].pop('cost_carry')
    elif change in ('empty','removed'):
        if change=='empty':middle['holdings']=[];middle['summary']['coverage_units']['funds']['holdings']=[]
        else:middle['holdings'][0]['symbol']='000002'
    elif change=='fingerprint':middle['summary']['account_fingerprint']='DIFFERENT'
    elif change in ('same_time','same_time_revision'):
        middle['as_of']=current['as_of'];middle['fetched_at']=current['fetched_at'] if change=='same_time' else '2026-09-03T10:30:00+08:00'
    vault.put('snapshot','middle',middle)
    assert carry_candidates(vault,[row])==[]


@pytest.mark.parametrize('change',['other_account','other_platform','other_unit','other_partition','future'])
def test_unrelated_scope_cannot_supply_or_interrupt_the_baseline(state,change):
    vault,previous,_,row=state;other=snapshot('other',2)
    other['holdings'][0]['cost']='999'
    if change=='other_account':other['account_id']='account-2'
    elif change=='other_platform':other['platform_id']='dev.other'
    elif change=='other_unit':other['summary']['coverage_units']={'other':{'holdings':[0],'liabilities':[]}}
    elif change=='other_partition':other['summary']['identity_partition']='other'
    else:other['as_of']='2026-09-04T10:00:00+08:00'
    vault.put('snapshot','other',other)
    assert carry_candidates(vault,[row])[0]['previous_snapshot_id']=='previous'
    vault.delete('snapshot','previous')
    assert carry_candidates(vault,[row])==[]


@pytest.mark.parametrize('change',['disabled','missing','current_clear','previous_clear','known_cost','excluded','unknown_quantity','symbol_market'])
def test_unknown_opt_out_cleared_or_unrelated_positions_never_propose_cost(state,change):
    vault,previous,current,row=state
    if change=='disabled':current['summary']['cost_carry']='unsupported';vault.put('snapshot','current',current)
    elif change=='missing':vault.delete('snapshot','current')
    elif change=='current_clear':vault.put('override',row['id'],{'snapshot_id':'current','cost':None})
    elif change=='previous_clear':vault.put('override',row['id'],{'snapshot_id':'previous','cost':None})
    elif change=='known_cost':row['cost']='90'
    elif change=='excluded':row['excluded']=True
    elif change=='unknown_quantity':row['quantity']=None
    else:previous['holdings'][0]['market']='other_fund';vault.put('snapshot','previous',previous)
    assert carry_candidates(vault,[row])==[]


def test_audited_manual_cost_follows_time_and_an_explicit_clear_blocks_older_history(state):
    vault,previous,_,row=state;previous['holdings'][0]['cost']=None;vault.put('snapshot','previous',previous)
    vault.put('override_history','z-first',{'holding':row['id'],'previous':None,
        'next':{'snapshot_id':'previous','cost':'60'},'at':'2026-09-01T12:00:00Z'})
    vault.put('override_history','a-later',{'holding':row['id'],'previous':{'snapshot_id':'previous','cost':'60'},
        'next':{'snapshot_id':'previous','cost':'85'},'at':'2026-09-01T13:00:00Z'})
    assert carry_candidates(vault,[row])[0]['cost']=='85'
    vault.put('override_history','clear',{'holding':row['id'],'previous':{'snapshot_id':'previous','cost':'85'},
        'next':{'snapshot_id':'previous','cost':None},'at':'2026-09-01T14:00:00Z'})
    assert carry_candidates(vault,[row])==[]


def test_policy_is_derived_only_from_verified_paged_source_receipt():
    from types import SimpleNamespace as NS
    batch=NS(kind='quantity_value',timestamp_kind='source',valuation='source',scope='holdings',evidence=['r1'])
    manifest=NS(operations={'read':NS(capability='file.read_text',spec={'proof':{'kind':'paged_portfolio','scope':'holdings'}})})
    receipts={'r1':{'operation':'read'}}
    assert describe(manifest,batch,receipts)=={'cost_carry':POLICY}
    for field,value in (('kind','value'),('timestamp_kind','retrieved'),('valuation','market'),('evidence',['r1','r2'])):
        changed=copy.copy(batch);setattr(changed,field,value);assert describe(manifest,changed,receipts)=={}
    manifest.operations['read'].spec['proof']['kind']='json_statement'
    assert describe(manifest,batch,receipts)=={}


@pytest.mark.parametrize('missing',[None,'namespace','stable','migrated','old_namespace','binding','constraint','length','platform'])
def test_legacy_digest_bridge_requires_committed_stable_identity_and_exact_migration_constraint(state,missing):
    vault,previous,current,row=state
    current['summary'].update(identity_namespace='statement',identity_kind='stable')
    previous['summary'].update(account_fingerprint='old-digest',migrated_coverage=True,migrated_identity_namespace='statement')
    account={'id':'account-1','platform_id':current['platform_id'],'connector_identities':{'statement':'synthetic-binding'},
        'connector_identity_constraints':{'statement':[{'prefix':'synthetic:','expected':'old-digest','length':64}]}}
    if missing=='namespace':current['summary'].pop('identity_namespace')
    elif missing=='stable':current['summary']['identity_kind']='weak'
    elif missing=='migrated':previous['summary'].pop('migrated_coverage')
    elif missing=='old_namespace':previous['summary']['migrated_identity_namespace']='other'
    elif missing=='binding':account['connector_identities']['statement']='unconfirmed'
    elif missing=='constraint':account['connector_identity_constraints']['statement'][0]['expected']='different-old'
    elif missing=='length':account['connector_identity_constraints']['statement'][0]['length']=8
    elif missing=='platform':account['platform_id']='other-platform'
    vault.put('account',account['id'],account)
    for s in (current,previous):vault.put('snapshot',s['id'],s)
    candidates=carry_candidates(vault,[row])
    if missing is None:assert candidates[0]['cost']=='80'
    else:assert candidates==[]
