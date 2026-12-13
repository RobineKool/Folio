"""Bounded Windows browser process tree, private to the host (not guest RPC).

The worker waits for OS job assignment before starting Node/Chromium. The job
forbids breakaway and kills descendants when the parent's handle closes. A
failed termination is explicit: callers must retain their session lease.
"""
import multiprocessing
import copy
import os
import threading
import time
from urllib.parse import urlencode

from ..adapters.package import canonical, read_json
from .browser_network import BrowserNetworkPolicy
from .errors import ConnectorError
from .schema import configured

MAX_REPLY = 8 * 1024 * 1024


class WindowsJob:
    def __init__(self, pid):
        self.handle = None
        if os.name != 'nt':
            raise ConnectorError('UNAVAILABLE')
        import ctypes as c
        from ctypes import wintypes as w
        class Basic(c.Structure):
            _fields_ = [('process_time', c.c_int64), ('job_time', c.c_int64), ('flags', w.DWORD),
                ('min_working', c.c_size_t), ('max_working', c.c_size_t), ('active', w.DWORD),
                ('affinity', c.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]
        class IO(c.Structure):
            _fields_ = [(name, c.c_uint64) for name in ('read_ops', 'write_ops', 'other_ops',
                'read_bytes', 'write_bytes', 'other_bytes')]
        class Extended(c.Structure):
            _fields_ = [('basic', Basic), ('io', IO), ('process_memory', c.c_size_t),
                ('job_memory', c.c_size_t), ('peak_process', c.c_size_t), ('peak_job', c.c_size_t)]
        class Accounting(c.Structure):
            _fields_ = [(name, c.c_int64) for name in ('user', 'kernel', 'period_user', 'period_kernel')] + [
                (name, w.DWORD) for name in ('faults', 'total', 'active', 'terminated')]
        kernel = c.WinDLL('kernel32', use_last_error=True)
        for name, args, result in (
            ('CreateJobObjectW', [c.c_void_p, w.LPCWSTR], w.HANDLE),
            ('OpenProcess', [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
            ('CloseHandle', [w.HANDLE], w.BOOL),
            ('SetInformationJobObject', [w.HANDLE, c.c_int, c.c_void_p, w.DWORD], w.BOOL),
            ('QueryInformationJobObject', [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p], w.BOOL),
            ('AssignProcessToJobObject', [w.HANDLE, w.HANDLE], w.BOOL),
            ('TerminateJobObject', [w.HANDLE, w.UINT], w.BOOL)):
            function = getattr(kernel, name); function.argtypes = args; function.restype = result
        self._kernel, self._ctypes, self._accounting = kernel, c, Accounting
        handle = kernel.CreateJobObjectW(None, None)
        process = None
        try:
            limits = Extended()
            limits.basic.flags = 0x2000 | 0x200 | 0x8  # kill on close, job memory, process count
            limits.job_memory = 2 * 1024 * 1024 * 1024
            limits.basic.active = 32
            if not handle or not kernel.SetInformationJobObject(handle, 9, c.byref(limits), c.sizeof(limits)):
                raise ConnectorError('UNAVAILABLE')
            process = kernel.OpenProcess(0x1101, False, pid)  # quota, terminate, query-limited
            if not process or not kernel.AssignProcessToJobObject(handle, process):
                raise ConnectorError('UNAVAILABLE')
            self.handle = handle
        finally:
            if process: kernel.CloseHandle(process)
            if handle and self.handle is None: kernel.CloseHandle(handle)

    def active(self):
        if self.handle is None: return 0
        info = self._accounting(); c = self._ctypes
        if not self._kernel.QueryInformationJobObject(self.handle, 1, c.byref(info), c.sizeof(info), None):
            raise ConnectorError('BUSY')
        return info.active

    def close(self):
        if self.handle is None: return
        if not self._kernel.TerminateJobObject(self.handle, 1):
            raise ConnectorError('BUSY')
        expires = time.monotonic() + 3
        while self.active():
            if time.monotonic() >= expires: raise ConnectorError('BUSY')
            time.sleep(.02)
        self._kernel.CloseHandle(self.handle)
        self.handle = None

    def __del__(self):
        # Last resort on parent shutdown: kill-on-close still applies. Explicit
        # close(), not garbage collection, is required before releasing a lease.
        if self.handle is not None:
            self._kernel.CloseHandle(self.handle)
            self.handle = None


def launch_options(proxy_url, *, interactive):
    """No ambient proxy/profile; failed interception reaches a deny-only proxy.

    These flags require real renderer channel tests on the supported Edge build;
    their presence alone does not prove browser network isolation.
    """
    return {'channel': 'msedge', 'headless': not interactive, 'chromium_sandbox': True,
        'timeout': 20000, 'proxy': {'server': proxy_url, 'bypass': '<-loopback>'},
        'args': ['--disable-quic', '--disable-background-networking', '--disable-breakpad',
            '--disable-crash-reporter', '--disable-domain-reliability',
            '--deny-permission-prompts', '--disable-notifications',
            '--host-resolver-rules=MAP * ~NOTFOUND',
            '--webrtc-ip-handling-policy=disable_non_proxied_udp',
            '--force-webrtc-ip-handling-policy=disable_non_proxied_udp']}


def navigation(policy, name, arguments):
    """Build navigation from a fixed rule, never accept an arbitrary guest URL."""
    try:
        rule = policy.rules[name]
        if rule.prefix or rule.methods != ['GET'] or 'document' not in rule.resources or rule.frames == 'child':
            raise ValueError()
        values = {**configured(rule.query, arguments), **rule.query_constants}
        query = urlencode({k: str(v).lower() if type(v) is bool else str(v) for k, v in values.items()})
        return rule.origin + rule.path + ('?' + query if query else '')
    except Exception:
        raise ConnectorError('OPERATION') from None


async def deny_connection(reader, writer):
    # No parsing, forwarding or request logging; especially no proxy credentials.
    writer.close()
    await writer.wait_closed()


async def _serve(pipe, policy, storage, network, interactive, declaration, deadline):
    import asyncio
    from playwright.async_api import async_playwright
    from .browser_routes import BrowserRoutes
    from .browser_dom import BrowserDom
    from .browser_spec import BrowserDeclaration, validate_operation
    from .schema import Operation
    server = await asyncio.start_server(deny_connection, '127.0.0.1', 0)
    router = browser = dom = None
    try:
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.launch(**launch_options(
                    'http://127.0.0.1:' + str(server.sockets[0].getsockname()[1]), interactive=interactive))
                router = await BrowserRoutes.create(browser, policy, storage=storage, network=network,
                    interactive=interactive, deadline=deadline, cancel=threading.Event())
                declared = BrowserDeclaration.model_validate_json(declaration) if declaration is not None else None
                if declared is not None: dom = await BrowserDom.create(router, declared)
                pipe.send_bytes(canonical({'ready': True}))
                count = 0
                while time.monotonic() < deadline:
                    if not await asyncio.to_thread(pipe.poll, min(.1, max(0, deadline-time.monotonic()))):
                        continue
                    message = read_json(pipe.recv_bytes(64*1024)); count += 1
                    if count > 200: raise ConnectorError('LIMIT')
                    router.check()
                    command = message.get('command')
                    if command == 'navigate' and dom is None and set(message) == {'command', 'rule', 'arguments'}:
                        target = navigation(policy, message['rule'], message['arguments'])
                        await router.navigate(target,
                            timeout=max(1, min(20000, int((deadline-time.monotonic())*1000))))
                        router.check(); result = {'navigated': True}
                    elif command == 'dom' and dom is not None and set(message) == {'command', 'operation', 'arguments'}:
                        operation = Operation.model_validate(message['operation'])
                        validate_operation(declared, operation)
                        arguments = configured(operation.parameters, message['arguments'])
                        if operation.capability == 'browser.navigate':
                            page = declared.pages[operation.spec['page']]
                            await router.navigate(navigation(policy, page.rule, arguments),
                                timeout=max(1, min(20000, int((deadline-time.monotonic())*1000))))
                            result = {'navigated': True}
                        else:
                            result = await dom.execute(operation, arguments)
                    elif command == 'status' and set(message) == {'command'}:
                        result = {'requests': router.transport.requests, 'bytes': router.transport.bytes,
                            'denied': dict(router.denied), 'pages': len(router.context.pages)}
                    elif command == 'storage' and set(message) == {'command'}:
                        saved = await router.storage_state()
                        router.secrets.storage(saved)
                        custody = policy.storage_policy()
                        if custody: result = custody.capture(saved)
                        elif saved == {'cookies': [], 'origins': []}: result = saved
                        else: raise ConnectorError('INPUT')
                    else: raise ConnectorError('OPERATION')
                    router.check()
                    raw = canonical({'result': result})
                    if len(raw) > MAX_REPLY: raise ConnectorError('LIMIT')
                    pipe.send_bytes(raw)
                raise ConnectorError('TIMEOUT')
            finally:
                if dom: await dom.close()
                if router: await router.close()
                if browser: await browser.close()
    finally:
        server.close(); await server.wait_closed()


def _worker(pipe, policy, storage, network, interactive, declaration, deadline):
    try:
        import logging
        logging.disable(logging.CRITICAL)
        for name in ('DEBUG', 'PWDEBUG', 'PWDEBUGIMPL'):
            os.environ.pop(name, None)
        # No browser/driver child may start before the parent owns this tree.
        pipe.send_bytes(canonical({'waiting': True}))
        if not pipe.poll(10) or pipe.recv_bytes(100) != b'start':
            raise ConnectorError('TIMEOUT')
        import asyncio
        checked = BrowserNetworkPolicy.model_validate_json(policy)
        asyncio.run(_serve(pipe, checked, storage, network, interactive, declaration, deadline))
    except BaseException as exc:
        try: pipe.send_bytes(canonical({'error': exc.code if isinstance(exc, ConnectorError) else 'HTTP'}))
        except (OSError, EOFError): pass
    finally:
        pipe.close()


class BrowserWorker:
    """Single-owner host RPC. storage() returns secrets only to session custody.

    BrowserBroker uses this private channel; raw storage is not guest-callable
    and never an Observation. The owning session must call close successfully
    before releasing its lease. Capability advertisement remains gated.
    """
    def __init__(self, policy, *, storage=None, network=None, interactive=False, declaration=None, deadline, cancel):
        self.pipe = self.process = self.job = None
        self.deadline, self.cancel, self.closed = min(deadline, time.monotonic()+300), cancel, False
        self._guard = threading.RLock()
        self._done = threading.Event()
        self._watcher = None
        checked = BrowserNetworkPolicy.model_validate(policy)
        self._dom = None
        if declaration is not None:
            from .browser_spec import BrowserDeclaration
            declared = BrowserDeclaration.model_validate(declaration)
            if declared.network != checked: raise ConnectorError('AUTHORIZATION')
            self._dom = canonical(declared.model_dump(mode='json'))
        if storage is not None:
            custody = checked.storage_policy()
            if custody: storage = custody.storage(storage)
            elif storage != {'cookies': [], 'origins': []}: raise ConnectorError('INPUT')
        if os.name != 'nt': raise ConnectorError('UNAVAILABLE')
        self._check()
        self._initial = (canonical(checked.model_dump(mode='json')), copy.deepcopy(storage),
            copy.deepcopy(network), interactive, self._dom)

    def start(self):
        # Attach self.close to the session lease BEFORE starting. A failed close
        # then remains retryable even if startup fails before returning ready.
        self._check()
        if self.process is not None: raise ConnectorError('CONFLICT')
        ctx = multiprocessing.get_context('spawn'); self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(target=_worker, args=(child, *self._initial, self.deadline), daemon=True)
        try:
            self.process.start(); child.close()
            if self._receive() != {'waiting': True}: raise ConnectorError('UNAVAILABLE')
            self.job = WindowsJob(self.process.pid)
            self._watcher = threading.Thread(target=self._watch, daemon=True)
            self._watcher.start()
            self.pipe.send_bytes(b'start')
            if self._receive() != {'ready': True}: raise ConnectorError('UNAVAILABLE')
        except BaseException as exc:
            child.close(); self.close()
            if isinstance(exc, ConnectorError): raise
            raise ConnectorError('UNAVAILABLE') from None
        finally:
            self._initial = None

    def _watch(self):
        while not self._done.wait(.05):
            if self.cancel.is_set() or time.monotonic() >= self.deadline:
                try: self.close()
                except ConnectorError: pass  # Keep the job/lease until termination is confirmed.

    def _check(self, deadline=None):
        if self.cancel.is_set(): raise ConnectorError('CANCELLED')
        if time.monotonic() >= min(self.deadline,deadline if deadline is not None else self.deadline): raise ConnectorError('TIMEOUT')
        if self.closed: raise ConnectorError('CANCELLED')

    def _receive(self, deadline=None):
        limit = min(self.deadline, deadline if deadline is not None else self.deadline)
        while True:
            self._check(limit)
            try:
                ready = self.pipe.poll(min(.05, max(0, limit-time.monotonic())))
            except Exception:
                self._check(limit); raise ConnectorError('HTTP') from None
            if ready:
                try: message = read_json(self.pipe.recv_bytes(MAX_REPLY))
                except Exception:
                    self._check(limit); raise ConnectorError('HTTP') from None
                self._check(limit)
                if 'error' in message: raise ConnectorError(message['error'])
                return message
            try:
                alive = self.process.is_alive()
            except Exception:
                self._check(limit); raise ConnectorError('HTTP') from None
            if not alive: raise ConnectorError('HTTP')

    def execute(self, command, *, deadline=None, **arguments):
        try:
            self._check(deadline)
            if command not in ('navigate', 'status', 'storage', 'dom'): raise ConnectorError('OPERATION')
            if command == 'dom':
                from .browser_spec import BrowserDeclaration, validate_operation
                from .schema import Operation
                try:
                    if self._dom is None or set(arguments) != {'operation', 'arguments'}: raise ValueError()
                    operation = Operation.model_validate(arguments['operation'])
                    validate_operation(BrowserDeclaration.model_validate_json(self._dom), operation)
                    configured(operation.parameters, arguments['arguments'])
                except Exception: raise ConnectorError('OPERATION') from None
            elif command == 'navigate' and self._dom is not None: raise ConnectorError('OPERATION')
            raw = canonical({'command': command, **arguments})
            if len(raw) > 64*1024: raise ConnectorError('INPUT')
            self.pipe.send_bytes(raw)
            return self._receive(deadline)['result']
        except BaseException as exc:
            self.close()
            if isinstance(exc, ConnectorError): raise
            raise ConnectorError('HTTP') from None

    def close(self):
        with self._guard:
            self.closed = True
            if self.job:
                self.job.close()  # Failure retains handles and requires caller retry.
                self.job = None
            if self.process and self.process.pid is not None:
                if self.process.is_alive(): self.process.terminate()
                self.process.join(3)
                if self.process.is_alive(): raise ConnectorError('BUSY')
                self.process.close()
            self.process = None
            if self.pipe: self.pipe.close(); self.pipe = None
            self._initial = None
            self._dom = None
            self._done.set()
        if self._watcher and self._watcher != threading.current_thread():
            self._watcher.join(.2)
