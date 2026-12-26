"""Window-scoped desktop capabilities. No platform names or navigation rules here.

Selectors and permitted actions are immutable package declarations. The host
checks a fresh tree before every operation; a guest handle never names an OS
window, coordinate, executable path, keyboard command or another run's control.
"""
import multiprocessing
import secrets
import time
from typing import Literal

from pydantic import Field, model_validator

from ..adapters.package import canonical, read_json
from .broker import Observation
from .errors import ConnectorError
from .schema import Strict, configured, json_size

CAPABILITIES=frozenset({'desktop.read','desktop.invoke','desktop.navigate','desktop.scroll'})
MAX_REPLY=8*1024*1024


def provider_diagnostic(exc):
    """Classify static native call sites, never exception messages or UI values."""
    stages={'GetRuntimeId':'runtime_id','GetChildren':'children','GetFirstChildControl':'children',
        'GetNextSiblingControl':'children','GetParentControl':'parent','CreateControlFromElement':'tree_control',
        'Name':'metadata','AutomationId':'metadata','IsOffscreen':'metadata','IsEnabled':'metadata',
        'IsPassword':'metadata','ControlType':'metadata','ControlTypeName':'metadata','Value':'route',
        'DefaultAction':'default_action','GetPattern':'pattern','GetLegacyIAccessiblePattern':'pattern',
        'Invoke':'invoke','DoDefaultAction':'invoke','Scroll':'scroll','SetFocus':'bind','SetActive':'bind'}
    host={'scan':'scan','_metadata':'metadata','_children':'children','_checked':'verify','invoke':'invoke','scroll':'scroll','bind':'bind',
        '_check_target':'verify','check':'verify'}
    stage='';tb=exc.__traceback__
    while tb is not None:
        code=tb.tb_frame.f_code;name=code.co_filename.replace('\\','/').rsplit('/',1)[-1]
        if name=='desktop_windows.py':stage=host.get(code.co_name,stage)
        elif name=='uiautomation.py':stage=stages.get(code.co_name,stage)
        tb=tb.tb_next
    native={0x80040201:'element_unavailable',0x80040204:'not_supported',0x80004001:'not_implemented',
        0x80004002:'no_interface',0x80010001:'call_rejected',0x8001010A:'call_later',
        0x80010108:'disconnected',0x800401FD:'disconnected',0x80070057:'invalid_argument',0x80004005:'failed'}
    hr=getattr(exc,'hresult',None)
    fault=native.get(hr&0xffffffff,'') if isinstance(hr,int) else ''
    if not fault:
        fault=next((label for kind,label in ((ValueError,'invalid_value'),(TypeError,'invalid_type'),
            (AttributeError,'missing_attribute')) if isinstance(exc,kind)),'')
    return {'desktop_stage':stage,'desktop_fault':fault}


class Target(Strict):
    executable: str = Field(min_length=5,max_length=100,pattern=r'^[^\\/:*?"<>|]+\.exe$')
    title: str = Field(min_length=1,max_length=200)


class NumberName(Strict):
    prefix: str = Field(min_length=1,max_length=150)
    suffix: str = Field(default='',max_length=50)


class Selector(Strict):
    # Deliberately no arbitrary regex, XPath, script or positional click target.
    kind: str | None = Field(default=None,pattern=r'^[A-Z][A-Za-z]+Control$',max_length=50)
    name: str | None = Field(default=None,max_length=200)
    number_name: NumberName | None = None
    automation_id: str | None = Field(default=None,min_length=1,max_length=150)
    route_suffix: str | None = Field(default=None,min_length=2,max_length=200)

    @model_validator(mode='after')
    def valid(self):
        if self.name is not None and self.number_name is not None:
            raise ValueError('Conflicting name selectors')
        return self

    def matches(self,node):
        for key in ('kind','name','automation_id'):
            value=getattr(self,key)
            if value is not None and node.get(key)!=value:return False
        if self.route_suffix and not node.get('route','').replace('\\','/').endswith(self.route_suffix):return False
        if self.number_name:
            name=node.get('name','');prefix=self.number_name.prefix;suffix=self.number_name.suffix
            if not name.startswith(prefix) or not name.endswith(suffix):return False
            number=name[len(prefix):len(name)-len(suffix) if suffix else None]
            if not 1<=len(number)<=9 or not number.isascii() or not number.isdecimal():return False
        return True


class DesktopSpec(Strict):
    target: Target
    selector: Selector = Field(default_factory=Selector)
    guards: list[Selector] = Field(default_factory=list,max_length=12)
    max_nodes: int = Field(default=12000,ge=1,le=12000)
    max_depth: int = Field(default=22,ge=1,le=30)
    # Expose only declared route suffixes, never complete local paths or URLs.
    routes: list[str] = Field(default_factory=list,max_length=20)
    # Optional accessibility fallback for a text label in an unnamed group.
    # Exactly these labels must be present; when omitted only the selected text
    # label is allowed. Never use a nearest arbitrary parent.
    parent_labels: list[str] = Field(default_factory=list,max_length=10)
    settle_ms: int = Field(default=0,ge=0,le=1000)
    axis: Literal['vertical','horizontal'] = 'vertical'
    amount: Literal['small_forward','small_backward','large_forward','large_backward'] = 'small_forward'

    @model_validator(mode='after')
    def bounded(self):
        if any(not 1<=len(s)<=200 for s in [*self.routes,*self.parent_labels]):
            raise ValueError('Invalid labels')
        return self


def validate(operation):
    if operation.capability not in CAPABILITIES:raise ConnectorError('UNAVAILABLE')
    try:
        spec=DesktopSpec.model_validate(operation.spec)
        if operation.capability=='desktop.read':
            if operation.parameters or spec.parent_labels:raise ValueError('Invalid read')
        else:
            field=operation.parameters.get('handle')
            if set(operation.parameters)!={'handle'} or field.type!='string' or not field.required:
                raise ValueError('Handle required')
            s=spec.selector
            if not s.kind or not (s.name or s.number_name or s.automation_id or s.route_suffix):
                raise ValueError('Action needs a specific selector')
            if operation.capability=='desktop.navigate' and not s.route_suffix:
                raise ValueError('Navigation requires a route')
            if operation.capability=='desktop.scroll' and spec.parent_labels:
                raise ValueError('Scroll target cannot use a fallback')
        return spec
    except Exception:raise ConnectorError('OPERATION') from None


def _empty_document_tree(nodes):
    """Retry only a bare shell. Content can be a sibling of the document."""
    has_document=False
    for node in nodes:
        kind=node['kind']
        if node is nodes[0] and kind=='WindowControl':continue
        if kind=='DocumentControl':
            has_document=True
        elif kind not in ('PaneControl','GroupControl','CustomControl') or node.get('name'):
            return False
    return has_document


class DesktopSession:
    """Trusted driver interface, exercised with synthetic controls in unit tests.

    Driver.scan returns an already bounded, password-pruned tree whose `key`s
    are UIA runtime identities, not names or paths. The driver retains native
    control references inside the isolated worker. This class exposes only
    opaque handles and a clipped representation to the Wasm caller.
    """
    def __init__(self,driver,*,interactive=False,navigation=False):
        self.driver=driver;self.interactive=interactive;self.navigation=navigation
        self.target=None;self.handles={};self.closed=False

    def _settle(self,milliseconds,deadline,cancel):
        end=min(deadline,time.monotonic()+milliseconds/1000)
        while time.monotonic()<end:
            if cancel.wait(max(0,min(.05,end-time.monotonic()))):raise ConnectorError('CANCELLED')
            self.driver.check()
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')

    def _scan(self,spec,deadline,cancel,*,reading):
        if self.closed:raise ConnectorError('CANCELLED')
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        first=self.target is None
        if first:
            self.driver.bind(spec.target,interactive=self.interactive,deadline=deadline,cancel=cancel)
            self.target=spec.target
        if self.target!=spec.target:raise ConnectorError('AUTHORIZATION')
        # The first settle interval starts *after* activation. Some UIA providers
        # publish only empty document wrappers on first accessibility access.
        # Retry only a routed, unguarded initial window read, before any handles
        # or evidence exist. Never retry a guard, an action or a later read.
        if reading and spec.settle_ms:self._settle(spec.settle_ms,deadline,cancel)
        initial_document=first and reading and spec.routes and not spec.guards and spec.selector==Selector()
        for attempt in range(3):
            self.driver.check()
            nodes=self.driver.scan(max_nodes=spec.max_nodes,max_depth=spec.max_depth,deadline=deadline,cancel=cancel)
            if not nodes or len(nodes)>spec.max_nodes or len({n['key'] for n in nodes})!=len(nodes):
                raise ConnectorError('INCOMPLETE',desktop_reason='tree_incomplete')
            for guard in spec.guards:
                if sum(guard.matches(n) for n in nodes)!=1:raise ConnectorError('SOURCE_CHANGED')
            self.driver.check()
            if not initial_document or not _empty_document_tree(nodes):return nodes
            if attempt<2:self._settle(200*(attempt+1),deadline,cancel)
        raise ConnectorError('INCOMPLETE',desktop_reason='document_not_ready')

    def execute(self,operation,arguments,*,deadline,cancel):
        spec=validate(operation)
        try:configured(operation.parameters,arguments)
        except ValueError:raise ConnectorError('OPERATION') from None
        if operation.capability!='desktop.read' and not self.navigation:
            raise ConnectorError('AUTHORIZATION')
        nodes=self._scan(spec,deadline,cancel,reading=operation.capability=='desktop.read')
        matches=nodes[:1] if operation.capability=='desktop.read' and spec.selector==Selector() else [n for n in nodes if spec.selector.matches(n)]
        if len(matches)!=1:raise ConnectorError('DESKTOP_CONTROL',desktop_reason='selector_not_unique')
        root=matches[0]
        if operation.capability=='desktop.read':
            # Refresh handles on every read. Never retain a stale tree across a
            # navigation, scroll, refresh or a new observation.
            self.handles={};included={root['key']};output=[];by_key={}
            for node in nodes:
                if node['key'] not in included and node.get('parent') not in included:continue
                included.add(node['key']);handle=secrets.token_urlsafe(24)
                safe={key:node.get(key,'') for key in ('kind','name','automation_id')}
                safe.update(handle=handle,parent=by_key.get(node.get('parent')),
                            offscreen=bool(node.get('offscreen')),enabled=bool(node.get('enabled')))
                safe['route']=next((r for r in spec.routes if node.get('route','').replace('\\','/').endswith(r)),'')
                # Fingerprint all selector-relevant fields; handles cannot be
                # recycled to a control with the same runtime ID but a new label.
                self.handles[handle]={k:node.get(k) for k in ('key','kind','name','automation_id','route','parent')}
                by_key[node['key']]=handle
                output.append(safe)
            json_size(output,MAX_REPLY)
            return Observation({'nodes':output},complete=False)
        saved=self.handles.get(arguments['handle'])
        if not saved or saved!={k:root.get(k) for k in saved} or root.get('offscreen') or not root.get('enabled'):
            raise ConnectorError('DESKTOP_CONTROL',desktop_reason='stale_handle')
        self.driver.check()
        if cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        self.handles={}
        if operation.capability=='desktop.scroll':
            self.driver.scroll(root['key'],spec.axis,spec.amount)
        else:
            self.driver.invoke(root['key'],spec.parent_labels)
        self._settle(spec.settle_ms,deadline,cancel)
        self.driver.check()
        return Observation({'performed':True})

    def close(self):
        self.closed=True;self.handles={};self.driver.close()


def _worker(pipe,interactive,navigation):
    session=None
    try:
        from ..adapters.limits import process_memory_limit
        job=process_memory_limit()
        import logging
        logging.disable(logging.CRITICAL)
        from .desktop_windows import WindowsDriver
        from .schema import Operation
        import threading
        session=DesktopSession(WindowsDriver(),interactive=interactive,navigation=navigation)
        expires=time.monotonic()+300
        while time.monotonic()<expires and pipe.poll(15):
            request=read_json(pipe.recv_bytes(128*1024))
            if request.get('close'):break
            result=session.execute(Operation.model_validate(request['operation']),request['arguments'],
                deadline=min(request['deadline_ms']/1000,expires),cancel=threading.Event())
            raw=canonical({'data':result.data,'complete':result.complete,'empty':result.empty})
            if len(raw)>MAX_REPLY:raise ConnectorError('LIMIT')
            pipe.send_bytes(raw)
    except BaseException as exc:
        try:pipe.send_bytes(canonical({'error':exc.code if isinstance(exc,ConnectorError) else 'DESKTOP_CONTROL',
            'desktop_reason':exc.desktop_reason if isinstance(exc,ConnectorError) else 'provider_unavailable',
            **({'desktop_stage':exc.desktop_stage,'desktop_fault':exc.desktop_fault} if isinstance(exc,ConnectorError)
               else provider_diagnostic(exc))}))
        except (OSError,EOFError):pass
    finally:
        if session:session.close()
        pipe.close()


class DesktopBroker:
    capabilities=CAPABILITIES
    simulation=False

    def __init__(self,*,interactive=False,navigation=False):
        self.interactive=interactive;self.navigation=navigation
        self.process=None;self.pipe=None;self.closed=False

    def validate(self,operation):validate(operation)

    def execute(self,operation,arguments,*,deadline,cancel):
        self.validate(operation)
        if self.closed or cancel.is_set():raise ConnectorError('CANCELLED')
        if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
        try:
            if self.process is None:
                ctx=multiprocessing.get_context('spawn');self.pipe,child=ctx.Pipe()
                self.process=ctx.Process(target=_worker,args=(child,self.interactive,self.navigation),daemon=True)
                try:self.process.start()
                finally:child.close()
            request=canonical({'operation':operation.model_dump(mode='json'),'arguments':arguments,'deadline_ms':int(deadline*1000)})
            self.pipe.send_bytes(request)
            while True:
                if cancel.is_set():raise ConnectorError('CANCELLED')
                if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
                if self.pipe.poll(max(0,min(.05,deadline-time.monotonic()))):
                    message=read_json(self.pipe.recv_bytes(MAX_REPLY))
                    if 'error' in message:raise ConnectorError(message['error'],desktop_reason=message.get('desktop_reason',''),
                        desktop_stage=message.get('desktop_stage',''),desktop_fault=message.get('desktop_fault',''))
                    if cancel.is_set():raise ConnectorError('CANCELLED')
                    if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
                    return Observation(**message)
        except BaseException as exc:
            self.close()
            if isinstance(exc,ConnectorError):raise
            raise ConnectorError('DESKTOP_CONTROL') from None

    def close(self):
        self.closed=True
        if self.pipe:
            # Killing the bounded worker releases its UIA references and OS
            # mutex even when a third-party accessibility provider has hung.
            self.pipe.close();self.pipe=None
        if self.process and self.process.pid is not None:
            if self.process.is_alive():self.process.terminate()
            self.process.join(3)
            if self.process.is_alive():self.process.kill();self.process.join(3)
            self.process.close()
        self.process=None
