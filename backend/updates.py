"""Stable Windows updates. Clients never supply paths, URLs, or commands."""
import base64
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .adapters.schema import APP_VERSION
from .installation import frozen
from .network import resolve_proxy

RELEASES = 'https://github.com/RobineKool/Folio/releases'
PUBLIC_KEY = base64.b64decode('MJ8m/Tuv/1FZ/Qi+ya7v/YFvFSsvOoGnMMDzRK49Mzk=')
MAX_SIZE = 512 * 1024 * 1024
INTERVAL = 6 * 3600
VERSION = r'(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}'


class UpdateError(Exception):
    pass


def installer_name(version):
    if not re.fullmatch(VERSION,version):
        raise UpdateError('版本格式不受支持。')
    return f'Folio-{version}-windows-x64-setup.exe'


def signed_message(version, digest):
    # This format is distinct from the publisher's adapter/archive signatures.
    return f'Folio.Windows.Setup.v1\n{installer_name(version)}\n{digest}\n'.encode('ascii')


def latest(client):
    # Follow the official stable pointer without burning the shared API quota.
    with client.stream('GET', RELEASES+'/latest') as response:
        location = response.headers.get('location','')
        match = re.fullmatch(re.escape(RELEASES+'/tag/v')+'('+VERSION+')',location)
        if response.status_code not in (301,302,307,308) or not match:
            raise UpdateError('未取得 GitHub 正式版信息，请稍后重试。')
        return match.group(1)


def newer(version):
    current = APP_VERSION.split('-')[0]
    def parts(v):
        return tuple(map(int,v.split('.')))
    return parts(version)>parts(current) or (version==current and '-' in APP_VERSION)


def stream_asset(client, url, limit, cancelled):
    deadline = time.monotonic()+600
    for _ in range(4):
        if cancelled():
            raise InterruptedError()
        with client.stream('GET',url) as response:
            if response.is_redirect:
                url = response.url.join(response.headers['location'])
                if (url.scheme!='https' or url.port not in (None,443) or url.userinfo or
                        url.host not in ('release-assets.githubusercontent.com','objects.githubusercontent.com')):
                    raise UpdateError('安装包下载地址未通过校验。')
                continue
            response.raise_for_status()
            total = 0
            for block in response.iter_bytes(128*1024):
                if cancelled():
                    raise InterruptedError()
                total += len(block)
                if total>limit or time.monotonic()>deadline:
                    raise UpdateError('更新文件超过大小或时间限制。')
                yield block
            return
    raise UpdateError('安装包下载重定向次数过多。')


def file_digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src,'sha256').hexdigest()


def stage(client, version, directory, cancelled):
    name = installer_name(version)
    url = f'{RELEASES}/download/v{version}/{name}'
    try:
        signature = b''.join(stream_asset(client,url+'.sig',512,cancelled))
        digest, encoded = signature.decode('ascii').split()
        if not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError()
        Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).verify(
            base64.b64decode(encoded, validate=True), signed_message(version,digest))
    except (InvalidSignature,ValueError,httpx.HTTPStatusError):
        raise UpdateError('此版本缺少有效的官方更新签名，已停止自动安装。') from None
    directory.mkdir(parents=True,exist_ok=True)
    target = directory/name
    if target.is_file() and target.stat().st_size<=MAX_SIZE and file_digest(target)==digest:
        return target, digest
    checksum = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        temp = Path(tmp)/name
        with temp.open('xb') as out:
            for block in stream_asset(client,url,MAX_SIZE,cancelled):
                checksum.update(block)
                out.write(block)
        if checksum.hexdigest()!=digest or not temp.stat().st_size:
            raise UpdateError('安装包与官方签名不匹配，已放弃本次更新。')
        if cancelled():
            raise InterruptedError()
        temp.replace(target)
    return target, digest


def launch_after_exit(path, digest):
    if not path.is_file() or path.is_symlink() or file_digest(path)!=digest:
        raise UpdateError('更新文件已变化，未运行安装程序。')
    subprocess.Popen([str(path),'/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',
                      '/NOCLOSEAPPLICATIONS',f'/DIR={Path(sys.executable).parent}',
                      f'/FolioParent={os.getpid()}'],cwd=path.parent,close_fds=True)


class Updates:
    def __init__(self, vault):
        self.vault = vault
        self.installed = frozen() and Path(sys.executable).name.lower()=='folio.exe'
        self.directory = vault.directory.parent/'updates'
        self.enabled = vault.get('device','automatic_updates',True) is True
        self.lock = threading.RLock()
        self.pending = None
        self.revision = 0
        self.busy = False
        self.version = self.checked = self.error = ''
        self.notify = None

    def status(self):
        with self.lock:
            return dict(current=APP_VERSION, installed=self.installed, enabled=self.enabled,
                        latest=self.version, checked=self.checked, busy=self.busy,
                        available=bool(self.version and newer(self.version)), ready=bool(self.pending),
                        error=self.error, releases=RELEASES+'/latest')

    def configure(self, enabled):
        with self.lock:
            self.vault.put('device','automatic_updates',enabled)
            self.enabled = enabled
            if not enabled:
                self.revision += 1
                self.pending = None
            return self.status()

    def start(self, *, automatic=False, download=False):
        with self.lock:
            if self.busy or (automatic and not self.enabled):
                return self.status()
            self.busy = True
            self.error = ''
            threading.Thread(target=self._check,args=(self.revision,download or self.enabled),
                             daemon=True,name='folio-update').start()
            return self.status()

    def _check(self, revision, download):
        def cancelled():
            return revision!=self.revision
        try:
            proxy = resolve_proxy(self.vault.get('settings','binance_network',{}))
            with httpx.Client(proxy=proxy,timeout=25,trust_env=False,follow_redirects=False,
                              headers={'Accept-Encoding':'identity'}) as client:
                version = latest(client)
                with self.lock:
                    if cancelled():return
                    self.checked = datetime.now(timezone.utc).isoformat()
                    self.version = version
                    if self.pending and self.pending[0].name!=installer_name(version):
                        self.pending = None
                    if not newer(version):return
                    ready = bool(self.pending)
                if self.installed and download and not ready:
                    result = stage(client,version,self.directory,cancelled)
                    with self.lock:
                        if cancelled():return
                        self.pending = result
                if self.notify and not ready and not cancelled():
                    self.notify(f'发现 v{version}，'+('退出持仓簿后自动安装。' if self.pending else '可在设置中查看。'))
        except Exception as exc:
            with self.lock:
                if not cancelled():
                    self.error = str(exc) if isinstance(exc,UpdateError) else '更新检查或下载失败，请检查网络、代理与磁盘空间后重试。'
        finally:
            with self.lock:
                self.busy = False

    def schedule(self, stop):
        if self.installed and re.fullmatch(VERSION,APP_VERSION):
            try:
                (self.directory/installer_name(APP_VERSION)).unlink(missing_ok=True)
            except OSError:
                pass
        if stop.wait(15):return
        while not stop.is_set():
            self.start(automatic=True)
            if stop.wait(INTERVAL):return

    def finish(self):
        with self.lock:
            self.revision += 1
            if self.installed and self.pending:
                launch_after_exit(*self.pending)
