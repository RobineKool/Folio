"""Cost review commits use one transaction, with synthetic source snapshots."""
from datetime import timedelta
from decimal import Decimal,localcontext

import pytest

from tests.fixtures.legacy_binance_costs import sync_costs,store_basis
from backend.vault import Vault
from tests.test_connector_v3_binance_baseline import PooledSource
from backend.connectors import SyncError


@pytest.mark.parametrize('failure',['cost_report','cost_report_history','cost_basis_history','cost_binance_basis'])
def test_report_basis_or_history_write_failure_rolls_back_all_three_wallets(tmp_path,monkeypatch,failure):
    vault=Vault(tmp_path,test_key=b'P'*32);source=PooledSource()
    try:
        sync_costs(vault,source);first=vault.get('cost_report','binance')
        store_basis(vault,first,'AAA','80','confirmed_history')
        before=vault.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()
        source.through+=timedelta(days=1);source.extra=Decimal('0.01');source.earned='0.11'
        original=vault.put
        def put(kind,key,value):
            if kind==failure:raise RuntimeError('Synthetic commit interruption')
            return original(kind,key,value)
        monkeypatch.setattr(vault,'put',put)
        with pytest.raises(RuntimeError,match='Synthetic commit interruption'):sync_costs(vault,source)
        assert vault.db.execute('SELECT kind,id,payload FROM records ORDER BY kind,id').fetchall()==before
    finally:vault.db.close()


def test_manual_pool_basis_change_during_acquisition_cannot_be_overwritten(tmp_path,monkeypatch):
    vault=Vault(tmp_path,test_key=b'P'*32);source=PooledSource()
    try:
        sync_costs(vault,source);first=vault.get('cost_report','binance');store_basis(vault,first,'AAA','80','confirmed_history')
        original=source.request;changed=[];snapshot_ids={s['id'] for s in vault.all('snapshot')}
        def request(*args):
            if not changed:
                store_basis(vault,first,'AAA','150','manual_pool');changed.append(True)
            return original(*args)
        monkeypatch.setattr(source,'request',request)
        source.through+=timedelta(days=1);source.extra=Decimal('0.01');source.earned='0.11'
        with pytest.raises(SyncError):sync_costs(vault,source)
        assert {s['id'] for s in vault.all('snapshot')}==snapshot_ids
        assert vault.get('cost_report','binance')['id']==first['id']
        assert vault.all('cost_binance_basis')[0]['cost']=='150'
        assert vault.all('cost_binance_basis')[0]['origin']=='manual_pool'
    finally:vault.db.close()


@pytest.mark.parametrize('precision',[6,28,80,160])
def test_three_wallet_quantity_sum_does_not_round_into_a_false_reconciliation(tmp_path,precision):
    from backend.models import Snapshot
    from tests.fixtures.legacy_binance_costs import SOURCES
    source=PooledSource();start=int(source.initial.timestamp()*1000)
    weights=('123456789012345678901234567890.12345','0.00001','0')
    with localcontext() as exact:
        exact.prec=160
        snapshots={name:Snapshot(source=name,account='Synthetic exact pool',as_of=source.initial,method='api',
            holdings=[dict(symbol='AAA',name='Synthetic',currency='USD',quantity=weight)],summary={'connection_ref':source.connection})
            for name,weight in zip(SOURCES,weights)}
    def request(path,params):
        if path=='/api/v3/myTrades':return [dict(symbol='AAAUSDT',id=1,isBuyer=True,time=start-1,
            qty='123456789012345678901234567890.12346',quoteQty='80',commission='0',commissionAsset='AAA')]
        if path.endswith('/history/rewardsRecord'):return {'rows':[],'total':0}
        if path=='/sapi/v1/convert/tradeFlow':return {'list':[],'moreData':False}
        return []
    source.crypto=lambda name:snapshots[name];source.request=request
    vault=Vault(tmp_path,test_key=b'P'*32)
    try:
        with localcontext() as context:
            context.prec=precision
            sync_costs(vault,source)
            row=vault.get('cost_report','binance')['rows'][0]
            assert row['quantity']=='123456789012345678901234567890.12346' and row['candidate_cost']=='80'
    finally:vault.db.close()
