"""Declarative PDF text reconstruction versus the frozen statement baseline."""
import copy
from decimal import Decimal
from pathlib import Path
import threading
import time

import pytest

from backend.adapters.package import read_json
from backend.connector_v3.text_evidence import reconstruct,TextPortfolioProof
from backend.connector_v3.evidence import statement
from backend.connector_v3.errors import ConnectorError
from tests.reference.statement import parse_text
from tests.reference.data import statement_text

PROOF=Path(__file__).parents[1]/'backend/connector_v3/packages/usmart/statement-proof.json'


@pytest.fixture
def proof():
    from backend.connector_v3.schema import Manifest
    from backend.connector_v3.evidence import statement_proof
    manifest = Manifest.model_validate_json((PROOF.parent / 'manifest.json').read_bytes())
    return statement_proof(manifest, read_json(PROOF.read_bytes()))


@pytest.mark.parametrize('replacement',['50.00','50.01'])
def test_original_row_amounts_settlement_cash_debt_and_rounding_match_baseline(proof,replacement):
    source=statement_text().replace('50.00 60.00%',replacement+' 60.00%')
    identity,batch=reconstruct(proof,{'text':source},'r1');old=parse_text(source,'synthetic')
    assert identity.value=='12345678' and batch.as_of==old.as_of
    assert Decimal(batch.totals['USD'])==sum(h.value for h in old.holdings)
    assert batch.liabilities=={'USD':'0.00'}
    assert len(batch.holdings)==len(old.holdings)
    for new,previous in zip(batch.holdings,old.holdings):
        assert new.symbol==previous.symbol and new.currency==previous.currency
        for field in ('quantity','price','value','settled','cost'):
            value=getattr(new,field)
            assert (Decimal(value) if value is not None else None)==getattr(previous,field)
    assert any('未交收' in w for w in batch.warnings)


@pytest.mark.parametrize('old,new',[
 ('100.01 期末账户','105.01 期末账户'),('期末净资产 150.01','期末净资产 160.01'),
 ('基金持仓明细\n暂无数据','基金持仓明细\n某基金 USD 99.00'),('市场/币种 美股/USD','市场/币种 港股/HKD'),
 ('AAA 测试甲','AAA'),('BBB 测试乙','AAA 测试甲'),('结单日期 2026-09-08','结单日期 2026-09-08 结单日期 2026-09-09'),
 ('账户号码 12345678','账户号码 12345678 账户号码 12345679'),('50.00 60.00%','49.99 60.00%'),
 ('0.5000 0.5000','-0.5000 0.5000'),('期末账户结余 50.00','期末账户结余 -50.00'),
 ('期末负债总额 0.00','期末负债总额 -1.00'),('期权做多持仓记录','未知段落'),
 ])
def test_missing_or_inconsistent_source_is_rejected(proof,old,new):
    with pytest.raises(ConnectorError):reconstruct(proof,{'text':statement_text().replace(old,new)},'r1')


def test_adjustment_uses_declared_symbol_and_requires_verified_role(proof):
    from backend.row_kinds import check_adjustments
    proof['adjustment_symbol'] = 'DEMO.DIFF'
    _, batch = reconstruct(proof, {'text': statement_text()}, 'r1')
    line, = [row for row in batch.holdings if row.category == 'other']
    assert line.symbol == 'DEMO.DIFF'
    negative = {**line.model_dump(mode='json'), 'value': '-0.01'}
    with pytest.raises(ValueError):
        check_adjustments({'method': 'manual', 'holdings': [negative]})
    check_adjustments({'method': 'connector', 'adapter': {'protocol': 3}, 'holdings': [negative],
                       'summary': {'asset_table': {'adjustments': ['DEMO.DIFF']}}})


def test_valid_empty_stock_inventory_is_proven_by_cash_and_independent_totals(proof):
    source=statement_text();a=source.index('AAA ');b=source.index('期权做多持仓记录')
    source=source[:a]+source[b:]
    source=source.replace('期末股票市值 100.01','期末股票市值 0.00').replace('期末净资产 150.01','期末净资产 50.00')
    _,batch=reconstruct(proof,{'text':source},'r1')
    assert [h.symbol for h in batch.holdings]==['CASH.USD']
    with pytest.raises(ConnectorError):reconstruct(proof,{'text':source.replace('期末股票市值 0.00','期末股票市值 1.00')},'r1')


def test_publisher_patterns_execute_in_bounded_worker_and_cancel(proof):
    expected=reconstruct(proof,{'text':statement_text()},'r1')
    assert statement(proof,{'text':statement_text()},'r1')==expected
    cancel=threading.Event();cancel.set()
    with pytest.raises(ConnectorError,match='CANCELLED'):statement(proof,{'text':statement_text()},'r1',cancel=cancel)


def test_pathological_pattern_cannot_hold_the_host_server(proof):
    proof['identity']['pattern']=r'(?P<value>(a+)+)$'
    start=time.monotonic()
    with pytest.raises(ConnectorError,match='TIMEOUT'):
        statement(proof,{'text':statement_text()+'a'*4000+'!'},'r1',deadline=time.monotonic()+1)
    assert time.monotonic()-start<6


@pytest.mark.parametrize('patch',[{'total_tolerance':'10'},{'total_tolerance':'0.02'},{'net_tolerance':'NaN'},
 {'replacements':{'':'a'}},{'positions':{'start':'a','end':'a'}}])
def test_invalid_proof_bounds_fail_before_execution(proof,patch):
    proof.update(patch)
    with pytest.raises(ValueError):TextPortfolioProof.model_validate(proof)


def test_labels_are_package_data_not_platform_dispatch(proof):
    text=statement_text()
    # Translate every literal label in the declaration and source. Same host
    # algorithm, no platform ID, official key or parser-name branch involved.
    replacements={'账户号码':'Account ID','结单日期':'Date','市场/币种':'Market/Currency',
                  '股票持仓明细':'Positions','碎股持仓明细':'Fractions','期权做多持仓记录':'Options',
                  '期末股票市值':'Securities','期末账户结余':'Cash','期末负债总额':'Debt','期末净资产':'Net'}
    import json
    encoded=json.dumps(proof,ensure_ascii=False)
    for old,new in replacements.items():encoded=encoded.replace(old,new);text=text.replace(old,new)
    _,batch=reconstruct(json.loads(encoded),{'text':text},'r1')
    assert batch.totals=={'USD':'150.01'}
