"""Protocol boundary and compatibility regressions. No real credentials, browser or network."""
import json
from pathlib import Path
import re

import pytest
import wasmtime

from backend.connector_v3.partitions import account_partition_names
from backend.connector_v3.service import ConnectorService
from backend.cost_review import status
from backend.portfolio_partitions import annotate
from backend.vault import Vault

ROOT = Path(__file__).resolve().parents[1]
RELEASES = json.loads((ROOT / 'packaging/connector-release.json').read_text(encoding='utf8'))['packages']


def test_no_platform_dispatch_or_branded_ui_in_shared_code():
    # Brand assets and archived record decoders are not active integration points.
    frontend = ROOT / 'frontend/src'
    paths = [p for p in frontend.rglob('*') if p.suffix in ('.ts', '.tsx', '.css')
             and 'assets' not in p.parts and p.name not in ('legacySources.ts', 'assetBrands.ts')]
    paths += [ROOT / 'backend' / name for name in (
        'portfolio.py', 'portfolio_partitions.py', 'instruments.py', 'models.py',
        'profit.py', 'reported_returns.py', 'market.py', 'app.py', 'mail_connection.py',
        'network.py', 'row_kinds.py', 'adapters/routes.py', 'adapters/registry.py', 'adapters/archive_registry.py',
        'backup.py', 'identities.py', 'adapter_cleanup.py', 'connection_removal.py', 'import_management.py')]
    paths += [p for p in (ROOT / 'backend/connector_v3').glob('*.py')
              if not p.name.startswith('migration') and p.name != 'history.py']
    brands = {str(p['id']).split('.')[2] for p in RELEASES}
    selector = re.compile('|'.join(map(re.escape, [*brands, '币安', '盈立', '理财通'])), re.I)
    offenders = [str(p.relative_to(ROOT)) for p in paths if selector.search(p.read_text('utf8'))]
    assert offenders == []
    assert not [p.name for p in paths if 'ROUNDING' in p.read_text('utf8')
                and p.name not in {'text_evidence.py', 'models.py', 'row_kinds.py'}]


@pytest.mark.parametrize('record', RELEASES, ids=[r['id'] for r in RELEASES])
def test_install_and_remove_do_not_activate_any_source(tmp_path, record):
    vault = Vault(tmp_path, test_key=b'B'*32)
    service = ConnectorService(vault, enabled=True)
    try:
        ident = record['id']
        preview = service.inspect((ROOT / record['path']).read_bytes())
        assert preview['digest'] == record['sha256']
        assert preview['permission_hash'] == record['permission_hash']
        assert not vault.all('connector_package')
        service.install(preview['preview_id'], preview['digest'], preview['permission_hash'])
        package = service.load(ident)
        manifest, files = package.contents()
        assert not wasmtime.Module(wasmtime.Engine(), files[manifest.entry]).imports
        assert set(files) <= {manifest.entry, *manifest.tests, 'manifest.json', 'LICENSE', 'THIRD_PARTY_LICENSES.txt'}
        account_features = status(vault)['providers']
        if ident == 'org.folio.binance':
            groups = account_partition_names(manifest.model_dump(mode='json'))
            assert len(groups) == 3 and set(groups) == {'理财', '资金', '现货'}
        if ident == 'org.folio.usmart':
            assert account_features == {'statement':[manifest.name], 'carry':[]}
        if ident == 'org.folio.licaitong':
            assert account_features == {'statement':[], 'carry':[manifest.name]}
        for action in ('disable', 'uninstall'):
            for kind in ('secret','account','connector_connection','connector_job','snapshot','current','settings'):
                assert not vault.all(kind)
            service.action(ident, action, vault.get('connector_package', ident)['revision'])
            assert status(vault)['providers'] == {'statement':[], 'carry':[]}
    finally:
        service.close()
        vault.db.close()


def test_non_official_partition_projection_is_precise_and_preserves_sources():
    platform = 'org.example.asset'
    manifest = {'scopes': {'left':{'label':'第一组'}, 'right':{'label':'第二组'}}}
    def make(name, amount):
        snap = dict(id=name, platform_id=platform, account_id='a', method='connector',
                    summary=dict(connector_scope=name, kind='quantity', identity_kind='stable',
                                 identity_namespace='account', account_fingerprint='verified'))
        row = dict(id=name, snapshot_id=name, instrument_id='crypto:XYZ', excluded=False,
                   hidden_by_default=False, currency='USD', quantity=amount, cost_currency='USD',
                   as_of='2026-01-01T00:00:00+00:00', price='2', price_stale=False,
                   pnl_rate_estimated=False, pnl_needs_review=False, threshold_values={'USD':amount})
        return snap,row
    first,a = make('left','0.00000001')
    second,b = make('right','9007199254740993')
    def project():
        rows = [a.copy(),b.copy()]
        annotate(rows,[first,second],'USD',{platform:manifest})
        return [row['partition_total'] for row in rows if 'partition_total' in row]
    total, = project()
    assert total['quantity'] == '9007199254740993.00000001'
    assert total['base_cost'] is None and total['unrealized'] is None
    assert set(total['partition_members']) == {'left','right'}
    assert not any('partition_total' in row for row in (a,b))
    for key,value in [('platform_id','different'), ('account_id','other')]:
        original = second[key]
        second[key] = value
        assert not project()
        second[key] = original
    for key,value in [('identity_partition','left'), ('identity_kind','unknown'), ('identity_namespace','other'),
                      ('account_fingerprint','foreign'), ('kind','value')]:
        original = second['summary'].copy()
        second['summary'][key] = value
        assert not project()
        second['summary'] = original
    b['hidden_by_default'] = True
    assert not project()


@pytest.mark.parametrize('release', RELEASES, ids=[r['id'] for r in RELEASES])
def test_scope_state_stays_local_to_connection_and_current_grant(tmp_path, release):
    from backend.connector_v3.partitions import account_scope_status
    from backend.connector_v3.service import ConnectionBody
    vault = Vault(tmp_path, test_key=b'X'*32)
    service = ConnectorService(vault, enabled=True)
    try:
        ident = release['id']
        preview = service.inspect((ROOT / release['path']).read_bytes())
        service.install(preview['preview_id'],preview['digest'],preview['permission_hash'])
        package = vault.get('connector_package',ident)
        account = service.create_account(ident,'演示账户')['id']
        def statuses(owner=account):
            return {s['id']:s for s in account_scope_status(package, owner, vault.all('connector_connection'))}
        rows = statuses()
        assert rows and not any(r['selected'] for r in rows.values())
        if ident == 'org.folio.usmart':
            assert set(rows['holdings']['overlaps'])=={'desktop_us_equities','desktop_usd_cash'}
            return
        if ident == 'org.folio.licaitong':
            assert rows['holdings']['overlaps']==['web_holdings']
            return
        scope='stocks' if ident=='org.folio.binance' else 'fund'
        key=service.configure(ConnectionBody(adapter_id=ident, account_id=account, method='api', scopes=[scope],
            accepted_digest=preview['digest'], accepted_permissions=preview['permission_hash']))['id']
        rows=statuses()
        assert len(rows)==4
        assert [k for k,r in rows.items() if r['selected']]==[scope]
        assert [k for k,r in rows.items() if r['authorized']]==[scope]
        assert not any(r['verified'] for r in rows.values())
        assert not any(r['selected'] for r in statuses('other').values())
        c=vault.get('connector_connection',key)
        c.update(verified=True)
        vault.put('connector_connection',key,c)
        assert statuses()[scope]['verified']
        package['active']='unexpected'
        assert not statuses()[scope]['verified'] and not statuses()[scope]['authorized']
    finally:
        service.close()
        vault.db.close()


def test_archive_cleanup_never_reinterprets_third_party_names():
    from backend.identities import platform_for
    from backend.legacy_removal import release_desktop_partitions, PARTITION
    from backend.row_kinds import is_adjustment
    assert platform_for('binance_unrelated')=='binance_unrelated'
    external={'platform_id':'dev.harbor.example','partitions':[PARTITION]}
    release_desktop_partitions(external,[])
    assert external['partitions']==[PARTITION]
    holding=dict(symbol='ROUNDING.USD',category='other',quantity='1',value='0.01',currency='USD')
    assert not is_adjustment({'source':'manual','method':'manual',
        'summary':{'asset_table':{'adjustments':['ROUNDING.USD']}}},holding)


def test_cost_conversion_uses_selected_quote_or_an_eligible_cached_rate():
    from decimal import Decimal
    from backend.quote_sources import convert_cost
    row={'cost':'13','cost_currency':'USDT','price_as_of':'2026-04-09'}
    snap={'as_of':'2026-04-01'}
    def as_usd(amount,currency):
        assert currency=='USD'
        return Decimal(amount)
    def rate(when):
        return lambda _: {'price':'1.01','currency':'USD','as_of':when}
    assert convert_cost(row,snap,None,as_usd,rate('2026-03-30')) is None
    assert convert_cost(row,snap,None,as_usd,rate('2026-04-01'))==Decimal('13.13')
    selected={'usdt_usd':'0.98','as_of':row['price_as_of']}
    assert convert_cost(row,snap,selected,as_usd,rate('2026-04-03'))==Decimal('12.74')
