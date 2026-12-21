"""Synthetic custody and process-lock checks; no browser or real session needed."""
import copy
import json
import multiprocessing
import threading
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from backend.adapters.package import read_json
from backend.connector_v3.authorization import Authorization
from backend.connector_v3.browser_sessions import BrowserSessions, PREFIX, StoragePolicy, authority
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.package import permission_digest
from backend.connector_v3.schema import Manifest
from backend.vault import Vault


class Package:
    digest = 'a' * 64
    publisher = 'b' * 64
    domains = ['.example.test', 'assets.example.test']

    def contents(self):
        value = read_json((Path(__file__).parents[1] / 'backend/connector_v3/examples/statement/manifest.json').read_bytes())
        value['methods'] = {'file':value['methods']['file']}
        value['methods']['file']['kind'] = 'browser'
        value['methods']['file']['proof'] = None
        value['methods']['file']['operations'] = ['assets']
        value['methods']['file']['browser'] = {'network':{
            'storage_origins':['https://assets.example.test'],'cookie_domains':self.domains,
            'rules':{'page':{'purpose':'Synthetic asset page','origin':'https://assets.example.test',
                'path':'/assets','resources':['document'],'mime_types':['text/html'],'credentials':True}}},
            'pages':{'account':{'rule':'page'}},'views':{'assets':{'page':'account','root':'#assets',
                'fields':{'name':{'selector':'.name'}}}}}
        value['operations'] = {'assets':{'capability':'browser.read','purpose':'Synthetic asset fields','spec':{'view':'assets'}}}
        value['required_host_capabilities'] = ['workflow.v1','browser.v1','browser.read']
        return Manifest.model_validate(value), {}


def storage():
    return {'cookies': [{'name': 'session', 'value': 'PRIVATE-SYNTHETIC-COOKIE', 'domain': '.example.test',
        'path': '/', 'expires': -1, 'httpOnly': True, 'secure': True, 'sameSite': 'Lax'}],
        'origins': [{'origin': 'https://assets.example.test', 'localStorage': [
            {'name': 'state', 'value': 'PRIVATE-SYNTHETIC-TOKEN'}]}]}


@pytest.fixture
def setup(tmp_path):
    vault = Vault(tmp_path, test_key=b'B' * 32)
    package = Package()
    manifest, _ = package.contents()
    connection = {'id': 'browser-one', 'account_id': 'account-one', 'adapter_id': manifest.id,
        'method': 'file', 'kind': 'browser', 'scopes': ['holdings'], 'partition_map': {'holdings': 'holdings'},
        'config': {}, 'revision': 'first'}
    grant = Authorization.accept(package, accepted_digest=package.digest, accepted_permissions=permission_digest(manifest),
        connection_id=connection['id'], account_id=connection['account_id'], method='file', scopes=['holdings'])
    connection['grant'] = json.loads(json.dumps(asdict(grant)))
    vault.put('connector_connection', connection['id'], connection)
    vault.put('connector_package', manifest.id, {'enabled': True, 'active': package.digest, 'publisher': package.publisher})
    vault.put('account', connection['account_id'], {'id': connection['account_id'], 'platform_id': manifest.id})
    policy = StoragePolicy(('https://assets.example.test',), ('.example.test', 'assets.example.test'))
    auth = authority(package, connection, policy)
    manager = BrowserSessions(vault)
    yield manager, vault, auth, package, connection
    manager.close()
    vault.db.close()


def begin(manager, auth, interactive=True):
    return manager.begin(auth, interactive=interactive, deadline=time.monotonic() + 20, cancel=threading.Event())


def test_encrypted_custody_reuses_only_in_memory_state_and_excludes_backups(setup, tmp_path):
    manager, vault, auth, _, _ = setup
    lease = begin(manager, auth)
    manager.save(lease, storage())
    generation = lease.generation
    assert 'PRIVATE-SYNTHETIC' not in repr(lease)
    blob = vault.db.execute('SELECT payload FROM records WHERE kind=? AND id=?', ('secret', PREFIX + auth.connection_id)).fetchone()[0]
    assert b'PRIVATE-SYNTHETIC' not in blob
    lease.close()
    assert lease.storage is None
    assert all(p.read_bytes() == b'' for p in (vault.directory / '.connector-browser-locks').iterdir())
    restored = begin(manager, auth, False)
    assert restored.storage == storage() and restored.generation == generation
    restored.storage['cookies'][0]['value'] = 'EDIT-LOCAL-COPY'
    assert vault.get('secret', PREFIX + auth.connection_id)['storage'] == storage()
    manager.assert_generation(auth, generation)
    restored.close()
    from backend.backup import KINDS, export_backup, restore_backup
    assert 'secret' not in KINDS
    # A portable archive has an explicit allowlist; test actual export/restore of
    # a source containing just this private state, without incomplete stubs.
    source = Vault(tmp_path / 'backup-source', test_key=b'S' * 32)
    destination = Vault(tmp_path / 'backup-destination', test_key=b'D' * 32)
    try:
        source.put('secret', PREFIX + auth.connection_id, vault.get('secret', PREFIX + auth.connection_id))
        restore_backup(destination, export_backup(source, 'synthetic-passphrase'), 'synthetic-passphrase')
        assert destination.all('secret') == []
    finally:
        source.db.close()
        destination.db.close()


def test_os_lock_prevents_overlapping_managers_and_separate_vault_handles(setup):
    manager, vault, auth, _, _ = setup
    lease = begin(manager, auth)
    other_vault = Vault(vault.directory, test_key=b'B' * 32)
    other = BrowserSessions(other_vault)
    try:
        with pytest.raises(ConnectorError, match='BUSY'):
            begin(other, auth)
        lease.close()
        after = begin(other, auth)
        after.close()
    finally:
        other.close()
        other_vault.db.close()


def test_distinct_accounts_have_distinct_sessions_and_can_run_together(setup):
    manager, vault, auth, package, connection = setup
    first = begin(manager, auth)
    manager.save(first, storage())
    other = copy.deepcopy(connection)
    other.update(id='browser-two', account_id='account-two')
    other['grant'].update(connection_id=other['id'], account_id=other['account_id'])
    vault.put('connector_connection', other['id'], other)
    vault.put('account', other['account_id'], {'id': other['account_id'], 'platform_id': auth.adapter_id})
    other_auth = authority(package, other, auth.policy)
    second = begin(manager, other_auth)
    assert second.storage is None and second.generation != first.generation
    manager.save(second, {'cookies': [], 'origins': []})
    assert vault.get('secret', PREFIX + auth.connection_id)['storage'] == storage()
    manager.close()
    assert first.cancel.is_set() and second.cancel.is_set() and first.released and second.released


@pytest.mark.parametrize('field,value', [('adapter_id', 'dev.unrelated.platform'), ('kind', 'api'),
    ('account_id', 'other'), ('scopes', ['different'])])
def test_forged_connection_or_grant_cannot_create_session_authority(setup, field, value):
    _, _, auth, package, connection = setup
    changed = copy.deepcopy(connection)
    changed[field] = value
    with pytest.raises(ConnectorError, match='AUTHORIZATION'):
        authority(package, changed, auth.policy)


def _hold_session(directory, auth, pipe):
    vault = Vault(Path(directory), test_key=b'B' * 32)
    manager = BrowserSessions(vault)
    lease = begin(manager, auth)
    pipe.send(lease.generation)
    pipe.recv()
    manager.close()
    vault.db.close()


def test_os_releases_session_lock_after_worker_crash(setup):
    manager, vault, auth, _, _ = setup
    ctx = multiprocessing.get_context('spawn')
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_hold_session, args=(str(vault.directory), auth, child))
    try:
        process.start()
        child.close()
        assert parent.poll(15)
        parent.recv()
        with pytest.raises(ConnectorError, match='BUSY'):
            begin(manager, auth)
        process.terminate()
        process.join(5)
        assert not process.is_alive()
        recovered = begin(manager, auth)
        recovered.close()
    finally:
        if process.is_alive():
            process.kill()
        process.join(5)
        parent.close()
        child.close()
        process.close()


def test_relogin_and_logout_invalidate_old_preview_generation_and_late_save(setup):
    manager, vault, auth, _, _ = setup
    original = begin(manager, auth)
    manager.save(original, storage())
    original.close()
    login = begin(manager, auth)
    assert login.generation != original.generation and login.storage is None
    with pytest.raises(ConnectorError, match='CONFLICT'):
        manager.assert_generation(auth, original.generation)
    manager.save(login, storage())
    manager.invalidate(auth.connection_id)
    with pytest.raises(ConnectorError, match='CANCELLED'):
        manager.save(login, storage())
    with pytest.raises(ConnectorError, match='CONFLICT'):
        manager.assert_generation(auth, login.generation)
    assert not vault.get('secret', PREFIX + auth.connection_id)
    login.close()


def test_invalidation_by_another_manager_rejects_a_running_session_refresh(setup):
    manager, vault, auth, _, _ = setup
    lease = begin(manager, auth)
    manager.save(lease, storage())
    BrowserSessions(vault).invalidate(auth.connection_id)
    assert not lease.cancel.is_set()  # A different process has no local event.
    with pytest.raises(ConnectorError, match='CONFLICT'):
        manager.save(lease, storage())
    lease.close()


@pytest.mark.parametrize('change', ['account', 'revision', 'config', 'scope', 'grant', 'identity', 'package', 'publisher', 'disabled', 'removed'])
def test_changed_authority_prevents_refresh_and_preserves_holdings(setup, change):
    manager, vault, auth, package, connection = setup
    vault.put('snapshot', 'unchanged', {'id': 'unchanged', 'amount': '123.45'})
    before = vault.all('snapshot')
    lease = begin(manager, auth)
    manager.save(lease, storage())
    updated = copy.deepcopy(connection)
    if change == 'account': updated['account_id'] = 'another-account'
    elif change == 'revision': updated['revision'] = 'changed'
    elif change == 'config': updated['config'] = {'edited': True}
    elif change == 'scope': updated['scopes'] = ['different']
    elif change == 'grant': updated['grant']['permissions'] = 'c' * 64
    if change in ('account', 'revision', 'config', 'scope', 'grant'):
        vault.put('connector_connection', updated['id'], updated)
    elif change == 'identity':
        vault.put('account', auth.account_id, {'id': auth.account_id, 'platform_id': auth.adapter_id, 'connector_identities': {'account': 'changed'}})
    elif change == 'removed': vault.delete('connector_connection', auth.connection_id)
    else:
        p = vault.get('connector_package', auth.adapter_id)
        if change == 'package': p['active'] = 'c' * 64
        elif change == 'publisher': p['publisher'] = 'c' * 64
        else: p['enabled'] = False
        vault.put('connector_package', auth.adapter_id, p)
    with pytest.raises(ConnectorError, match='CONFLICT'):
        manager.save(lease, storage())
    assert vault.all('snapshot') == before
    lease.close()


def test_purpose_changes_discard_saved_session_even_with_same_connection_id(setup):
    manager, vault, auth, package, connection = setup
    lease = begin(manager, auth)
    manager.save(lease, storage())
    lease.close()
    # A legitimately reauthorized package update changes the immutable policy.
    updated = Package(); updated.domains = ['assets.example.test']; updated.digest = 'c'*64
    manifest,_ = updated.contents()
    grant = Authorization.accept(updated,accepted_digest=updated.digest,accepted_permissions=permission_digest(manifest),
        connection_id=connection['id'],account_id=connection['account_id'],method='file',scopes=['holdings'])
    connection['grant'] = json.loads(json.dumps(asdict(grant))); connection['revision'] = 'changed-policy'
    vault.put('connector_connection',connection['id'],connection)
    record = vault.get('connector_package',auth.adapter_id);record['active']=updated.digest
    vault.put('connector_package',auth.adapter_id,record)
    changed = authority(updated, connection)
    with pytest.raises(ConnectorError, match='LOGIN_REQUIRED'):
        begin(manager, changed, False)
    assert vault.get('secret', PREFIX + auth.connection_id)['storage'] is None
    with pytest.raises(ConnectorError, match='CONFLICT'):
        manager.assert_generation(auth, lease.generation)


def test_caller_cannot_change_custody_outside_signed_method(setup):
    _,_,auth,package,connection = setup
    assert authority(package,connection).policy == auth.policy
    with pytest.raises(ConnectorError,match='AUTHORIZATION'):
        authority(package,connection,StoragePolicy(('https://assets.example.test',),('assets.example.test',)))


def test_shutdown_cancels_all_and_does_not_release_lock_before_browser_dies(setup):
    manager, vault, auth, _, _ = setup
    lease = begin(manager, auth)
    def still_alive():
        raise RuntimeError('PRIVATE-SYNTHETIC-BROWSER-ERROR')
    lease.attach_browser(still_alive)
    with pytest.raises(ConnectorError, match='BUSY') as error:
        manager.close()
    assert 'PRIVATE' not in str(error.value) and lease.cancel.is_set() and not lease.released
    with pytest.raises(ConnectorError, match='BUSY'):
        begin(BrowserSessions(vault), auth)
    # The eventual bounded driver reports process death; releasing is now safe.
    lease._close_browser = lambda: None
    lease.close()
    with pytest.raises(ConnectorError, match='CANCELLED'):
        manager.save(lease, storage())


@pytest.mark.parametrize('mutate', [
    lambda d: d['cookies'][0].update(domain='.unrelated.test'),
    lambda d: d['cookies'][0].update(value='private\r\nheader'),
    lambda d: d['cookies'][0].update(expires=float('nan')),
    lambda d: d['cookies'][0].update(partitionKey='https://unrelated.test'),
    lambda d: d['cookies'].append(copy.deepcopy(d['cookies'][0])),
    lambda d: d['origins'][0].update(origin='http://assets.example.test'),
    lambda d: d['origins'][0].update(indexedDB=[{'private': True}]),
    lambda d: d['origins'][0]['localStorage'].append({'name': 'state', 'value': 'duplicate'}),
    lambda d: d.update(unrelated='PRIVATE'),
])
def test_storage_rejects_foreign_and_malformed_state_without_token_diagnostics(setup, mutate):
    manager, vault, auth, _, _ = setup
    lease = begin(manager, auth)
    bad = storage()
    mutate(bad)
    with pytest.raises(ConnectorError, match='INPUT') as error:
        manager.save(lease, bad)
    assert 'PRIVATE' not in str(error.value)
    assert vault.get('secret', PREFIX + auth.connection_id)['storage'] is None
    lease.close()


@pytest.mark.parametrize('origin', ['http://assets.example.test', 'https://127.0.0.1', 'https://[::1]',
    'https://localhost', 'https://assets.example.test:444', 'https://user@assets.example.test',
    'https://assets.example.test/path', 'https://assets.example.test/?query=x', 'https://assets.example.test/#fragment'])
def test_storage_policy_requires_exact_https_origins(origin):
    with pytest.raises(ConnectorError, match='OPERATION'):
        StoragePolicy((origin,), ('.example.test',))


@pytest.mark.parametrize('origins,domains', [
    (['https://assets.example.test'], ('.example.test',)),
    (('https://assets.example.test',), ['.example.test']),
    (('https://assets.example.test',), ('..example.test',)),
    (('https://assets.example.test',), ('.unrelated.test',)),
    (('https://assets.example.test',), ('.example.test', '.example.test')),
])
def test_policy_is_immutable_and_cannot_expand_to_unrelated_cookie_domains(origins, domains):
    with pytest.raises(ConnectorError, match='OPERATION'):
        StoragePolicy(origins, domains)


def test_noninteractive_missing_expired_or_unconfirmed_session_requires_login(setup):
    manager, vault, auth, _, _ = setup
    with pytest.raises(ConnectorError, match='LOGIN_REQUIRED'):
        begin(manager, auth, False)
    lease = begin(manager, auth)
    manager.save(lease, storage())
    lease.close()
    record = vault.get('secret', PREFIX + auth.connection_id)
    record['expires'] = 0
    vault.put('secret', PREFIX + auth.connection_id, record)
    with pytest.raises(ConnectorError, match='LOGIN_REQUIRED'):
        begin(manager, auth, False)
    assert vault.get('secret', PREFIX + auth.connection_id)['storage'] is None


def test_bounded_wait_and_cancel_prevent_open_or_storage_refresh(setup):
    manager, vault, auth, _, _ = setup
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ConnectorError, match='CANCELLED'):
        manager.begin(auth, interactive=True, cancel=cancel, deadline=time.monotonic() + 10)
    cancel.clear()
    with pytest.raises(ConnectorError, match='TIMEOUT'):
        manager.begin(auth, interactive=True, cancel=cancel, deadline=time.monotonic() - 1)
    lease = begin(manager, auth)
    lease.deadline = time.monotonic() - 1
    with pytest.raises(ConnectorError, match='TIMEOUT'):
        manager.save(lease, storage())
    lease.close()


def test_browser_custody_requires_supported_process_boundary():
    import os
    from backend.connector_v3.browser import BrowserBroker
    from backend.connector_v3.host import HostBroker
    assert (BrowserBroker.capabilities<=HostBroker.capabilities)==(os.name=='nt')
