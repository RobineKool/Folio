"""Normal dynamic-provider read failures; all controls are local stand-ins."""
import threading
import time
from types import SimpleNamespace

import pytest

from backend.connector_v3.errors import ConnectorError
from tests.test_connector_v3_desktop import Control,scan,windows_driver


def retired():
    error=OSError('synthetic retired UIA node');error.hresult=-2147220991  # UIA_E_ELEMENTNOTAVAILABLE
    return error


@pytest.mark.parametrize('phase',['metadata','tree_conversion'])
def test_retired_table_node_restarts_whole_scan_without_splicing_rows(phase):
    old=Control(3,'old synthetic row');new=Control(4,'new synthetic row')
    table=Control(2,kind='TableControl',children=[old]);root=Control(1,'Synthetic','WindowControl',[table])
    driver=windows_driver(root);calls=[];metadata=driver._metadata;children=table.GetChildren
    def replace():
        table.children=[new];new.parent=table;raise retired()
    if phase=='metadata':
        def read(control,parent):
            if control is old:replace()
            return metadata(control,parent)
        driver._metadata=read
    else:
        def read_children():
            if table.children==[old]:replace()
            return children()
        table.GetChildren=read_children
    original=root.GetChildren
    def root_children():calls.append('root');return original()
    root.GetChildren=root_children
    nodes=scan(driver)
    assert calls==['root','root']
    assert [n['key'] for n in nodes]==[(1,),(2,),(4,)]
    assert set(driver.controls)==set(driver.records)=={(1,),(2,),(4,)}
    assert 'old synthetic row' not in str(nodes) and not old.actions and not new.actions


def test_persistently_retired_node_stops_after_three_full_attempts_and_clears_refs():
    child=Control(2);root=Control(1,'Synthetic','WindowControl',[child]);driver=windows_driver(root);calls=[]
    def unavailable():calls.append(1);raise retired()
    child.GetChildren=unavailable
    with pytest.raises(OSError) as error:scan(driver)
    assert error.value.hresult==-2147220991 and len(calls)==3
    assert not driver.controls and not driver.records


@pytest.mark.parametrize('condition',['cancel','deadline'])
def test_retry_obeys_original_cancellation_and_deadline(condition):
    root=Control(1,'Synthetic','WindowControl');driver=windows_driver(root);calls=[]
    cancel=threading.Event();deadline=time.monotonic()+1
    def unavailable():
        calls.append(1)
        if condition=='cancel':cancel.set()
        else:time.sleep(.02)
        raise retired()
    root.GetChildren=unavailable
    if condition=='deadline':deadline=time.monotonic()+.01
    with pytest.raises(ConnectorError,match='CANCELLED' if condition=='cancel' else 'TIMEOUT'):
        driver.scan(max_nodes=100,max_depth=22,deadline=deadline,cancel=cancel)
    assert len(calls)==1 and not driver.controls and not driver.records


def test_other_provider_errors_are_not_retried_or_returned_as_partial_trees():
    child=Control(2);root=Control(1,'Synthetic','WindowControl',[child]);driver=windows_driver(root);calls=[]
    def unavailable():
        calls.append(1);error=OSError('synthetic provider failure');error.hresult=-2147467259;raise error
    child.GetChildren=unavailable
    with pytest.raises(OSError):scan(driver)
    assert len(calls)==1 and not driver.controls and not driver.records


def test_action_is_never_repeated_when_provider_retires_during_invocation():
    button=Control(2,'Synthetic refresh','ButtonControl');root=Control(1,'Synthetic','WindowControl',[button]);driver=windows_driver(root)
    def invoke(**kw):button.actions.append('invoke');raise retired()
    button.invoke_pattern=SimpleNamespace(Invoke=invoke);scan(driver)
    with pytest.raises(OSError):driver.invoke((2,),[])
    assert button.actions==['invoke']


def test_complete_retry_still_requires_same_action_handle_identity():
    from backend.connector_v3.desktop import DesktopSession
    from tests.test_connector_v3_desktop import operation,perform
    button=Control(2,'Synthetic refresh','ButtonControl');root=Control(1,'Synthetic','WindowControl',[button]);driver=windows_driver(root)
    driver.bind=lambda *a,**kw:None
    session=DesktopSession(driver,navigation=True)
    read=perform(session,operation()).data
    handle=next(n['handle'] for n in read['nodes'] if n['name']=='Synthetic refresh')
    replacement=Control(3,'Synthetic refresh','ButtonControl');replacement.parent=root
    original=root.GetChildren;calls=[]
    def children():
        calls.append(1)
        if len(calls)==1:root.children=[replacement];raise retired()
        return original()
    root.GetChildren=children
    with pytest.raises(ConnectorError,match='DESKTOP_CONTROL'):
        perform(session,operation('desktop.invoke',selector={'kind':'ButtonControl','name':'Synthetic refresh'}),{'handle':handle})
    assert calls==[1,1] and not button.actions and not replacement.actions
