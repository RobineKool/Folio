"""Source amounts/returns retain their meaning without a platform-name branch."""
import copy
from decimal import Decimal
import pytest

from backend.adapters.package import canonical,read_json,build_package
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.schema import Batch,ReportedReturns,ReportedTotals,CandidateHolding
from backend.connector_v3.service import ConnectionBody
from backend.identities import stable
from backend.portfolio import dashboard
from backend.profit import save_manual_profit
from tests.test_connector_v3_service import setup,statement


def source_statement():
    value=statement()
    value.update(kind='quantity_value',valuation='source',totals={'USD':'40'},warnings=['按来源显示精度记录。'])
    value['holdings']=[{'market':'us_stock','symbol':'SYNTH','name':'合成股票','category':'stock','currency':'USD',
        'quantity':'0.4','settled':'0.3','price':'100','value':'40','cost':'44','price_as_of':value['as_of'],
        'note':'合成来源的交易时段金额。','reported_returns':{'daily_label':'今日盈亏','daily':'0.1',
        'cumulative_label':'持仓盈亏','cumulative':'-4','percent':'-9.09','unit_cost':'110'}}]
    return value


def install_source_schema(setup):
    service,connection,key,files=setup
    manifest=read_json(files['manifest.json']);manifest['version']='0.2.0'
    manifest['scopes']['holdings']['kind']='quantity_value'
    for operation in manifest['operations'].values():
        if operation['capability']=='file.read_text':
            operation['spec']['proof'].update(valuation='valuation',warnings='warnings')
    files['manifest.json']=canonical(manifest)
    p=service.inspect(build_package(files,key));service.install(p['preview_id'],p['digest'],p['permission_hash'])
    c=service.connection(connection)
    # Installation revokes the previous grant. Only explicit fresh authorization
    # accepts the new source semantics, including independent evidence fields.
    connection=service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=c['account_id'],method='file',
        scopes=c['scopes'],accepted_digest=p['digest'],accepted_permissions=p['permission_hash'],
        expected_revision=c['revision']),connection)['id']
    return service,connection


def test_source_valuation_and_platform_returns_survive_newer_quotes_and_manual_override(setup):
    service,connection=install_source_schema(setup);data=source_statement()
    preview=service.preview(connection,data=canonical(data))
    assert 'identity_hint' not in preview  # Stable source account IDs stay private.
    assert dashboard(service.vault,'USD')['reported_returns']==[]  # Unconfirmed preview is absent.
    snapshot=preview['snapshots'][0]
    assert snapshot['holdings'][0]['settled']=='0.3'
    assert snapshot['holdings'][0]['price_as_of'] and snapshot['warnings']==data['warnings']
    assert snapshot['summary']['reported_returns']['us_stock:SYNTH']['percent']=='-9.09'
    service.commit(preview['preview_id'])
    account=service.connection(connection)['account_id']
    service.vault.put('quote_approval',stable('quote',account,'us_stock','SYNTH'),{'approved':True})
    service.vault.put('market_data','us_stock:SYNTH',{'quote':{'price':'900','currency':'USD','kind':'quote',
        'as_of':'2026-10-19T00:00:00Z','source':'Synthetic newer quote'}})
    state=dashboard(service.vault,'USD');row=state['holdings'][0]
    assert Decimal(row['value'])==40 and row['valuation_kind']=='source'
    assert row['pnl_source']=='platform' and Decimal(row['unrealized'])==-4
    assert Decimal(row['unrealized_percent'])==Decimal('-9.09')
    assert row['reported_returns']['provider']==service.load('dev.example.statement').contents()[0].name
    group=state['reported_returns'][0]
    assert group=={'source':'custom.dev.example.statement','provider':row['reported_returns']['provider'],
        'currency':'USD','daily_label':'今日盈亏','cumulative_label':'持仓盈亏','count':1,
        'daily_known':1,'cumulative_known':1,'daily':'0.1','cumulative':'-4',
        'oldest_read_at':row['as_of'],'newest_read_at':row['as_of']}
    assert dashboard(service.vault,'CNY')['reported_returns']==state['reported_returns']
    save_manual_profit(service.vault,row,'total_cost','50')
    overridden=dashboard(service.vault,'USD')['holdings'][0]
    assert overridden['pnl_source']=='manual_cost' and Decimal(overridden['unrealized'])==-10
    assert Decimal(overridden['value'])==40
    assert dashboard(service.vault,'USD')['reported_returns']==state['reported_returns']


def test_source_return_fields_require_independent_source_semantics(setup):
    service,connection,_,_=setup
    # The guest emits source valuation but the signed proof did not declare it.
    with pytest.raises(ConnectorError):service.preview(connection,data=canonical(source_statement()))
    assert service.vault.all('snapshot')==[]


def test_same_symbol_in_different_markets_does_not_share_reported_return(setup):
    service,connection=install_source_schema(setup);data=source_statement()
    second=copy.deepcopy(data['holdings'][0]);second['market']='crypto'
    second['reported_returns']['cumulative']='7';data['holdings'].append(second);data['totals']['USD']='80'
    service.commit(service.preview(connection,data=canonical(data))['preview_id'])
    rows=dashboard(service.vault,'USD')['holdings']
    assert len(rows)==2
    assert sorted(Decimal(row['pnl_amount']) for row in rows)==[Decimal('-4'),Decimal('7')]
    group=dashboard(service.vault,'USD')['reported_returns'][0]
    assert group['cumulative']=='3' and group['daily']=='0.2' and group['count']==2


@pytest.mark.parametrize('change',[
    {'daily':'NaN'},{'cumulative':'1e2'},{'percent':'Infinity'},{'unit_cost':'-1'},
    {'daily':None,'cumulative':None},{'cumulative':None,'percent':'2'},
])
def test_reported_amounts_do_not_invent_unknowns_or_accept_non_decimal_values(change):
    value=copy.deepcopy(source_statement()['holdings'][0]['reported_returns']);value.update(change)
    with pytest.raises(ValueError):ReportedReturns.model_validate(value)


def test_unknown_return_is_not_zero_and_settled_input_is_validated():
    returns=ReportedReturns(daily_label='当日',cumulative_label='累计',daily='0',cumulative=None)
    assert returns.cumulative is None and returns.daily=='0'
    h=copy.deepcopy(source_statement()['holdings'][0]);h['settled']='-1'
    with pytest.raises(ValueError):CandidateHolding.model_validate(h)
    h['settled']='0.3';h['price_as_of']='2026-01-01'
    with pytest.raises(ValueError):CandidateHolding.model_validate(h)


def test_market_revaluation_cannot_claim_platform_returns():
    source=source_statement()
    with pytest.raises(ValueError):Batch(scope='holdings',kind=source['kind'],as_of=source['as_of'],
        timestamp_kind='source',holdings=source['holdings'],totals=source['totals'],evidence=['r1'])


def test_wholly_unknown_returns_keep_labels_without_inventing_zero_or_changing_old_serialization():
    unknown=ReportedReturns(daily_label='万份收益',cumulative_label='累计收益',unavailable=True)
    assert unknown.daily is None and unknown.cumulative is None
    assert ReportedReturns.model_validate(unknown.model_dump())==unknown
    known=ReportedReturns(daily_label='当日',cumulative_label='累计',daily='0')
    assert 'unavailable' not in known.model_dump()  # Existing evidence hashes stay compatible.
    for field in ('daily','cumulative','percent','unit_cost'):
        with pytest.raises(ValueError):ReportedReturns.model_validate({**unknown.model_dump(),field:'0'})


@pytest.mark.parametrize('change',[{'daily':'NaN'},{'cumulative':'Infinity'},{'daily':'1e2'},{'currency':'cny'}])
def test_source_page_return_totals_reject_non_decimal_or_ambiguous_currency(change):
    value={'currency':'CNY','daily_label':'昨日收益','cumulative_label':'累计收益',**change}
    with pytest.raises(ValueError):ReportedTotals.model_validate(value)


def test_source_page_returns_require_matching_valuation_currency_and_keep_unknowns():
    source=source_statement();source['scope']='holdings';source['timestamp_kind']='source';source['evidence']=['r1']
    source.pop('account');source.pop('complete')
    batch=Batch.model_validate(source)
    assert 'reported_totals' not in batch.model_dump()
    totals=ReportedTotals(currency='USD',daily_label='昨日收益',cumulative_label='累计收益')
    with_totals=Batch.model_validate({**batch.model_dump(), 'reported_totals':totals.model_dump()})
    assert with_totals.reported_totals.daily is None and with_totals.reported_totals.cumulative is None
    for change in ({'valuation':'market'},{'reported_totals':{**totals.model_dump(),'currency':'CNY'}}):
        with pytest.raises(ValueError):Batch.model_validate({**with_totals.model_dump(),**change})
