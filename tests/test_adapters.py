"""Historical protocol 1/2 library contracts in an explicit 0.4 host context.

All identities, PDFs and keys are synthetic; current bundled releases are
covered separately and are never replaced globally by these archived fixtures.
"""
import base64
import io
import json
import zipfile
from pathlib import Path
from decimal import Decimal

import pytest
import wasmtime
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import NameObject, DictionaryObject, DecodedStreamObject

from backend.vault import Vault
from backend.app import Engine, create_app
from backend.models import Snapshot
from backend.portfolio import dashboard, save_snapshot, latest_snapshots
from backend.backup import export_backup, restore_backup
from backend.adapters.cli import example, api_example
from backend.adapters.package import AdapterError, canonical, digest, build_package, inspect_package, read_json
from backend.adapters.registry import Registry, permission_hash, OFFICIAL
from backend.adapters.runtime import run_parser, parse_wasm, parse_rules
from backend.adapters.schema import ImportBatch, ConnectionBody
from backend.adapters.service import AdapterService
from backend.adapters.network import public_target, verified_index
from backend.adapters.legacy_network import query_policy
from tests.fixtures.legacy_archives import LEGACY_PACKAGES as BUNDLED


TEXT = read_json(example()['tests/example.json'])['input']['text']
LEGACY_EXAMPLES = Path(__file__).parents[1] / 'backend/adapters/examples'


@pytest.fixture(autouse=True)
def historical_package_context(monkeypatch):
    # These are historical parser/library contracts, not current-bundle checks.
    monkeypatch.setattr('backend.adapters.schema.APP_VERSION', '0.4.0')
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', BUNDLED)
    monkeypatch.setattr('backend.adapters.archive_registry.BUNDLED', BUNDLED)


def test_04_release_accepts_existing_packages_without_an_explicit_upper_bound():
    from backend.adapters.cli import load_files
    from backend.adapters.runtime import test_package as check_samples
    from backend.adapters.schema import APP_VERSION
    assert APP_VERSION == '0.4.0'
    for path in BUNDLED.glob('*.folio-adapter'):
        package = inspect_package(path.read_bytes())
        assert 'max_app' not in read_json(package['files']['manifest.json'])
        assert package['manifest']['max_app'] == '0.4.99'
        check_samples(package)
    files = load_files(LEGACY_EXAMPLES / 'bybit-accounts')
    package = inspect_package(build_package(files, Ed25519PrivateKey.generate()))
    assert package['manifest']['version'] == '1.1.1'


@pytest.mark.parametrize('bound,value', [('max_app', '0.3.99'), ('min_app', '0.5.0')])
def test_04_release_preserves_explicit_package_version_restrictions(bound, value):
    files = example()
    manifest = read_json(files['manifest.json'])
    manifest[bound] = value
    files['manifest.json'] = canonical(manifest)
    with pytest.raises(AdapterError, match='兼容性'):
        inspect_package(build_package(files, Ed25519PrivateKey.generate()))


def pdf(text=TEXT):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
    stream = DecodedStreamObject()
    lines = [line.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)') for line in text.splitlines()]
    stream.set_data(('BT /F1 12 Tf 16 TL 20 760 Td ' + ' T* '.join('(' + line + ') Tj' for line in lines) + ' ET').encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO(); writer.write(output)
    return output.getvalue()


@pytest.fixture
def vault(tmp_path):
    value = Vault(tmp_path, test_key=b'A' * 32)
    yield value
    value.db.close()


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


def package(key, version='1.0.0', edit=None):
    files = example()
    manifest = read_json(files['manifest.json'])
    manifest['version'] = version
    if edit:
        edit(manifest, files)
    files['manifest.json'] = canonical(manifest)
    return build_package(files, key)


def install(registry, data):
    preview = registry.inspect(data)
    registry.install(preview['preview_id'], preview['digest'], permission_hash(preview['manifest']))
    return preview


@pytest.fixture
def setup(vault, key):
    service = AdapterService(vault)
    install(service.registry, package(key))
    account = service.create_account('dev.example.broker', 'Synthetic account')['id']
    return service, account


def preview(service, account, text=TEXT, **kwargs):
    return service.preview_import('dev.example.broker', account, 'holdings', pdf(text), **kwargs)


def commit(service, account, text=TEXT):
    return service.commit(preview(service, account, text)['preview_id'])


def test_end_to_end_pdf_install_preview_rename_upgrade_rollback(setup, key):
    service, account = setup
    result = preview(service, account)
    assert not service.vault.all('snapshot')
    assert result['snapshot']['holdings'][0]['cost'] is None
    saved = service.commit(result['preview_id'])
    first = dashboard(service.vault)['holdings'][0]
    assert first['market'] == 'none'
    service.rename_account(account, 'Renamed account')
    assert dashboard(service.vault)['holdings'][0]['id'] == first['id']
    assert commit(service, account)['duplicate']
    assert len(service.vault.all('snapshot')) == 1
    first_digest = service.registry.load('dev.example.broker')['digest']
    install(service.registry, package(key, '1.1.0'))
    assert commit(service, account)['duplicate']
    record = service.vault.get('adapter', 'dev.example.broker')
    rollback = service.registry.change(record['id'], 'rollback', record['revision'], first_digest)
    service.registry.install(rollback['preview_id'], rollback['digest'], permission_hash(rollback['manifest']))
    assert service.registry.load(record['id'])['manifest']['version'] == '1.0.0'
    assert service.vault.get('snapshot', saved['id'])['adapter']['version'] == '1.0.0'


def test_preview_binds_current_snapshot_and_account_identity(setup):
    service, account = setup
    old = preview(service, account)
    commit(service, account, TEXT.replace('2026-01-01', '2026-01-02'))
    with pytest.raises(AdapterError):
        service.commit(old['preview_id'])
    with pytest.raises(AdapterError, match='另一个'):
        preview(service, account, TEXT.replace('SYNTHETIC001', 'SYNTHETIC002'))
    latest = latest_snapshots(service.vault)[0]['id']
    commit(service, account)
    assert latest_snapshots(service.vault)[0]['id'] == latest


def test_atomic_transactions_include_nested_evidence_and_cursor(vault):
    with pytest.raises(RuntimeError):
        with vault.transaction():
            save_snapshot(vault, Snapshot(source='manual', account='example', as_of='2026-01-01T00:00:00+00:00', holdings=[]))
            vault.put('mail_state', 'cursor', {'uid': 1})
            raise RuntimeError('synthetic failure')
    assert not vault.all('snapshot') and not vault.all('current') and not vault.all('mail_state')


def test_signature_immutable_version_trust_and_busy_switch(setup, key):
    service, _ = setup
    current = service.registry.load('dev.example.broker')['digest']
    with pytest.raises(AdapterError, match='同一版本'):
        install(service.registry, package(key, edit=lambda m, f: m.update(description='different bytes')))
    with pytest.raises(AdapterError, match='发布者'):
        install(service.registry, package(Ed25519PrivateKey.generate(), '1.0.1'))
    pending = service.registry.inspect(package(key, '1.0.1'))
    service.registry.busy = lambda _: True
    with pytest.raises(AdapterError, match='正在同步'):
        service.registry.install(pending['preview_id'], pending['digest'], permission_hash(pending['manifest']))
    assert service.registry.load('dev.example.broker')['digest'] == current
    corrupt = bytearray(package(key)); corrupt[len(corrupt) // 2] ^= 1
    with pytest.raises(AdapterError): inspect_package(bytes(corrupt))
    assert package(key) == package(key)


def test_official_namespace_cannot_be_spoofed(vault, key):
    with pytest.raises(AdapterError, match='官方'):
        Registry(vault).inspect(package(key, edit=lambda m, f: m.update(id='org.folio.usmart')))


@pytest.mark.parametrize('path', ['../escape', '/absolute', 'a/../../escape', 'C:/private', 'a\\secret'])
def test_zip_paths_rejected(key, path):
    files = example(); files[path] = b'no'
    with pytest.raises(AdapterError): inspect_package(build_package(files, key))


def test_zip_symlink_duplicates_and_bomb_rejected(key):
    good = package(key)
    for name, data, mode in [('rules.json', b'{}', None), ('link', b'secret', 0o120777), ('bomb', b'x' * (17 * 1024 * 1024), None)]:
        buf = io.BytesIO(good)
        with zipfile.ZipFile(buf, 'a') as archive:
            info = zipfile.ZipInfo(name)
            if mode: info.external_attr = mode << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
        with pytest.raises(AdapterError): inspect_package(buf.getvalue())


@pytest.mark.parametrize('capability,data', [('mail','mail_credentials'), ('file_pdf','pdf_password'), ('file_pdf','document_text')])
def test_actual_data_access_cannot_be_underdeclared(key, capability, data):
    with pytest.raises(AdapterError):
        inspect_package(package(key, edit=lambda m, f: m.update(access=[a for a in m['access'] if a['data'] != data])))


@pytest.mark.parametrize('module,name', [('wasi_snapshot_preview1','fd_read'), ('wasi_snapshot_preview1','environ_get'), ('env','secret'), ('env','fetch'), ('host','account')])
def test_wasm_cannot_import_system_network_or_host(module, name):
    wasm = wasmtime.wat2wasm(f'(module (import "{module}" "{name}" (func)))')
    with pytest.raises(AdapterError, match='禁止导入'): parse_wasm(wasm, {})


@pytest.mark.parametrize('code', [
    '(module (memory (export "memory") 1) (func (export "alloc") (param i32) (result i32) i32.const 0) (func (export "parse") (param i32 i32) (result i64) (loop $x br $x) i64.const 0))',
    '(module (memory (export "memory") 2049) (func (export "alloc") (param i32) (result i32) i32.const 0) (func (export "parse") (param i32 i32) (result i64) i64.const 0))',
    '(module (memory (export "memory") 1) (func (export "alloc") (param i32) (result i32) i32.const -1) (func (export "parse") (param i32 i32) (result i64) i64.const 0))',
])
def test_wasm_resource_failure_is_not_empty_holdings(code):
    wasm = wasmtime.wat2wasm(code)
    pkg = {'manifest': {'parser': {'kind': 'wasm', 'entry': 'parser.wasm'}}, 'files': {'parser.wasm': wasm}}
    with pytest.raises(AdapterError): run_parser(pkg, {}, timeout=2)


def test_rules_unknown_script_amount_mismatch_empty_and_float_rejected():
    rules = read_json(example()['rules.json'])
    with pytest.raises(AdapterError):
        parse_rules({**rules, 'fields': {'as_of': {'eval': '__import__("os").environ'}}}, {'text': TEXT})
    result = parse_rules(rules, {'text': TEXT})
    result['totals']['USD'] = '99'
    with pytest.raises(ValueError): ImportBatch.model_validate(result)
    result['totals']['USD'] = '100'; result['holdings'][0]['value'] = 100.0
    with pytest.raises(ValueError): ImportBatch.model_validate(result)
    result = parse_rules(rules, {'text': TEXT.replace('AAA 2 100', '').replace('Total USD: 100', 'Total USD: 0')})
    with pytest.raises(ValueError): ImportBatch.model_validate(result)


def test_quote_identity_stays_stable_while_authorization_changes(setup):
    from backend.instruments import identify
    service, account = setup
    result = preview(service, account)
    h = result['snapshot']['holdings'][0]
    before = identify('custom.dev.example.broker', h)
    service.commit(result['preview_id'], approve_quotes=True)
    after = dashboard(service.vault)['holdings'][0]
    assert before['id'] == after['instrument_id'] and after['market'] == 'us_stock'
    h['market'] = 'hk_stock'; h['quote_approved'] = True
    assert identify('custom.dev.example.broker', h)['id'] != before['id']
    assert identify('custom.dev.example.broker', h)['market'] == 'none'


def test_backup_versions_directories_without_credentials_or_binaries(setup, tmp_path):
    service, account = setup
    commit(service, account)
    connection = service.configure(ConnectionBody(adapter_id='dev.example.broker', account_id=account, kind='mail', sender='statement@example.com', subject='Statement'))
    service.vault.put('secret', 'adapter:' + connection['id'], {'pdf_password': 'never-export'})
    data = export_backup(service.vault, 'synthetic-backup-password')
    target = Vault(tmp_path / 'target', test_key=b'B' * 32)
    restore_backup(target, data, 'synthetic-backup-password')
    assert dashboard(target)['gross'] == '100'
    assert target.get('account', account)['name'] == 'Synthetic account'
    assert not target.all('secret') and not target.all('adapter_blob')
    assert not target.all('adapter')[0]['enabled']
    assert not target.all('adapter_connection')[0]['verified']
    assert Registry(target).catalog()['installed'][0]['missing']
    target.db.close()


def test_uninstall_keeps_assets_and_shared_email(setup):
    service, account = setup
    commit(service, account)
    connection = service.configure(ConnectionBody(adapter_id='dev.example.broker', account_id=account, kind='mail', sender='statement@example.com', subject='Statement'))
    service.vault.put('secret', 'mail', {'auth_code': 'shared'})
    service.vault.put('secret', 'adapter:' + connection['id'], {'pdf_password': 'private'})
    record = service.vault.get('adapter', 'dev.example.broker')
    service.registry.change(record['id'], 'uninstall', record['revision'])
    assert dashboard(service.vault)['gross'] == '100'
    assert service.vault.get('secret', 'mail') == {'auth_code': 'shared'}
    assert not service.vault.get('secret', 'adapter:' + connection['id'])
    assert not service.vault.all('adapter_blob')


def test_new_user_offline_catalog_no_installs_and_migration_idempotent(vault):
    engine = Engine(vault)
    assert engine.adapters.registry.catalog()['installed'] == []
    assert len(engine.adapters.registry.catalog()['bundled']) == 3
    assert [j['id'] for j in engine.list()] == ['fx']
    assert (vault.directory / 'before-schema-2.sqlite3').exists()
    Engine(vault)
    assert not vault.all('adapter')


def test_existing_user_migration_preserves_snapshot_cost_and_tag_ids(vault):
    saved = save_snapshot(vault, Snapshot(source='usmart', account='legacy synthetic', as_of='2026-01-01T00:00:00+00:00', holdings=[{'symbol':'AAA','name':'Example','currency':'USD','quantity':'2','value':'100'}]))
    old = dashboard(vault)['holdings'][0]
    vault.put('override', old['id'], {'snapshot_id':saved['id'], 'cost':'80'})
    vault.put('mail_state', 'synthetic', {'uid': 7})
    Engine(vault)
    new = dashboard(vault)['holdings'][0]
    assert new['id'] == old['id'] and new['snapshot_id'] == saved['id'] and new['cost'] == '80'
    assert vault.get('mail_state','synthetic')['uid'] == 7
    assert not vault.all('adapter') and not vault.all('adapter_blob')
    assert not vault.all('connector_package') and not vault.all('connector_connection')


@pytest.mark.parametrize('address', ['127.0.0.1', '10.0.0.1', '169.254.169.254', '::1', '192.168.1.1'])
def test_ssrf_targets_rejected(monkeypatch, address):
    monkeypatch.setattr('backend.adapters.network.socket.getaddrinfo', lambda *a, **k: [(2,1,6,'',(address,443))])
    with pytest.raises(AdapterError): public_target('https://broker.example/positions')


def test_api_pagination_partial_failure_never_returns_complete(monkeypatch):
    policy = {'id':'example', 'origin':'https://broker.example', 'auth':{'kind':'bearer'}, 'read_only_basis':'Synthetic position query', 'operations':{'positions':{'method':'GET','path':'/positions','pagination':{'kind':'page','parameter':'page','rows':'rows','total':'total'}}}}
    answers = iter([{'rows':[{'symbol':'AAA'}],'total':2}, {'rows':[],'total':2}])
    calls=[]
    def fetch(url, **kw):
        calls.append(kw)
        return canonical(next(answers))
    monkeypatch.setattr('backend.adapters.network.fetch', fetch)
    with pytest.raises(AdapterError, match='不完整'): query_policy(policy, ['positions'], {'api_key':'private'}, {})
    assert calls[0]['headers'] == {'Authorization':'Bearer private'}
    assert calls[1]['params']['page'] == 2


def test_signed_update_index_rejects_other_publisher(key):
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    releases=[{'id':'dev.example.broker','version':'1.1.0','digest':'a'*64,'url':'https://example.com/release.folio-adapter'}]
    data=canonical({'public_key':base64.b64encode(public).decode(), 'releases':releases, 'signature':base64.b64encode(key.sign(canonical(releases))).decode()})
    assert verified_index(data, digest(public)) == releases
    with pytest.raises(AdapterError): verified_index(data, 'b'*64)


def test_update_without_online_source_is_a_non_network_status(vault, key, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail('Local update checks must not request a remote URL')
    monkeypatch.setattr('backend.adapters.registry.fetch', no_network)
    registry = Registry(vault)
    install(registry, package(key))
    result = registry.updates('dev.example.broker')
    assert result['channel'] == 'manual' and result['releases'] == []
    assert '导入' in result['message']
    assert registry.catalog()['installed'][0]['update_channel'] == 'manual'
    for ident in OFFICIAL.values():
        registry.bootstrap_official(ident)
        before = vault.get('adapter', ident)
        result = registry.updates(ident)
        assert result['channel'] == 'bundled' and result['releases'] == []
        assert '不访问在线' in result['message']
        assert vault.get('adapter', ident) == before
    with pytest.raises(AdapterError, match='尚未安装'):
        registry.updates('missing.adapter')


def test_bundled_update_is_verified_and_needs_install_confirmation(vault, key, tmp_path, monkeypatch):
    root = tmp_path / 'bundled'; root.mkdir()
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    (root / 'trust.json').write_bytes(canonical({'publisher': digest(public)}))
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', root)
    ident = OFFICIAL['binance']
    def release(v, author_key=key, description=None):
        def edit(manifest, files):
            manifest['id'] = ident
            if description: manifest['description'] = description
        return package(author_key, v, edit)
    registry = Registry(vault)
    original = install(registry, release('1.0.0'))
    path = root / (ident + '.folio-adapter')
    path.write_bytes(release('1.1.0'))
    update = registry.updates(ident)['releases'][0]
    assert update['source'] == 'bundled' and update['version'] == '1.1.0'
    assert registry.load(ident)['digest'] == original['digest']
    preview = registry.inspect_official(ident)
    assert preview['digest'] == update['digest'] and preview['previous_version'] == '1.0.0'
    registry.install(preview['preview_id'], preview['digest'], permission_hash(preview['manifest']))
    assert registry.updates(ident)['releases'] == []
    path.write_bytes(release('1.0.0'))
    assert registry.updates(ident)['releases'] == []  # never offer an older bundled package
    path.write_bytes(release('1.1.0', description='Changed bytes in an existing version'))
    with pytest.raises(AdapterError, match='同一版本'):
        registry.updates(ident)
    path.write_bytes(release('1.2.0', Ed25519PrivateKey.generate()))
    with pytest.raises(AdapterError, match='签名不匹配'):
        registry.updates(ident)


def test_online_update_reports_no_release_and_preserves_signature_checks(vault, key, monkeypatch):
    registry = Registry(vault)
    install(registry, package(key, edit=lambda m, f: m.update(update_url='https://example.com/index.json')))
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    releases = [{'id':'dev.example.broker','version':'1.0.0','digest':'a'*64,'url':'https://example.com/package.folio-adapter'}]
    def response(url, **kwargs):
        assert url == 'https://example.com/index.json'
        return canonical({'public_key':base64.b64encode(public).decode(), 'releases':releases,
                          'signature':base64.b64encode(key.sign(canonical(releases))).decode()})
    monkeypatch.setattr('backend.adapters.registry.fetch', response)
    result = registry.updates('dev.example.broker')
    assert result['channel'] == 'online' and not result['releases'] and result['message']
    releases[0]['version'] = '1.1.0'
    assert registry.updates('dev.example.broker')['releases'] == releases
    public = Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    with pytest.raises(AdapterError): registry.updates('dev.example.broker')


def test_old_api_routes_refuse_new_execution_and_keep_imported_history(setup, key):
    service, account = setup
    original = commit(service, account)
    before = canonical(service.vault.all('snapshot'))
    with TestClient(create_app(service.vault, run_scheduler=False)) as client:
        auth={'X-Folio-Token':client.get('/api/bootstrap').json()['token']}
        data=package(key)
        assert client.post('/api/adapters/inspect', files={'file':('example.folio-adapter',data)}).status_code == 403
        assert client.post('/api/adapters/inspect', files={'file':('example.folio-adapter',data)},headers=auth).status_code==410
        assert client.post('/api/adapters/install',json={'preview_id':'historical','digest':'old','permissions':'old'},headers=auth).status_code==410
        assert client.post('/api/imports/preview',files={'file':('example.pdf',pdf())},data={'adapter_id':'dev.example.broker','account_id':account},headers=auth).status_code==410
        assert client.post('/api/imports/commit',json={'preview_id':'historical'},headers=auth).status_code==410
        assert client.get('/api/dashboard').json()['gross']=='100'
        assert canonical(service.vault.all('snapshot')) == before
        assert service.vault.get('snapshot', original['id']) is not None


def test_third_party_api_authorize_preview_schedule_and_failed_page(vault, key, tmp_path, monkeypatch):
    files = api_example()
    policy = read_json(files.pop('policy-request.json'))
    maintainer = Ed25519PrivateKey.generate()
    pub = maintainer.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    catalog = tmp_path / 'catalog'; (catalog / 'policies').mkdir(parents=True)
    (catalog / 'trust.json').write_bytes(canonical({'publisher':digest(pub)}))
    (catalog / 'policies' / 'synthetic.json').write_bytes(canonical({'policy':policy, 'public_key':base64.b64encode(pub).decode(), 'signature':base64.b64encode(maintainer.sign(canonical(policy))).decode()}))
    monkeypatch.setattr('backend.adapters.registry.BUNDLED', catalog)
    day, broken, requests = ['2026-01-01'], [False], []
    def fetch(url, **kwargs):
        requests.append((url, kwargs['headers']))
        assert kwargs['headers'] == {'X-Api-Key':'PRIVATE_TEST_KEY'}
        if url.endswith('/summary'):
            return canonical({'date':day[0]+'T00:00:00+00:00','account':'SYNTHETIC001','totalUSD':'100'})
        return canonical({'rows': [] if broken[0] else [{'symbol':'AAA','quantity':'2','value':'100'}], 'total':1})
    monkeypatch.setattr('backend.adapters.network.fetch', fetch)
    service=AdapterService(vault)
    install(service.registry,build_package(files,key))
    account=service.create_account('dev.example.api','API synthetic')['id']
    c=service.configure(ConnectionBody(adapter_id='dev.example.api',account_id=account,kind='api'))
    vault.put('secret','adapter:'+c['id'],{'api_key':'PRIVATE_TEST_KEY'})
    with pytest.raises(AdapterError,match='首次'): service.run(c['id'])
    checked=service.preview_api(c['id'])
    assert 'PRIVATE_TEST_KEY' not in canonical(checked).decode()
    service.commit(checked['preview_id'])
    c=vault.get('adapter_connection',c['id'])
    c=service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=account,kind='api',expected_revision=c['revision'],schedule={'mode':'interval','minutes':30}),c['id'])
    day[0]='2026-01-02'
    service.run(c['id'])
    assert vault.get('adapter_job',c['id'])['status']=='success'
    latest=latest_snapshots(vault)[0]['id']
    broken[0]=True; service.run(c['id'])
    assert vault.get('adapter_job',c['id'])['status']=='error'
    assert latest_snapshots(vault)[0]['id']==latest
    assert 'PRIVATE_TEST_KEY' not in canonical(vault.all('import_run')).decode()


def test_synthetic_mail_atomic_attachments_retry_and_retired_skip_preserves_cursor(setup, monkeypatch):
    from test_certificate_mail import mailbox, message
    service, account = setup
    c=service.configure(ConnectionBody(adapter_id='dev.example.broker',account_id=account,kind='mail',sender='proof@example.com',subject='Certificate'))
    commit(service,account)
    service.vault.put('config','usmart_mail',{'username':'investment@example.com','host':'imap.163.com','mail_provider':'imap'})
    service.vault.put('secret','mail',{'auth_code':'synthetic-auth'})
    good=pdf(TEXT.replace('2026-01-01','2026-01-02'))
    bad=pdf(TEXT.replace('Total USD: 100','Total USD: 99'))
    mailbox(monkeypatch,[message(attachments=(good,bad))])
    service.run(c['id'])
    assert len(service.vault.all('snapshot'))==1
    assert not service.vault.all('mail_state')
    assert service.vault.get('adapter_blocked',c['id'])
    mailbox(monkeypatch,[message(attachments=(good,good))])
    service.run(c['id'])
    assert len(service.vault.all('snapshot'))==2
    assert service.vault.all('mail_state')[0]['uid']==1
    assert not service.vault.get('adapter_blocked',c['id'])
    mailbox(monkeypatch,[message(attachments=(good,)),message(attachments=(bad,))])
    service.run(c['id'])
    with TestClient(create_app(service.vault,run_scheduler=False)) as client:
        token={'X-Folio-Token':client.get('/api/bootstrap').json()['token']}
        failure=next(item['blocked'] for item in client.get('/api/connections/adapters').json() if item['id']==c['id'])
        assert client.post('/api/connections/adapters/'+c['id']+'/skip',json={'failure':'outdated'},headers=token).status_code==410
        assert client.post('/api/connections/adapters/'+c['id']+'/skip',json={'failure':failure},headers=token).status_code==410
    assert service.vault.all('mail_state')[0]['uid']==1
    assert service.vault.get('adapter_blocked',c['id'])
    assert not service.vault.all('import_gap')


def test_permission_expansion_revokes_schedule_and_publisher_change_requires_trust(setup, key):
    service, account=setup
    c=service.configure(ConnectionBody(adapter_id='dev.example.broker',account_id=account,kind='mail',sender='proof@example.com',subject='Certificate'))
    commit(service,account)
    c=service.vault.get('adapter_connection',c['id'])
    service.configure(ConnectionBody(adapter_id=c['adapter_id'],account_id=account,kind='mail',sender=c['sender'],subject=c['subject'],expected_revision=c['revision'],schedule={'mode':'interval'}),c['id'])
    install(service.registry,package(key,'1.1.0',edit=lambda m,f:m.update(config=[{'key':'region','label':'Region','default':'US'}])))
    changed=service.vault.get('adapter_connection',c['id'])
    assert not changed['verified'] and changed['schedule']['mode']=='off'
    new=service.registry.inspect(package(Ed25519PrivateKey.generate(),'2.0.0'))
    assert new['trust_changed']
    with pytest.raises(AdapterError,match='信任'):
        service.registry.install(new['preview_id'],new['digest'],permission_hash(new['manifest']))
    service.registry.install(new['preview_id'],new['digest'],permission_hash(new['manifest']),renew_trust=True)
    assert service.registry.load('dev.example.broker')['publisher']==new['publisher']


def test_new_parser_result_needs_explicit_historical_reparse(setup, key):
    service,account=setup
    original=commit(service,account)
    def change(m,f):
        rules=read_json(f['rules.json']); rules['columns']['cost']='75'; f['rules.json']=canonical(rules)
        case=read_json(f['tests/example.json']); case['expected']['holdings'][0]['cost']='75'; f['tests/example.json']=canonical(case)
    install(service.registry,package(key,'1.0.1',edit=change))
    checked=preview(service,account)
    with pytest.raises(AdapterError,match='重新解析'): service.commit(checked['preview_id'])
    corrected=service.commit(preview(service,account,reprocess=True)['preview_id'])
    assert service.vault.get('snapshot',corrected['id'])['supersedes']==original['id']
    assert service.vault.get('snapshot',original['id'])['holdings'][0]['cost'] is None
    assert dashboard(service.vault)['holdings'][0]['cost']=='75'


def test_official_usmart_wasm_preserves_cost_evidence():
    from test_cost_automation import text_with_activity
    from backend.usmart import parse_text
    package=inspect_package((BUNDLED/'org.folio.usmart.folio-adapter').read_bytes())
    text=text_with_activity()
    parsed=run_parser(package,{'text':text,'pages':[text]})
    expected=parse_text(text,'synthetic').summary['cost_activity']
    assert parsed.cost_activity.complete
    assert parsed.cost_activity.model_dump(mode='json')['trades']==expected['trades']


def test_official_package_cannot_parse_a_different_platform():
    from test_licaitong import certificate_pages
    package=inspect_package((BUNDLED/'org.folio.usmart.folio-adapter').read_bytes())
    pages=certificate_pages()
    with pytest.raises(AdapterError):run_parser(package,{'text':'\n'.join(pages),'pages':pages})


def test_date_correction_rebuilds_current_without_resurrecting_old_snapshot(vault):
    first=Snapshot(source='manual',account='Example',as_of='2026-01-03T00:00:00+00:00',holdings=[{'symbol':'AAA','name':'Example','currency':'USD','quantity':'1','value':'10'}],source_hash='first')
    original=save_snapshot(vault,first)
    corrected=first.model_copy(update={'as_of':first.as_of.replace(day=1),'source_hash':'correction','supersedes':original['id']})
    replacement=save_snapshot(vault,corrected)
    assert latest_snapshots(vault)[0]['id']==replacement['id']
    vault.delete('meta','indexed')
    assert latest_snapshots(vault)[0]['id']==replacement['id']


def test_manual_and_csv_use_the_same_adapter_account_scope(setup):
    service,account=setup
    original=commit(service,account)
    with TestClient(create_app(service.vault,run_scheduler=False)) as client:
        auth={'X-Folio-Token':client.get('/api/bootstrap').json()['token']}
        csv=b'symbol,name,currency,quantity,value\nAAA,Synthetic,USD,3,150\n'
        response=client.post('/api/import/csv',headers=auth,files={'file':('example.csv',csv)},data={'source':'manual','account':'renamed','account_id':account,'as_of':'2026-01-02T00:00:00+00:00'})
        assert response.status_code==200,response.text
        saved=client.post('/api/import/commit/'+response.json()['preview_id'],json={},headers=auth)
        assert saved.status_code==200,saved.text
        assert len(latest_snapshots(service.vault))==1
        assert dashboard(service.vault)['gross']=='150'
        assert service.vault.get('snapshot',original['id']) is not None


def test_redirect_is_not_followed_and_credential_request_pins_dns(monkeypatch):
    import httpx
    from backend.adapters.network import fetch
    calls=[]
    monkeypatch.setattr('backend.adapters.network.socket.getaddrinfo',lambda *a,**kw:[(2,1,6,'',('93.184.216.34',443))])
    def remote(request):
        calls.append(request)
        return httpx.Response(302,headers={'Location':'http://127.0.0.1/private'})
    client=httpx.Client(transport=httpx.MockTransport(remote))
    monkeypatch.setattr('backend.adapters.network.httpx.Client',lambda **kw:client)
    with pytest.raises(AdapterError,match='重定向'):fetch('https://broker.example/positions',headers={'Authorization':'Bearer SYNTHETIC'},network={'mode':'direct'})
    assert len(calls)==1
    assert calls[0].url.host=='93.184.216.34'
    assert calls[0].headers['Host']=='broker.example'
    assert calls[0].extensions['sni_hostname']=='broker.example'
