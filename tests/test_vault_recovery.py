from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
import sqlite3

import pytest

from backend import vault as storage
from backend.app import Engine
from backend.vault import Vault, VaultStartupError


def reversible_protection(value, decrypt=False):
    return value.removeprefix(b'synthetic:') if decrypt else b'synthetic:' + value


def test_retry_after_key_failure(tmp_path, monkeypatch):
    def unavailable(*args):
        raise OSError('synthetic DPAPI failure')

    monkeypatch.setattr(storage, 'dpapi', unavailable)
    with pytest.raises(VaultStartupError):
        Vault(tmp_path)
    assert not (tmp_path / 'key.dpapi').exists()
    assert not (tmp_path / 'portfolio.sqlite3').exists()
    monkeypatch.setattr(storage, 'dpapi', reversible_protection)
    with closing(Vault(tmp_path).db):
        assert (tmp_path / 'key.dpapi').stat().st_size > 0


def test_concurrent_first_start_repairs_abandoned_empty_key_once(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, 'dpapi', reversible_protection)
    keyfile = tmp_path / 'key.dpapi'
    keyfile.touch()
    with ThreadPoolExecutor(max_workers=3) as pool:
        keys = list(pool.map(lambda _: storage._master_key(tmp_path), range(3)))
    assert len(set(keys)) == 1
    assert reversible_protection(keyfile.read_bytes(), True) == keys[0]


@pytest.mark.parametrize('bad_key', [None, b'', b'synthetic:short', b'synthetic:' + b'X' * 32])
def test_existing_db_requires_matching_key(tmp_path, monkeypatch, bad_key):
    monkeypatch.setattr(storage, 'dpapi', reversible_protection)
    vault = Vault(tmp_path)
    vault.put('holding', 'one', {'amount': '3'})
    vault.db.close()
    keyfile = tmp_path / 'key.dpapi'
    original = keyfile.read_bytes()
    if bad_key is None:
        keyfile.unlink()
    else:
        keyfile.write_bytes(bad_key)
    with pytest.raises(VaultStartupError, match='配对'):
        Vault(tmp_path)
    assert (keyfile.read_bytes() if keyfile.exists() else None) == bad_key
    keyfile.write_bytes(original)
    recovered = Vault(tmp_path)
    with closing(recovered.db):
        assert recovered.get('holding', 'one') == {'amount': '3'}


@pytest.mark.parametrize('broken', [b'', b'not a database', None])
def test_migration_replaces_only_invalid_checkpoint(tmp_path, broken):
    vault = Vault(tmp_path, test_key=b'T' * 32)
    with closing(vault.db):
        vault.put('holding', 'one', 1)
        target = tmp_path / 'before-schema-2.sqlite3'
        if broken is None:
            with closing(sqlite3.connect(target)) as other:
                other.execute('CREATE TABLE unrelated(value TEXT)')
        else:
            target.write_bytes(broken)
        engine = Engine(vault)
        engine.close()
        with closing(sqlite3.connect(target)) as snapshot:
            assert snapshot.execute('SELECT kind,id FROM records').fetchall() == [('holding', 'one')]
        first = target.read_bytes()
        vault.put('holding', 'two', 2)
        with vault.transaction():
            vault.migration_backup(2)
        assert target.read_bytes() == first


def test_failed_checkpoint_blocks_engine_and_retries(tmp_path, monkeypatch):
    vault = Vault(tmp_path, test_key=b'T' * 32)
    with closing(vault.db):
        vault.put('holding', 'one', 1)
        replace = os.replace

        def fail_publish(source, target):
            if target.name == 'before-schema-3.sqlite3':
                raise OSError('synthetic disk failure')
            return replace(source, target)

        with monkeypatch.context() as patch:
            patch.setattr(storage.os, 'replace', fail_publish)
            with pytest.raises(OSError):
                Engine(vault)
        assert vault.get('meta', 'identity_schema') is None
        assert not (tmp_path / 'before-schema-3.sqlite3').exists()
        assert not list(tmp_path.glob('.migration-*'))
        engine = Engine(vault)
        engine.close()
        assert vault.get('meta', 'identity_schema') == 2
        assert storage._valid_backup(tmp_path / 'before-schema-3.sqlite3')


def test_invalid_checkpoint_inside_transaction_aborts(tmp_path):
    vault = Vault(tmp_path, test_key=b'T' * 32)
    with closing(vault.db):
        with pytest.raises(VaultStartupError), vault.transaction():
            vault.put('holding', 'one', 1)
            vault.migration_backup(2)
        assert vault.get('holding', 'one') is None
