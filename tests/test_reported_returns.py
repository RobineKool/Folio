from copy import deepcopy
from decimal import Decimal

from backend.asset_visibility import VisibilityChange, change_visibility
from tests.reference.web import parse_page, snapshot
from backend.models import Holding, Snapshot
from backend.portfolio import dashboard, save_snapshot
from backend.reported_returns import summarize_reported_returns, connector_provenance
from tests.reference.data import page
from tests.test_profit_overrides import vault


def test_platform_totals_use_current_holdings_and_keep_cost_pnl_independent(vault):
    parsed = parse_page(page())
    save_snapshot(vault, snapshot(parsed, 'Synthetic', at='2026-01-01T00:00:00+00:00'))
    parsed['reported_returns']['000002']['cumulative'] = '75.20'
    save_snapshot(vault, snapshot(parsed, 'Synthetic', at='2026-02-01T00:00:00+00:00'))
    save_snapshot(vault, Snapshot(source='manual', account='Other', as_of='2026-02-01T00:00:00+00:00',
        holdings=[Holding(symbol='A', name='A', currency='CNY', quantity=1, value=150, cost=100)]))
    state = dashboard(vault, 'CNY')
    groups = {g['cumulative_label']: g for g in state['reported_returns']}
    assert len(groups) == 2  # A realized/accumulated money-fund amount is not floating P&L.
    assert groups['累计收益(元)']['cumulative'] == '2.56'
    assert groups['累计浮动盈亏(元)']['cumulative'] == '75.20'
    assert groups['累计浮动盈亏(元)']['count'] == 1  # Older snapshot omitted.
    assert groups['累计收益(元)']['daily'] == '0.30'
    assert state['cost_pnl']['unrealized'] == '50'
    assert state['pnl']['unrealized'] == '127.76'  # Each holding once; no page-header +20.
    assert Decimal(state['gross']) == Decimal('1384.56')
    assert all(h['cost'] is None for h in state['holdings'] if h['source'] == 'custom.dev.example.web')
    # Totals stay in CNY even without USD FX and are independent of cost coverage.
    assert dashboard(vault, 'USD')['reported_returns'] == state['reported_returns']


def test_removed_holdings_are_not_in_reported_totals(vault):
    save_snapshot(vault, snapshot(parse_page(page()), 'Synthetic'))
    row = next(h for h in dashboard(vault, 'CNY')['holdings'] if h['symbol'] == '000002')
    change_visibility(vault, VisibilityChange(action='remove', holdings=[
        {'id': row['id'], 'snapshot_id': row['snapshot_id']}]))
    groups = dashboard(vault, 'CNY')['reported_returns']
    assert len(groups) == 1 and groups[0]['cumulative_label'] == '累计收益(元)'
    change_visibility(vault, VisibilityChange(action='remove', platforms=['dev.example.web']))
    assert dashboard(vault, 'CNY')['reported_returns'] == []


def test_unknown_zero_currency_and_exclusions_do_not_conflate(vault):
    save_snapshot(vault, snapshot(parse_page(page()), 'Synthetic'))
    sample = next(h for h in dashboard(vault, 'CNY')['holdings'] if h['symbol'] == '000002')
    rows = [deepcopy(sample) for _ in range(5)]
    rows[0]['reported_returns'].update(cumulative='0.00', daily=None)
    rows[1]['reported_returns'].update(cumulative=None, daily='0.10')
    rows[1]['as_of'] = '2020-01-01T00:00:00+00:00'
    rows[2]['currency'] = 'USD'
    rows[2]['reported_returns'].update(cumulative='-2.00', daily='0.20')
    rows[3]['excluded'] = True
    rows[4]['hidden_by_default'] = True
    groups = {g['currency']: g for g in summarize_reported_returns(rows)}
    assert groups['CNY']['cumulative'] == '0.00' and groups['CNY']['count'] == 2
    assert groups['CNY']['cumulative_known'] == 1 and groups['CNY']['daily_known'] == 1
    assert groups['CNY']['daily'] == '0.10'
    assert groups['CNY']['oldest_read_at'] == rows[1]['as_of']
    assert groups['USD']['cumulative'] == '-2.00' and groups['USD']['count'] == 1
    rows[0]['reported_returns'].update(cumulative=None, daily=None)
    assert summarize_reported_returns(rows[:1])[0]['cumulative'] is None
    rows[0]['reported_returns'].update(cumulative='NaN', daily='invalid')
    assert summarize_reported_returns(rows[:1])[0]['daily'] is None


def test_manual_cost_does_not_replace_platform_value_or_double_count(vault):
    save_snapshot(vault, snapshot(parse_page(page()), 'Synthetic'))
    state = dashboard(vault, 'CNY')
    row = next(h for h in state['holdings'] if h['symbol'] == '000002')
    vault.put('override', row['id'], {'snapshot_id': row['snapshot_id'], 'cost': '900'})
    after = dashboard(vault, 'CNY')
    assert after['cost_pnl']['unrealized'] == '100.00'
    assert after['pnl']['unrealized'] == '-47.44'  # Web amount wins absent explicit manual P&L mode.
    assert after['reported_returns'] == state['reported_returns']
    assert next(h for h in after['holdings'] if h['symbol']=='000002')['reported_returns']['cumulative'] == '-50.00'


def projected_row(source='custom.dev.example.provider', provider='合成来源', **changes):
    return {'source':source,'method':'connector','reported_returns_source':{'source':source,'provider':provider},
        'currency':'USD','as_of':'2026-09-01T00:00:00+00:00',
        'reported_returns':{'provider':'不采纳收益对象中的提供方','daily_label':'当日盈亏','cumulative_label':'累计盈亏',
            'daily':'0.10','cumulative':'-2.00'},**changes}


def test_provider_labels_currencies_and_financial_meanings_have_independent_groups():
    rows=[projected_row(),projected_row(),projected_row('custom.dev.example.other'),
        projected_row(provider='修改后的来源名称'),projected_row(currency='CNY'),
        projected_row(reported_returns={'daily_label':'当日收益','cumulative_label':'已实现收益','daily':None,'cumulative':'3.00'})]
    rows[1]['as_of']='2026-09-02T00:00:00+00:00'
    groups=summarize_reported_returns(rows)
    assert len(groups)==5
    main=groups[0]
    assert main['source']=='custom.dev.example.provider' and main['provider']=='合成来源'
    assert main['count']==2 and main['daily']=='0.20' and main['cumulative']=='-4.00'
    assert main['oldest_read_at']==rows[0]['as_of'] and main['newest_read_at']==rows[1]['as_of']
    assert {g['provider'] for g in groups}=={'合成来源','修改后的来源名称'}
    assert groups[-1]['cumulative_label']=='已实现收益' and groups[-1]['daily'] is None


def test_unverified_legacy_or_copied_source_metadata_never_becomes_an_unknown_provider_group():
    rows=[projected_row('unknown.legacy.one'),projected_row('unknown.legacy.two'),projected_row()]
    for row in rows[:2]:row.pop('reported_returns_source')
    rows[2]['reported_returns_source']['source']='custom.dev.example.different'
    assert summarize_reported_returns(rows)==[]


def test_connector_unknown_zero_exclusions_and_large_amounts_preserve_exact_source_values():
    rows=[projected_row() for _ in range(5)]
    rows[0]['reported_returns'].update(daily=None,cumulative='0.00')
    rows[1]['reported_returns'].update(daily='0.00',cumulative=None)
    rows[2]['reported_returns'].update(daily='NaN',cumulative='Infinity')
    rows[3]['excluded']=True;rows[4]['hidden_by_default']=True
    group=summarize_reported_returns(rows)[0]
    assert group['count']==3 and group['daily_known']==1 and group['cumulative_known']==1
    assert group['daily']=='0.00' and group['cumulative']=='0.00'
    rows[0]['reported_returns'].update(daily=None,cumulative=None)
    assert summarize_reported_returns(rows[:1])[0]['cumulative'] is None
    rows[0]['reported_returns']['cumulative']='12345678901234567890123456789012.34'
    rows[1]['reported_returns']['cumulative']='0.01'
    assert summarize_reported_returns(rows[:2])[0]['cumulative']=='12345678901234567890123456789012.35'


def test_host_projection_only_labels_consistent_protocol3_source_snapshots():
    value={'source':'custom.dev.example.provider','platform_id':'dev.example.provider','method':'connector',
        'adapter':{'id':'dev.example.provider','protocol':3},'summary':{'valuation':'source','provider':'合成来源'}}
    assert connector_provenance(value)=={'source':value['source'],'provider':'合成来源'}
    variants=[{'method':'web'},{'platform_id':None},{'source':'unknown.legacy'},
        {'adapter':{'id':'dev.example.provider','protocol':2}},
        {'adapter':{'id':'dev.example.other','protocol':3}},
        {'summary':{'valuation':'market','provider':'合成来源'}},
        {'summary':{'valuation':'source','provider':''}}]
    assert all(connector_provenance({**value,**change}) is None for change in variants)
