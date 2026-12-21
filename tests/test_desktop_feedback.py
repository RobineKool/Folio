"""Foreground guards and completion semantics, without a real client or native UI."""
import io
import threading
from types import SimpleNamespace as NS

import pytest

from backend.source_errors import SyncError
from backend.desktop_feedback import DesktopNotice, configure_dpi, notice_position
from tests.reference.data import capture
from tests.reference.desktop import number, parse_capture, GROUPS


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
