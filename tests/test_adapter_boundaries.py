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
        'profit.py', 'reported_returns.py', 'market.py')]
    paths += [p for p in (ROOT / 'backend/connector_v3').glob('*.py')
              if not p.name.startswith('migration') and p.name != 'history.py']
    brands = {str(p['id']).split('.')[2] for p in RELEASES}
    selector = re.compile('|'.join(map(re.escape, [*brands, '币安', '盈立', '理财通'])), re.I)
    offenders = [str(p.relative_to(ROOT)) for p in paths if selector.search(p.read_text('utf8'))]
    assert offenders == []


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
