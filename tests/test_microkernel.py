"""Integration checks of a fresh platform using the public HTTP service and signed SDK bytes."""
from urllib.parse import urlsplit, parse_qs
import uuid

import pytest

from backend.adapters.package import canonical
from backend.backup import export_backup, restore_backup
from backend.connector_v3.examples.standalone import build
from backend.connector_v3.http import acquire
from backend.connector_v3.partitions import account_partition
from backend.instruments import identify
from backend.portfolio import dashboard
from backend.vault import Vault
from backend.app import create_app
from fastapi.testclient import TestClient


def test_other_platform_symbols_and_labels_are_not_translated():
    for symbol in ('LD', 'LDO', 'LDU', 'LDBTC'):
        holding = dict(market='crypto', symbol=symbol, category='crypto', name=symbol, currency='USD')
        meta = identify('custom.dev.external', holding)
        assert meta['market'] == 'crypto' and meta['category'] == 'crypto'
        assert meta['icon'] != 'receipt'
    for symbol in ('ROUNDING.A', 'ROUNDING.USD'):
        meta = identify('custom.dev.external', dict(symbol=symbol, name=symbol, market='us_stock',
            category='stock', quantity='5', value='50', currency='USD'))
        assert meta['market']=='us_stock' and meta['icon']!='adjustment'
    raw = dict(symbol='EQ_UNKNOWN', name='EQ_UNKNOWN', category='other', currency='USD')
    assert identify('custom.dev.external', raw)['symbol'] == 'EQ_UNKNOWN'
    names = ['账户（美元）', '账户（港币）', '现货 · 美元', '移动钱包']
    for name in names:
        assert account_partition({'scopes': {'a': {'label': name}}}, 'a') == ('a', name)


def synthetic_api(monkeypatch):
    calls = []
    def fetch(url, **kwargs):
        uri = urlsplit(url)
        assert uri.hostname == 'broker.example'
        assert kwargs['headers'] == {'X-Readonly-Key': 'SYNTHETIC-NONCREDENTIAL'}
        calls.append(uri.path)
        common = {'success': True, 'accountId': 'SYNTHETIC-API-ACCOUNT-001'}
        if uri.path == '/v1/identity':
            return canonical({**common, 'readOnly': True})
        assert uri.path == '/v1/holdings'
        page = int(parse_qs(uri.query)['page'][0])
        return canonical({**common, 'page': page, 'total': 2,
                          'items': [{'asset':'SYNTHA','quantity':'3.125'}, {'asset':'SYNTHB','quantity':'8'}]})

    def isolated(kind, payload, **limits):
        assert kind == 'http'
        return acquire(**payload)
    monkeypatch.setattr('backend.adapters.network.fetch', fetch)
    monkeypatch.setattr('backend.connector_v3.isolate.execute', isolated)
    return calls


def configure(client, ident, raw):
    def ownership():
        return tuple({item['id'] for item in client.get(path).json()}
                     for path in ('/api/accounts', '/api/connectors/connections'))
    before = ownership()
    response = client.post('/api/adapters/inspect',files={'file':('example.folio-adapter', raw)})
    assert response.status_code == 200, response.text
    p = response.json()
    assert p['manifest']['methods']['api']['label'] == '核对储备余额'
    def post(url, body):
        r = client.post('/api/'+url,json=body)
        assert r.status_code == 200, r.text
        return r.json()
    post('adapters/install', dict(preview_id=p['preview_id'], digest=p['digest'], permissions=p['permission_hash']))
    assert ownership() == before
    account = post('accounts', dict(platform_id=ident, name='模拟储备'))['id']
    task = dict(adapter_id=ident,account_id=account,method='api', scopes=['holdings'],
                accepted_digest=p['digest'],accepted_permissions=p['permission_hash'])
    assert client.post('/api/connectors/connections',json={**task,'accepted_permissions':'0'*64}).is_error
    key = post('connectors/connections', task)['id']
    base = 'connectors/connections/'+key
    post(base+'/credentials', {'api':{'api_key':'SYNTHETIC-NONCREDENTIAL'}})
    return key


def test_independent_package_lifecycle_and_no_bundle_dependency(tmp_path,monkeypatch):
    monkeypatch.setattr('backend.adapters.trust.BUNDLED', tmp_path/'no-platforms')
    v = Vault(tmp_path/'local', test_key=b'S'*32)
    app = create_app(v,run_scheduler=False)
    service = app.state.engine.connectors
    ident = 'dev.harbor.demo'+uuid.uuid4().hex[:8]
    calls = synthetic_api(monkeypatch)
    try:
        with TestClient(app) as client:
            client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
            assert not client.get('/api/adapters').json()['bundled']
            key = configure(client, ident, build(ident))
            assert not calls and not v.all('snapshot')
            def scope_rows():
                account,=[a for a in client.get('/api/accounts').json() if a['platform_id']==ident]
                return account['scope_status']
            scope,=scope_rows()
            assert scope['selected'] and scope['authorized'] and not scope['verified']
            path = '/api/connectors/connections/'+key
            response=client.post(path+'/preview')
            assert response.status_code==200,response.text
            preview=response.json()
            snap,=preview['snapshots']
            table=snap['summary']['asset_table']
            assert table['complete'] and table['mode']=='full' and not table['empty_confirmed']
            assert table['coverage']==['holdings'] and table['method']=='api'
            assert {e['operation'] for e in table['evidence']}=={'identity','inventory'}
            assert not v.all('snapshot') and len(calls)==4
            assert client.post('/api/connectors/commit',json={'preview_id':preview['preview_id']}).is_success
            assert client.post('/api/connectors/commit',json={'preview_id':preview['preview_id']}).is_error
            assert len(v.all('snapshot'))==1
            assert scope_rows()[0]['verified']
            rows = client.get('/api/dashboard').json()['holdings']
            assert {h['partition_name'] for h in rows}=={'储备账户（美元）'}
            assert {h['symbol']:h['quantity'] for h in rows}=={'SYNTHA':'3.125','SYNTHB':'8'}
            revision=service.connection(key)['revision']
            assert client.post(path+'/schedule',json={'revision':revision,'schedule':{'mode':'interval','minutes':30}}).is_success
            calls.clear()
            service.scheduled_run(key)
            assert len(calls)==4 and len(dashboard(v)['holdings'])==2
            assert v.get('connector_job',key)['status']=='success'
            assert b'SYNTHETIC-NONCREDENTIAL' not in canonical([v.all('snapshot'),service.catalog(),service.connections()])
            calls.clear()
            for action in ('disable','uninstall'):
                service.action(ident,action,v.get('connector_package',ident)['revision'])
                assert not any(s['authorized'] or s['verified'] for s in scope_rows())
                service.tick()
                assert client.post(path+'/preview').is_error
                assert not calls and len(dashboard(v)['holdings'])==2
            assert not v.get('secret','connector:'+key)
            assert not client.get('/api/dashboard').json()['installed_adapters']
            target=Vault(tmp_path/'restored',test_key=b'C'*32)
            try:
                restore_backup(target,export_backup(v,'synthetic-passphrase'),'synthetic-passphrase')
                assert len(dashboard(target)['holdings'])==2
                assert not target.all('secret')
            finally:
                target.db.close()
    finally:
        v.db.close()


def test_catalog_uses_distribution_file_not_platform_branches(tmp_path,monkeypatch):
    from backend.connector_v3 import bundled
    record = dict(format_version=1,status='release',packages=[])
    file = tmp_path/'release.json'
    monkeypatch.setattr(bundled, 'RELEASE_FILE', file)
    file.write_bytes(canonical(record))
    assert bundled.packages()=={}
    ident = 'org.folio.future'
    row = dict(id=ident,channel='bundled',path='backend/adapters/bundled/'+ident+'.folio-adapter')
    record['packages'].append(row)
    file.write_bytes(canonical(record))
    assert bundled.catalog_ids()=={ident}
    assert not bundled.packages()
    for bad in (dict(row,path='../../secret'),dict(row,channel='unknown'),dict(row,id='../future')):
        with pytest.raises(ValueError):bundled.release_entries({**record,'packages':[bad]})
    with pytest.raises(ValueError):bundled.release_entries({**record,'packages':[row,row]})


def test_market_plugin_switches_without_account_packages(tmp_path,monkeypatch):
    import httpx
    from backend.market import Providers, MarketSettings, MarketEngine, quote, refresh_instrument
    from backend.models import now
    from backend.quote_sources import SOURCES, Source
    from pydantic import ValidationError
    v = Vault(tmp_path,test_key=b'M'*32)
    try:
        engine=MarketEngine(v)
        assert not v.all('connector_package')
        assert MarketSettings(sources={'us_stock':'off'}).selected('us_stock')=='off'
        with pytest.raises(ValidationError):MarketSettings(sources={'crypto':'yahoo'})
        with pytest.raises(ValidationError):MarketSettings(sources={'crypto':'https://external.invalid/'})
        calls=[]
        def response(request):
            calls.append(request.url.host)
            assert not request.headers.get('Authorization')
            assert request.url.path=='/v2/prices/LDO-USD/spot'
            return httpx.Response(200,json={'data':{'base':'LDO','currency':'USD','amount':'2.38'}})
        def local(io, symbol):
            assert symbol=='LDO' and not hasattr(io,'vault')
            return {'quote':quote('3.14','USD',now(),'Local demo','quote')}
        monkeypatch.setitem(SOURCES,'demo', Source('crypto','Local demo',local))
        assert {'id':'demo','name':'Local demo'} in engine.status()['sources']['crypto']
        for source,price in [('coinbase','2.38'),('demo','3.14'),('off','3.14')]:
            engine.configure(MarketSettings(sources={'crypto':source}))
            assert engine.status()['selected']['crypto']==source
            provider=Providers(v,engine.settings(),httpx.Client(transport=httpx.MockTransport(response)))
            try:
                meta=dict(id='crypto:LDO',symbol='LDO',market='crypto')
                assert refresh_instrument(v,provider,meta)==(source!='off')
                assert v.get('market_data','crypto:LDO')['quote']['price']==price
            finally:provider.close()
        assert calls==['api.coinbase.com'] and not v.all('secret')
    finally:
        v.db.close()


def test_signed_previous_version_reuses_grant_until_explicit_review(tmp_path,monkeypatch):
    from pathlib import Path
    from backend.connector_v3.errors import ConnectorError
    from backend.connector_v3.service import ConnectorService,ConnectionBody
    from backend.models import Schedule
    from tests.test_connector_v3_binance import mock_exchange, generate
    base=Path(__file__).resolve().parents[1]
    from backend.adapters.package import build_package, read_json
    from backend.connector_v3.tooling import load_files
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    ident='dev.example.upgrades'
    signer=Ed25519PrivateKey.generate()
    files=load_files(base/'backend/connector_v3/packages/binance')
    spec=read_json(files['manifest.json'])
    v=Vault(tmp_path,test_key=b'M'*32)
    service=ConnectorService(v,enabled=True)
    _,calls=mock_exchange(monkeypatch,generate.build())
    def inspect(version):
        manifest=canonical(dict(spec,id=ident,version=version))
        return service.inspect(build_package({**files,'manifest.json':manifest},signer))
    try:
        with pytest.raises(ConnectorError):
            service.inspect((base/'tests/fixtures/connector_packages/binance-4.0.0.folio-adapter').read_bytes())
        old=inspect('1.0.0')
        service.install(old['preview_id'],old['digest'],old['permission_hash'])
        account=service.create_account(ident,'合成旧版账户')['id']
        def configuration(p):
            return ConnectionBody(adapter_id=ident,account_id=account,method='api',scopes=['spot'],
                                  accepted_digest=p['digest'],accepted_permissions=p['permission_hash'])
        key=service.configure(configuration(old))['id']
        service.credentials(key,{'api':{'api_key':'SYNTHETIC-KEY','api_secret':'SYNTHETIC-SECRET'}})
        service.commit(service.preview(key)['preview_id'])
        service.schedule(key,Schedule(mode='interval',minutes=60),service.connection(key)['revision'])
        before=service.connection(key)
        assert before['verified'] and before['grant']
        newer=inspect('1.1.0')
        assert service.connection(key)==before
        service.scheduled_run(key)
        assert v.get('connector_job',key)['status']=='success'
        secret=v.get('secret','connector:'+key)
        assert secret
        saved=v.all('snapshot')
        original={h['id'] for h in dashboard(v)['holdings']}
        service.install(newer['preview_id'],newer['digest'],newer['permission_hash'])
        current=service.connection(key)
        assert current['pending_schedule']==before['schedule'] and current['schedule']['mode']=='off'
        assert not current['grant'] and not current['verified'] and current['scopes']==['spot']
        assert v.get('secret','connector:'+key)==secret and v.all('snapshot')==saved
        calls.clear()
        with pytest.raises(ConnectorError):service.preview(key)
        assert not calls
        body=configuration(newer)
        body.expected_revision=current['revision']
        service.configure(body,key)
        service.commit(service.preview(key)['preview_id'])
        assert service.connection(key)['scopes']==['spot']
        assert original=={h['id'] for h in dashboard(v)['holdings']}
    finally:
        service.close()
        v.db.close()


def seed_manual(client, symbol='ABCD'):
    from datetime import datetime, timezone, timedelta
    stamp = datetime.now(timezone.utc) - timedelta(hours=2)
    item = dict(symbol=symbol,name='模拟持仓',category='stock',currency='USD',risk='medium',
                quantity='2',price='20',value='40',cost='34')
    def post(path,body):
        r=client.post('/api/'+path,json=body)
        assert r.is_success, r.text
        return r.json()
    def save(stamp, value):
        raw = dict(source='manual',account='自管账户',as_of=stamp.isoformat(),
                   holdings=[{**item, 'value':value, 'price':str(int(value)//2)}])
        preview=post('import/manual', raw)
        post('import/commit/'+preview['preview_id'], {})
    save(stamp,'40')
    save(stamp,'40')
    save(stamp-timedelta(days=1),'28')
    row,=client.get('/api/dashboard').json()['holdings']
    assert row['value']=='40' and row['cost']=='34'
    def tags(**data):
        post('tags',{'version':client.get('/api/tags').json()['version'],**data})
    tags(action='create_group',name='目标',color='blue')
    group=client.get('/api/tags').json()['groups'][0]
    tags(action='create_tag',group_id=group['id'],name='储备')
    catalog=client.get('/api/tags').json()
    post('holdings/'+row['id']+'/tags',dict(version=catalog['version'],tag_ids=[catalog['groups'][0]['tags'][0]['id']]))
    post('cash',dict(name='手动余额',currency='USD',balance='100',as_of=stamp.isoformat()))


@pytest.mark.parametrize('symbol',['ABCD','ROUNDING.A','ROUNDING.USD'])
def test_no_packages_manual_cost_tags_history_and_portable_restore(tmp_path,monkeypatch,symbol):
    monkeypatch.setattr('backend.adapters.trust.BUNDLED', tmp_path/'empty')
    local=Vault(tmp_path/'local',test_key=b'A'*32)
    restored=Vault(tmp_path/'restore',test_key=b'B'*32)
    try:
        with TestClient(create_app(local,run_scheduler=False)) as client:
            client.headers['X-Folio-Token']=client.get('/api/bootstrap').json()['token']
            seed_manual(client,symbol)
            assert client.get('/api/adapters').json()['installed']==[]
            assert not local.all('connector_package') and not local.all('connector_connection')
            assert len(local.all('snapshot'))==3
            restore_backup(restored,export_backup(local,'portable-synthetic'),'portable-synthetic')
            for v in (local,restored):
                d=dashboard(v, 'USD')
                assert len(d['holdings'])==2 and float(d['gross'])==140
                row=next(h for h in d['holdings'] if h['symbol']==symbol)
                assert row.get('row_kind')!='adjustment'
                assert row['cost']=='34' and float(row['unrealized'])==6
                assert [t['name'] for t in row['custom_tags']]==['储备']
                assert len(v.all('snapshot'))==3 and not v.all('secret')
            # Editing must stay available even when the symbol resembles a statement difference.
            route='/api/holdings/'+row['id']
            assert client.post(route+'/cost',json={'snapshot_id':row['snapshot_id'],'cost':'32'}).is_success
            assert client.post(route+'/profit',json={'snapshot_id':row['snapshot_id'],'amount':'9'}).is_success
            edited=next(h for h in dashboard(local,'USD')['holdings'] if h['symbol']==symbol)
            assert edited['cost']=='32' and float(edited['unrealized'])==9
    finally:
        local.db.close()
        restored.db.close()


def test_empty_coverage_counts_by_account_partition_without_visible_holdings():
    from backend.portfolio_partitions import annotate
    sources = [
        dict(id=account+scope, account_id=account, platform_id='dev.example', method='connector',
             summary=dict(kind='quantity', connector_scope=scope, identity_partition='wallet',
                          partition_title='钱包（美元）'))
        for account in ['first','second'] for scope in ['cash','stocks']
    ]
    groups=annotate([],sources,'USD',{})
    assert len(groups)==4 and len({g['partition_key'] for g in groups.values()})==2
    assert groups['firstcash']==groups['firststocks']
    assert groups['firstcash']['partition_name']=='钱包（美元）'
