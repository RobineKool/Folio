"""Foreground guards and completion semantics, without a real client or native UI."""
import io
import threading
from types import SimpleNamespace as NS

import pytest

from backend import usmart_desktop_reader as reader
from backend.source_errors import SyncError
from backend.legacy_connectors import LegacyConnectorRetired
from backend.desktop_feedback import DesktopNotice, configure_dpi, notice_position
from tests.test_usmart_desktop import vault, connect, capture, ready
from backend.adapters.legacy_desktop_data import number, parse_capture, GROUPS


class Notice:
    def __init__(self):
        self.events = []

    def update(self, text):
        self.events.append(('progress', text))

    def finish(self, state, text):
        self.events.append((state, text))


@pytest.mark.parametrize('scale', [1, 1.25, 1.5, 2])
@pytest.mark.parametrize('work', [
    (0, 0, 2560, 1392),       # bottom taskbar
    (-1920, 0, 0, 1040),     # monitor to the left
    (80, -1440, 2560, 0),    # top monitor with a left taskbar
])
def test_notice_uses_work_area_corner_in_one_coordinate_space(scale, work):
    left, top, right, bottom = work
    width, height, margin = (round(v * scale) for v in (420, 310, 20))
    x, y = notice_position(NS(left=left, top=top, right=right, bottom=bottom), width, height, margin)
    assert right - (x + width) == bottom - (y + height) == margin
    assert x >= left and y >= top


@pytest.mark.parametrize('process_default,thread_context', [(True, True), (False, True), (False, False)])
def test_notice_fixes_dpi_default_or_window_thread_before_uia(process_default, thread_context):
    calls = []
    def process(context):
        calls.append(('process', context))
        return process_default
    def thread(context):
        calls.append(('thread', context))
        return thread_context
    user = NS(SetProcessDpiAwarenessContext=process, SetThreadDpiAwarenessContext=thread,
              SetProcessDPIAware=lambda: calls.append(('legacy',)))
    configure_dpi(user)
    assert calls[0] == ('process', -4)
    if process_default:
        assert len(calls) == 1
    elif thread_context:
        assert calls == [('process', -4), ('thread', -4)]
    else:
        assert calls[-1] == ('legacy',)


def test_notice_uses_legacy_dpi_api_when_modern_api_is_unavailable():
    calls = []
    configure_dpi(NS(SetProcessDPIAware=lambda: calls.append('fixed')))
    assert calls == ['fixed']


def test_observed_24h_session_badge_preserves_signed_returns():
    data = capture()
    row = data['groups'][GROUPS[1]]['rows'][0]['cells']
    row[2], row[4] = '24h-4.000', '24h+0.100'
    parsed = parse_capture(data)
    assert parsed['reported_returns']['SYNTH']['cumulative'] == '-4.000'
    assert parsed['reported_returns']['SYNTH']['daily'] == '0.100'
    for invalid in ('24hours-4', '24h24h-4', 'other-4', '24h', '24h1,23'):
        with pytest.raises(SyncError):
            number(invalid)


def client(monkeypatch, foreground=2, minimized=False):
    calls = []
    window = NS(Name='uSMART Trade', ProcessId=99, NativeWindowHandle=1,
        Restore=lambda: calls.append('restore'), SetActive=lambda: calls.append('activate'))
    auto = NS(GetRootControl=lambda: NS(GetChildren=lambda: [window]), IsIconic=lambda _: minimized)
    monkeypatch.setattr(reader, 'process_path', lambda _: 'uSMART Trade.exe')
    monkeypatch.setattr(reader, 'foreground_window', lambda: foreground)
    return auto, calls


def test_scheduled_reader_does_not_restore_or_activate_background_client(monkeypatch):
    auto, calls = client(monkeypatch)
    with pytest.raises(reader.DesktopWaiting):
        reader.Reader(auto, False)
    assert calls == []
    auto, calls = client(monkeypatch, minimized=True)
    with pytest.raises(SyncError):
        reader.Reader(auto, False)
    assert calls == []


def test_explicit_manual_sync_attempts_activation_only_once(monkeypatch):
    auto, calls = client(monkeypatch)
    monkeypatch.setattr(reader.time, 'sleep', lambda _: None)
    with pytest.raises(reader.DesktopWaiting):
        reader.Reader(auto, True)
    assert calls == ['activate']


def test_switching_away_stops_before_observation_or_control_invocation(monkeypatch):
    auto, calls = client(monkeypatch, foreground=1)
    r = reader.Reader(auto, False)
    r.observe = lambda: pytest.fail('must not inspect or invoke controls after focus leaves')
    monkeypatch.setattr(reader, 'foreground_window', lambda: 2)
    with pytest.raises(reader.DesktopWaiting):
        r.action(lambda _: True)
    assert calls == []


def test_focus_is_rechecked_after_slow_control_discovery(monkeypatch):
    auto, calls = client(monkeypatch, foreground=1)
    auto.PatternId = NS(InvokePattern=1)
    r = reader.Reader(auto, False)
    control = NS(Name='刷新', IsOffscreen=False, ControlTypeName='TextControl',
        GetPattern=lambda _: NS(Invoke=lambda **_: calls.append('invoke')), GetLegacyIAccessiblePattern=lambda: None)
    def observe(page='personal'):
        monkeypatch.setattr(reader, 'foreground_window', lambda: 2)
        return [control], [], 'synthetic'
    r.observe = observe
    with pytest.raises(reader.DesktopWaiting):
        r.action(lambda _: True)
    assert calls == []


@pytest.mark.parametrize('interactive', [False, True])
def test_retired_reader_entries_stop_before_any_os_query_or_callback(monkeypatch, interactive):
    def no_read(*args, **kwargs):
        pytest.fail('Retired entry points must not query or operate the desktop')
    monkeypatch.setattr(reader, 'unlocked', no_read)
    monkeypatch.setattr(reader, 'Reader', no_read)
    with pytest.raises(LegacyConnectorRetired):reader.read_account(interactive=interactive, progress=no_read)
    with pytest.raises(LegacyConnectorRetired):reader.main()


def test_historical_reader_waiting_preserves_last_success_and_holdings_without_native_panel(vault):
    service = connect(vault)
    old = vault.all('current')
    previous = vault.get('job', 'usmart_desktop')
    service.reader = lambda **_: (_ for _ in ()).throw(reader.DesktopWaiting('等待前台'))
    service.feedback = lambda _: pytest.fail('scheduled job must not display native UI')
    try:
        with pytest.raises(reader.DesktopWaiting):service.sync()
        assert vault.get('job', 'usmart_desktop') == previous
        assert vault.all('current') == old and not service.reading
    finally:
        service.feedback = None
        service.close()


def test_historical_reader_reports_completion_after_holdings_are_persisted(vault):
    service = connect(vault)
    notice = Notice()
    service.feedback = lambda _: notice
    data = capture()
    cells = data['groups'][GROUPS[1]]['rows'][0]['cells']
    cells[2], cells[3], cells[6], cells[8] = '盘前-2.000', '-4.55%', '42.000', '105.00'
    service.reader = lambda **kw: (kw['progress']('reading'), data)[1]
    def finished(state, message):
        assert state == 'success'
        current = next(row for row in vault.all('current') if row.get('connection_id') == service.source)
        assert current['holdings'][0]['value'] == '42.000'
        assert vault.get('snapshot', current['id'])['holdings'] == current['holdings']
        notice.events.append((state, message))
    notice.finish = finished
    try:
        service.sync(interactive=True)
        assert notice.events[0][0] == 'progress'
        assert notice.events[-1][0] == 'success'
        assert sum(e[0] == 'success' for e in notice.events) == 1
    finally:
        service.feedback = None
        service.close()


def test_preview_completion_clearly_does_not_claim_saved(vault):
    service = connect(vault)
    notice = Notice()
    service.feedback = lambda _: notice
    old = vault.all('current')
    flow_id = ready(service, service.accounts()[0]['id'])
    assert notice.events[-1][0] == 'ready' and '尚未保存' in notice.events[-1][1]
    assert vault.all('current') == old
    service.cancel(flow_id)


def test_cancellation_cannot_report_ready_or_write_positions(vault):
    service = connect(vault)
    notice = Notice()
    service.feedback = lambda _: notice
    entered, release = threading.Event(), threading.Event()
    def read(**kw):
        entered.set()
        release.wait(2)
        return capture()
    service.reader = read
    before = vault.all('current')
    flow = service.start(service.accounts()[0]['id'])['flow']['id']
    assert entered.wait(1)
    service.cancel(flow)
    release.set()
    import time
    for _ in range(100):
        if not service.reading:
            break
        time.sleep(.01)
    assert notice.events[-1][0] == 'cancelled'
    assert service.status()['flow'] is None and vault.all('current') == before


def test_closed_panel_or_failed_os_notification_cannot_fail_sync():
    notice = object.__new__(DesktopNotice)
    notice.process = NS(poll=lambda: 0, stdin=io.BytesIO())
    notice.process.stdin.close()
    notice.notify = lambda *args: (_ for _ in ()).throw(OSError('unavailable'))
    notice.update('progress')
    notice.finish('success', 'saved')
