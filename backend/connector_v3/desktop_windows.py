"""Generic UI Automation driver, used only inside the bounded desktop worker.

No screenshots, application files, edit values, keystrokes, coordinate clicks,
process memory reads, commands or process launches are exposed to packages.
"""
import os
from pathlib import PureWindowsPath
import time

from .errors import ConnectorError
from ..windows import process_path


def unlocked():
    import ctypes as c
    from ctypes import wintypes as w
    user=c.WinDLL('user32',use_last_error=True)
    user.OpenInputDesktop.argtypes=[w.DWORD,w.BOOL,w.DWORD];user.OpenInputDesktop.restype=w.HANDLE
    user.GetUserObjectInformationW.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD,c.POINTER(w.DWORD)]
    user.CloseDesktop.argtypes=[w.HANDLE]
    handle=user.OpenInputDesktop(0,False,1)
    if not handle:return False
    try:
        name=c.create_unicode_buffer(256);needed=w.DWORD()
        return bool(user.GetUserObjectInformationW(handle,2,name,c.sizeof(name),c.byref(needed))) and name.value.casefold()=='default'
    finally:user.CloseDesktop(handle)


class WindowLock:
    def __init__(self,handle):
        import ctypes as c
        from ctypes import wintypes as w
        self.kernel=c.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateMutexW.argtypes=[c.c_void_p,w.BOOL,w.LPCWSTR];self.kernel.CreateMutexW.restype=w.HANDLE
        self.kernel.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD]
        self.kernel.ReleaseMutex.argtypes=[w.HANDLE];self.kernel.CloseHandle.argtypes=[w.HANDLE]
        self.handle=self.kernel.CreateMutexW(None,False,'Local\\Folio-Connector-Window-'+str(handle))
        self.owned=False
        if self.handle:self.owned=self.kernel.WaitForSingleObject(self.handle,0) in (0,128)
        if not self.owned:self.close();raise ConnectorError('BUSY')

    def close(self):
        if self.handle:
            if self.owned:self.kernel.ReleaseMutex(self.handle)
            self.kernel.CloseHandle(self.handle);self.handle=None


class WindowsDriver:
    child_request=None

    def __init__(self):
        if os.name!='nt':raise ConnectorError('UNAVAILABLE')
        import uiautomation as auto
        auto.Logger.SetLogFile('');auto.SetGlobalSearchTimeout(1)
        self.auto=auto;self.window=None;self.lock=None;self.controls={};self.records={}
        # Only cache a single raw sibling list. Never fetch a subtree, names,
        # values or editable text before pruning password and edit controls.
        automation=auto.uiautomation._AutomationClient.instance().IUIAutomation
        request=automation.CreateCacheRequest()
        request.TreeFilter=automation.RawViewCondition
        request.TreeScope=3  # TreeScope_Element | TreeScope_Children
        for field in ('RuntimeId','ControlType','IsPassword','IsEnabled','IsOffscreen'):
            request.AddProperty(getattr(auto.PropertyId,field+'Property'))
        self.child_request=request

    def bind(self,target,*,interactive,deadline,cancel):
        if not unlocked():raise ConnectorError('DESKTOP_WAITING')
        windows=[]
        for window in self.auto.GetRootControl().GetChildren():
            if cancel.is_set():raise ConnectorError('CANCELLED')
            if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
            if window.Name==target.title and PureWindowsPath(process_path(window.ProcessId)).name.casefold()==target.executable.casefold():
                windows.append(window)
        if len(windows)!=1:raise ConnectorError('DESKTOP_TARGET')
        self.window=windows[0];self.target=target;self.pid=self.window.ProcessId
        self.path=process_path(self.pid);self.handle=self.window.NativeWindowHandle
        self.root_key=tuple(self.window.GetRuntimeId())
        if not self.handle or not self.root_key:raise ConnectorError('DESKTOP_TARGET')
        self.lock=WindowLock(self.handle)
        if interactive and (self.auto.IsIconic(self.handle) or self.auto.GetForegroundWindow()!=self.handle):
            self._check_target()
            if self.auto.IsIconic(self.handle):self.window.Restore(waitTime=0)
            self.window.SetActive(waitTime=0)
            if self.auto.GetForegroundWindow()!=self.handle:
                self._check_target()
                self.window.SetFocus()
            until=min(deadline,time.monotonic()+5)
            while self.auto.GetForegroundWindow()!=self.handle and time.monotonic()<until:
                self._check_target()
                if cancel.wait(.05):raise ConnectorError('CANCELLED')
        if self.auto.IsIconic(self.handle) or self.auto.GetForegroundWindow()!=self.handle:
            raise ConnectorError('DESKTOP_WAITING',desktop_reason='foreground_not_ready' if interactive else '')
        self.check()

    def _check_target(self):
        if not self.window or not unlocked():raise ConnectorError('DESKTOP_WAITING')
        if (self.window.NativeWindowHandle!=self.handle or self.window.ProcessId!=self.pid or
                self.window.Name!=self.target.title or process_path(self.pid)!=self.path or
                tuple(self.window.GetRuntimeId())!=self.root_key):raise ConnectorError('DESKTOP_TARGET')

    def check(self):
        self._check_target()
        if self.auto.IsIconic(self.handle) or self.auto.GetForegroundWindow()!=self.handle:
            raise ConnectorError('DESKTOP_WAITING',desktop_reason='foreground_changed')

    @staticmethod
    def _metadata(control,parent,*,cached=None,key=None,kind=None):
        if cached is None:
            key=tuple(control.GetRuntimeId())
            kind=control.ControlTypeName
        route=''
        if kind in ('DocumentControl','HyperlinkControl'):
            legacy=control.GetLegacyIAccessiblePattern()
            if legacy:route=str(legacy.Value or '')
        result={'key':key,'parent':parent,'kind':kind,
                'name':control.Name,'automation_id':control.AutomationId,
                'offscreen':bool(control.IsOffscreen if cached is None else cached.CachedIsOffscreen),
                'enabled':bool(control.IsEnabled if cached is None else cached.CachedIsEnabled),'route':route}
        if not result['key'] or any(len(result[k])>4096 for k in ('name','automation_id','route')):
            raise ConnectorError('LIMIT')
        return result

    def _children(self,control,cache):
        if cache is None:
            return [(child,None) for child in control.GetChildren()]
        children=cache.GetCachedChildren()
        if not children:return []
        result=[]
        for i in range(children.Length):
            element=children.GetElement(i)
            result.append((self.auto.Control(element=element),element))
        return result

    def scan(self,*,max_nodes,max_depth,deadline,cancel):
        # Dynamic providers can retire a table node while it is being read.
        # Discard the entire observation, never skip a row or splice attempts.
        # This retry applies only to read-only traversal, not to any action.
        for attempt in range(3):
            try:
                return self._scan_once(max_nodes=max_nodes,max_depth=max_depth,deadline=deadline,cancel=cancel)
            except Exception as exc:
                self.controls={};self.records={}
                hr=getattr(exc,'hresult',None)
                if not isinstance(hr,int) or hr&0xffffffff!=0x80040201:raise
                if cancel.is_set():raise ConnectorError('CANCELLED') from None
                remaining=deadline-time.monotonic()
                if remaining<=0:raise ConnectorError('TIMEOUT') from None
                if attempt==2:raise
                if cancel.wait(min(.05,remaining)):raise ConnectorError('CANCELLED') from None

    def _scan_once(self,*,max_nodes,max_depth,deadline,cancel):
        self.check();self.controls={};self.records={};nodes=[];stack=[(self.window,None,0,None)];visited=set()
        while stack:
            if cancel.is_set():raise ConnectorError('CANCELLED')
            if time.monotonic()>=deadline:raise ConnectorError('TIMEOUT')
            control,parent,depth,cached=stack.pop()
            key=tuple(control.GetRuntimeId() if cached is None else
                      cached.GetCachedPropertyValue(self.auto.PropertyId.RuntimeIdProperty))
            if key in visited:raise ConnectorError('INCOMPLETE',desktop_reason='tree_repeated_node')
            visited.add(key)
            # Password and editable input subtrees are never returned, including
            # their Name. Do not query ValuePattern on any control.
            if (control.IsPassword if cached is None else cached.CachedIsPassword):continue
            kind=control.ControlTypeName if cached is None else self.auto.ControlTypeNames[cached.CachedControlType]
            if kind=='EditControl':continue
            if len(nodes)>=max_nodes:raise ConnectorError('LIMIT')
            if kind=='WindowControl' and parent is not None:
                raise ConnectorError('DESKTOP_CONTROL',desktop_reason='unexpected_window')
            # Earlier siblings may have taken time to traverse. Refresh this
            # element's flags in the same call that gathers its direct children,
            # before touching its name. Never reuse these properties for actions.
            current=None
            if self.child_request is not None:
                current=control.Element.BuildUpdatedCache(self.child_request)
                if (current.CachedIsPassword or self.auto.ControlTypeNames[current.CachedControlType]!=kind
                        or tuple(current.GetCachedPropertyValue(self.auto.PropertyId.RuntimeIdProperty))!=key):
                    raise ConnectorError('SOURCE_CHANGED')
            node=(self._metadata(control,parent) if current is None else
                  self._metadata(control,parent,cached=current,key=key,kind=kind))
            nodes.append(node);self.controls[key]=control;self.records[key]=node
            children=self._children(control,current)
            if children and depth>=max_depth:raise ConnectorError('INCOMPLETE',desktop_reason='tree_depth_exceeded')
            stack.extend((child,key,depth+1,meta) for child,meta in reversed(children))
        self.check()
        return nodes

    def _checked(self,key,*,interactable=True):
        self.check()
        control=self.controls.get(key);record=self.records.get(key)
        if not control or not record or control.IsPassword or control.ControlTypeName=='EditControl':
            raise ConnectorError('DESKTOP_CONTROL',desktop_reason='stale_handle')
        if self._metadata(control,record['parent'])!=record:
            raise ConnectorError('DESKTOP_CONTROL',desktop_reason='control_changed')
        if interactable and (record['offscreen'] or not record['enabled']):
            raise ConnectorError('DESKTOP_CONTROL',desktop_reason='control_unavailable')
        # Recheck every live parent and its selector-relevant metadata. A
        # recycled provider object moved within the same window is also stale.
        parent=control
        for _ in range(32):
            parent_key=tuple(parent.GetRuntimeId());expected=self.records.get(parent_key)
            if not expected or parent.IsPassword or parent.ControlTypeName=='EditControl':break
            ancestor=parent.GetParentControl() if parent_key!=self.root_key else None
            actual_parent=tuple(ancestor.GetRuntimeId()) if ancestor is not None else None
            if self._metadata(parent,actual_parent)!=expected:break
            if parent_key==self.root_key:return control
            parent=ancestor
            if parent is None:break
        raise ConnectorError('DESKTOP_CONTROL',desktop_reason='ancestry_changed')

    def invoke(self,key,parent_labels):
        control=self._checked(key)
        pattern=control.GetPattern(self.auto.PatternId.InvokePattern)
        legacy=control.GetLegacyIAccessiblePattern()
        # Chromium labels often delegate invocation to an unnamed wrapper.
        # An omitted label list allows only this exact, freshly checked label;
        # additional labels must still be declared in the signed operation.
        labels_allowed=parent_labels or ([control.Name] if control.ControlTypeName=='TextControl' and control.Name else [])
        if not pattern and not (legacy and legacy.DefaultAction) and labels_allowed:
            parent=control.GetParentControl()
            for _ in range(2):
                if parent is None:break
                parent_key=tuple(parent.GetRuntimeId())
                if parent_key not in self.records:break
                parent=self._checked(parent_key)
                if parent.ControlTypeName!='GroupControl' or parent.Name:break
                children=parent.GetChildren()
                if any(child.IsPassword or child.ControlTypeName not in ('TextControl','GroupControl','ImageControl') for child in children):break
                # Complete bounded subtree from the fresh scan, not a partial
                # search that could overlook a second action inside the group.
                descendants={parent_key};labels=[]
                for node in self.records.values():
                    if node['parent'] in descendants:
                        descendants.add(node['key'])
                        # Inert SVG decorations need not themselves accept input.
                        # The label and actual invoked wrapper remain interactable.
                        current=self._checked(node['key'],interactable=node['kind']!='ImageControl')
                        # Detect an inserted sibling even if existing labels
                        # and runtime IDs are unchanged since the scan.
                        expected_children=[n['key'] for n in self.records.values() if n['parent']==node['key']]
                        if [tuple(c.GetRuntimeId()) for c in current.GetChildren()]!=expected_children:
                            raise ConnectorError('DESKTOP_CONTROL',desktop_reason='wrapper_changed')
                        if node['kind']=='TextControl' and node['name']:labels.append(node['name'])
                        elif node['kind']=='ImageControl':
                            image_action=current.GetLegacyIAccessiblePattern()
                            if (node['name'] or expected_children or current.GetPattern(self.auto.PatternId.InvokePattern)
                                    or (image_action and image_action.DefaultAction)):
                                raise ConnectorError('DESKTOP_CONTROL',desktop_reason='wrapper_unsupported')
                        elif node['kind']!='GroupControl' or node['name']:raise ConnectorError('DESKTOP_CONTROL',desktop_reason='wrapper_unsupported')
                if ([tuple(c.GetRuntimeId()) for c in children]!=[n['key'] for n in self.records.values() if n['parent']==parent_key]
                        or labels!=labels_allowed):break
                pattern=parent.GetPattern(self.auto.PatternId.InvokePattern)
                if pattern:
                    self._checked(parent_key)
                    break
                parent=parent.GetParentControl()
        self._checked(key)
        if pattern:pattern.Invoke(waitTime=0)
        elif legacy and legacy.DefaultAction:legacy.DoDefaultAction(waitTime=0)
        else:raise ConnectorError('DESKTOP_CONTROL',desktop_reason='invoke_unavailable')
        self.controls={};self.records={};self.check()

    def scroll(self,key,axis,amount):
        control=self._checked(key)
        pattern=control.GetPattern(self.auto.PatternId.ScrollPattern)
        if not pattern:raise ConnectorError('DESKTOP_CONTROL')
        names={'small_forward':'SmallIncrement','small_backward':'SmallDecrement','large_forward':'LargeIncrement','large_backward':'LargeDecrement'}
        value=getattr(self.auto.ScrollAmount,names[amount]);none=self.auto.ScrollAmount.NoAmount
        self._checked(key)
        pattern.Scroll(value if axis=='horizontal' else none,value if axis=='vertical' else none,waitTime=0)
        self.controls={};self.records={};self.check()

    def close(self):
        self.controls={};self.records={};self.window=None
        if self.lock:self.lock.close();self.lock=None
