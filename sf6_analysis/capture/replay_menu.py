"""Local launcher controls. Limited to the two verified replay menu buttons."""
import ctypes as ct
from ctypes import wintypes as wt
import time

from .replay_screen import OPEN_LATEST, PLAY, SIZE


class Menu:
    def __init__(self, window):
        self.hwnd = window.handle
        self.pid = window.pid
        self.user = u = ct.WinDLL("user32", use_last_error=True)
        u.GetForegroundWindow.restype = wt.HWND
        u.WindowFromPoint.argtypes = [wt.POINT]
        u.WindowFromPoint.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        u.GetClientRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
        u.ClientToScreen.argtypes = [wt.HWND, ct.POINTER(wt.POINT)]
        u.SetForegroundWindow.argtypes = [wt.HWND]
        u.GetAsyncKeyState.restype = ct.c_short
        self.play_requested = False

    def foreground(self):
        pid = wt.DWORD()
        self.user.GetWindowThreadProcessId(self.hwnd, ct.byref(pid))
        return pid.value == self.pid and self.user.GetForegroundWindow() == self.hwnd

    def focus(self):
        if not self.foreground():
            self.user.SetForegroundWindow(self.hwnd)
        print("SF6を前面にして、操作せずにお待ちください。", flush=True)
        deadline = time.monotonic() + 20
        while not self.foreground():
            if time.monotonic() > deadline:
                raise RuntimeError("SF6が前面にありません。")
            time.sleep(.1)
        time.sleep(.6)

    def click(self, point):
        if point not in (OPEN_LATEST, PLAY) or (self.play_requested and point != PLAY):
            raise ValueError("リプレイ操作の順序が不正です。")
        if point == PLAY:
            self.play_requested = True
        user = self.user
        rect = wt.RECT()
        pos = wt.POINT(*point)
        if (not self.foreground() or not user.GetClientRect(self.hwnd, ct.byref(rect))
                or (rect.bottom, rect.right) != SIZE or not user.ClientToScreen(self.hwnd, ct.byref(pos))
                or user.WindowFromPoint(pos) != self.hwnd):
            raise RuntimeError("SF6の表示位置またはフォーカスが変わりました。")
        if not user.SetCursorPos(pos.x, pos.y):
            raise RuntimeError("カーソルを移動できません。")
        time.sleep(.15)
        actual = wt.POINT()
        if (not user.GetCursorPos(ct.byref(actual)) or not self.foreground()
                or user.WindowFromPoint(actual) != self.hwnd
                or abs(actual.x - pos.x) > 3 or abs(actual.y - pos.y) > 3
                or any(user.GetAsyncKeyState(vk) & 0x8000 for vk in (1, 2, 16, 17, 18, 27))):
            raise RuntimeError("別の入力を検出したためクリックを中止しました。")
        try:
            user.mouse_event(0x0002, 0, 0, 0, 0)  # left down
            time.sleep(.085)
        finally:
            user.mouse_event(0x0004, 0, 0, 0, 0)  # left up
