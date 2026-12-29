"""Thin ctypes layer over Win32: input, windows, hotkeys. All coordinates are physical pixels."""

from __future__ import annotations

import ctypes
import os
import re
import threading
import time
import winreg
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]  # fmt: skip


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD), ("time", w.DWORD),
                ("dwExtraInfo", ULONG_PTR)]  # fmt: skip


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _U)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


user32.GetForegroundWindow.restype = w.HWND
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.IsWindow.argtypes = [w.HWND]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [w.HWND]
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [w.POINT], w.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.ShowWindowAsync.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowTextLengthW.argtypes = [w.HWND]
WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]


user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
user32.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
user32.MonitorFromWindow.restype = w.HMONITOR
user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(MONITORINFO)]
MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
user32.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.c_void_p, MONITORENUMPROC, w.LPARAM]
user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
user32.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPCWSTR, w.UINT, w.UINT, ctypes.c_void_p]
user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.OpenProcess.restype = w.HANDLE
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
advapi32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
advapi32.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]

VK = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "capslock": 0x14, "printscreen": 0x2C, "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "playpause": 0xB3,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC,
    "]": 0xDD, "'": 0xDE,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"},
}  # fmt: skip
ALIASES = {
    "control": "ctrl", "return": "enter", "escape": "esc", "windows": "win", "super": "win", "meta": "win",
    "cmd": "win", "del": "delete", "pgup": "pageup", "pgdn": "pagedown", "pgdown": "pagedown", "pgdwn": "pagedown", "page_up": "pageup",
    "page_down": "pagedown", "plus": "=", "arrowleft": "left", "arrowright": "right", "arrowup": "up",
    "arrowdown": "down", "option": "alt", "mute": "volumemute",
}  # fmt: skip
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B, 0x2C, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}
MEDIA = {"volumemute", "volumedown", "volumeup", "nexttrack", "prevtrack", "playpause"}
MODIFIERS = ("ctrl", "shift", "alt", "win")


def parse_keys(combo: str) -> list[str]:
    """'Ctrl+Shift+T' -> ['ctrl', 'shift', 't']. Raises ValueError on unknown keys."""
    parts = [p.strip().lower() for p in combo.replace("++", "+plus").split("+") if p.strip()]
    names = [ALIASES.get(p, p) for p in parts]
    if not names:
        raise ValueError("no keys given")
    for n in names:
        if n not in VK:
            raise ValueError(f"unknown key: {n}")
    return sorted(set(names), key=lambda n: (MODIFIERS.index(n) if n in MODIFIERS else 9, names.index(n)))


# --- input -------------------------------------------------------------------

last_injected = 0.0  # so the Esc watcher can tell our keys from the user's


def _send(items: list[INPUT]) -> None:
    global last_injected
    last_injected = time.monotonic()
    arr = (INPUT * len(items))(*items)
    sent = user32.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    last_injected = time.monotonic()
    if sent != len(items):
        raise OSError("Windows blocked the input")


def _key(vk: int, up: bool = False) -> INPUT:
    flags = (2 if up else 0) | (1 if vk in EXTENDED else 0)
    return INPUT(type=1, ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0))


def press(names: list[str]) -> None:
    vks = [VK[n] for n in names]
    try:
        _send([_key(v) for v in vks])
        time.sleep(0.03)
    finally:
        _send([_key(v, True) for v in reversed(vks)])


def type_unicode(text: str) -> None:
    items = []
    for char in text:
        data = char.encode("utf-16-le")
        units = [int.from_bytes(data[i : i + 2], "little") for i in range(0, len(data), 2)]
        # Emoji are two units. Both go down before either comes up, or apps see two broken halves.
        items += [INPUT(type=1, ki=KEYBDINPUT(0, u, 4, 0, 0)) for u in units]
        items += [INPUT(type=1, ki=KEYBDINPUT(0, u, 6, 0, 0)) for u in units]
    if items:
        _send(items)


def _mouse(flags: int, data: int = 0) -> INPUT:
    return INPUT(type=0, mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0))


_BUTTON = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}


def cursor_pos() -> tuple[int, int]:
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def move_to(x: int, y: int) -> None:
    global last_injected
    last_injected = time.monotonic()
    user32.SetCursorPos(int(x), int(y))
    _send([_mouse(1)])  # zero-distance move, so apps get a real hover event


def click(button: str = "left", count: int = 1) -> None:
    down, up = _BUTTON[button]
    for _ in range(count):
        _send([_mouse(down)])
        time.sleep(0.02)
        _send([_mouse(up)])
        time.sleep(0.04)


def drag(x1: int, y1: int, x2: int, y2: int) -> None:
    move_to(x1, y1)
    time.sleep(0.05)
    _send([_mouse(2)])
    try:
        for i in range(1, 21):
            move_to(round(x1 + (x2 - x1) * i / 20), round(y1 + (y2 - y1) * i / 20))
            time.sleep(0.015)
    finally:
        _send([_mouse(4)])


def wheel(dx: int, dy: int) -> None:
    """Notches. Positive dy scrolls down, positive dx scrolls right."""
    if dy:
        _send([_mouse(0x0800, -120 * dy)])
    if dx:
        _send([_mouse(0x1000, 120 * dx)])


def user_idle() -> float:
    """Seconds since the user last touched the mouse or keyboard. Our own input doesn't count."""
    if any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (1, 2, 4)):
        return 0.0  # holding a button, so probably dragging
    info = LASTINPUTINFO(cbSize=ctypes.sizeof(LASTINPUTINFO))
    user32.GetLastInputInfo(ctypes.byref(info))
    idle = ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000
    return 99.0 if abs(time.monotonic() - idle - last_injected) < 0.06 else idle


def switching() -> bool:
    """Did the user just press something that changes the active window? Ask often: it reports what is new."""
    states = [user32.GetAsyncKeyState(vk) & 0x8001 for vk in (1, 2, 0x09, 0x0D, 0x12, 0x5B)]
    return any(states) and time.monotonic() - last_injected > 0.15


def key_down(name: str) -> bool:
    return bool(user32.GetAsyncKeyState(VK[name]) & 0x8000)


# --- windows -----------------------------------------------------------------


def foreground() -> int:
    return user32.GetForegroundWindow() or 0


def title_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def pid_of(hwnd: int) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def is_ours(hwnd: int) -> bool:
    return bool(hwnd) and pid_of(hwnd) == os.getpid()


def process_of(hwnd: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid_of(hwnd))
    if not h:
        return ""
    try:
        size = w.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        return os.path.basename(buf.value) if ok else ""
    finally:
        kernel32.CloseHandle(h)


def _elevated(process_handle: int) -> bool:
    token = w.HANDLE()
    if not advapi32.OpenProcessToken(process_handle, 8, ctypes.byref(token)):
        return True  # we aren't allowed to look, so it outranks us
    try:
        value, size = w.DWORD(), w.DWORD()
        advapi32.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size))
        return bool(value.value)
    finally:
        kernel32.CloseHandle(token)


def outranks_us(hwnd: int) -> bool:
    """Windows silently drops input sent to apps running as administrator. Detect it instead."""
    if ctypes.windll.shell32.IsUserAnAdmin():
        return False
    h = kernel32.OpenProcess(0x1000, False, pid_of(hwnd))
    if not h:
        return False
    try:
        return _elevated(h)
    finally:
        kernel32.CloseHandle(h)


def focus(hwnd: int) -> bool:
    if hwnd and user32.IsWindow(hwnd):
        if user32.IsIconic(hwnd):
            user32.ShowWindowAsync(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.05)
        if foreground() != hwnd:  # Windows only allows it right after input, so send a key that does nothing
            _send([_key(0xE8, True)])
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.05)
    return foreground() == hwnd


def usable(hwnd: int) -> bool:
    return bool(hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd))


def window_at(x: int, y: int) -> int:
    return user32.GetAncestor(user32.WindowFromPoint(w.POINT(x, y)), 2) or 0


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def covered(hwnd: int) -> bool:
    """Is a good part of this window behind others?"""
    left, top, width, height = window_rect(hwnd)
    spots = [window_at(left + width * i // 6, top + height * j // 6) for i in range(1, 6) for j in range(1, 6)]
    return sum(s != hwnd and not is_ours(s) for s in spots) > 4


def is_chromium(hwnd: int) -> bool:
    """Browsers, Firefox too, and apps made of web pages such as Discord. They take keys and clicks while covered."""
    buf = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, buf, 64)
    return buf.value.startswith(("Chrome_WidgetWin", "MozillaWindowClass"))


def post_text(hwnd: int, text: str, at_end: bool = False) -> None:
    """Typing for a window that isn't active."""
    if at_end:
        user32.PostMessageW(hwnd, 0x0100, 0x23, 1)  # the End key
        user32.PostMessageW(hwnd, 0x0101, 0x23, 0xC0000001)
        time.sleep(0.12)  # a browser takes the first letter right after a key as part of that key
    data = text.encode("utf-16-le")
    for i in range(0, len(data), 2):
        user32.PostMessageW(hwnd, 0x0102, int.from_bytes(data[i : i + 2], "little"), 1)


def _post(hwnd: int, message: int, wparam: int, lparam: int) -> None:
    if not user32.PostMessageW(w.HWND(hwnd), message, w.WPARAM(wparam), w.LPARAM(lparam)):
        raise OSError("the window didn't take it")


def post_key(hwnd: int, name: str, times: int = 1) -> None:
    """One key for a browser-like window that isn't active."""
    vk = VK[name]
    far = name in ("home", "end", "pageup", "pagedown", "left", "right", "up", "down", "insert", "delete")
    info = 1 | user32.MapVirtualKeyW(vk, 0) << 16 | far << 24
    for _ in range(times):
        _post(hwnd, 0x0100, vk, info)
        _post(hwnd, 0x0101, vk, info | 0xC0000000)
        time.sleep(0.03)


def post_click(hwnd: int, x: int, y: int, count: int = 1) -> None:
    """A left click for a browser-like window that isn't active. The pointer stays where it is."""
    p = w.POINT(x, y)
    user32.ScreenToClient(w.HWND(hwnd), ctypes.byref(p))
    spot = (p.y & 0xFFFF) << 16 | (p.x & 0xFFFF)
    _post(hwnd, 0x0200, 0, spot)
    time.sleep(0.05)
    for i in range(count):
        _post(hwnd, 0x0203 if i == 1 else 0x0201, 1, spot)
        _post(hwnd, 0x0202, 0, spot)


def exclusive() -> bool:
    """A game that owns the whole screen, and would be minimized if anything came in front of it for a moment."""
    state = ctypes.c_int()
    failed = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return bool(failed) or state.value == 3


def windows() -> list[tuple[int, str]]:
    """The windows a person would see in Alt+Tab, front to back."""
    found: list[tuple[int, str]] = []

    def each(hwnd, _):
        cloaked = w.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        tool = user32.GetWindowLongPtrW(hwnd, -20) & 0x80
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) and not cloaked.value and not tool:
            if not is_ours(hwnd) and title_of(hwnd) != "Program Manager":
                found.append((hwnd, title_of(hwnd)))
        return True

    user32.EnumWindows(WNDENUMPROC(each), 0)
    return found


def show(hwnd: int, how: str) -> None:
    user32.ShowWindowAsync(hwnd, {"minimize": 6, "maximize": 3, "restore": 9}[how])


def show_behind(hwnd: int) -> None:
    """Visible, so it can be worked in, but at the very back and without becoming active."""
    if user32.IsIconic(hwnd):
        user32.ShowWindowAsync(hwnd, 4)
        time.sleep(0.15)
    user32.SetWindowPos(w.HWND(hwnd), w.HWND(1), 0, 0, 0, 0, 0x4013)


def dark_mode(on: bool) -> None:
    """The same switch as in Settings, and every open app is told."""
    key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(not on))
    # to every window, WM_SETTINGCHANGE, skipping any that hang
    user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 2, 200, None)


def sleep_pc() -> None:
    ctypes.WinDLL("powrprof").SetSuspendState(False, False, False)


def close(hwnd: int) -> None:
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # the same as pressing X, so it can still ask to save


def monitor_rect(hwnd: int) -> tuple[int, int, int, int]:
    """left, top, width, height of the monitor showing hwnd (or the primary one)."""
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 1 if not hwnd else 2), ctypes.byref(info))
    r = info.rcMonitor
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def monitors() -> list[tuple[int, int, int, int]]:
    """Every monitor as (left, top, width, height), ordered left to right the way people number screens."""
    found: list[tuple[int, int, int, int]] = []

    def each(hmon, _hdc, _lprc, _lparam):
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        r = info.rcMonitor
        found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(each), 0)
    found.sort(key=lambda m: (m[0], m[1]))
    return found


def fullscreen(hwnd: int) -> bool:
    """A game or video filling the whole monitor. A maximized window has a caption, so it doesn't count."""
    if not hwnd or user32.GetWindowLongPtrW(hwnd, -16) & 0xC00000 == 0xC00000:
        return False
    r = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    left, top, width, height = monitor_rect(hwnd)
    covers = r.left <= left and r.top <= top and r.right >= left + width and r.bottom >= top + height
    return covers and process_of(hwnd).lower() != "explorer.exe"  # the desktop itself


def hide_from_capture(hwnd: int) -> None:
    user32.SetWindowDisplayAffinity(hwnd, 0x11)


def set_click_through(hwnd: int, on: bool) -> None:
    style = user32.GetWindowLongPtrW(hwnd, -20)
    new = (style | 0x80020) if on else (style & ~0x20)
    if new != style:
        user32.SetWindowLongPtrW(hwnd, -20, new)


def shortcut(combo: str) -> tuple[int, int]:
    """'ctrl+alt+m' -> what Windows wants. Raises ValueError if it can't be a system-wide shortcut."""
    names = parse_keys(combo)
    keys = [n for n in names if n not in MODIFIERS]
    if len(keys) != 1:
        raise ValueError("use one key together with Ctrl, Alt or Shift")
    if set(names) <= {"shift", *keys} and not re.fullmatch(r"f\d+", keys[0]):
        raise ValueError("add Ctrl or Alt, or use an F key, or you couldn't type that letter any more")
    return sum({"alt": 1, "ctrl": 2, "shift": 4, "win": 8}[n] for n in names if n in MODIFIERS) | 0x4000, VK[keys[0]]


class Hotkey:
    """A system-wide shortcut that can be changed while the app runs."""

    def __init__(self, on_press, on_fail) -> None:
        self.on_press, self.on_fail = on_press, on_fail
        self.combo, self._thread, self._id = "", None, 0

    def set(self, combo: str) -> None:
        if combo == self.combo:
            return
        if self._thread and self._thread.is_alive():
            user32.PostThreadMessageW(self._id, 0x0012, 0, 0)  # WM_QUIT
            self._thread.join(1)
        self.combo, self._thread = combo, None
        if not combo:
            return
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(combo, ready), daemon=True)
        self._thread.start()
        ready.wait(1)

    def _loop(self, combo: str, ready: threading.Event) -> None:
        msg = w.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # makes the queue that WM_QUIT is posted to
        self._id = ctypes.windll.kernel32.GetCurrentThreadId()
        try:
            taken = not user32.RegisterHotKey(None, 1, *shortcut(combo))
        except ValueError:
            taken = True
        ready.set()
        if taken:
            self.on_fail(combo)
            return
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:
                    self.on_press()
        finally:
            user32.UnregisterHotKey(None, 1)
