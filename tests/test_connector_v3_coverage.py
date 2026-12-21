"""Cross-method coverage is declared in the package, never selected by its ID."""
import copy
from datetime import datetime,timedelta,timezone
from decimal import Decimal

import pytest

from backend.connector_v3.coverage import describe,compose
from backend.connector_v3.schema import Batch,Manifest
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.service import ConnectionBody
from backend.models import Snapshot
from backend.portfolio import dashboard,latest_snapshots,save_snapshot,holding_id
from backend.backup import export_backup,restore_backup
from backend.vault import Vault
from tests.test_connector_v3_usmart_statement import installed,pdf,statement_text,package,fast_wasm


def connection(installed,method):
    service,account,p=installed
    return service.configure(ConnectionBody(adapter_id=p['id'],account_id=account,method=method,
        scopes=p['manifest']['methods'][method]['scopes'],desktop_navigation=method.startswith('desktop'),
        accepted_digest=p['active'],accepted_permissions=p['permissions']))['id']


def desktop_snapshot(installed,scope,*,as_of='2026-09-09T00:00:00+08:00',value='80',symbol='SYNTH',fetched='2026-10-01T00:00:00Z'):
    service,account,p=installed
    m=Manifest.model_validate(service.load(p['id']).contents()[0])
    holding=({'symbol':symbol,'name':'合成股票','market':'us_stock','category':'stock','currency':'USD','quantity':'1','price':value,'value':value}
        if scope=='desktop_us_equities' else {'symbol':'CASH.USD','name':'合成现金','category':'cash','currency':'USD','quantity':value,'price':'1','value':value})
    batch=Batch(scope=scope,kind='quantity_value',as_of=as_of,timestamp_kind='retrieved',holdings=[holding],totals={'USD':value},evidence=['synthetic'])
    return Snapshot(source='custom.'+p['id'],platform_id=p['id'],account_id=account,account=account,partition_id=scope,
        as_of=batch.as_of,fetched_at=fetched,holdings=[holding],source_hash=scope+as_of+value+fetched,
        method='connector',adapter={'protocol':3,'id':p['id']},summary={'totals':batch.totals,**describe(m,batch)})


def test_statement_stocks_and_cash_choose_independent_winners_and_keep_debt(installed):
    service,_,_=installed;key=connection(installed,'file')
    text=statement_text().replace('期末负债总额 0.00','期末负债总额 10.00').replace('期末净资产 150.01','期末净资产 140.01')
    service.commit(service.preview(key,data=pdf(text))['preview_id'])
    save_snapshot(service.vault,desktop_snapshot(installed,'desktop_us_equities'))
    rows=latest_snapshots(service.vault)
    assert {h['symbol'] for s in rows for h in s['holdings']}=={'SYNTH','CASH.USD'}
    assert sum(Decimal(v) for s in rows for v in s['liabilities'].values())==10
    save_snapshot(service.vault,desktop_snapshot(installed,'desktop_usd_cash',value='25'))
    assert sum(Decimal(h['value']) for s in latest_snapshots(service.vault) for h in s['holdings'])==105
    # A newer complete statement supersedes both desktop ranges.
    service.commit(service.preview(key,data=pdf(statement_text().replace('2026-09-08','2026-09-10')))['preview_id'])
    assert {h['symbol'] for s in latest_snapshots(service.vault) for h in s['holdings']}=={'AAA','BBB','ROUNDING.USD','CASH.USD'}


def test_equal_source_dates_use_commit_order_and_ids_remain_stable(installed):
    service,_,_=installed;key=connection(installed,'file')
    service.commit(service.preview(key,data=pdf(statement_text()))['preview_id'])
    original=next(s for s in service.vault.all('snapshot') if s['partition_id']=='holdings')
    old=next(h for h in original['holdings'] if h['symbol']=='AAA')
    now=datetime.now(timezone.utc)+timedelta(seconds=1)
    snap=desktop_snapshot(installed,'desktop_us_equities',as_of='2026-09-08T00:00:00+08:00',symbol='AAA',fetched=now.isoformat())
    assert holding_id(original,old)==holding_id(snap.model_dump(mode='json'),snap.holdings[0].model_dump(mode='json'))
    save_snapshot(service.vault,snap)
    assert next(h for s in latest_snapshots(service.vault) for h in s['holdings'] if h['symbol']=='AAA')['value']=='80'


def test_complete_empty_source_clears_older_positions_without_cross_account_effect(installed):
    service,account,p=installed;key=connection(installed,'file')
    save_snapshot(service.vault,desktop_snapshot(installed,'desktop_us_equities',as_of='2026-09-07T00:00:00+08:00'))
    text=statement_text();a=text.index('AAA ');b=text.index('期权做多持仓记录');text=text[:a]+text[b:]
    text=text.replace('期末股票市值 100.01','期末股票市值 0.00').replace('期末净资产 150.01','期末净资产 50.00')
    other=service.create_account(p['id'],'另一合成账户')['id']
    save_snapshot(service.vault,desktop_snapshot((service,other,p),'desktop_us_equities',as_of='2026-09-07T00:00:00+08:00'))
    service.commit(service.preview(key,data=pdf(text))['preview_id'])
    assert all(h['category']=='cash' for s in latest_snapshots(service.vault) if s['account_id']==account for h in s['holdings'])
    assert any(s['account_id']==other and s['holdings'] for s in latest_snapshots(service.vault))


def test_coverage_rejects_out_of_range_or_ambiguous_holdings(installed):
    service,_,p=installed;m=service.load(p['id']).contents()[0]
    cash=Batch(scope='desktop_us_equities',kind='quantity_value',as_of='2026-01-01T00:00:00Z',
        timestamp_kind='source',holdings=[{'symbol':'CASH.USD','name':'cash','category':'cash','currency':'USD','quantity':'1','value':'1'}],
        totals={'USD':'1'},evidence=['r1'])
    with pytest.raises(ConnectorError,match='EVIDENCE'):describe(m,cash)
    cash.scope='holdings';cash.holdings[0].market='us_stock'
    with pytest.raises(ConnectorError,match='EVIDENCE'):describe(m,cash)


def test_overlapping_read_and_stale_preview_cannot_race_statement_with_desktop(installed):
    service,account,p=installed;key=connection(installed,'file')
    service.active['other']={'account_id':account,'adapter_id':p['id'],'scopes':['desktop_us_equities'],'coverage_slots':{'us_equities'}}
    with pytest.raises(ConnectorError,match='BUSY'):service.preview(key,data=pdf(statement_text()))
    service.active.clear()
    preview=service.preview(key,data=pdf(statement_text()))
    save_snapshot(service.vault,desktop_snapshot(installed,'desktop_usd_cash'))
    with pytest.raises(ConnectorError,match='CONFLICT'):service.commit(preview['preview_id'])
    assert len(service.vault.all('snapshot'))==1


def test_generic_coverage_metadata_survives_backup_and_missing_package(installed,tmp_path):
    service,_,p=installed;key=connection(installed,'file')
    service.commit(service.preview(key,data=pdf(statement_text()))['preview_id'])
    save_snapshot(service.vault,desktop_snapshot(installed,'desktop_usd_cash',value='25'))
    recovered=Vault(tmp_path/'restored',test_key=b'x'*32)
    try:
        restore_backup(recovered,export_backup(service.vault,'synthetic-backup-password'),'synthetic-backup-password')
        assert not recovered.all('connector_blob')
        rows=latest_snapshots(recovered)
        assert sum(Decimal(h['value']) for s in rows for h in s['holdings'])==Decimal('125.01')
    finally:recovered.db.close()
