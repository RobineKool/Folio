"""Receipt units remain raw; only verified positive target quantities match.

All platforms, accounts, credentials, sources and balances here are synthetic.
"""
import copy
from dataclasses import replace
from datetime import datetime,timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.adapters.package import canonical,digest
from backend.app import create_app
from backend.connector_v3.evidence import validate_method_proofs,verify
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import permission_digest
from backend.connector_v3.representations import CAPABILITY,describe,match
from backend.connector_v3.schema import Manifest
from backend.identities import current_key
from backend.models import Holding,Snapshot
from backend.portfolio import dashboard,holding_id,save_snapshot
from backend.vault import Vault
from tests.test_connector_v3_http_quantity_sources import composed,COMBINED
from tests.test_connector_v3_http_numbered_pages import AT


def related(*,group='flexible',empty=False):
    original,value,bodies=composed(root=True,empty=empty)
    raw=original.model_dump(mode='json');raw['id']='dev.independent.receipts'
    raw['name']='Synthetic custodian';raw['required_host_capabilities'].append(CAPABILITY)
    raw['scopes']['wallet']={'label':'Receipt ledger','description':'Raw shares','kind':'quantity',
        'representations':[{'market':'synthetic_receipt','symbol':'R-BTC','target_scope':'fund',
            'target_market':'crypto','target_symbol':'BTC','group':group,'label':'Synthetic flexible balance','max_age_seconds':86400}]}
    proof=raw['methods']['api']['proof'];proof['scopes']['fund']['sources'][0]['group']='flexible'
    method=raw['methods']['api'];method['scopes']=method['default_scopes']=['fund','wallet'];method['operations'].append('wallet')
    operation=copy.deepcopy(raw['operations']['locked']);operation['spec']['path']='/v1/wallet'
    operation['spec']['rows']['items']['fields']={f:{'path':f} for f in ('coin','quantity')}
    raw['operations']['wallet']=operation
    proof['operations']['wallet']={'rows':'items','unique':['coin']}
    proof['scopes']['wallet']={'evidence':['wallet'],'sources':[{'operation':'wallet','symbol':'coin','quantities':['quantity']}],
        'market':'synthetic_receipt','unknown_market':'synthetic_receipt','unknown_currency':'USD','category':'other'}
    bodies['wallet']=[(None,[{'coin':'R-BTC','quantity':'2'},{'coin':'R-UNKNOWN','quantity':'5'}])]
    manifest=Manifest.model_validate(raw)
    receipts=[copy.deepcopy(next(iter(value.receipts.values())))];second={}
    for turn in range(2):
        for name in sorted(n for n in bodies if n!='identity'):
            second[name]=[]
            for page,body in bodies[name]:
                response={'count':len(body),'items':body} if isinstance(body,list) else body
                receipts.append({'operation':name,'arguments':{'page':page} if page is not None else {},'at':AT,
                    'data':{'response':copy.deepcopy(response),'response_hash':digest(canonical(body))},'complete':False,'empty':False})
                second[name].append('r'+str(len(receipts)))
    receipts.append(copy.deepcopy(receipts[0]));result=copy.deepcopy(value.result)
    result['identity']['evidence']=['r1','r'+str(len(receipts))]
    batch=result['batches'][0];batch['evidence']=[r for name in ('fund','locked') for r in second[name]]
    batch['empty_evidence']=batch['evidence'][-1] if empty else None
    wallet=copy.deepcopy(batch);wallet.update(scope='wallet',evidence=second['wallet'],empty_evidence=None,holdings=[
        {**Holding(market='synthetic_receipt',symbol=s,name=s,quantity=q,currency='USD',category='other').model_dump(mode='json'),
            'reported_returns':None} for s,q in [('R-BTC','2'),('R-UNKNOWN','5')]])
    for h in wallet['holdings']:h.pop('quote_approved',None)
    result['batches'].append(wallet)
    return manifest,replace(value,result=result,receipts={'r'+str(i+1):r for i,r in enumerate(receipts)}),bodies


def snapshots(manifest,result):
    return [Snapshot(source='custom.'+manifest.id,platform_id=manifest.id,account_id='account',account='account',
        partition_id=b.scope,connection_id='connection',method='connector',as_of=b.as_of,
        holdings=[Holding(**h.model_dump(exclude={'reported_returns'}),quote_approved=True) for h in b.holdings],
        adapter={'protocol':3,'id':manifest.id,'digest':'d'*64},summary={'connector_scope':b.scope,'valuation':'quantity',
            'provider':manifest.name,'identity_kind':'stable','identity_namespace':'account','account_fingerprint':'f'*64,
            **describe(manifest,b,'a'*64)}) for b in result.batches]


@pytest.fixture
def pair(tmp_path):
    manifest,value,_=related();result=verify(manifest,value)
    vault=Vault(tmp_path,test_key=b'R'*32)
    vault.put('account','account',{'id':'account','platform_id':manifest.id,'name':'Synthetic account','partitions':['fund','wallet']})
    for snap in snapshots(manifest,result):save_snapshot(vault,snap)
    yield vault
    vault.db.close()


def receipt(vault):return next(h for h in dashboard(vault)['holdings'] if h['symbol']=='R-BTC')


@pytest.mark.parametrize('group,expected', [('flexible','0.3'),(None,'1')])
def test_independent_groups_are_private_and_units_need_not_equal(group,expected):
    manifest,value,_=related(group=group);validate_method_proofs(manifest)
    result=verify(manifest,value);fund=result.batches[0]
    assert {h.symbol:h.quantity for h in fund.holdings}==COMBINED
    assert fund._quantity_groups=={'flexible':{'crypto:BTC':'0.3','crypto:ETH':'2'}}
    assert 'groups' not in canonical(fund.model_dump(mode='json')).decode()
    source,target=snapshots(manifest,result)[::-1]
    left=source.model_dump(mode='json');right=target.model_dump(mode='json');left['id']='left';right['id']='right'
    matched=match(left,left['holdings'][0],[left,right])
    assert matched and matched['matched_quantity']==expected and matched['total_quantity']=='1'
    assert left['holdings'][0]['quantity']=='2' and matched['provider']=='Synthetic custodian'
    forged=copy.deepcopy(value.result);forged['batches'][0]['_quantity_groups']={'flexible':{'crypto:BTC':'999'}}
    with pytest.raises(ConnectorError):verify(manifest,replace(value,result=forged))


@pytest.mark.parametrize('bad',['capability','duplicate','target','same_scope','chain','value_scope','method','no_target_method','group','age','zero_age','bool_age'])
def test_invalid_relationship_declarations_reject_before_running(bad):
    manifest,_,_=related();raw=manifest.model_dump(mode='json');rule=raw['scopes']['wallet']['representations'][0]
    if bad=='capability':raw['required_host_capabilities'].remove(CAPABILITY)
    elif bad=='duplicate':raw['scopes']['wallet']['representations']*=2
    elif bad=='target':rule['target_scope']='missing'
    elif bad=='same_scope':rule['target_scope']='wallet'
    elif bad=='chain':raw['scopes']['fund']['representations']=[{**rule,'market':'crypto','symbol':'BTC','target_scope':'wallet','target_market':'synthetic_receipt','target_symbol':'R-BTC'}]
    elif bad=='value_scope':raw['scopes']['fund']['kind']='value'
    elif bad=='method':raw['methods']['api']['kind']='file'
    elif bad=='no_target_method':raw['methods']['api']['scopes']=raw['methods']['api']['default_scopes']=['wallet']
    elif bad=='group':rule['group']='missing'
    else:rule['max_age_seconds']={'age':86401,'zero_age':0,'bool_age':True}[bad]
    with pytest.raises((ValidationError,ConnectorError)):validate_method_proofs(Manifest.model_validate(raw))


def test_relationship_terms_are_in_permission_digest():
    manifest,_,_=related();old=permission_digest(manifest)
    raw=manifest.model_dump(mode='json');raw['scopes']['wallet']['representations'][0]['max_age_seconds']=3600
    assert permission_digest(Manifest.model_validate(raw))!=old


def test_group_can_include_multiple_complete_sources_without_resumming_receipt_units():
    manifest,value,_=related();raw=manifest.model_dump(mode='json')
    raw['methods']['api']['proof']['scopes']['fund']['sources'][1]['group']='flexible'
    result=verify(Manifest.model_validate(raw),value)
    assert result.batches[0]._quantity_groups=={'flexible':{'crypto:BTC':'1','crypto:ETH':'2','crypto:USDT':'2'}}
    assert result.batches[1].holdings[0].quantity=='2'


def test_complete_empty_target_retains_raw_receipt_pending():
    manifest,value,_=related(empty=True);result=verify(manifest,value)
    assert result.batches[0].holdings==[] and result.batches[0].empty_evidence
    target,source=snapshots(manifest,result)
    left=source.model_dump(mode='json');right=target.model_dump(mode='json');left['id']='left';right['id']='right'
    assert not match(left,left['holdings'][0],[left,right]) and left['holdings'][0]['quantity']=='2'


@pytest.mark.parametrize('scope',['wallet','fund'])
def test_selecting_one_scope_needs_only_its_sources_and_does_not_fabricate_target(scope):
    manifest,value,_=related();result=copy.deepcopy(value.result)
    result['batches']=[b for b in result['batches'] if b['scope']==scope]
    names={'identity',*manifest.methods['api'].proof['scopes'][scope]['evidence']}
    receipts={ref:r for ref,r in value.receipts.items() if r['operation'] in names}
    verified=verify(manifest,replace(value,result=result,receipts=receipts))
    assert [b.scope for b in verified.batches]==[scope]


@pytest.mark.parametrize('field',['identity_namespace','account_fingerprint'])
def test_missing_stable_source_binding_does_not_exclude_receipt(pair,field):
    source=next(s for s in pair.all('current') if s['partition_id']=='wallet')
    source['summary'].pop(field);pair.put('current',current_key(source),source)
    assert not receipt(pair)['excluded']


def test_matched_receipt_is_excluded_but_raw_snapshot_and_unknown_receipt_survive(pair):
    row=receipt(pair);state=dashboard(pair)
    assert row['is_receipt'] and row['excluded'] and row['hidden_by_default'] and row['exclusion_reason']=='representation_receipt'
    assert row['base_value'] is None and row['unrealized'] is None and row['weight'] is None
    assert state['valuation']['excluded_count']==1 and state['missing_valuations']==4
    unknown=next(h for h in state['holdings'] if h['symbol']=='R-UNKNOWN');assert not unknown['excluded'] and not unknown['is_receipt']
    raw=next(s for s in pair.all('snapshot') if s['partition_id']=='wallet')
    assert raw['holdings'][0]['quantity']=='2' and len(raw['holdings'])==2


@pytest.mark.parametrize('bad',['empty','zero_group','missing_group','nan_group','negative_group','excess_group','missing_target','old','other_key','other_fingerprint','weak','namespace','connection','account','package','manual_remove'])
def test_bad_or_current_empty_target_restores_pending_without_receipt_reimport(pair,bad):
    assert receipt(pair)['excluded']
    current=next(s for s in pair.all('current') if s['partition_id']=='fund');key=current_key(current);before=copy.deepcopy(pair.all('snapshot'))
    if bad=='empty':current['holdings']=[]
    elif bad=='missing_target':current['holdings']=[h for h in current['holdings'] if h['symbol']!='BTC']
    elif bad=='missing_group':current['summary']['representations']['groups']={}
    elif bad in ('zero_group','nan_group','negative_group','excess_group'):
        current['summary']['representations']['groups']['flexible']['crypto:BTC']={'zero_group':'0','nan_group':'NaN','negative_group':'-1','excess_group':'2'}[bad]
    elif bad=='old':current['as_of']=(datetime.fromisoformat(AT)-timedelta(seconds=86401)).isoformat()
    elif bad in ('other_key','package'):current['summary']['representations']['authority']='b'*64
    elif bad=='other_fingerprint':current['summary']['account_fingerprint']='x'*64
    elif bad=='weak':current['summary']['identity_kind']='weak'
    elif bad=='namespace':current['summary']['identity_namespace']='another'
    elif bad in ('connection','account'):current[bad+'_id']='another'
    elif bad=='manual_remove':pair.put('asset_exclusion',current_key(current),{'all':True})
    pair.put('current',key,current)
    # Current-pointer mutation above is a focused fault fixture, not an import.
    row=receipt(pair)
    assert not row['excluded'] and not row['hidden_by_default'] and row['receipt_match'] is None
    assert row['price'] is None and row['price_source']=='凭证待核对'
    assert pair.all('snapshot')==before


def test_hidden_underlying_row_does_not_suppress_a_visible_receipt(pair):
    target=next(s for s in pair.all('current') if s['partition_id']=='fund')
    row=next(h for h in target['holdings'] if h['symbol']=='BTC')
    pair.put('asset_exclusion',current_key(target),{'holdings':{holding_id(target,row):AT}})
    assert not receipt(pair)['excluded']


def test_match_boundary_is_inclusive_but_raw_equality_is_not_required(pair):
    target=next(s for s in pair.all('current') if s['partition_id']=='fund')
    target['as_of']=(datetime.fromisoformat(AT)-timedelta(seconds=86400)).isoformat()
    pair.put('current',current_key(target),target)
    assert receipt(pair)['excluded']


def test_matched_receipt_cannot_be_edited_through_old_editor(pair):
    row=receipt(pair)
    with TestClient(create_app(pair,run_scheduler=False)) as client:
        token=client.get('/api/bootstrap').json()['token']
        response=client.post('/api/holdings/'+row['id'],headers={'X-Folio-Token':token},
            json={'snapshot_id':row['snapshot_id'],'category':'other','risk':'unclassified','cost':'100'})
    assert response.status_code==409 and pair.all('override')==[]


def test_portable_backup_retains_raw_reconciliation_but_excludes_credential_epoch(pair,tmp_path):
    from backend.backup import export_backup,restore_backup
    pair.put('secret','connector:connection',{'api':{'generation':'PRIVATE-SYNTHETIC-EPOCH','values':{'key':'PRIVATE-SYNTHETIC-KEY'}}})
    archive=export_backup(pair,'synthetic-backup-password')
    restored=Vault(tmp_path/'restored',test_key=b'Z'*32)
    try:
        restore_backup(restored,archive,'synthetic-backup-password')
        assert not restored.all('secret') and restored.all('snapshot')==pair.all('snapshot')
        assert receipt(restored)['receipt_match']['matched_quantity']=='0.3'
    finally:restored.db.close()
