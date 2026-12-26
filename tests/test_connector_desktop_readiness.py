"""Ordinary foreground handoff and inert dropdown decoration regressions.

All controls are Python stand-ins; these tests never act on a user's desktop.
"""
import copy
import threading
import time
from types import SimpleNamespace

import pytest

from backend.adapters.package import canonical
from backend.connector_v3 import desktop,desktop_windows
from backend.connector_v3.desktop import DesktopSession
from backend.connector_v3.desktop_windows import WindowsDriver
from backend.connector_v3.errors import ConnectorError
from tests.test_connector_v3_desktop import Control,Driver,node,operation,perform,scan,windows_driver
from tests.test_connector_v3_desktop_service import installed,configure
from tests.test_connector_v3_usmart import package,fast_wasm


class ColdDocument(Driver):
    def __init__(self,ready_after=1):
        super().__init__()
        self.ready_after=ready_after
        self.scans=0
        self.empty=[self.nodes[0],node(10,'','DocumentControl'),node(11,'','PaneControl',10),
                    node(12,'','DocumentControl',11),node(13,'','GroupControl',12)]

    def scan(self,**kwargs):
        self.scans+=1
        if self.scans<=self.ready_after:return self.empty
        return [self.nodes[0],node(20,'','DocumentControl',route='/dashboard'),node(21,'Sign in',parent=20)]


def test_initial_read_settles_after_binding_and_replaces_whole_empty_document(monkeypatch):
    driver=ColdDocument(2)
    session=DesktopSession(driver,interactive=True)
    waits=[]
    def settle(ms,deadline,cancel):
        assert driver.bound==session.target
        waits.append(ms)
    monkeypatch.setattr(session,'_settle',settle)
    result=perform(session,operation(routes=['/dashboard'],settle_ms=350))
    assert waits==[350,200,400] and driver.scans==3 and not driver.actions
    assert [n['name'] for n in result.data['nodes']]==['Synthetic Portfolio','','Sign in']
    assert {item['key'] for item in session.handles.values()}=={1,20,21}


def test_persistent_shell_stops_without_a_login_claim_or_handles(monkeypatch):
    driver=ColdDocument(10)
    session=DesktopSession(driver)
    monkeypatch.setattr(session,'_settle',lambda *a:None)
    with pytest.raises(ConnectorError,match='INCOMPLETE') as error:
        perform(session,operation(routes=['/dashboard']))
    assert error.value.desktop_reason=='document_not_ready'
    assert driver.scans==3 and not session.handles and not driver.actions


@pytest.mark.parametrize('kind,name',[
    ('TableControl',''),('ButtonControl','Refresh'),('TextControl','Sign in'),('GroupControl','Balances')])
def test_unrelated_empty_document_never_hides_populated_sibling(monkeypatch,kind,name):
    driver=ColdDocument(10)
    driver.empty.extend([node(30,'','PaneControl'),node(31,name,kind,parent=30)])
    session=DesktopSession(driver)
    monkeypatch.setattr(session,'_settle',lambda *a:pytest.fail('A populated window must not be retried'))
    result=perform(session,operation(routes=['/dashboard']))
    assert driver.scans==1 and not driver.actions
    assert result.data['nodes'][-1]['kind']==kind and result.data['nodes'][-1]['name']==name


@pytest.mark.parametrize('condition',['cancel','deadline','foreground'])
def test_empty_document_wait_preserves_original_budget_and_focus(condition):
    driver=ColdDocument()
    cancel=threading.Event()
    session=DesktopSession(driver)
    deadline=time.monotonic()+(.01 if condition=='deadline' else 2)
    def wait(seconds):
        if condition=='foreground':driver.foreground=False
        elif condition=='cancel':cancel.set()
        else:time.sleep(seconds)
        return cancel.is_set()
    cancel.wait=wait
    with pytest.raises(ConnectorError,match={'cancel':'CANCELLED','deadline':'TIMEOUT','foreground':'DESKTOP_WAITING'}[condition]):
        session.execute(operation(routes=['/dashboard']),{},deadline=deadline,cancel=cancel)
    assert driver.scans==1 and not driver.actions and not session.handles


def test_readiness_never_retries_a_guard_later_read_or_populated_login_page():
    driver=ColdDocument()
    with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):
        perform(DesktopSession(driver),operation(routes=['/dashboard'],guards=[{'route_suffix':'/dashboard'}]))
    assert driver.scans==1
    driver=ColdDocument(0)
    session=DesktopSession(driver)
    op=operation(routes=['/dashboard'])
    assert perform(session,op).data['nodes'][-1]['name']=='Sign in'
    driver.ready_after=2
    assert len(perform(session,op).data['nodes'])==len(driver.empty)
    assert driver.scans==2 and not driver.actions


def foreground_driver(monkeypatch,*,foreground=0,focus=True):
    state={'foreground':foreground,'calls':[]}
    window=Control(1,'Synthetic Portfolio','WindowControl')
    window.ProcessId=12;window.NativeWindowHandle=7
    def active(**kw):state['calls'].append(('active',kw));return False
    def set_focus():
        state['calls'].append(('focus',))
        if focus:state['foreground']=7
        return focus
    window.SetActive=active;window.SetFocus=set_focus
    driver=object.__new__(WindowsDriver)
    driver.window=None;driver.lock=None;driver.controls={};driver.records={}
    driver.auto=SimpleNamespace(GetRootControl=lambda:SimpleNamespace(GetChildren=lambda:[window]),
        IsIconic=lambda handle:False,GetForegroundWindow=lambda:state['foreground'])
    monkeypatch.setattr(desktop_windows,'unlocked',lambda:True)
    monkeypatch.setattr(desktop_windows,'process_path',lambda pid:r'C:\Synthetic\Synthetic Portfolio.exe')
    monkeypatch.setattr(desktop_windows,'WindowLock',lambda handle:SimpleNamespace(close=lambda:None))
    return driver,state


def test_manual_bind_uses_uia_focus_if_standard_activation_did_not_complete(monkeypatch):
    driver,state=foreground_driver(monkeypatch)
    driver.bind(SimpleNamespace(title='Synthetic Portfolio',executable='Synthetic Portfolio.exe'),
        interactive=True,deadline=time.monotonic()+1,cancel=threading.Event())
    assert state['calls']==[('active',{'waitTime':0}),('focus',)]
    driver.check();driver.close()


def test_manual_bind_does_not_disturb_an_already_foreground_window(monkeypatch):
    driver,state=foreground_driver(monkeypatch,foreground=7)
    driver.bind(SimpleNamespace(title='Synthetic Portfolio',executable='Synthetic Portfolio.exe'),
        interactive=True,deadline=time.monotonic()+1,cancel=threading.Event())
    assert state['calls']==[]
    driver.close()


def test_automatic_bind_does_not_request_foreground_or_keyboard_focus(monkeypatch):
    driver,state=foreground_driver(monkeypatch)
    with pytest.raises(ConnectorError,match='DESKTOP_WAITING'):
        driver.bind(SimpleNamespace(title='Synthetic Portfolio',executable='Synthetic Portfolio.exe'),
            interactive=False,deadline=time.monotonic()+1,cancel=threading.Event())
    assert not state['calls'] and state['foreground']==0
    driver.close()


def test_denied_focus_handoff_is_bounded_and_has_a_fixed_diagnostic(monkeypatch):
    driver,state=foreground_driver(monkeypatch,focus=False)
    clock=[100.0]
    def advance():clock[0]+=.1;return clock[0]
    monkeypatch.setattr(desktop_windows.time,'monotonic',advance)
    with pytest.raises(ConnectorError,match='DESKTOP_WAITING') as error:
        driver.bind(SimpleNamespace(title='Synthetic Portfolio',executable='Synthetic Portfolio.exe'),
            interactive=True,deadline=100.2,cancel=threading.Event())
    assert error.value.desktop_reason=='foreground_not_ready' and len(state['calls'])==2
    driver.close()


@pytest.mark.parametrize('decoration',['offscreen','disabled'])
def test_visible_dropdown_wrapper_can_contain_an_inert_noninteractive_icon(decoration):
    label=Control(3,'Synthetic holdings (2)');image=Control(4,kind='ImageControl')
    if decoration=='offscreen':image.IsOffscreen=True
    else:image.IsEnabled=False
    group=Control(2,kind='GroupControl',children=[image,label]);root=Control(1,'Synthetic','WindowControl',[group])
    group.invoke_pattern=SimpleNamespace(Invoke=lambda **_:group.actions.append('invoke'))
    driver=windows_driver(root);scan(driver);driver.invoke((3,),[])
    assert group.actions==['invoke'] and not image.actions and not driver.controls


def test_changed_action_label_is_still_rejected_before_invocation():
    label=Control(3,'Synthetic holdings (2)');group=Control(2,kind='GroupControl',children=[label])
    root=Control(1,'Synthetic','WindowControl',[group]);driver=windows_driver(root)
    group.invoke_pattern=SimpleNamespace(Invoke=lambda **_:group.actions.append('invoke'))
    scan(driver);label.Name='Synthetic holdings (3)'
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL') as error:driver.invoke((3,),[])
    assert error.value.desktop_reason=='control_changed' and not group.actions


def test_missing_dropdown_match_has_a_host_defined_reason():
    session=DesktopSession(Driver())
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL') as error:
        perform(session,operation(selector={'kind':'TextControl','name':'Synthetic missing dropdown'}))
    assert error.value.desktop_reason=='selector_not_unique'
    assert '定位：未找到唯一匹配的控件' in str(error.value)
    session.close()


def unavailable_worker(pipe,*args):
    pipe.recv_bytes()
    pipe.send_bytes(canonical({'error':'DESKTOP_CONTROL','desktop_reason':'invoke_unavailable'}))
    pipe.close()


def test_native_reason_crosses_the_bounded_worker_channel(monkeypatch):
    monkeypatch.setattr(desktop,'_worker',unavailable_worker)
    broker=desktop.DesktopBroker()
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL') as error:
        broker.execute(operation(),{},deadline=time.monotonic()+5,cancel=threading.Event())
    assert error.value.desktop_reason=='invoke_unavailable'
    assert broker.closed and broker.process is None


def test_native_diagnostic_survives_service_redaction_and_preserves_holdings(installed,monkeypatch):
    service,_,_,_=installed;key=configure(installed,'desktop_cash')
    service.commit(service.preview(key)['preview_id'])
    before=copy.deepcopy(service.vault.all('current'))
    def unavailable(**kwargs):raise ConnectorError('DESKTOP_CONTROL',desktop_reason='invoke_unavailable')
    monkeypatch.setattr('backend.connector_v3.host.DesktopBroker',unavailable)
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL') as error:service.preview(key)
    assert error.value.desktop_reason=='invoke_unavailable'
    state=service.connections()[0]['state']
    assert state['code']=='DESKTOP_CONTROL' and '目标控件未提供可用的操作接口' in state['message']
    assert service.vault.all('current')==before
    failed=next(r for r in service.vault.all('import_run') if r['status']=='error')
    assert failed['message']==state['message']
