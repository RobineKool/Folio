"""Compose available capabilities without giving guests access to host services."""
import os

from ..network import api_settings
from .desktop import DesktopBroker
from .desktop_positions import CLOSED_POSITIONS_CAPABILITY
from .files import FileBroker
from .mailbox import MailboxBroker
from .errors import ConnectorError
from .http import HttpBroker
from .checkpoints import CheckpointBroker
from .browser import BrowserBroker,validate_manifest_operation
from .representations import CAPABILITY as REPRESENTATIONS,PREFIX_CAPABILITY
from .baselines import BaselineBroker
from .position_reconstruction import CAPABILITY as POSITIONS
from .position_quotes import CAPABILITY as POSITION_QUOTES,QUANTITY_CAPABILITY
from .http_activity_pages import CAPABILITY as ACTIVITY_PAGES
from .http_activity import TRANSFORMS as ACTIVITY_TRANSFORMS,POOLED_COSTS,TEMPORAL,OBSERVATION_TIME
from .http_activity_split import CAPABILITY as ACTIVITY_SPLIT


class HostBroker:
    # The Windows worker contains Python/Node/Edge in one bounded OS job.
    # Other platforms have no equivalent verified process boundary yet.
    capabilities=DesktopBroker.capabilities|MailboxBroker.capabilities|HttpBroker.capabilities|CheckpointBroker.capabilities|BaselineBroker.capabilities|{REPRESENTATIONS,POSITIONS,POSITION_QUOTES,ACTIVITY_PAGES,ACTIVITY_TRANSFORMS,ACTIVITY_SPLIT,POOLED_COSTS,TEMPORAL,OBSERVATION_TIME,'portfolio.scoped_coverage.v1','http.activity.v1'}
    capabilities=capabilities|{'portfolio.cost_policy.v1','portfolio.security_rules.v1','browser.read_order.v1',PREFIX_CAPABILITY,QUANTITY_CAPABILITY,CLOSED_POSITIONS_CAPABILITY,'http.inventory_filters.v1','portfolio.storage_partitions.v1'}
    if os.name=='nt':capabilities=capabilities|BrowserBroker.capabilities
    simulation=False

    def __init__(self,vault,*,data=None,password='',mail=False,config=None,interactive=False,navigation=False,credentials=None,checkpoint_session=None,
            browser_manifest=None,browser_package=None,browser_connection=None,browser_sessions=None,baseline_session=None):
        self.file=MailboxBroker(vault,password,config) if mail else FileBroker(data,password)
        self.validator=MailboxBroker(None)  # Only validate operation schemas during inspection.
        self.desktop=DesktopBroker(interactive=interactive,navigation=navigation)
        self.inspection_only = vault is None
        self.http=HttpBroker(credentials, {} if self.inspection_only else api_settings(vault))
        self.checkpoints=CheckpointBroker(vault,checkpoint_session)
        self.baselines=BaselineBroker(vault,baseline_session)
        self.browser_manifest=browser_manifest
        self.browser=BrowserBroker(browser_sessions,browser_package,browser_connection,interactive=interactive,
            network=api_settings(vault)) if browser_connection is not None else None

    def validate(self,operation):
        if operation.capability.startswith('browser.'):
            if self.browser:self.browser.validate(operation)
            elif self.browser_manifest:validate_manifest_operation(self.browser_manifest,operation)
            else:raise ConnectorError('AUTHORIZATION')
        elif operation.capability=='portfolio.baseline.read':self.baselines.validate(operation)
        elif operation.capability.startswith('checkpoint.'):self.checkpoints.validate(operation)
        elif operation.capability=='http.request':self.http.validate(operation)
        elif operation.capability in DesktopBroker.capabilities:self.desktop.validate(operation)
        else:self.validator.validate(operation)

    def execute(self,operation,arguments,**limits):
        if self.inspection_only:raise ConnectorError('AUTHORIZATION')
        self.validate(operation)
        driver=(self.browser if operation.capability.startswith('browser.') else self.baselines if operation.capability=='portfolio.baseline.read' else self.checkpoints if operation.capability.startswith('checkpoint.') else
            self.http if operation.capability=='http.request' else self.desktop if operation.capability in DesktopBroker.capabilities else self.file)
        if operation.capability not in driver.capabilities:raise ConnectorError('AUTHORIZATION')
        return driver.execute(operation,arguments,**limits)

    def start(self,*,deadline,cancel):
        if self.browser:self.browser.start(deadline=deadline,cancel=cancel)

    def finish(self):
        if self.browser:self.browser.finish()

    def close(self):
        try:self.desktop.close()
        finally:
            try:self.file.close();self.validator.close();self.http.close();self.checkpoints.close();self.baselines.close()
            finally:
                if self.browser:self.browser.close()
