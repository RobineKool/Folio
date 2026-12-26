"""Synthetic controls only. These tests never bind or manipulate a real window."""
import copy
import threading
import time
from types import SimpleNamespace

import pytest

from backend.connector_v3 import desktop
from backend.connector_v3.desktop import DesktopSession,DesktopSpec,Selector,validate
from backend.connector_v3.errors import ConnectorError
from backend.connector_v3.schema import Operation

TARGET={'executable':'Synthetic Portfolio.exe','title':'Synthetic Portfolio'}


def operation(capability='desktop.read',**spec):
    parameters={} if capability=='desktop.read' else {'handle':{'label':'控件','required':True,'type':'string'}}
    return Operation(capability=capability,purpose='读取合成桌面测试数据',parameters=parameters,spec={'target':TARGET,**spec})


def node(key,name,kind='TextControl',parent=1,**extra):
    return {**dict(key=key,parent=parent,kind=kind,name=name,automation_id='',route='',enabled=True,offscreen=False),**extra}


class Driver:
    def __init__(self):
        self.nodes=[node(1,'Synthetic Portfolio','WindowControl',None),node(2,'资产','HyperlinkControl',route='/app/main.html#/assets'),
                    node(3,'持仓(2)'),node(4,'刷新','ButtonControl'),node(5,'完整持仓','TableControl')]
        self.actions=[];self.closed=False;self.foreground=True
    def bind(self,target,**kwargs):self.bound=target;self.interactive=kwargs['interactive']
    def check(self):
        if not self.foreground:raise ConnectorError('DESKTOP_WAITING')
    def scan(self,**kwargs):return copy.deepcopy(self.nodes)
    def invoke(self,key,labels):self.actions.append(('invoke',key,labels))
    def scroll(self,key,axis,amount):self.actions.append(('scroll',key,axis,amount))
    def close(self):self.closed=True


def perform(session,op,args=None):
    return session.execute(op,args or {},deadline=time.monotonic()+2,cancel=threading.Event())


def handles(session):
    observed=perform(session,operation(routes=['/main.html#/assets']))
    return {n['name']:n['handle'] for n in observed.data['nodes']},observed


def test_read_is_window_scoped_opaque_and_never_a_complete_holdings_claim():
    driver=Driver();session=DesktopSession(driver,interactive=False)
    found,result=handles(session)
    assert driver.interactive is False and len(found)==5
    assert result.complete is False and result.empty is False
    assert result.data['nodes'][1]['route']=='/main.html#/assets'
    assert all('key' not in n and str(n['handle'])!=str(i+1) for i,n in enumerate(result.data['nodes']))
    assert result.data['nodes'][1]['parent']==found['Synthetic Portfolio']
    assert '/app/' not in str(result.data)
    session.close();assert driver.closed and not session.handles


@pytest.mark.parametrize('capability,selector,extra',[
    ('desktop.invoke',{'kind':'ButtonControl','name':'刷新'},{}),
    ('desktop.navigate',{'kind':'HyperlinkControl','name':'资产','route_suffix':'/main.html#/assets'},{}),
    ('desktop.scroll',{'kind':'TableControl','name':'完整持仓'},{'axis':'vertical','amount':'large_forward'}),
])
def test_exact_handle_actions_invalidate_all_previous_handles(capability,selector,extra):
    driver=Driver();session=DesktopSession(driver,navigation=True);found,_=handles(session)
    op=operation(capability,selector=selector,**extra);args={'handle':found[selector['name']]}
    assert perform(session,op,args).data=={'performed':True}
    assert len(driver.actions)==1 and not session.handles
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):perform(session,op,args)
    assert len(driver.actions)==1


@pytest.mark.parametrize('change',['different_run','new_read','new_name','changed_route','moved','duplicate','offscreen','disabled'])
def test_changed_or_foreign_controls_never_receive_actions(change):
    driver=Driver();session=DesktopSession(driver,navigation=True);found,_=handles(session)
    old=found['刷新'];op=operation('desktop.invoke',selector={'kind':'ButtonControl','name':'刷新'})
    if change=='different_run':session=DesktopSession(Driver(),navigation=True);handles(session)
    elif change=='new_read':handles(session)
    elif change=='new_name':driver.nodes[3]['name']='买入'
    elif change=='changed_route':driver.nodes[3]['route']='different'
    elif change=='moved':driver.nodes[3]['parent']=2
    elif change=='duplicate':driver.nodes.append(node(9,'刷新','ButtonControl'))
    elif change=='offscreen':driver.nodes[3]['offscreen']=True
    elif change=='disabled':driver.nodes[3]['enabled']=False
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):perform(session,op,{'handle':old})
    assert not driver.actions


@pytest.mark.parametrize('change',['foreground','no_consent','cancelled','expired','guard_changed','target_changed'])
def test_host_rechecks_permission_target_page_foreground_and_budgets(change):
    driver=Driver();session=DesktopSession(driver,navigation=change!='no_consent');found,_=handles(session)
    op=operation('desktop.invoke',selector={'kind':'ButtonControl','name':'刷新'},guards=[{'kind':'HyperlinkControl','route_suffix':'#/assets'}])
    cancel=threading.Event();deadline=time.monotonic()+2
    if change=='foreground':driver.foreground=False
    if change=='cancelled':cancel.set()
    if change=='expired':deadline=time.monotonic()-1
    if change=='guard_changed':driver.nodes[1]['route']='#/orders'
    if change=='target_changed':op.spec['target']={**TARGET,'title':'Another App'}
    with pytest.raises(ConnectorError):session.execute(op,{'handle':found['刷新']},deadline=deadline,cancel=cancel)
    assert not driver.actions


@pytest.mark.parametrize('spec',[
    {'target':{**TARGET,'executable':'C:\\private\\program.exe'}},
    {'target':{**TARGET,'executable':'program.exe /run'}},
    {'selector':{'regex':'.*'}},
    {'max_nodes':12001},{'max_depth':31},{'settle_ms':1001},{'x':100,'y':200},
])
def test_arbitrary_paths_code_coordinates_and_unbounded_reads_are_rejected(spec):
    with pytest.raises(ConnectorError,match='OPERATION'):validate(operation(**spec))


@pytest.mark.parametrize('capability,spec',[
    ('desktop.invoke',{'selector':{'kind':'ButtonControl'}}),
    ('desktop.navigate',{'selector':{'kind':'HyperlinkControl','name':'资产'}}),
    ('desktop.scroll',{'selector':{'kind':'TableControl','name':'持仓'},'parent_labels':['持仓']}),
    ('desktop.read',{'parent_labels':['持仓']}),
])
def test_action_selectors_must_be_specific(capability,spec):
    with pytest.raises(ConnectorError,match='OPERATION'):validate(operation(capability,**spec))


def test_numeric_label_match_is_anchored_and_bounded_without_regex():
    selector=Selector(number_name={'prefix':'持仓(','suffix':')'})
    for name in ('持仓(0)','持仓(123)'):assert selector.matches({'name':name})
    for name in ('持仓()','持仓(-1)','持仓(1) 买入','持仓(1234567890)','持仓(１)'):
        assert not selector.matches({'name':name})


def hanging_worker(pipe,*args):
    pipe.recv_bytes()
    time.sleep(60)


@pytest.mark.parametrize('cancelled',[True,False])
def test_hung_accessibility_provider_is_terminated(monkeypatch,cancelled):
    monkeypatch.setattr(desktop,'_worker',hanging_worker)
    broker=desktop.DesktopBroker();cancel=threading.Event()
    timer=threading.Timer(.5,cancel.set) if cancelled else None
    if timer:timer.start()
    start=time.monotonic()
    try:
        with pytest.raises(ConnectorError,match='CANCELLED' if cancelled else 'TIMEOUT'):
            broker.execute(operation(),{},deadline=start+(5 if cancelled else .5),cancel=cancel)
        assert time.monotonic()-start<5 and broker.closed and broker.process is None
    finally:
        if timer:timer.cancel()
        broker.close()


class Control:
    def __init__(self,key,name='',kind='TextControl',children=(),password=False):
        self.key=key;self.Name=name;self.ControlTypeName=kind;self.AutomationId=''
        self.IsPassword=password;self.IsOffscreen=False;self.IsEnabled=True
        self.children=list(children);self.parent=None;self.actions=[];self.invoke_pattern=None
        for child in self.children:child.parent=self
    def GetRuntimeId(self):return [self.key]
    def GetChildren(self):return self.children
    def GetParentControl(self):return self.parent
    def GetLegacyIAccessiblePattern(self):return None
    def GetPattern(self,_):return self.invoke_pattern


def windows_driver(root):
    from backend.connector_v3.desktop_windows import WindowsDriver
    driver=object.__new__(WindowsDriver)
    driver.window=root;driver.root_key=tuple(root.GetRuntimeId());driver.check=lambda:None
    driver.auto=SimpleNamespace(PatternId=SimpleNamespace(InvokePattern=1,ScrollPattern=2))
    driver.controls={};driver.records={}
    return driver


def scan(driver,depth=22):
    return driver.scan(max_nodes=100,max_depth=depth,deadline=time.monotonic()+1,cancel=threading.Event())


def test_windows_scan_prunes_password_and_edit_subtrees():
    root=Control(1,'Synthetic','WindowControl',[
        Control(2,'password-is-never-read',children=[Control(3,'nested-secret')],password=True),
        Control(4,'editable-account-id','EditControl',children=[Control(5,'hidden-input')]),Control(6,'持仓')])
    nodes=scan(windows_driver(root))
    assert [n['key'] for n in nodes]==[(1,),(6,)]
    assert 'secret' not in str(nodes) and 'account-id' not in str(nodes)


def test_cached_children_match_live_order_and_never_supply_action_metadata():
    button=Control(4,'刷新','ButtonControl')
    root=Control(1,'Synthetic','WindowControl',[
        Control(2,'secret',password=True),Control(3,children=[button]),Control(5,'input','EditControl')])
    driver=windows_driver(root)
    reference=scan(driver)
    seen=[]
    class Cache:
        def __init__(self,control):
            self.control=control
            self.CachedControlType=control.ControlTypeName
            self.CachedIsPassword=control.IsPassword
            self.CachedIsEnabled=control.IsEnabled
            self.CachedIsOffscreen=control.IsOffscreen
        def GetCachedPropertyValue(self,prop):return self.control.GetRuntimeId()
        def GetCachedChildren(self):
            children=self.control.children
            return SimpleNamespace(Length=len(children),GetElement=lambda i:Cache(children[i]))
        def BuildUpdatedCache(self,request):
            seen.append(self.control.key)
            return Cache(self.control)
    driver.child_request=object()
    driver.auto.ControlTypeNames={name:name for name in ('WindowControl','ButtonControl','EditControl','TextControl')}
    driver.auto.PropertyId=SimpleNamespace(RuntimeIdProperty=30000)
    driver.auto.Control=lambda element:element.control
    for item in [root,*root.children,button]:item.Element=Cache(item)
    # Fail even on a discarded read of either excluded control's name.
    del root.children[0].Name,root.children[2].Name
    assert scan(driver)==reference and seen==[1,3,4]
    button.Name='changed'
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):driver.invoke((4,),[])
    assert not button.actions
    assert scan(driver)[-1]['name']=='changed' and seen==[1,3,4]*2
    # A sibling can turn into an input before its turn in the traversal.
    def changed(request):
        button.IsPassword=True
        del button.Name
        return Cache(button)
    button.Element.BuildUpdatedCache=changed
    with pytest.raises(ConnectorError,match='SOURCE_CHANGED'):scan(driver)
    assert not driver.records and not driver.controls


def test_depth_limits_and_child_windows_do_not_become_partial_success():
    root=Control(1,'Synthetic','WindowControl',[Control(2,children=[Control(3)])])
    with pytest.raises(ConnectorError,match='INCOMPLETE'):scan(windows_driver(root),depth=1)
    root.children=[Control(4,'unexpected','WindowControl')]
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):scan(windows_driver(root))


@pytest.mark.parametrize('change',['name','detached','moved','disabled','password'])
def test_native_reference_is_rechecked_immediately_before_invoke(change):
    button=Control(2,'刷新','ButtonControl');root=Control(1,'Synthetic','WindowControl',[button]);driver=windows_driver(root)
    button.invoke_pattern=SimpleNamespace(Invoke=lambda **_:button.actions.append('invoke'))
    scan(driver)
    if change=='name':button.Name='买入'
    if change=='detached':button.parent=Control(9,'Different','WindowControl')
    if change=='moved':button.parent=Control(9,'New parent',children=[]);button.parent.parent=root
    if change=='disabled':button.IsEnabled=False
    if change=='password':button.IsPassword=True
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):driver.invoke((2,),[])
    assert not button.actions


@pytest.mark.parametrize('other',['', '买入'])
def test_unnamed_parent_fallback_requires_all_declared_labels(other):
    label=Control(3,'资产总览');children=[label,Control(4,'(美元)')]
    if other:children.append(Control(5,other))
    group=Control(2,kind='GroupControl',children=children);root=Control(1,'Synthetic','WindowControl',[group]);driver=windows_driver(root)
    group.invoke_pattern=SimpleNamespace(Invoke=lambda **_:group.actions.append('invoke'));scan(driver)
    if other:
        with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):driver.invoke((3,),['资产总览','(美元)'])
        assert not group.actions
    else:
        driver.invoke((3,),['资产总览','(美元)']);assert group.actions==['invoke']


def test_parent_fallback_cannot_use_a_group_changed_after_scan():
    label=Control(3,'刷新');group=Control(2,kind='GroupControl',children=[label])
    root=Control(1,'Synthetic','WindowControl',[group]);driver=windows_driver(root)
    group.invoke_pattern=SimpleNamespace(Invoke=lambda **_:group.actions.append('invoke'));scan(driver)
    extra=Control(4,'买入');extra.parent=group;group.children.append(extra)
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):driver.invoke((3,),['刷新'])
    assert not group.actions


@pytest.mark.parametrize('decoration',['plain','named','action','child','extra_label'])
def test_label_wrapper_allows_only_inert_unlabelled_images(decoration):
    label=Control(3,'合成持仓(8)');image=Control(4,kind='ImageControl')
    group=Control(2,kind='GroupControl',children=[image,label])
    root=Control(1,'Synthetic','WindowControl',[group]);driver=windows_driver(root)
    group.invoke_pattern=SimpleNamespace(Invoke=lambda **_:group.actions.append('invoke'))
    if decoration=='named':image.Name='另一个操作'
    if decoration=='action':image.invoke_pattern=SimpleNamespace(Invoke=lambda **_:image.actions.append('invoke'))
    if decoration=='child':
        child=Control(5,'另一个操作');child.parent=image;image.children=[child]
    if decoration=='extra_label':
        child=Control(5,'另一个操作');child.parent=group;group.children.append(child)
    scan(driver)
    if decoration=='plain':
        driver.invoke((3,),[]);assert group.actions==['invoke']
    else:
        with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):driver.invoke((3,),[])
        assert not group.actions and not image.actions
