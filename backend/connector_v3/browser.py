"""Signed browser operations; session state never becomes an Observation."""
import time

from ..adapters.package import canonical
from .authorization import Authorization, BROWSER_ACTIONS
from .broker import Observation
from .browser_process import BrowserWorker
from .browser_sessions import authority
from .browser_spec import BrowserDeclaration, CAPABILITIES, validate_operation
from .errors import ConnectorError


def validate_manifest_operation(manifest,operation):
    for method in manifest.methods.values():
        if method.kind!='browser':continue
        if any(manifest.operations[name]==operation for name in method.operations):
            validate_operation(BrowserDeclaration.model_validate(method.browser),operation)
            return
    raise ConnectorError('OPERATION')


class BrowserBroker:
    capabilities=frozenset({'browser.v1','browser.portfolio.v1','browser.responses.v1','browser.cache_query.v1','browser.json_form.v1',*CAPABILITIES})

    def __init__(self,sessions,package,connection,*,interactive,network=None):
        self.sessions=sessions
        self.authority=authority(package,connection)
        manifest,_=package.contents()
        self.declaration=BrowserDeclaration.model_validate(manifest.methods[connection['method']].browser)
        grant=Authorization(**connection['grant'])
        self.allowed={canonical(manifest.operations[name].model_dump(mode='json')) for name in grant.operations}
        self.actions=grant.browser_actions
        self.interactive=interactive
        self.network=network
        self.lease=self.worker=self.stage=None
        self.closed=False

    def validate(self,operation):
        try:
            validate_operation(self.declaration,operation)
            if canonical(operation.model_dump(mode='json')) not in self.allowed:raise ValueError()
            if operation.capability in BROWSER_ACTIONS and not self.actions:raise ValueError()
        except Exception:raise ConnectorError('AUTHORIZATION') from None

    def start(self,*,deadline,cancel):
        if self.closed or self.lease is not None:raise ConnectorError('CONFLICT')
        self.lease=self.sessions.begin(self.authority,interactive=self.interactive,reuse=True,deadline=deadline,cancel=cancel)
        self.worker=BrowserWorker(self.declaration.network.model_dump(mode='json'),storage=self.lease.storage,
            declaration=self.declaration.model_dump(mode='json'),network=self.network,
            interactive=self.interactive,deadline=deadline,cancel=cancel)
        self.lease.attach_browser(self.worker.close)
        self.worker.start()

    def execute(self,operation,arguments,*,deadline,cancel):
        self.validate(operation)
        if self.closed or self.worker is None or cancel is not self.lease.cancel:raise ConnectorError('AUTHORIZATION')
        with self.sessions.vault.lock,self.sessions.lock:self.sessions.check(self.lease)
        result=self.worker.execute('dom',operation=operation.model_dump(mode='json'),arguments=arguments,deadline=deadline)
        with self.sessions.vault.lock,self.sessions.lock:self.sessions.check(self.lease)
        return Observation(result)

    def finish(self):
        """After valid guest output, before independent financial verification.

        This stages only in host memory. Service commit is the sole persistence
        path and must separately verify the candidate and user consent.
        """
        if self.closed or self.worker is None:raise ConnectorError('CONFLICT')
        saved=None
        if self.authority.policy is not None:
            saved=self.worker.execute('storage',deadline=min(self.lease.deadline,time.monotonic()+5))
        self.worker.close()  # No stage or released lease while a tree is alive.
        self.stage=self.sessions.stage(self.lease,saved,automatic=not self.interactive)
        self.close()

    def close(self):
        if self.lease is not None:self.lease.close()
        elif self.worker is not None:self.worker.close()
        self.closed=True

    def discard(self):
        if self.stage is not None:self.stage.storage=None
        self.stage=None
