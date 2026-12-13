"""Encrypted local records; the master key is protected by Windows user DPAPI."""
import ctypes
import json
import os
import sqlite3
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .installation import VaultStartupError


class Blob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.POINTER(ctypes.c_byte))]


def dpapi(data: bytes, decrypt=False) -> bytes:
    if os.name != 'nt':
        raise RuntimeError('正式运行需要 Windows DPAPI；不提供明文凭证降级。')
    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    out = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN; current Windows user scope, not machine scope.
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


@contextmanager
def _file_lock(directory):
    # Keep the same lock file across runs so all processes lock the same inode.
    with (directory / '.vault.lock').open('a+b') as file:
        file.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX)
        yield
        # Closing the descriptor releases the lock, including on exceptions.


_RECOVER_KEY = ('无法用当前 Windows 用户打开持仓库。请从同一份备份恢复原数据库和配对的 key.dpapi，'
                '或在新的空数据目录中通过持仓簿恢复便携备份。')


@contextmanager
def _temporary_file(directory, prefix):
    with tempfile.NamedTemporaryFile(dir=directory, prefix=prefix, delete=False) as file:
        path = Path(file.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def _master_key(directory):
    path = directory / 'key.dpapi'
    with _file_lock(directory):
        protected = path.read_bytes() if path.exists() else b''
        if protected:
            try:
                key = dpapi(protected, True)
            except OSError as exc:
                raise VaultStartupError(_RECOVER_KEY) from exc
            if len(key) != 32:
                raise VaultStartupError(_RECOVER_KEY)
            return key
        if any(directory.glob('portfolio.sqlite3*')) or any(directory.glob('before-schema-*.sqlite3')):
            raise VaultStartupError(_RECOVER_KEY)
        key = AESGCM.generate_key(bit_length=256)
        try:
            protected = dpapi(key)
            if not protected:
                raise ValueError('empty DPAPI result')
            with _temporary_file(directory, '.key-') as temporary:
                with temporary.open('wb') as handle:
                    handle.write(protected)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
        except (OSError, ValueError) as exc:
            raise VaultStartupError('Windows 未能安全保存新密钥。请检查当前用户及数据目录的写入权限后重新启动。') from exc
        return key


def _valid_backup(path):
    if not path.is_file() or path.stat().st_size == 0:
        return False
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            columns = [(row[1], row[2].upper(), row[5]) for row in db.execute('PRAGMA table_info(records)')]
            return columns == [('kind', 'TEXT', 1), ('id', 'TEXT', 2), ('payload', 'BLOB', 0)] and (
                db.execute('PRAGMA quick_check').fetchall() == [('ok',)])
    except sqlite3.DatabaseError as exc:
        if getattr(exc, 'sqlite_errorcode', 0) & 255 in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return False
        raise


class Vault:
    def __init__(self, directory: Path, test_key: bytes | None = None):
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        key = test_key if test_key is not None else _master_key(directory)
        self.aes = AESGCM(key)
        self.lock = threading.RLock()
        self._transactions = 0
        self.db = sqlite3.connect(directory / 'portfolio.sqlite3', check_same_thread=False)
        try:
            if test_key is None and self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'").fetchone():
                row = self.db.execute('SELECT kind,id,payload FROM records LIMIT 1').fetchone()
                if row:
                    try:
                        self._decode(*row)
                    except (InvalidTag, ValueError) as exc:
                        raise VaultStartupError(_RECOVER_KEY) from exc
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, payload BLOB NOT NULL, PRIMARY KEY(kind,id))')
            self.db.commit()
        except BaseException:
            self.db.close()
            raise

    def put(self, kind, key, value):
        nonce = os.urandom(12)
        payload = nonce + self.aes.encrypt(nonce, json.dumps(value, ensure_ascii=False).encode(), f'{kind}:{key}'.encode())
        with self.transaction():
            self.db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)', (kind, key, payload))

    def get(self, kind, key, default=None):
        with self.lock:
            row = self.db.execute('SELECT payload FROM records WHERE kind=? AND id=?', (kind, key)).fetchone()
        return self._decode(kind, key, row[0]) if row else default

    def _decode(self, kind, key, payload):
        return json.loads(self.aes.decrypt(payload[:12], payload[12:], f'{kind}:{key}'.encode()))

    def all(self, kind, limit=None):
        with self.lock:
            if limit is None:
                rows = self.db.execute('SELECT id,payload FROM records WHERE kind=?', (kind,)).fetchall()
            else:
                rows = self.db.execute('SELECT id,payload FROM records WHERE kind=? ORDER BY rowid DESC LIMIT ?', (kind, limit)).fetchall()
        return [self._decode(kind, key, value) for key, value in rows]

    def delete(self, kind, key):
        with self.transaction():
            self.db.execute('DELETE FROM records WHERE kind=? AND id=?', (kind, key))

    @contextmanager
    def transaction(self):
        """Nested savepoints: a put must never commit its caller's transaction."""
        with self.lock:
            name = 'folio_' + str(self._transactions)
            self.db.execute('SAVEPOINT ' + name)
            self._transactions += 1
            try:
                yield
            except BaseException:
                self.db.execute('ROLLBACK TO ' + name)
                raise
            finally:
                self._transactions -= 1
                self.db.execute('RELEASE ' + name)

    def migration_backup(self, version):
        target = self.directory / ('before-schema-' + str(version) + '.sqlite3')
        with self.lock, _file_lock(self.directory):
            if _valid_backup(target):
                return
            if self.db.in_transaction:
                raise VaultStartupError('迁移缺少有效的迁移前备份。请退出持仓簿并重新启动。')
            with _temporary_file(self.directory, '.migration-') as temporary:
                with closing(sqlite3.connect(temporary)) as destination:
                    self.db.backup(destination)
                    destination.execute('PRAGMA journal_mode=DELETE')
                if not _valid_backup(temporary):
                    raise VaultStartupError('无法验证迁移前备份。请检查数据目录的可用空间和写入权限后重试。')
                os.replace(temporary, target)
