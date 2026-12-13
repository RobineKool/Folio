import runpy
from pathlib import Path
from decimal import Decimal
import pytest
from backend.models import Holding
from backend.usmart import parse_text, StatementError
from backend.adapters.package import inspect_package, AdapterError
from backend.adapters.runtime import run_parser, checked_parser_result
from tests.fixtures.legacy_archives import legacy_package


@pytest.fixture(autouse=True)
def legacy_host_version(monkeypatch):
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')

def fixture():
    return runpy.run_path(str(Path(__file__).with_name('test_finance.py')))['statement_text']()

@pytest.mark.parametrize('negative', [False, True])
def test_signed_rounding_in_legacy_and_signed_package(negative):
    text=fixture()
    if negative:text=text.replace('50.00 60.00%', '50.01 60.00%')
    package=inspect_package(legacy_package('org.folio.usmart'))
    parsed=run_parser(package,{'text':text,'pages':[text]})
    legacy=parse_text(text,'synthetic')
    for holdings in [parsed.holdings,legacy.holdings]:
        assert sum(h.value for h in holdings)==Decimal('150.01')
        assert next(h.value for h in holdings if h.symbol=='ROUNDING.USD')==Decimal('-.01' if negative else '.01')
        assert holdings[0].value==Decimal('50.01' if negative else '50.00')
        assert all(h.cost is None for h in holdings)

@pytest.mark.parametrize('replacement', ['50.02', '49.99'])
def test_real_discrepancies_still_rejected(replacement):
    text=fixture().replace('50.00 60.00%', replacement+' 60.00%')
    with pytest.raises(StatementError):parse_text(text,'synthetic')
    package=inspect_package(legacy_package('org.folio.usmart'))
    with pytest.raises(AdapterError,match='股票明细'):run_parser(package,{'text':text,'pages':[text]})

@pytest.mark.parametrize('changes', [{'symbol':'STOCK'},{'value':'-.02'},{'cost':'10'},{'quantity':'2'},{'category':'stock'}])
def test_negative_value_exception_cannot_be_used_for_positions(changes):
    with pytest.raises(ValueError):Holding(**{'symbol':'ROUNDING.USD','name':'Rounding','category':'other','currency':'USD','quantity':'1','value':'-.01',**changes})

def test_error_mapping_keeps_private_parser_output_out_of_diagnostics():
    with pytest.raises(AdapterError,match='股票明细'):checked_parser_result({'error':'股票明细与汇总不平'},1)
    with pytest.raises(AdapterError) as caught:checked_parser_result({'error':'PRIVATE_ACCOUNT_12345'},1)
    assert 'PRIVATE' not in str(caught.value)
