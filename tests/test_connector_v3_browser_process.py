"""Only test-created process trees; never attach to a user's browser/profile."""
import os
import copy
import multiprocessing
import subprocess
import sys
import threading
import time

import pytest

from backend.adapters.package import canonical
from backend.connector_v3 import browser_process as bounded
from backend.connector_v3.browser_network import BrowserNetworkPolicy
from backend.connector_v3.errors import ConnectorError

POLICY = {'rules': {'page': {'purpose': 'Synthetic public asset page',
    'origin': 'https://account.example.test', 'path': '/assets',
    'resources': ['document'], 'mime_types': ['text/html']}}}
WINDOWS = pytest.mark.skipif(os.name != 'nt', reason='Browser tree custody currently requires Windows jobs')


def _tree(pipe):
    pipe.send_bytes(b'waiting')
    if pipe.recv_bytes(100) != b'start': return
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    pipe.send_bytes(str(child.pid).encode())
    time.sleep(60)


def _hung(pipe, *args):
    pipe.send_bytes(canonical({'waiting': True}))
    if pipe.recv_bytes(100) != b'start': return
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    pipe.send_bytes(canonical({'ready': True}))
    time.sleep(60)  # Model blocked DNS/browser command; parent must kill the tree.


@WINDOWS
def test_windows_job_terminates_owned_worker_and_descendant_before_releasing_handle():
    ctx = multiprocessing.get_context('spawn'); parent, child = ctx.Pipe()
    process = ctx.Process(target=_tree, args=(child,), daemon=True); job = None
    try:
        process.start(); child.close()
        assert parent.poll(10) and parent.recv_bytes(100) == b'waiting'
        job = bounded.WindowsJob(process.pid)
        assert job.active() == 1
        parent.send_bytes(b'start'); assert parent.poll(10)
        descendant = int(parent.recv_bytes(100)); assert descendant != process.pid
        assert job.active() == 2
        job.close(); process.join(3)
        assert not process.is_alive() and job.active() == 0 and job.handle is None
        job.close()
    finally:
        if job: job.close()
        if process.is_alive(): process.terminate(); process.join(3)
        if process.pid is not None: process.close()
        parent.close(); child.close()


@WINDOWS
@pytest.mark.parametrize('cause', ['cancel', 'deadline'])
def test_watchdog_kills_hung_worker_and_child_without_waiting_for_an_rpc(monkeypatch, cause):
    monkeypatch.setattr(bounded, '_worker', _hung)
    cancel = threading.Event()
    worker = bounded.BrowserWorker(POLICY, deadline=time.monotonic()+20, cancel=cancel)
    try:
        worker.start(); job = worker.job
        assert job.active() == 2
        if cause == 'cancel': cancel.set()
        else: worker.deadline = time.monotonic() - .01
        assert worker._done.wait(5)
        assert job.handle is None and worker.process is None and worker.closed
        with pytest.raises(ConnectorError, match='CANCELLED' if cause == 'cancel' else 'TIMEOUT'):
            worker.execute('status')
    finally: worker.close()


@WINDOWS
def test_bounded_rpc_timeout_discards_output_and_kills_tree(monkeypatch):
    monkeypatch.setattr(bounded, '_worker', _hung)
    worker = bounded.BrowserWorker(POLICY, deadline=time.monotonic()+20, cancel=threading.Event())
    try:
        worker.start()
        with pytest.raises(ConnectorError, match='TIMEOUT'):
            worker.execute('status',deadline=time.monotonic()+.15)
        assert worker.closed and worker.job is None and worker.process is None
    finally: worker.close()


@WINDOWS
def test_failed_tree_close_retains_handle_until_retry(monkeypatch):
    worker = bounded.BrowserWorker(POLICY, deadline=time.monotonic()+10, cancel=threading.Event())
    class Job:
        attempts = 0
        def close(self):
            self.attempts += 1
            if self.attempts == 1: raise ConnectorError('BUSY')
    job = worker.job = Job()
    with pytest.raises(ConnectorError, match='BUSY'): worker.close()
    assert worker.job is job and not worker._done.is_set()
    worker.close()
    assert worker.job is None and worker._done.is_set() and job.attempts == 2


@WINDOWS
def test_failed_job_assignment_never_sends_start_and_cleans_the_waiting_worker(monkeypatch):
    monkeypatch.setattr(bounded, '_worker', _hung)
    def unavailable(pid): raise ConnectorError('UNAVAILABLE')
    monkeypatch.setattr(bounded, 'WindowsJob', unavailable)
    worker = bounded.BrowserWorker(POLICY, deadline=time.monotonic()+15, cancel=threading.Event())
    with pytest.raises(ConnectorError, match='UNAVAILABLE'): worker.start()
    assert worker.closed and worker.process is None and worker.pipe is None and worker.job is None


@WINDOWS
def test_unknown_rpc_is_rejected_in_parent_and_closes_owned_tree(monkeypatch):
    monkeypatch.setattr(bounded, '_worker', _hung)
    worker = bounded.BrowserWorker(POLICY, deadline=time.monotonic()+15, cancel=threading.Event())
    try:
        worker.start(); job = worker.job
        with pytest.raises(ConnectorError, match='OPERATION'):
            worker.execute('evaluate', script='SYNTHETIC-NOT-EXECUTED')
        assert worker.closed and worker.process is None and job.handle is None
    finally: worker.close()


def test_navigation_uses_fixed_signed_page_and_validated_parameters():
    p = BrowserNetworkPolicy.model_validate(POLICY)
    assert bounded.navigation(p, 'page', {}) == 'https://account.example.test/assets'
    with pytest.raises(ConnectorError, match='OPERATION'): bounded.navigation(p, 'https://evil.test', {})
    with pytest.raises(ConnectorError, match='OPERATION'): bounded.navigation(p, 'page', {'url':'https://evil.test'})
    declaration = copy.deepcopy(POLICY)
    declaration['rules']['page']['query'] = {'ready': {'label':'Ready'}}
    p = BrowserNetworkPolicy.model_validate(declaration)
    assert bounded.navigation(p, 'page', {'ready':'a&token=PRIVATE'}) == 'https://account.example.test/assets?ready=a%26token%3DPRIVATE'


def test_launch_settings_have_no_profile_or_proxy_escape():
    options = bounded.launch_options('http://127.0.0.1:12345', interactive=False)
    assert options['proxy'] == {'server':'http://127.0.0.1:12345','bypass':'<-loopback>'}
    assert options['headless'] and options['chromium_sandbox']
    assert '--disable-quic' in options['args']
    assert '--host-resolver-rules=MAP * ~NOTFOUND' in options['args']
    assert not any('user-data-dir' in item or item == '--no-sandbox' for item in options['args'])


@WINDOWS
@pytest.mark.skipif(os.environ.get('RUN_CONNECTOR_BROWSER_TESTS') != '1',
    reason='Explicit local Edge check; uses a fresh isolated, headless context')
def test_actual_edge_worker_starts_in_job_and_closes_all_descendants():
    worker = bounded.BrowserWorker(POLICY, deadline=time.monotonic()+35, cancel=threading.Event())
    try:
        worker.start(); job = worker.job
        assert job.active() >= 3  # Python, Playwright Node, Chromium.
        assert worker.execute('status') == {'requests':0, 'bytes':0, 'denied':{}, 'pages':1}
        assert worker.execute('storage') == {'cookies':[], 'origins':[]}
        worker.close()
        assert job.handle is None and worker.process is None
    finally: worker.close()
