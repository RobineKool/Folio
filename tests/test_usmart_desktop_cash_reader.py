"""Synthetic UI controls only; these tests never operate a Windows client."""
from types import SimpleNamespace

import pytest

from backend.connectors import SyncError
from backend.adapters.legacy_desktop_data import GROUPS, parse_capture
from backend.usmart_desktop_reader import Reader
from tests.test_usmart_desktop import cash_capture


def control(name, kind='TextControl', route='', invoked=None):
    legacy = SimpleNamespace(Value=route, DefaultAction='')
    return SimpleNamespace(Name=name, ControlTypeName=kind, IsOffscreen=False,
        GetLegacyIAccessiblePattern=lambda: legacy,
        GetPattern=lambda _: SimpleNamespace(Invoke=lambda **_: invoked.append(name)))


def reader(nodes):
    r = object.__new__(Reader)
    r.require_foreground = lambda: None
    r.observe = lambda page='personal': (nodes, [c.Name for c in nodes], '99990001' if page == 'personal' else None)
    r.auto = SimpleNamespace(PatternId=SimpleNamespace(InvokePattern=1))
    return r


def panel_nodes():
    fields = cash_capture()['cash']['fields']
    texts = ['美股资产', '资产总览', '(美元)', '其他', '(美元)']
    for key, value in fields.items():
        texts.extend((key, value))
    # Distracting monetary controls outside the asset panel must not be used.
    texts.extend(('证券交易', '可用现金', '999999', '购买力', '888888'))
    return [control(n) for n in texts]


def test_reader_cash_panel_uses_labeled_fields_only_inside_asset_overview():
    result = reader(panel_nodes()).cash_panel()
    assert result == cash_capture()['cash']


@pytest.mark.parametrize('mutate', [
    lambda nodes: nodes.__setitem__(0, control('美股碎股资产')),
    lambda nodes: nodes.__setitem__(2, control('(新元)')),
    lambda nodes: nodes.insert(4, control('美股资产')),
    lambda nodes: nodes.insert(4, control('可用现金')),
    lambda nodes: nodes.__setitem__(next(i for i, c in enumerate(nodes) if c.Name == '冻结资金'), control('未知字段')),
])
def test_reader_cash_missing_wrong_or_ambiguous_fields_fail_closed(mutate):
    nodes = panel_nodes(); mutate(nodes)
    with pytest.raises(SyncError): reader(nodes).cash_panel()


def test_navigation_uses_sidebar_route_and_never_order_tab(monkeypatch):
    monkeypatch.setattr('backend.usmart_desktop_reader.time.sleep', lambda _: None)
    invoked = []
    nodes = [control('交易', invoked=invoked),
        control('交易', 'HyperlinkControl', 'file:///app/renderer/sg.html#/trade', invoked)]
    reader(nodes).navigate('trade', page='personal')
    assert invoked == ['交易']
    invoked.clear()
    nodes[1] = control('交易', 'HyperlinkControl', 'file:///app/renderer/hk.html#/trade', invoked)
    with pytest.raises(SyncError): reader(nodes).navigate('trade', page='personal')
    assert not invoked


@pytest.mark.parametrize('name', ['交易', '买入', '卖出', '解锁交易', '刷新', '入金'])
def test_trade_actions_reject_every_nonasset_control(name):
    invoked = []
    with pytest.raises(SyncError): reader([control(name, invoked=invoked)]).action(lambda _: True, page='trade')
    assert not invoked


def test_foreground_loss_prevents_asset_invocation():
    invoked = []
    r = reader([control('美股资产', invoked=invoked)])
    checks = iter([True, False])
    def foreground():
        if not next(checks): raise SyncError('失去前台')
    r.require_foreground = foreground
    with pytest.raises(SyncError, match='前台'): r.action(lambda _: True, page='trade')
    assert not invoked


@pytest.mark.parametrize('problem', ['cash_changed', 'identity_changed'])
def test_cash_does_not_return_partial_data_on_mid_read_changes(monkeypatch, problem):
    monkeypatch.setattr('backend.usmart_desktop_reader.time.sleep', lambda _: None)
    r = reader([])
    r.progress = lambda _: None
    r.navigate = lambda *_, **__: None
    r.action = lambda *_, **__: None
    r.choose = lambda *_, **__: None
    observations = iter([cash_capture()['cash'], cash_capture('26.50')['cash'] if problem == 'cash_changed' else cash_capture()['cash']])
    r.cash_panel = lambda: next(observations)
    identities = iter(['99990001', '99990002' if problem == 'identity_changed' else '99990001'])
    r.observe = lambda page='personal': ([], ['美股资产'], next(identities) if page == 'personal' else None)
    with pytest.raises(SyncError, match='变化'): r.cash('99990001')


def test_cash_capture_never_opens_or_validates_stock_groups(monkeypatch):
    monkeypatch.setattr('backend.usmart_desktop_reader.time.sleep', lambda _: None)
    r = reader([])
    r.progress = lambda _: None
    pages = []
    r.navigate = lambda destination, **_: pages.append(destination)
    r.action = lambda *_, **__: None
    r.observe = lambda page='personal': ([], ['美股资产', 'V4.6.12'], '99990001' if page == 'personal' else None)
    r.cash_panel = lambda: cash_capture()['cash']
    def forbidden(*_, **__):
        pytest.fail('Cash must not depend on the stock dropdown or table')
    r.selected = r.menu = r.choose = r.table = forbidden
    result = r.capture_cash()
    assert pages == ['trade', 'personal']
    assert result['cash'] == cash_capture()['cash']
    assert 'groups' not in result and 'counts' not in result


@pytest.mark.parametrize('inclusive', [False, True])
def test_stock_capture_never_navigates_to_cash_or_reads_trade_page(monkeypatch, inclusive):
    monkeypatch.setattr('backend.usmart_desktop_reader.time.sleep', lambda _: None)
    data = cash_capture()
    if inclusive:
        data['counts'][GROUPS[0]] = data['groups'][GROUPS[0]]['reported_count'] = 1
        data['counts'][GROUPS[1]] = 0  # A stale zero badge must not skip the table.
    r = reader([])
    r.progress = lambda _: None
    r.selected = lambda: ('美股持仓', data['identity'])
    r.menu = lambda: data['counts']
    r.choose = r.action = lambda *_, **__: None
    reads = []
    def table(group):
        reads.append(group)
        return {**data['groups'][group], 'identity': data['identity']}
    r.table = table
    def observe(page='personal'):
        assert page == 'personal'
        return [], [data['version']], data['identity']
    r.observe = observe
    def forbidden(*_, **__):
        pytest.fail('Stocks must not navigate to or read the cash page')
    r.cash = r.navigate = r.cash_panel = forbidden
    result = r.capture()
    assert result['groups'] and 'cash' not in result
    assert reads == [GROUPS[0], GROUPS[0], GROUPS[1], GROUPS[1]]
    assert len(parse_capture(result, scope='stocks')['holdings']) == 1
