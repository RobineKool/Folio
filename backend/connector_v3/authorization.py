"""Host-created per-connection authorizations. Guest output cannot mint a grant."""
from dataclasses import asdict, dataclass

from .errors import ConnectorError
from .package import Package, permission_digest
from .schema import configured

DESKTOP_ACTIONS = frozenset({'desktop.invoke', 'desktop.scroll', 'desktop.navigate'})
BROWSER_ACTIONS = frozenset({'browser.invoke', 'browser.scroll'})


def task_available(manifest, connection):
    """A connection survives package replacement, but cannot select a different task."""
    task = manifest.methods.get(connection['method'])
    return bool(task and task.kind == connection['kind'] and connection['scopes']
                and set(connection['scopes']) <= set(task.scopes))


def require_task(manifest, connection):
    if not task_available(manifest, connection):
        raise ConnectorError('AUTHORIZATION')
    return manifest.methods[connection['method']]


def method_operations(manifest,method,scopes):
    selected=manifest.methods[method]
    proof=selected.proof or {}
    activity=proof.get('activity')
    if activity and set(scopes)&set(activity['scopes']) and not set(activity['scopes'])<=set(scopes):
        raise ConnectorError('AUTHORIZATION')
    if proof.get('kind')=='http_portfolio':
        needed={proof['identity_operation'],*(o for s in scopes for o in proof['scopes'][s]['evidence'])}
        from .position_quotes import operations
        needed.update(operations(proof,scopes))
        return [o for o in selected.operations if o in needed or manifest.operations[o].capability.startswith('checkpoint.') or
            manifest.operations[o].capability=='portfolio.baseline.read' and manifest.operations[o].spec['scope'] in scopes]
    return selected.operations


@dataclass(frozen=True)
class Authorization:
    package_digest: str
    publisher: str
    permissions: str
    connection_id: str
    account_id: str
    method: str
    scopes: tuple[str, ...]
    operations: tuple[str, ...]
    desktop_navigation: bool
    browser_actions: bool = False

    def wire(self):
        value=asdict(self)
        if not self.browser_actions:value.pop('browser_actions')
        return value

    @classmethod
    def accept(cls, package: Package, *, accepted_digest, accepted_permissions,
               connection_id, account_id, method, scopes, desktop_navigation=False,browser_actions=False):
        manifest, _ = package.contents()
        if accepted_digest != package.digest or accepted_permissions != permission_digest(manifest):
            raise ConnectorError('AUTHORIZATION')
        selected = manifest.methods.get(method)
        if (type(desktop_navigation) is not bool or type(browser_actions) is not bool or selected is None or not connection_id or not account_id or
            not scopes or len(set(scopes)) != len(scopes) or set(scopes)-set(selected.scopes)):
            raise ConnectorError('AUTHORIZATION')
        needs_navigation = any(manifest.operations[o].capability in DESKTOP_ACTIONS for o in selected.operations)
        if needs_navigation and not desktop_navigation:
            raise ConnectorError('AUTHORIZATION')
        if (any(manifest.operations[o].capability in BROWSER_ACTIONS for o in selected.operations) and not browser_actions
                or browser_actions and selected.kind!='browser'):
            raise ConnectorError('AUTHORIZATION')
        return cls(package.digest,package.publisher,accepted_permissions,connection_id,account_id,
                   method,tuple(scopes),tuple(method_operations(manifest,method,scopes)),desktop_navigation,browser_actions)

    def check(self, package, context):
        manifest, _ = package.contents()
        if (package.digest != self.package_digest or package.publisher != self.publisher or
            permission_digest(manifest) != self.permissions or
            context.connection_id != self.connection_id or context.account_id != self.account_id or
            context.method != self.method or tuple(context.scopes) != self.scopes or
            self.method not in manifest.methods or tuple(method_operations(manifest,self.method,self.scopes)) != self.operations):
            raise ConnectorError('AUTHORIZATION')
        if any(manifest.operations[o].capability in DESKTOP_ACTIONS for o in self.operations) and not self.desktop_navigation:
            raise ConnectorError('AUTHORIZATION')
        if (type(self.browser_actions) is not bool or
                any(manifest.operations[o].capability in BROWSER_ACTIONS for o in self.operations) and not self.browser_actions):
            raise ConnectorError('AUTHORIZATION')
        try:
            return configured(manifest.methods[self.method].config, context.config)
        except ValueError:
            raise ConnectorError('INPUT') from None
