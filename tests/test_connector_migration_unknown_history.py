"""Unreferenced earlier history is never proved by the later account Key."""
from copy import deepcopy
import hashlib
import json
from decimal import Decimal

import pytest

from backend.adapters.package import digest
from backend.adapters.metadata import LegacyAdapterMetadata
from backend.connector_v3.errors import ConnectorError
from backend.models import Snapshot
from backend.portfolio import save_snapshot,latest_snapshots,dashboard,holding_id
from backend.import_management import RemovalTarget,RemovalBody,removal_plan,remove_imports
from backend.backup import export_backup,restore_backup
from backend.vault import Vault
from tests.test_connector_v3_binance import installed,fast_wasm
from tests.test_connector_v3_binance_migration import legacy,inspect


@pytest.fixture
def unidentified(legacy):
    service,_,_,_=legacy;v=service.vault
    old=next(s for s in v.all('snapshot') if s['source']=='binance_spot')
    old['summary'].pop('connection_ref');v.put('snapshot',old['id'],old)
    save_snapshot(v,Snapshot(source=old['source'],account=old['account'],method='api',as_of='2026-09-10T00:00:00Z',
        holdings=[dict(symbol='BTC',name='Synthetic current',category='crypto',currency='USD',quantity='4',price='30')],
        summary={'connection_ref':hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest()}))
    v.delete('meta','indexed')
    return legacy,old


def approve(unidentified,link):
    legacy,old=unidentified;service,_,_,_=legacy;p=inspect(legacy)
    current=next(e['target'] for e in p['migration']['partition_associations'] if not e['history_only'])
    values={}
    for i in p['migration']['issues']:
        if i['id'].startswith('split_'):values[i['id']]='split'
        elif i['id'].startswith('family_'):values[i['id']]='own'
        elif i['id'].startswith('account_'):
            values[i['id']]='family_'+digest(current.encode())[:32] if link and '较早记录没有凭证引用' in i['description'] else 'own'
        else:values[i['id']]='none'
    p=service.resolve_migration(p['preview_id'],values)
    children={i['id']:'fresh' if i['id'].startswith('manual_') else i['options'][-1]['id'] for i in p['migration']['issues'] if not i.get('reset_review')}
    if children:p=service.resolve_migration(p['preview_id'],{**values,**children})
    assert p['migration']['ready']
    return p


@pytest.mark.parametrize('link',[False,True])
@pytest.mark.parametrize('one_family',[False,True])
def test_earlier_unknown_record_requires_explicit_history_choice_even_with_only_one_known_key(unidentified,link,one_family):
    legacy,old=unidentified;service,_,_,_=legacy;v=service.vault
    if one_family:
        for row in v.all('snapshot'):
            if row['source'] in ('binance_earn','binance_funding'):
                row['summary']['connection_ref']=hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest();v.put('snapshot',row['id'],row)
        v.delete('meta','indexed')
    original=deepcopy(v.all('snapshot'));before=dashboard(v)
    stored=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall();p=inspect(legacy)
    issue=next(i for i in p['migration']['issues'] if '较早记录没有凭证引用' in i['description'])
    assert issue['reset_review'] and not p['migration']['ready']
    assert any(e['history_only'] and e['reference_missing'] for e in p['migration']['partition_associations'])
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==stored
    assert 'OTHER-SYNTHETIC-KEY' not in json.dumps(p) and hashlib.sha256(b'OTHER-SYNTHETIC-KEY').hexdigest() not in json.dumps(p)
    with pytest.raises(ConnectorError,match='MIGRATION'):
        service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    p=approve(unidentified,link);service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    older=v.get('snapshot',old['id']);current=next(s for s in v.all('snapshot') if s['source']=='binance_spot' and s['id']!=old['id'])
    assert (older['summary']['coverage_account_id']==current['summary']['coverage_account_id']) is link
    assert older['summary']['migration_archive_only'] and older['summary'].get('connection_ref') is None
    assert old['id'] not in {s['id'] for s in latest_snapshots(v,include_empty=True)}
    assert len([c for c in service.connections() if c['method']=='api' and c['scopes']==['spot']])==1
    for prior in original:
        saved=v.get('snapshot',prior['id'])
        for field in ('account_id','partition_id','holdings','as_of','connection_id'):assert saved.get(field)==prior.get(field)
        assert [holding_id(saved,h) for h in saved['holdings']]==[holding_id(prior,h) for h in prior['holdings']]
    # Separating unknown stocks is an explicit existing choice; the Spot head
    # and its original known-price BTC quantity must remain unchanged.
    assert next(s for s in latest_snapshots(v) if s['source']=='binance_spot')['holdings'][0]['quantity']=='4'
    after=dashboard(v)
    assert sum(Decimal(h['value'] or 0) for h in after['holdings'] if h['category']=='crypto')==sum(
        Decimal(h['value'] or 0) for h in before['holdings'] if h['category']=='crypto')


def test_clearing_the_later_source_does_not_reactivate_unidentified_earlier_holdings(unidentified):
    legacy,old=unidentified;service,_,_,_=legacy;v=service.vault;p=approve(unidentified,False)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    key=next(c['id'] for c in service.connections() if c['method']=='api' and c['scopes']==['spot'])
    plan=removal_plan(v,RemovalTarget(connection_id=key))[0]
    with v.transaction():remove_imports(v,RemovalBody(connection_id=key,revision=plan['revision']))
    assert v.get('snapshot',old['id']) and all(s['source']!='binance_spot' for s in latest_snapshots(v,include_empty=True))


def test_portable_history_keeps_the_manual_association_and_archive_status_without_authority(unidentified,tmp_path):
    legacy,old=unidentified;service,_,_,_=legacy;v=service.vault;p=approve(unidentified,False)
    service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    restored=Vault(tmp_path/'unknown-portable',test_key=b'U'*32)
    try:
        restore_backup(restored,export_backup(v,'synthetic-unknown-history-password'),'synthetic-unknown-history-password')
        assert restored.get('snapshot',old['id'])==v.get('snapshot',old['id'])
        assert old['id'] not in {s['id'] for s in latest_snapshots(restored,include_empty=True)}
        assert not restored.all('secret') and not restored.all('connector_blob')
        assert all(not c['grant'] and not c['verified'] and c['schedule']['mode']=='off' for c in restored.all('connector_connection'))
    finally:restored.db.close()


@pytest.mark.parametrize('kind',['account','snapshot','platform','secret','connector_package'])
def test_unidentified_history_selection_is_applied_in_the_same_install_transaction(unidentified,monkeypatch,kind):
    legacy,_=unidentified;service,_,_,registry=legacy;v=service.vault;p=approve(unidentified,False)
    before=v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall();put=v.put
    def interrupted(record_kind,ident,value):
        if record_kind==kind:raise RuntimeError('Synthetic unknown-history interruption')
        return put(record_kind,ident,value)
    monkeypatch.setattr(v,'put',interrupted)
    with pytest.raises(RuntimeError):service.install(p['preview_id'],p['digest'],p['permission_hash'],migrate_legacy=True)
    assert v.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before
    assert p['preview_id'] in service.previews and LegacyAdapterMetadata(v).export('org.folio.binance')
