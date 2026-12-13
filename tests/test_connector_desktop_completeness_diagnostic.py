"""Fixed labels for ordinary incomplete-tree failures; synthetic controls only."""
import copy
import threading
import time

import pytest

from backend.adapters.package import canonical
from backend.connector_v3 import desktop
from backend.connector_v3.errors import ConnectorError,DESKTOP_TREE_REASONS
from tests.test_connector_v3_desktop import Control,Driver,operation,perform,scan,windows_driver
from tests.test_connector_v3_desktop_service import installed,configure
from tests.test_connector_v3_usmart import package,fast_wasm


@pytest.mark.parametrize('reason',list(DESKTOP_TREE_REASONS))
def test_incomplete_tree_label_survives_fixed_error_reconstruction(reason):
    first=ConnectorError('INCOMPLETE',desktop_reason=reason)
    second=ConnectorError(first.code,desktop_reason=first.desktop_reason)
    assert second.code=='INCOMPLETE' and second.desktop_reason==reason
    assert str(second)==str(first) and DESKTOP_TREE_REASONS[reason] in str(second)
    assert ConnectorError('INCOMPLETE').desktop_reason==''
    assert ConnectorError('DESKTOP_CONTROL',desktop_reason=reason).desktop_reason==''


@pytest.mark.parametrize('mode,reason',[('repeated','tree_repeated_node'),('depth','tree_depth_exceeded')])
def test_native_incomplete_tree_still_stops_once_and_discards_all_refs(mode,reason):
    child=Control(2,children=[Control(3)])
    root=Control(1,'Synthetic','WindowControl',[child,child] if mode=='repeated' else [child])
    driver=windows_driver(root);calls=[];children=root.GetChildren
    def observed():calls.append(1);return children()
    root.GetChildren=observed
    with pytest.raises(ConnectorError) as failure:scan(driver,depth=22 if mode=='repeated' else 1)
    assert failure.value.code=='INCOMPLETE' and failure.value.desktop_reason==reason
    assert calls==[1] and not driver.controls and not driver.records


@pytest.mark.parametrize('mode',['empty','repeated'])
def test_session_incomplete_tree_does_not_return_any_observation(mode):
    driver=Driver();driver.nodes=[] if mode=='empty' else driver.nodes+[copy.deepcopy(driver.nodes[0])]
    session=desktop.DesktopSession(driver)
    with pytest.raises(ConnectorError) as failure:perform(session,operation())
    assert failure.value.desktop_reason=='tree_incomplete' and not session.handles


def incomplete_worker(pipe,*args):
    pipe.recv_bytes()
    pipe.send_bytes(canonical({'error':'INCOMPLETE','desktop_reason':'tree_repeated_node'}));pipe.close()


def test_incomplete_reason_crosses_existing_worker_channel(monkeypatch):
    monkeypatch.setattr(desktop,'_worker',incomplete_worker);broker=desktop.DesktopBroker()
    with pytest.raises(ConnectorError) as failure:
        broker.execute(operation(),{},deadline=time.monotonic()+5,cancel=threading.Event())
    assert failure.value.desktop_reason=='tree_repeated_node'
    assert broker.closed and broker.process is None


def test_fixed_tree_reason_reaches_history_without_changing_holdings(installed,monkeypatch):
    service,_,_,_=installed;key=configure(installed,'desktop_cash')
    service.commit(service.preview(key)['preview_id']);before=copy.deepcopy(service.vault.all('current'))
    def unavailable(**kwargs):raise ConnectorError('INCOMPLETE',desktop_reason='tree_depth_exceeded')
    monkeypatch.setattr('backend.connector_v3.host.DesktopBroker',unavailable)
    with pytest.raises(ConnectorError) as failure:service.preview(key)
    assert failure.value.desktop_reason=='tree_depth_exceeded'
    job=service.vault.get('connector_job',key)
    assert job['code']=='INCOMPLETE' and DESKTOP_TREE_REASONS['tree_depth_exceeded'] in job['message']
    failed=next(x for x in service.vault.all('import_run') if x['status']=='error')
    assert failed['message']==job['message'] and service.vault.all('current')==before
