from types import SimpleNamespace

import numpy as np
import pytest

from sf6_analysis.capture import latest, replay_screen as screen
from sf6_analysis.capture.replay_menu import Menu


def target(**overrides):
    defaults = dict(title="Street Fighter 6", process_name="StreetFighter6.exe",
                    is_visible=True, is_minimized=False, capture_excluded=False)
    return SimpleNamespace(**(defaults | overrides))


def test_only_one_visible_game_window():
    accepted = target()
    assert latest.game_window([target(process_name="other.exe"), accepted]) is accepted
    for windows in ([], [accepted, accepted], [target(is_minimized=True)], [target(is_visible=False)],
                    [target(capture_excluded=True)], [target(process_name=None)]):
        with pytest.raises(RuntimeError):
            latest.game_window(windows)


def example_screens():
    # Synthetic marks, deliberately no player names or screenshots in test data.
    random = np.random.default_rng(26)
    listing = np.zeros((1080, 1920, 4), dtype=np.uint8)
    listing[205:215, 1831:1836, :3] = (248, 138, 35)
    listing[67:115, 405:645, :3] = (140, 70, 30)
    listing[31:60, 57:153] = 230
    listing[138:167, 110:342] = 224
    listing[235:285, 680:780:2] = 235
    listing[230:255, 1520:1800, :] = random.integers(0, 190, (25, 280, 1))
    detail = np.zeros_like(listing)
    detail[110:190, 610:1220, :3] = (70, 40, 7)
    detail[135:169, 396:560:5] = 255
    detail[535:572, 579:1342] = 227
    detail[115:140, 1278:1405] = listing[230:255, 1534:1661]
    detail[115:140, 1407:1470] = listing[230:255, 1728:1791]
    return listing, detail


def test_selects_top_once_ignores_mismatched_time_and_wrong_tab(monkeypatch):
    listing, detail = example_screens()
    assert screen.first_row(listing)
    assert not screen.first_row(detail)
    changed = detail.copy()
    changed[115:140, 1441:1470] = 255 - changed[115:140, 1441:1470]
    assert not screen.matches_detail(changed, screen.date_strips(listing))
    frames = iter([listing, listing, detail, changed, detail, detail, detail])
    cap = SimpleNamespace(grab=lambda **kwargs: SimpleNamespace(data=next(frames)))
    monkeypatch.setattr(latest.time, "sleep", lambda _: None)
    clicks = []
    strips = latest.select_replay(cap, clicks.append, False)
    assert clicks == [screen.OPEN_LATEST]
    assert next(frames, None) is None and screen.matches_detail(detail, strips)
    listing[230:255, 1520:1800] = 255 - listing[230:255, 1520:1800]
    assert screen.matches_detail(detail, screen.date_strips(listing))
    for y, x in ((slice(205, 215), slice(1831, 1836)), (slice(138, 167), slice(110, 342)),
                 (slice(67, 115), slice(405, 645))):
        other = listing.copy()
        other[y, x] = 0
        assert not screen.first_row(other)
    with pytest.raises(ValueError):
        screen.first_row(listing[::2, ::2])


def test_monitor_play_and_finish():
    listing, detail = example_screens()
    monitor = latest.Monitor(screen.date_strips(listing))

    def send(t, image):
        monitor.frame(SimpleNamespace(timestamp_ns=round(t * 1e9), data=image))
        assert not monitor.error

    for index in range(3):
        send(.2 * index, detail)
    assert monitor.play_ready == 3
    hud = np.zeros_like(detail)
    hud[46:131, 911:1009, :3] = (230, 40, 190)
    hud[63:65, 201:810] = 230
    assert screen.has_hud(hud)
    for index in range(120):
        send(1 + .2 * index, hud)
    assert monitor.play_ready == 0
    for index in range(90):
        send(25 + .2 * index, detail)
    assert not monitor.watch.reason
    for index in range(40):
        send(43 + .2 * index, hud)
    end = np.zeros_like(detail)
    end[451:482, 589:1320, :3] = (70, 40, 7)
    end[497:532, 683:1237] = 218
    end[501:526, 885:1036:5] = 0
    end[552:578, 877:1043:5] = 185
    assert screen.replay_ended(end)
    send(52, end)
    assert not monitor.watch.reason
    send(52.5, end)
    assert monitor.watch.reason == "replay_menu"
    assert monitor.watch.first == 1
    assert monitor.watch.last > 50


def test_timeout_is_not_success():
    watch = screen.MatchWatch()
    watch.update(121, False)
    assert watch.reason == "start_timeout"
    watch = screen.MatchWatch()
    for i in range(200):
        watch.update(i / 5, True)
    watch.update(75, False)
    assert watch.reason == "missing_end_menu"
    watch = screen.MatchWatch()
    watch.update(1, True)
    watch.update(2, True)
    watch.update(3, False, True)
    watch.update(4, False, True)
    assert watch.reason == "too_short"


def test_menu_checks_foreground_and_releases_button(monkeypatch):
    # Fake Win32 calls only. No focus, cursor or button changes on the PC.
    class Stub:
        top = 10
        events = []

        def GetWindowThreadProcessId(self, handle, pid):
            pid._obj.value = 234

        def GetForegroundWindow(self):
            return self.top

        def GetClientRect(self, handle, rect):
            rect._obj.right, rect._obj.bottom = 1920, 1080
            return 1

        def ClientToScreen(self, handle, point):
            return 1

        def WindowFromPoint(self, point):
            return self.top

        def SetCursorPos(self, x, y):
            self.xy = x, y
            return 1

        def GetCursorPos(self, value):
            value._obj.x, value._obj.y = self.xy
            return 1

        def GetAsyncKeyState(self, vk):
            return 0

        def mouse_event(self, code, *rest):
            self.events.append(code)

    menu = Menu.__new__(Menu)
    menu.user, menu.hwnd, menu.pid, menu.play_requested = Stub(), 10, 234, False
    monkeypatch.setattr(latest.time, "sleep", lambda _: None)
    with pytest.raises(ValueError):
        menu.click((100, 999))
    menu.click(screen.OPEN_LATEST)
    assert menu.user.xy == screen.OPEN_LATEST
    menu.user.top = 99
    with pytest.raises(RuntimeError):
        menu.click(screen.PLAY)
    assert menu.user.events == [2, 4]
    menu.user.top = 10
    menu.click(screen.PLAY)
    assert menu.user.xy == screen.PLAY and menu.user.events == [2, 4, 2, 4]
    with pytest.raises(ValueError):
        menu.click(screen.OPEN_LATEST)
