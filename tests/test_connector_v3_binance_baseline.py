"""Stage-six oracle preparation only: no new runtime or live credentials.

Keep these inputs/expectations independent of a future Binance Wasm. They
deliberately exercise the frozen legacy package and native arithmetic first.
"""
import copy
import hashlib
import json
from datetime import datetime,timezone,timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from backend.adapters.official import crypto_snapshot
from tests.fixtures.legacy_binance_costs import (DAY,SOURCES,applied_costs,basis_key,dedupe,reconstruct,
    store_basis,sync_costs,with_reward_checkpoint)
from backend.connectors import SyncError,reconstruct_stocks
from backend.models import Snapshot
from backend.portfolio import latest_snapshots,save_snapshot
from backend.vault import Vault
from tests.fixtures.legacy_archives import historical_parser_package

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/'tests/fixtures/binance_stage6_baseline.json'
BASELINE=json.loads(FIXTURE.read_text(encoding='utf-8'))


def decimal_equal(actual,expected):
    if expected is None:assert actual is None
    else:assert actual is not None and Decimal(str(actual))==Decimal(expected)


@pytest.fixture(scope='module')
def legacy():
    declaration=BASELINE['legacy_package']
    package=historical_parser_package('org.folio.binance')
    assert package['digest']==declaration['digest']
    assert package['manifest']['version']==declaration['version']
    return package


@pytest.mark.parametrize('case',BASELINE['wallets'],ids=lambda case:case['name'])
def test_frozen_three_wallet_inputs_before_migration(legacy,case):
    quotes={key:Decimal(value) for key,value in case['prices'].items()}
    fx=Decimal(case['usdt_usd']) if case['usdt_usd'] is not None else None
    snap=crypto_snapshot(legacy,case['responses'],(quotes,fx),'a'*64)
    expected=case['expected']
    assert snap.source==expected['source']
    assert snap.summary['connection_ref']=='a'*64
    assert len(snap.holdings)==len(expected['holdings'])
    for actual,row in zip(snap.holdings,expected['holdings']):
        assert actual.symbol==row['symbol'] and actual.currency=='USD'
        for name in ('quantity','price','value','cost'):decimal_equal(getattr(actual,name),row[name])
    if expected['flexible_amounts'] is None:assert 'flexible_amounts' not in snap.summary
    else:
        assert {a:Decimal(q) for a,q in snap.summary['flexible_amounts'].items()}=={
            a:Decimal(q) for a,q in expected['flexible_amounts'].items()}


def check_cost(row,expected):
    for name in ('reconstructed_quantity','candidate_cost','rewards'):decimal_equal(row[name],expected[name])
    for name in ('trades','continued'):assert row[name]==expected[name]
    assert {a:Decimal(q) for a,q in row['fees'].items()}=={a:Decimal(q) for a,q in expected['fees'].items()}
    assert row['currency']=='USDT'


@pytest.mark.parametrize('case',BASELINE['costs'],ids=lambda case:case['name'])
def test_frozen_pooled_cost_inputs_before_migration(case):
    row=reconstruct(case['asset'],Decimal(case['closing']),dedupe(case['events']),case['basis'])
    check_cost(row,case['expected'])


@pytest.mark.parametrize('case',BASELINE['checkpoints'],ids=lambda case:case['name'])
def test_frozen_cumulative_reward_input_before_migration(case):
    events,used=with_reward_checkpoint(case['asset'],dedupe(case['events']),case['basis'],case['meters'],case['end'])
    assert used is case['expected']['used_checkpoint']
    check_cost(reconstruct(case['asset'],Decimal(case['closing']),events,case['basis']),case['expected'])


@pytest.mark.parametrize('case',BASELINE['stocks'],ids=lambda case:case['name'])
def test_frozen_equity_reconstruction_input_before_migration(case):
    rows=reconstruct_stocks(case['baseline'],case['fills'],case['after_ms'])
    assert len(rows)==len(case['expected'])
    for actual,row in zip(rows,case['expected']):
        assert actual.symbol==row['symbol'] and actual.currency=='USD'
        decimal_equal(actual.quantity,row['quantity'])
        decimal_equal(actual.cost,row['cost'])


class PooledSource:
    """Complete synthetic inputs for the existing three-wallet review."""
    key='synthetic-stage-six-key'
    initial=datetime(2026,9,8,tzinfo=timezone.utc)

    def __init__(self):
        self.through=self.initial
        self.earned='0.1'
        self.extra=Decimal(0)
        self.queries=[]
        self.fail_source=None

    @property
    def connection(self):return hashlib.sha256(self.key.encode()).hexdigest()

    def check_permissions(self):pass

    def crypto(self,source):
        if self.fail_source==source:raise SyncError('Synthetic partition failure')
        quantity={'binance_spot':Decimal(1),'binance_earn':Decimal(2)+self.extra,'binance_funding':Decimal(1)}[source]
        holdings=[dict(symbol='AAA',name='Synthetic principal',category='crypto',currency='USD',quantity=quantity,price='30')]
        if source=='binance_spot':holdings.append(dict(symbol='LDBTC',name='Synthetic receipt',currency='USD',quantity='99'))
        if source=='binance_funding':holdings.append(dict(symbol='EQ_AAPL',name='Synthetic real equity',currency='USD',quantity='8'))
        summary={'connection_ref':self.connection,'usdt_usd':'0.9'}
        if source=='binance_earn':summary['flexible_reward_meters']={'AAA':{'AAA001':self.earned}}
        return Snapshot(source=source,account='Synthetic baseline pool',as_of=self.through,method='api',holdings=holdings,summary=summary)

    def prices(self):return {'AAAUSDT':Decimal(30)},Decimal('0.9')

    def request(self,path,params):
        self.queries.append((path,copy.deepcopy(params)))
        start=int(self.initial.timestamp()*1000)
        if path=='/api/v3/myTrades':
            assert params=={'symbol':'AAAUSDT','fromId':0,'limit':1000}
            return [dict(symbol='AAAUSDT',id=1,isBuyer=True,time=start-2*DAY,qty='3.9',quoteQty='80',commission='0',commissionAsset='AAA')]
        if path.endswith('/history/rewardsRecord'):
            assert params['current']==1 and params['size']==100
            rows=[]
            if '/flexible/' in path:
                stamp=start-DAY if self.extra==0 else start+DAY//2
                if params['startTime']<=stamp<=params['endTime']:
                    rows=[dict(asset='AAA',time=stamp,rewards='0.02' if self.extra==0 else '0.005')]
            return {'rows':rows,'total':len(rows)}
        if path=='/sapi/v1/convert/tradeFlow':return {'list':[],'moreData':False}
        assert path in ('/sapi/v1/capital/deposit/hisrec','/sapi/v1/capital/withdraw/history')
        return []


def test_frozen_three_wallet_review_window_checkpoints_and_replay(tmp_path):
    vault=Vault(tmp_path,test_key=b'b'*32);source=PooledSource()
    sync_costs(vault,source)
    first=vault.get('cost_report','binance');row=first['rows'][0]
    assert first['through']-first['start']==89*DAY
    assert [r['asset'] for r in first['rows']]==['AAA']  # No LD receipts or EQ equities in the crypto pool.
    assert len(first['snapshot_ids'])==3 and first['pairs']==['AAAUSDT']
    assert Decimal(row['quantity'])==4 and Decimal(row['candidate_cost'])==80 and not row['continued']
    assert Decimal(row['rewards'])==Decimal('0.1') and len(first['flows'])==2
    assert vault.all('cost_binance_basis')==[]  # Initial cumulative counter still requires confirmation.
    for product in ('flexible','locked'):
        windows=[(p['startTime'],p['endTime']) for path,p in source.queries if f'/{product}/history/' in path]
        assert len(windows)==4 and windows[0][0]==first['start'] and windows[-1][1]==first['through']
        assert all(end-start<29*DAY for start,end in windows)
        assert all(left[1]+1==right[0] for left,right in zip(windows,windows[1:]))
    # Stand-in for an explicit reviewed initial baseline; no automatic acceptance.
    store_basis(vault,first,'AAA','80','confirmed_history')
    source.through+=timedelta(days=1);source.extra=Decimal('0.01');source.earned='0.11'
    sync_costs(vault,source)
    second=vault.get('cost_report','binance');basis=vault.get('cost_binance_basis',basis_key(source.connection,'AAA'))
    assert second['rows'][0]['continued'] and Decimal(second['rows'][0]['quantity'])==Decimal('4.01')
    assert Decimal(second['rows'][0]['candidate_cost'])==80 and Decimal(second['rows'][0]['rewards'])==Decimal('0.01')
    assert Decimal(basis['flexible_rewards']['AAA001'])==Decimal('0.11')
    history=vault.get('cost_report_history',second['id'])
    assert history['flows_since']==first['through'] and len(history['flows'])==1
    assert all(e['time']>history['flows_since'] for e in history['flows'])
    old_allocation=BASELINE['known_legacy_limits']['pooled_allocation']
    allocated={vault.get('snapshot',snapshot_id)['source']:Decimal(row['cost'])
        for (snapshot_id,symbol),row in applied_costs(vault,latest_snapshots(vault)).items()}
    assert sum((Fraction(value) for value in allocated.values()),Fraction())==Fraction(80)
    assert Decimal(basis['cost'])==Decimal(old_allocation['confirmed_cost'])
    old_total=sum((Fraction(cost) for cost in old_allocation['wallet_costs'].values()),Fraction())
    assert Fraction(basis['cost'])-old_total==Fraction(old_allocation['unallocated'])
    for name,quantity in [('binance_spot','1'),('binance_earn','2.01'),('binance_funding','1')]:
        assert abs(Fraction(allocated[name])-Fraction(80)*Fraction(quantity)/Fraction('4.01'))<Fraction('1e-35')
    sync_costs(vault,source)
    replay=vault.get('cost_report','binance')
    assert replay['snapshot_ids']==second['snapshot_ids']
    assert Decimal(replay['rows'][0]['rewards'])==0 and Decimal(replay['rows'][0]['candidate_cost'])==80
    assert Decimal(vault.get('cost_binance_basis',basis_key(source.connection,'AAA'))['quantity'])==Decimal('4.01')


@pytest.mark.parametrize('days,continued',[(89,True),(90,False)])
def test_frozen_eighty_nine_day_baseline_boundary(tmp_path,days,continued):
    vault=Vault(tmp_path,test_key=b'b'*32);source=PooledSource()
    sync_costs(vault,source);first=vault.get('cost_report','binance')
    store_basis(vault,first,'AAA','80','confirmed_history')
    source.through+=timedelta(days=days)
    sync_costs(vault,source)
    row=vault.get('cost_report','binance')['rows'][0]
    assert row['continued'] is continued
    decimal_equal(row['candidate_cost'],'80' if continued else None)
    if not continued:
        assert '89' in row['reason']
        assert vault.get('cost_binance_basis',basis_key(source.connection,'AAA'))['through']==first['through']


def test_frozen_partial_wallet_failure_preserves_previous_review_and_snapshots(tmp_path):
    vault=Vault(tmp_path,test_key=b'b'*32);source=PooledSource()
    sync_costs(vault,source)
    before=copy.deepcopy(vault.all('snapshot'));report=copy.deepcopy(vault.get('cost_report','binance'))
    source.through+=timedelta(days=1);source.fail_source=SOURCES[1]
    with pytest.raises(SyncError,match='Synthetic partition failure'):sync_costs(vault,source)
    assert vault.all('snapshot')==before and vault.get('cost_report','binance')==report


def test_pooled_allocation_requires_the_exact_confirmed_quantity_and_is_order_stable(tmp_path):
    vault=Vault(tmp_path,test_key=b'b'*32);source=PooledSource();ids=[]
    for name,quantity in zip(SOURCES,('123456789012345678901234567890.12345','.00001','0')):
        snap=Snapshot(source=name,account='Synthetic precise pool',as_of=source.initial,method='api',
            holdings=[dict(symbol='AAA',name='Synthetic principal',currency='USD',quantity=quantity)],
            summary={'connection_ref':source.connection})
        ids.append(save_snapshot(vault,snap)['id'])
    key=basis_key(source.connection,'AAA')
    record=dict(connection=source.connection,asset='AAA',quantity='123456789012345678901234567900',cost='80',
        through=int(source.initial.timestamp()*1000),snapshot_ids=ids,origin='confirmed_history',at=source.initial.isoformat())
    vault.put('cost_binance_basis',key,record)
    current=latest_snapshots(vault)
    # The previous default precision can round the actual sum to this number.
    # A rounded match is insufficient to apply the independently confirmed pool.
    assert applied_costs(vault,current)=={}
    record['quantity']='123456789012345678901234567890.12346'
    vault.put('cost_binance_basis',key,record)
    result=applied_costs(vault,current)
    assert result==applied_costs(vault,list(reversed(current)))
    assert len(result)==3 and sum((Fraction(r['cost']) for r in result.values()),Fraction())==80
    assert vault.get('cost_binance_basis',key)==record
