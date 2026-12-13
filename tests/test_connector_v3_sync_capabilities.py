"""Financial availability comes from verified formats, never publisher marketing."""
from pathlib import Path

from backend.connector_v3.schema import Manifest
from backend.connector_v3.service import ConnectorService
from backend.connector_v3.sync_capabilities import method_summary

PACKAGES = Path(__file__).resolve().parents[1] / 'backend/connector_v3/packages'


def manifest(name):
    return Manifest.model_validate_json((PACKAGES / name / 'manifest.json').read_text(encoding='utf-8'))


def scopes(m, method):
    return {v['scope']: v for v in method_summary(m, m.methods[method])}


def test_browser_returns_are_not_reverse_engineered_into_cost_or_pdf_support():
    m = manifest('licaitong')
    web = scopes(m, 'web')['web_holdings']
    assert (web['cost'], web['pnl']) == ('none', 'source')
    assert '累计收益不等同于持仓浮盈' in web['notes'][0]
    for method in ('file', 'mail'):
        assert {(s['cost'], s['pnl']) for s in scopes(m, method).values()} == {('none', 'none')}


def test_balances_baseline_positions_and_pooled_costs_are_distinct():
    m = manifest('binance')
    assert {(s['cost'], s['pnl']) for s in scopes(m, 'api').values()} == {('none', 'none')}
    history = scopes(m, 'stock_history')
    assert history['stocks']['cost'] == 'confirmed_baseline'
    assert history['spot']['cost'] == 'none'
    assert 'costs' not in m.methods
    from tests.pooled_cost_fixture import manifest as cost_manifest
    m = cost_manifest()
    costs = scopes(m, 'costs')
    assert set(costs) == {'spot', 'funding', 'earn'}
    assert {(s['cost'], s['pnl']) for s in costs.values()} == {('calculated', 'none')}
    m.methods['costs'].proof['activity']['costs']['temporal'] = False
    assert {s['cost'] for s in scopes(m, 'costs').values()} == {'activity'}
    m = manifest('bybit')
    assert {(s['cost'], s['pnl']) for s in scopes(m, 'api').values()} == {('none', 'none')}


def test_desktop_stock_fields_do_not_apply_to_cash_or_statements():
    m = manifest('usmart')
    stock = next(iter(scopes(m, 'desktop_stocks').values()))
    assert (stock['cost'], stock['pnl']) == ('source', 'source')
    cash = next(iter(scopes(m, 'desktop_cash').values()))
    assert (cash['cost'], cash['pnl']) == ('not_applicable', 'not_applicable')
    statement = next(iter(scopes(m, 'file').values()))
    assert statement['cost'] == 'activity' and statement['pnl'] == 'none'


def test_ui_fields_do_not_mutate_signed_manifest_and_work_for_other_publishers():
    m = manifest('licaitong')
    m.id = 'dev.synthetic.other'; m.name = '另一个发布者'
    original = m.model_dump(mode='json')
    ui = ConnectorService._ui_manifest(m)
    assert ui['methods']['web']['sync_data'][0]['pnl'] == 'source'
    assert m.model_dump(mode='json') == original
    for method in ui['methods'].values():
        method.pop('sync_data')
    ui.pop('capabilities')
    assert ui == original


def test_partial_or_optional_returns_are_not_advertised_as_universal():
    m = manifest('licaitong'); method = m.methods['web']
    method.proof['groups'][0].pop('returns')
    assert method_summary(m, method)[0]['pnl'] == 'partial'
    for group in method.proof['groups']:
        group.pop('returns', None)
    method.proof.pop('reported_totals', None)
    assert method_summary(m, method)[0]['pnl'] == 'none'
    method.proof = {'kind': 'future_proof', 'cost': True, 'pnl': True}
    assert method_summary(m, method)[0]['cost'] == 'unknown'
    assert method_summary(m, method)[0]['pnl'] == 'unknown'


def test_optional_json_fields_and_marketing_cannot_promise_financial_values():
    m = manifest('licaitong'); method = m.methods['file']
    for operation in method.operations:
        op = m.operations[operation]
        if op.capability == 'file.read_text':
            op.spec['proof']['kind'] = 'json_statement'
            op.purpose = '保证提供所有成本和收益'
    assert {(s['cost'], s['pnl']) for s in scopes(m, 'file').values()} == {('unknown', 'unknown')}
