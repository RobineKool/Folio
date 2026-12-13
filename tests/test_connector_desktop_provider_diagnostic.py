"""Ordinary accessibility failure diagnostics; no real windows or source data."""
import copy
import threading
import time

import pytest

from backend.adapters.package import canonical
from backend.connector_v3 import desktop
from backend.connector_v3.errors import ConnectorError
from tests.test_connector_v3_desktop import operation
from tests.test_connector_v3_desktop_service import installed,configure
from tests.test_connector_v3_usmart import package,fast_wasm


@pytest.mark.parametrize('method,expected',[('GetRuntimeId','runtime_id'),('GetChildren','children'),
    ('GetParentControl','parent'),('DefaultAction','default_action'),('GetPattern','pattern'),
    ('Value','route'),('CreateControlFromElement','tree_control')])
def test_provider_failure_is_classified_without_exception_text(method,expected):
    namespace={}
    exec(compile('def '+method+'():\n    raise ValueError("synthetic provider detail")\n',
        'uiautomation.py','exec'),namespace)
    try:namespace[method]()
    except ValueError as exc:diagnostic=desktop.provider_diagnostic(exc)
    assert diagnostic=={'desktop_stage':expected,'desktop_fault':'invalid_value'}
    error=ConnectorError('DESKTOP_CONTROL',desktop_reason='provider_unavailable',**diagnostic)
    assert 'synthetic provider detail' not in str(error) and '环节：' in str(error) and '类别：' in str(error)


def diagnostic_worker(pipe,*args):
    pipe.recv_bytes()
    pipe.send_bytes(canonical({'error':'DESKTOP_CONTROL','desktop_reason':'provider_unavailable',
        'desktop_stage':'children','desktop_fault':'element_unavailable'}));pipe.close()


@pytest.mark.parametrize('hresult',[0x80040201,0x80040201-(1<<32)])
def test_signed_and_unsigned_native_error_identify_an_unavailable_element(hresult):
    failure=OSError('synthetic system detail');failure.hresult=hresult
    assert desktop.provider_diagnostic(failure)=={'desktop_stage':'','desktop_fault':'element_unavailable'}


def test_stage_and_system_error_cross_worker_channel(monkeypatch):
    monkeypatch.setattr(desktop,'_worker',diagnostic_worker);broker=desktop.DesktopBroker()
    with pytest.raises(ConnectorError) as error:
        broker.execute(operation(),{},deadline=time.monotonic()+5,cancel=threading.Event())
    assert error.value.desktop_stage=='children' and error.value.desktop_fault=='element_unavailable'
    assert broker.closed and broker.process is None


def test_provider_diagnostic_reaches_history_and_preserves_holdings(installed,monkeypatch):
    service,_,_,_=installed;key=configure(installed,'desktop_cash');service.commit(service.preview(key)['preview_id'])
    before=copy.deepcopy(service.vault.all('current'))
    def unavailable(**kwargs):
        raise ConnectorError('DESKTOP_CONTROL',desktop_reason='provider_unavailable',
            desktop_stage='default_action',desktop_fault='not_implemented')
    monkeypatch.setattr('backend.connector_v3.host.DesktopBroker',unavailable)
    with pytest.raises(ConnectorError) as error:service.preview(key)
    assert error.value.desktop_stage=='default_action' and error.value.desktop_fault=='not_implemented'
    state=service.connections()[0]['state'];assert '环节：读取默认动作' in state['message'] and '类别：接口未实现' in state['message']
    failed=next(r for r in service.vault.all('import_run') if r['status']=='error')
    assert failed['message']==state['message'] and service.vault.all('current')==before
