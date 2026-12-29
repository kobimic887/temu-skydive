"""The hands. Every tool call from either brain goes through Hands.run, one at a time."""

from __future__ import annotations

import difflib
import json
import os
import subprocess
import threading
import time
import webbrowser
from contextlib import contextmanager
from typing import Protocol

from . import apps, guard, screen, skills, uia, win
from .config import log_action
from .screen import Frame

APPROVAL_SECONDS = 30
TAKEOVER_SECONDS = 120
LOADING_SECONDS = 15  # how long a new app gets to show its window
ALONGSIDE = 30  # seconds after its last action in which it still counts as busy in its own window
HANDS_ON = {"click", "type_text", "press_keys", "scroll", "drag", "open_app", "open_url", "open_settings"}

SETTINGS_APP = {"applicationframehost.exe", "systemsettings.exe"}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe", "zen.exe"}


class Stopped(Exception):
    pass


class Refused(Exception):
    """The action did not happen. The message goes back to the model."""


class Face(Protocol):
    """What the hands need from the UI. Called from worker threads."""

    def glide(self, x: int, y: int, ms: int) -> None: ...
    def pulse(self) -> None: ...
    def mark(self, x: int, y: int, shape: str, note: str) -> None: ...
    def ask(self, title: str, detail: str, reason: str, seconds: int) -> None: ...
    def ask_done(self) -> None: ...
    def pass_through(self, on: bool) -> None: ...
    def sound(self, what: str, on: bool) -> None: ...


def _p(kind: str, text: str, **extra) -> dict:
    return {"type": kind, "description": text, **extra}


_X = _p("number", "Horizontal position, 0 (left) to 1000 (right)")
_Y = _p("number", "Vertical position, 0 (top) to 1000 (bottom)")


def _tool(name: str, text: str, required: list[str], /, **props) -> dict:
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": name, "description": text, "parameters": schema}


# What people call it: the page's address in Windows.
SETTINGS_PAGES = {
    "home": "", "display": "display", "night light": "nightlight", "refresh rate": "display-advanced", "sound": "sound",
    "microphone": "sound-defaultinputproperties", "app volume": "apps-volume", "notifications": "notifications", "power": "powersleep",
    "storage": "storagesense", "bluetooth": "bluetooth", "printers": "printers", "mouse": "mousetouchpad", "touchpad": "devices-touchpad",
    "keyboard": "easeofaccess-keyboard", "wifi": "network-wifi", "network": "network-status", "vpn": "network-vpn",
    "wallpaper": "personalization-background", "colors": "colors", "lock screen": "lockscreen", "taskbar": "taskbar", "themes": "themes",
    "installed apps": "appsfeatures", "default apps": "defaultapps", "startup apps": "startupapps", "accounts": "yourinfo",
    "date and time": "dateandtime", "language": "regionlanguage", "game mode": "gaming-gamemode", "game bar": "gaming-gamebar",
    "graphics": "display-advancedgraphics", "microphone privacy": "privacy-microphone", "camera privacy": "privacy-webcam",
    "windows update": "windowsupdate", "about this pc": "about", "text size": "easeofaccess-display", "troubleshoot": "troubleshoot",
}  # fmt: skip

TOOLS = [
    _tool("click", "Click something on screen.", ["target", "x", "y"],
          target=_p("string", "The visible label or a short description of what you click, e.g. 'Save button'"),
          x=_X, y=_Y, button=_p("string", "Default left", enum=["left", "right"]),
          count=_p("integer", "2 for a double click. Default 1")),
    _tool("type_text", "Type into whatever has keyboard focus. Click the field first. Does not press Enter.",
          ["text"], text=_p("string", "Text to type")),
    _tool("press_keys", "Press one key or shortcut, e.g. 'enter', 'ctrl+t', 'alt+tab'.", ["keys"],
          keys=_p("string", "Keys joined with +"), times=_p("integer", "Repeat count, default 1"),
          sends=_p("boolean", "True if this sends a message, submits, buys or deletes something")),
    _tool("scroll", "Scroll at a point.", ["direction", "x", "y"],
          direction=_p("string", "Where to go", enum=["up", "down", "left", "right"]),
          amount=_p("integer", "Wheel notches, 1-20. Default 5"), x=_X, y=_Y),
    _tool("drag", "Drag from one point to another.", ["x1", "y1", "x2", "y2"], x1=_X, y1=_Y, x2=_X, y2=_Y),
    _tool("open_app", "Open an app, or go to it if it is open already.", ["name"], name=_p("string", "App name"),
          background=_p("boolean", "True if the user didn't ask to see the app and you only need it for the task. Then it stays "
                        "behind their windows and you work in it there. During a game it always does")),
    _tool("manage_window", "List the open windows, or switch to, minimize, maximize, restore or close one.", ["action"],
          action=_p("string", "What to do", enum=["list", "switch", "minimize", "maximize", "restore", "close"]),
          name=_p("string", "Part of the window's title. Empty means the active one")),
    _tool("pc_power", "Lock the PC, or put it to sleep, restart it or shut it down.", ["action"],
          action=_p("string", "What to do", enum=["lock", "sleep", "restart", "shutdown"])),
    _tool("open_url", "Open a web page, behind the game if they are in one. Only when they ask for a page or a task needs a website, never to look something up.", ["url"],
          url=_p("string", "Full http or https address")),
    _tool("open_settings", "Open Windows Settings at the right page. The first step for anything about Windows itself.", ["page"],
          page=_p("string", "The page", enum=list(SETTINGS_PAGES))),
    _tool("dark_mode", "Turn Windows dark mode on or off, right away and in the background.", ["on"], on=_p("boolean", "False for light mode")),
    _tool("screenshot", "Save a screenshot of the screen in the Pictures folder.", []),
    _tool("read_window", "List the buttons, links and fields of the active window with exact positions. "
          "Use when the picture is too small to read or a click missed.", []),
    _tool("look_at_screen", "Choose which monitor you see. Normally you follow the user's active window; use this when "
          "they ask about another screen while a full-screen app keeps the focus. Works in the background.", ["which"],
          which=_p("string", "'next' for the other screen, a number like '2', or 'back' to follow the active window again")),
    _tool("point_out", "Draw on screen to show the user where something is, without clicking it.", ["x", "y", "note"],
          x=_X, y=_Y, note=_p("string", "A few words"),
          shape=_p("string", "Default circle", enum=["circle", "arrow"])),
    _tool("wait", "Wait for something to load.", ["seconds"], seconds=_p("number", "0.5 to 10")),
]  # fmt: skip


class Hands:
    def __init__(self, face: Face) -> None:
        self.face = face
        self.frame: Frame | None = None  # what the model last saw; its coordinates refer to this
        self.stop = threading.Event()
        self.reader = uia.Reader()
        self._lock = threading.Lock()
        self._answer: bool | None = None
        self._answered = threading.Event()
        self.asking = False
        self.busy = False
        self.skills = skills.Skills()
        self.skills.apps.approve = self._approve_app
        self.skills.sound = face.sound
        self.ask_aloud = lambda question: None  # set by the running brain
        self._wants_screen = 0.0
        self._screen_until = 0.0
        self._target_window = 0
        self._mouse_at = win.cursor_pos()
        self._mouse_used = -100.0  # when the user last moved the mouse
        self._acted = -100.0  # when we last did something on the screen
        self._work = 0  # the window we are working in
        self._apart = False  # the user is busy in another window meanwhile
        self._switched = -100.0  # when the user last pressed something that can change the active window
        self._seen = 0  # the active window when we last looked
        self._field: tuple[int, uia.Element] | None = None  # the field we clicked last
        self._pressed: tuple = ()  # what was last pressed without the mouse, and when
        self._typed = ""
        self._apps: dict[str, str] = {}
        self._screen: int | None = None  # a monitor the user pinned, or None to follow the active window

    # --- called by the watcher and the UI ---

    def watch(self) -> None:
        """Call often. Remembers which window the user works in, and which one we do."""
        now, pos = time.monotonic(), win.cursor_pos()
        if pos != self._mouse_at:
            self._mouse_at = pos
            if now - win.last_injected > 0.15:
                self._mouse_used = now
        if win.switching():
            self._switched = now
        hwnd = win.foreground()
        if not hwnd or win.is_ours(hwnd):
            return
        self._target_window = hwnd
        # In a game nobody switches windows, so our place behind it is kept for longer.
        busy = self.busy or now - self._acted < (ALONGSIDE * 4 if self._apart and self.in_game else ALONGSIDE)
        if hwnd != self._seen:
            if busy and self._work and self._seen == self._work and now - self._switched < 0.7:
                self._apart = True  # they clicked over to something else while we were working
            self._seen = hwnd
        if hwnd == self._work or not busy or not win.usable(self._work):
            self._apart = False
        if not self._apart:
            self._work = hwnd

    def answer(self, yes: bool) -> None:
        self._answer = yes
        self._answered.set()

    def halt(self) -> None:
        self.stop.set()
        self.answer(False)

    def reset(self) -> None:
        self.stop.clear()
        self._apart, self._work, self._field = False, 0, None
        self._typed = ""
        self._wants_screen = self._screen_until = 0.0
        self._screen = None

    def installed(self, name: str) -> bool:
        return name.lower().strip() in {n.lower() for n in self._apps}

    def view_rect(self) -> tuple[int, int, int, int]:
        """The monitor to capture: the one the user pinned, or the one with their active window."""
        mons = win.monitors()
        if self._screen is not None and mons:
            return mons[self._screen % len(mons)]
        return win.monitor_rect(self.window)

    @property
    def user_window(self) -> int:
        hwnd = win.foreground()
        return hwnd if hwnd and not win.is_ours(hwnd) else self._target_window

    @property
    def window(self) -> int:
        """The one we work in: the user's own, unless they moved on to another meanwhile."""
        return self._work if self._apart and win.usable(self._work) else self.user_window

    @property
    def in_game(self) -> bool:
        return win.fullscreen(self.user_window)

    def covered_window(self) -> int:
        """Our window, if the user has theirs in front of it."""
        hwnd = self._work
        return hwnd if self._apart and win.usable(hwnd) and win.covered(hwnd) else 0

    @property
    def wants_yes(self) -> bool:
        return time.monotonic() - self._wants_screen < 20 and self._wants_screen > 0

    def heard(self, text: str, name: str = "") -> None:
        """Every request the user speaks or types. Only their own yes lets it interrupt a full-screen app."""
        if time.monotonic() - self._acted > 8 and not self.busy and not self.in_game:
            self._apart = False  # a new request is about what they are looking at
        if time.monotonic() - self._wants_screen > 45:
            return
        answer = guard.spoken_answer(text, name)
        if answer:
            self._screen_until = time.monotonic() + TAKEOVER_SECONDS
        if answer is not None:
            self._wants_screen = 0.0

    # --- called by the brain, on a worker thread ---

    def run(self, name: str, args: dict) -> dict:
        if name in skills.NAMES:  # no lock, no window, no cursor
            result = self.skills.run(name, args or {})
            private = name in apps.NAMES and result["ok"]  # mail stays out of the log
            log_action(name, args or {}, "ok" if private else str(result["result"])[:300])
            return result
        with self._lock:
            self.busy = True
            try:
                fn = getattr(self, f"do_{name}", None) if name in {t["name"] for t in TOOLS} else None
                if not fn:
                    raise Refused(f"There is no tool called {name}.")
                self._check()
                result = {"ok": True, "result": fn(**(args or {}))}
            except Stopped:
                result = {"ok": False, "result": "The user pressed stop. Do nothing more."}
            except (Refused, ValueError, OSError) as e:
                result = {"ok": False, "result": f"NOT done: {e}"}
            except TypeError:
                result = {"ok": False, "result": f"NOT done: wrong arguments for {name}."}
            finally:
                self.busy = False
                if name in HANDS_ON:
                    self._acted = time.monotonic()
                self.face.pass_through(False)
            log_action(name, args or {}, str(result["result"])[:300])
            if not self.stop.is_set():
                result["active_window"] = win.title_of(self.window)[:120]
            return result

    def _check(self) -> None:
        if self.stop.is_set():
            raise Stopped

    def _sleep(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise Stopped

    def _respect_game(self) -> None:
        """Never pull the user out of a full-screen game or video unless they said yes to that."""
        if not self.in_game:
            return
        waited = time.monotonic() + 1.2  # their yes may still be on its way from the microphone
        while self._wants_screen and time.monotonic() < waited:
            self._sleep(0.05)
        if time.monotonic() < self._screen_until:
            self._screen_until = time.monotonic() + TAKEOVER_SECONDS
            return
        self._wants_screen = time.monotonic()
        raise Refused(
            "the user is in a full-screen game or video, and this needs the screen. Nothing was touched. "
            "If a background tool can do it (music, set_volume, a lookup, an app opened in the background), use that. Otherwise ask in one short sentence if you may take over "
            "the screen, then wait for a yes."
        )

    def _reachable(self, hwnd: int) -> int:
        if win.outranks_us(hwnd):
            raise Refused("this window runs as administrator and Windows blocks control of it. Tell the user.")
        return hwnd

    @contextmanager
    def _borrow(self, hwnd: int, mouse: bool = False):
        """The real mouse and keyboard, for a moment. Waits for a pause in the user's own work and then puts back
        their window and pointer, so both can use the PC at once."""
        self._respect_game()
        deadline = time.monotonic() + 8
        while win.user_idle() < 0.3:
            if time.monotonic() > deadline:
                raise Refused("the user is busy with the mouse and keyboard, and this needs them for a moment. Try again.")
            self._sleep(0.05)
        theirs, spot, apart = win.foreground(), win.cursor_pos(), self._apart
        sharing = apart or time.monotonic() - self._mouse_used < 10
        self._reachable(hwnd)
        if theirs != hwnd and (apart or win.is_ours(theirs)) and not win.focus(hwnd):
            raise Refused("the window couldn't be brought forward. Try switching to it with manage_window.")
        if win.is_ours(win.foreground()):
            raise Refused("no app window is active. Click the window you need first.")
        try:
            yield
        finally:
            if mouse and sharing:
                time.sleep(0.05)
                win.move_to(*spot)
            if apart:
                self._give_back(theirs)

    def _give_back(self, theirs: int) -> None:
        """If our action pulled a window in front of the user's, that is the one to go on in, but behind theirs."""
        now = win.foreground()
        if now == theirs or not theirs:
            return
        if now and not win.is_ours(now):
            self._work = now
        win.focus(theirs)

    def _point(self, x, y) -> tuple[int, int]:
        if self.frame is None or not self.frame.width:
            raise Refused("no screen picture yet, try again in a second.")
        return self.frame.to_pixels(float(x), float(y))

    def _window_at(self, px: int, py: int) -> int:
        if self.frame.hwnd:
            return self.frame.hwnd
        hwnd = win.window_at(px, py)
        if self.covered_window() and hwnd == self.user_window:
            raise Refused("the user has put their own window there since your last picture. Look at the new picture, then retry.")
        return hwnd if hwnd and not win.is_ours(hwnd) else self.window

    def _approve(self, title: str, detail: str, reason: str) -> None:
        self._answer = None
        self._answered.clear()
        self.face.ask(title, detail, reason, APPROVAL_SECONDS)
        self.face.pass_through(False)
        self.asking = True
        self.ask_aloud(f"{title}? Yes or no?")
        self._answered.wait(APPROVAL_SECONDS)
        self.asking = False
        self.face.ask_done()
        self.face.pass_through(True)
        self._check()
        yes = self._answer
        if yes is None:
            raise Refused("the user did not answer the approval request in time. Treat that as no.")
        if not yes:
            raise Refused("the user said no. Don't try another way; ask what they want.")

    def _approve_app(self, title: str, detail: str, reason: str) -> None:
        """For mail and other accounts. Touches neither the mouse nor the window, so it works during a game."""
        with self._lock:
            try:
                self._check()
                self._approve(title, detail, reason)
            except Stopped:
                raise apps.AppError("the user pressed stop. Do nothing more.") from None
            except Refused as e:
                raise apps.AppError(str(e)) from None
            finally:
                self.face.pass_through(False)

    def _go(self, x: int, y: int) -> None:
        self.face.glide(x, y, 190)
        self._sleep(0.2)

    def _find(self, hwnd: int, target: str, x: int, y: int) -> uia.Element | None:
        if self.frame and self.frame.hwnd:  # it is behind something, so go by its own list
            things = self.reader.elements(hwnd, 1.5)
            inside = [e for e in things if e.contains(x, y) and e.kind != "document"]
            return uia.snap(things, target, x, y) or min(inside, key=lambda e: (e.right - e.left) * (e.bottom - e.top), default=None)
        hit = self.reader.at(x, y)
        if hit.name and hit.kind not in ("document", "other") and uia.similarity(target, hit.name) >= 0.6:
            return hit
        return uia.snap(self.reader.elements(hwnd, 1.0), target, x, y)

    def do_click(self, target: str, x, y, button: str = "left", count: int = 1) -> str:
        if button not in ("left", "right"):
            raise ValueError("button must be left or right")
        px, py = self._point(x, y)
        behind = self.frame.hwnd
        self.face.pass_through(True)  # look at, and click, what is behind our own panel
        hwnd = self._reachable(self._window_at(px, py))
        if hwnd == self.user_window:
            self._respect_game()
        elif not self._apart and any(hwnd == h for h, _ in win.windows()):
            self._work, self._apart = hwnd, True  # another window they can see, e.g. on the second screen
        found = self._find(hwnd, target, px, py)
        if found and not found.contains(px, py):
            px, py = found.center
        # Judge what is really under the pointer, whatever the model calls it.
        look = lambda: uia.NOTHING if behind else self.reader.at(px, py)  # noqa: E731
        under = found or look()
        label = under.name if under.kind != "document" else ""
        title = win.title_of(hwnd)
        reason = guard.click_reason(target, label, title or win.title_of(self.window)) if button == "left" else None
        if not behind:
            self._go(px, py)
        if reason:
            before = look().name
            what = f"Click “{(label or target)[:80]}”"
            self._approve(what, self._context(title), reason)
            if win.title_of(hwnd) != title or look().name != before or (
                behind and found and found not in self.reader.elements(hwnd, 1.5)
            ):
                raise Refused("the screen changed while waiting for approval. Look again and ask again.")
        self._check()
        count = max(1, min(int(count), 3))
        name = f"{under.kind} “{label[:80]}”" if label else f"the point you gave for “{target}”"
        this = (hwnd, under, count)
        again = self._pressed[:3] == this and time.monotonic() - self._pressed[3] < 20
        self._field = (hwnd, under) if under.kind == "field" else None
        if button == "left" and count < 3 and not again and self._directly(hwnd, under, count):
            self._pressed = (*this, time.monotonic())
            self.face.pulse()
            self._sleep(0.3)
            return f"Clicked {name}. If nothing changed, click it once more and the real mouse is used."
        self._pressed = ()
        if button == "left" and self._quietly(hwnd):
            win.post_click(hwnd, px, py, count)
            self.face.pulse()
            self._sleep(0.4)
            return f"Clicked {name} in the background. Check in the picture that it worked."
        with self._borrow(hwnd, mouse=True):
            if win.window_at(px, py) != hwnd:
                raise Refused("something else is in front of that now. Look again.")
            win.move_to(px, py)
            time.sleep(0.03)
            win.click(button, count)
            self.face.pulse()
            self._sleep(0.15)
        self._sleep(0.2)
        return f"Clicked {name}."

    def _quietly(self, hwnd: int) -> bool:
        """Can it get clicks and keys while the user is in another window? Browsers and apps like Spotify and Discord can."""
        return self._apart and hwnd != self.user_window and win.is_chromium(hwnd)

    def _directly(self, hwnd: int, e: uia.Element, count: int) -> bool:
        """Through Windows instead of the mouse, so the user's pointer stays where it is."""
        theirs, apart = win.foreground(), self._apart
        if e.kind == "field":
            # Typing goes straight into it later, so while the user works elsewhere there is nothing to do yet.
            return apart and count == 1
        done = self.reader.press(hwnd, e, count == 2)
        if done and apart:
            for _ in range(6):  # some apps come forward when pressed
                self._sleep(0.05)
                self._give_back(theirs)
        return done

    def _context(self, title: str) -> str:
        typed = f"\nText: “{self._typed[-400:]}”" if self._typed else ""
        return f"In: {title[:100] or 'the active window'}{typed}"

    def do_type_text(self, text: str) -> str:
        if refusal := guard.text_refusal(text, bool(self._field and self._field[1].password)):
            raise Refused(refusal)
        elsewhere = self._apart and self._field and self._field[0] != self.user_window
        if elsewhere and "\n" not in text and win.usable(self._field[0]):
            hwnd, box = self._field
            theirs = win.foreground()
            done = self.reader.write(self._reachable(hwnd), box, text, win.post_text if win.is_chromium(hwnd) else None)
            self._give_back(theirs)
            if done == "unsure":
                raise Refused("the text may be there, fully or partly, but the app didn't confirm it. Look at the field first and "
                              "never type it again unless the picture shows it is missing.")
            if done == "yes":
                self._typed = (self._typed + text)[-2000:]
                return f"Typed {len(text)} characters into “{box.name[:60]}”."
        hwnd = self.window
        with self._borrow(hwnd):
            if elsewhere and self._field[0] == hwnd:
                self.reader.focus_on(*self._field)
            return self._type_here(win.foreground(), text)

    def _type_here(self, hwnd: int, text: str) -> str:
        focus = self.reader.focused()
        if refusal := guard.text_refusal(text, focus.password):
            raise Refused(refusal)
        if focus.name and focus.kind in uia.PRESSABLE - {"combobox"}:
            raise Refused(f"the focus is on the {focus.kind} “{focus.name[:60]}”, not on a text field. Click the field first, then type.")
        process, title = win.process_of(hwnd), win.title_of(hwnd)
        if "\n" in text and guard.is_terminal(process, title):
            raise Refused("don't put line breaks in terminal text. Type one command, then press enter.")
        soft = guard.is_messaging(process, title)
        for i, line in enumerate(text.replace("\r", "").split("\n")):
            if i:
                win.press(["shift", "enter"] if soft else ["enter"])
            for j in range(0, len(line), 24):
                self._check()
                if win.foreground() != hwnd:
                    raise Refused("another window took focus partway, so only some of the text was typed. Check it.")
                win.type_unicode(line[j : j + 24])
                time.sleep(0.012)
        self._typed = (self._typed + text)[-2000:]
        self._sleep(0.15)
        where = f" into “{focus.name[:60]}”" if focus.name else ""
        return f"Typed {len(text)} characters{where}."

    def do_press_keys(self, keys: str, times: int = 1, sends: bool = False) -> str:
        names = win.parse_keys(keys)
        if set(names) <= win.MEDIA:  # these reach the music app from anywhere, also from a game
            for _ in range(max(1, min(int(times), 50))):
                self._check()
                win.press(names)
            return f"Pressed {'+'.join(names)}."
        hwnd = self.window
        times = max(1, min(int(times), 30))
        if len(names) == 1 and self._quietly(hwnd) and (done := self._keys_behind(self._reachable(hwnd), names[0], times, sends)):
            return done
        with self._borrow(hwnd):
            hwnd = win.foreground()
            if self._field and self._field[0] == hwnd and self._apart:
                self.reader.focus_on(*self._field)
            focus = self.reader.focused()
            process, title = win.process_of(hwnd), win.title_of(hwnd)
            reason = guard.keys_reason(set(names), process, title, focus.name, focus.kind, str(sends).lower() == "true")
            if not reason:
                self._press(names, times)
        if reason:
            times = 1
            self._approve(f"Press {'+'.join(names).title()}", self._context(title), reason)
            with self._borrow(hwnd):
                if win.foreground() != hwnd or win.title_of(hwnd) != title or self.reader.focused().name != focus.name:
                    raise Refused("the screen changed while waiting for approval. Look again and ask again.")
                self._press(names, 1)
        if "enter" in names or "delete" in names:
            self._typed = ""
        self._sleep(0.3)
        return f"Pressed {'+'.join(names)}" + (f" {times} times." if times > 1 else ".")

    def _keys_behind(self, hwnd: int, key: str, times: int, sends: bool) -> str:
        """A key for our window while the user is in theirs. Empty if it isn't clear what the key would reach."""
        theirs, title = win.foreground(), win.title_of(hwnd)
        want = self._field[1] if self._field and self._field[0] == hwnd else None
        focus = self.reader.focus_in(hwnd, want)
        if focus == uia.NOTHING:
            return ""
        # Pages make buttons out of anything, so whatever isn't a field counts as one.
        kind = focus.kind if focus.kind == "field" else "button"
        reason = guard.keys_reason({key}, win.process_of(hwnd), title, focus.name, kind, str(sends).lower() == "true")
        if reason:
            times = 1
            self._approve(f"Press {key.title()}", self._context(title), reason)
            now = self.reader.focus_in(hwnd)
            if win.title_of(hwnd) != title or (now.name, now.kind) != (focus.name, focus.kind):
                raise Refused("the screen changed while waiting for approval. Look again and ask again.")
        self._check()
        win.post_key(hwnd, key, times)
        if key in ("enter", "delete"):
            self._typed = ""
        if key in ("enter", "tab", "esc"):
            self._field = None  # the focus is likely to have moved on
        for _ in range(8):
            self._sleep(0.05)
            self._give_back(theirs)
        return f"Pressed {key}" + (f" {times} times" if times > 1 else "") + " in the background. Check in the picture that it worked."

    def _press(self, names: list[str], times: int) -> None:
        for _ in range(times):
            self._check()
            win.press(names)
            time.sleep(0.03)
        time.sleep(0.05)  # the app has to get them before the user's window comes back

    def do_scroll(self, direction: str, x, y, amount: int = 5) -> str:
        dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
        px, py = self._point(x, y)
        n = max(1, min(int(amount), 20))
        self.face.pass_through(True)
        hwnd = self._window_at(px, py)
        if self._apart and hwnd != self.user_window:
            went = self._scroll_behind(self._reachable(hwnd), px, py, direction, max(1, round(n / 5)))
            if went != "no":
                self._sleep(0.3)
                return f"Scrolled {direction} in the background." if went == "yes" else f"It can't scroll further {direction}."
        with self._borrow(hwnd, mouse=True):
            self._go(px, py)
            win.move_to(px, py)
            for _ in range(n):
                self._check()
                win.wheel(dx, dy)
                time.sleep(0.015)
            self._sleep(0.15)
        self._sleep(0.1)
        return f"Scrolled {direction}."

    def _scroll_behind(self, hwnd: int, x: int, y: int, direction: str, pages: int) -> str:
        """Browsers ignore the wheel in a covered window. Their lists do follow Page Down once something in them has the focus."""
        if not win.is_chromium(hwnd):
            return self.reader.scroll(hwnd, x, y, direction, pages)
        went = self.reader.scroll(hwnd, x, y, direction, pages, inner=True)
        if went == "no" and direction in ("up", "down"):
            things = [e for e in self.reader.elements(hwnd, 1.5) if e.kind in ("button", "link", "list item", "tree item")]
            near = min(things, key=lambda e: e.distance(x, y), default=None)
            if near and near.distance(x, y) < 80 and self.reader.focus_in(hwnd, near) != uia.NOTHING:
                win.post_key(hwnd, f"page{direction}", pages)
                return "yes"
        if went == "no":
            went = self.reader.scroll(hwnd, x, y, direction, pages)
        if went == "no" and direction in ("up", "down") and self.reader.focus_in(hwnd).kind not in ("", "field"):
            win.post_key(hwnd, f"page{direction}", pages)  # whatever has the focus passes it on to the page
            return "yes"
        return went

    def do_drag(self, x1, y1, x2, y2) -> str:
        a, b = self._point(x1, y1), self._point(x2, y2)
        self.face.pass_through(True)
        hwnd = self._window_at(*a)
        drop = self.reader.at(*b)
        if guard.RISKY.search(drop.name) or "recycle bin" in drop.name.lower() or "סל המיחזור" in drop.name:
            self._approve(f"Drag onto “{drop.name[:80]}”", self._context(win.title_of(hwnd)), "this may delete it")
            self.face.pass_through(True)
        with self._borrow(hwnd, mouse=True):
            self._go(*a)
            self.face.glide(*b, 400)
            win.drag(*a, *b)
        self._sleep(0.3)
        return "Dragged."

    def do_open_url(self, url: str) -> str:
        if not url.lower().startswith(("http://", "https://")):
            raise Refused("only http and https addresses can be opened.")
        if self.in_game or self._apart:
            return self._page_behind(lambda: webbrowser.open(url), BROWSERS)
        before = self.user_window, win.title_of(self.user_window)
        webbrowser.open(url)
        return "Page opened." if self._changed(before, 6) else "Asked the browser to open it; nothing visible yet."

    def do_open_settings(self, page: str = "home") -> str:
        want = " ".join(str(page).lower().replace("_", " ").replace("-", " ").split())
        close = difflib.get_close_matches(want, SETTINGS_PAGES, 1, 0.7) or [p for p in SETTINGS_PAGES if p in want][:1]
        if want and not close:
            raise Refused(f"there is no page called “{page}”. Pages: {', '.join(SETTINGS_PAGES)}.")
        at = close[0] if close else "home"
        launch = lambda: os.startfile(f"ms-settings:{SETTINGS_PAGES[at]}")  # noqa: E731, S606
        if self.in_game or self._apart:
            return self._page_behind(launch, SETTINGS_APP)
        before = self.user_window, win.title_of(self.user_window)
        launch()
        self._changed(before, 4)  # it may have been open already, on another page
        return f"Settings is open at {at}. Nothing is changed yet: find the control in the picture and click it."

    def do_dark_mode(self, on=True) -> str:
        dark = str(on).lower() in ("true", "yes", "on", "1")
        win.dark_mode(dark)
        return f"Windows is in {'dark' if dark else 'light'} mode now."

    def do_screenshot(self) -> str:
        path = screen.save_picture(self.view_rect())
        return f"Saved the screenshot as {path.name} in Pictures, Screenshots."

    def _page_behind(self, launch, owners: set[str]) -> str:
        if self.in_game and win.exclusive():
            self._respect_game()
        theirs, before = win.foreground(), dict(win.windows())
        open_already = next((h for h in before if h != theirs and owners is SETTINGS_APP and win.process_of(h).lower() in owners), 0)
        launch()
        mine, end, settled = 0, time.monotonic() + 8, 0.0
        while time.monotonic() < end and not (settled and time.monotonic() > settled):
            self._sleep(0.02)
            now = win.foreground()
            if now and now != theirs and not win.is_ours(now):
                mine = now
                win.focus(theirs)
            mine = mine or next((h for h, t in win.windows() if h != theirs and before.get(h) != t and win.process_of(h).lower() in owners), 0)
            if mine and not settled:
                settled = time.monotonic() + 1  # it may push itself forward once more
        mine = mine or open_already  # Settings keeps its title whichever page it shows
        if not mine:
            return "Asked Windows to open it; nothing visible yet."
        win.show_behind(mine)
        self._work, self._apart, self._field, self._acted = mine, True, None, time.monotonic()
        return "It is open behind the user's window. Your next picture shows it, and you can work in it there."

    def _changed(self, before: tuple[int, str], seconds: float) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._sleep(0.15)
            hwnd = win.foreground()
            if hwnd and not win.is_ours(hwnd) and (hwnd, win.title_of(hwnd)) != before:
                self._target_window = hwnd
                self._sleep(0.5)
                return True
        return False

    def load_apps(self) -> None:
        cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd], capture_output=True, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )  # fmt: skip
            rows = json.loads(out.stdout.decode("utf-8", "replace"))
            self._apps = {r["Name"]: r["AppID"] for r in (rows if isinstance(rows, list) else [rows])}
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            self._apps = {}

    def match_app(self, name: str) -> str | None:
        want = name.lower().strip()
        lower = {n.lower(): n for n in self._apps}
        if want in lower:
            return lower[want]
        inside = [n for n in lower if want in n and "uninstall" not in n]
        if want and inside:
            return lower[min(inside, key=len)]
        close = difflib.get_close_matches(want, list(lower), 1, 0.75)
        return lower[close[0]] if close else None

    def do_open_app(self, name: str, background: bool = False) -> str:
        if not self._apps:
            self.load_apps()
        app = self.match_app(name)
        if not app:
            near = difflib.get_close_matches(name, list(self._apps), 5, 0.3)
            raise Refused(f"no installed app matches “{name}”. Closest: {', '.join(near) or 'none'}.")
        if guard.RISKY.search(app) and not guard.RISKY.search(name):
            raise Refused(f"the closest match is “{app}”, which is not what was asked.")
        if self.in_game or self._apart or str(background).lower() == "true":
            return self._open_behind(app)
        before = self.user_window, win.title_of(self.user_window)
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{self._apps[app]}"])
        if self._changed(before, 8):
            return f"Opened {app}."
        return f"Started {app}, but no new window has appeared yet."

    def _windows_of(self, app: str) -> list[int]:
        """Its open windows. A music app's title is often the song, so the program's name counts too."""
        want = app.lower()
        stem = lambda h: win.process_of(h).lower().removesuffix(".exe")  # noqa: E731
        return [h for h, title in win.windows() if want in title.lower() or (len(s := stem(h)) > 2 and s in want.replace(" ", ""))]

    def _open_behind(self, app: str) -> str:
        """Open it without taking the user out of what they are doing, and go on working in it there."""
        theirs, known = win.foreground(), {h for h, _ in win.windows()}
        mine = next((h for h in self._windows_of(app) if h != theirs), 0)
        if mine:
            win.show_behind(mine)
        else:
            if self.in_game and win.exclusive():
                self._respect_game()  # a program that starts may push itself forward, and this game would be minimized
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{self._apps[app]}"])
            end = time.monotonic() + LOADING_SECONDS
            while not mine and time.monotonic() < end:
                self._sleep(0.03)
                if win.foreground() != theirs:
                    win.focus(theirs)
                fresh = [h for h in self._windows_of(app) if h not in known] or [h for h, _ in win.windows() if h not in known]
                mine = fresh[0] if fresh else 0
            if not mine:
                raise Refused(f"{app} was started, but no window showed up. It may still be loading.")
            for _ in range(10):  # apps like to push themselves forward while they load
                win.show_behind(mine)
                if win.foreground() != theirs:
                    win.focus(theirs)
                self._sleep(0.1)
        self._work, self._apart, self._field, self._acted = mine, True, None, time.monotonic()
        return f"{app} is open behind the user's window. Your next picture shows it, and you can work in it there."

    def do_manage_window(self, action: str, name: str = "") -> str:
        every = win.windows()
        if action == "list":
            return "\n".join(title[:90] for _, title in every[:30]) or "No windows are open."
        want = str(name).lower().strip()
        hwnd = next((h for h, t in every if want in t.lower()), 0) if want else self.window
        if want and not hwnd and (app := self.match_app(name)):
            hwnd = next(iter(self._windows_of(app)), 0)
        if not hwnd:
            raise Refused(f"no open window matches “{name}”. Open: {'; '.join(t[:50] for _, t in every[:12]) or 'none'}.")
        self._reachable(hwnd)
        title = win.title_of(hwnd)[:80]
        if action == "close":
            win.close(hwnd)
            self._sleep(0.6)
            return f"Closed “{title}”." if not win.usable(hwnd) else f"Asked “{title}” to close. It may be asking something first."
        if action != "minimize":
            self._respect_game()
        if action == "switch":
            if not win.focus(hwnd):
                raise Refused("Windows didn't allow switching to it.")
            self._work, self._apart = hwnd, False
            return f"Switched to “{title}”."
        if action not in ("minimize", "maximize", "restore"):
            raise ValueError("unknown action")
        win.show(hwnd, action)
        self._sleep(0.3)
        return f"Done: {action} “{title}”."

    def do_pc_power(self, action: str) -> str:
        if action == "lock":
            win.user32.LockWorkStation()
            return "Locked."
        if action not in ("sleep", "restart", "shutdown"):
            raise ValueError("unknown action")
        what = {"sleep": "Put the PC to sleep", "restart": "Restart the PC", "shutdown": "Shut down the PC"}[action]
        self._approve(what, "Unsaved work in open apps may be lost." if action != "sleep" else "", "it stops everything")
        if action == "sleep":
            win.sleep_pc()
        else:
            subprocess.Popen(["shutdown", "/r" if action == "restart" else "/s", "/t", "5"], creationflags=subprocess.CREATE_NO_WINDOW)
        return "Doing it now."

    def do_look_at_screen(self, which: str = "next") -> str:
        mons = win.monitors()
        n = len(mons)
        want = str(which).strip().lower()
        if want in ("back", "auto", "follow", "off", "active", "default"):
            self._screen = None
            return "Back to following your active window."
        if n < 2:
            return "There is only one monitor, so there is nothing to switch to."
        active = win.monitor_rect(self.window)
        current = self._screen if self._screen is not None else next((i for i, m in enumerate(mons) if m == active), 0)
        if want in ("next", "other", "switch", "toggle", ""):
            self._screen = (current + 1) % n
        elif want.isdigit():
            i = int(want) - 1
            if not 0 <= i < n:
                raise Refused(f"there are {n} monitors, numbered 1 to {n}.")
            self._screen = i
        else:
            raise Refused("say 'next', a monitor number, or 'back'.")
        return f"Now looking at screen {self._screen + 1} of {n}. Say 'look at my active screen' to follow your windows again."

    def near(self, args: dict) -> str:
        """The controls a missed click most likely meant."""
        px, py = self._point(args["x"], args["y"])
        target = str(args.get("target", ""))
        things = [e for e in self.reader.elements(self.window, 1.5) if e.name and e.kind != "document"]
        reach = max(self.frame.width, 1)
        best = sorted(things, key=lambda e: e.distance(px, py) / reach - uia.similarity(target, e.name))[:6]
        spots = [(e, *self.frame.to_model(*e.center)) for e in best]
        return "; ".join(f"{e.kind} “{e.name[:50]}” x={x} y={y}" for e, x, y in spots if 0 <= x <= 1000 and 0 <= y <= 1000)

    def fields(self) -> str:
        """Where it could type."""
        if not self.frame or not self.frame.width:
            return ""
        spots = [(e.name[:50] or "no name", *self.frame.to_model(*e.center)) for e in self.reader.elements(self.window, 1.5) if e.kind == "field" and not e.password]
        return "; ".join(f"“{n}” x={x} y={y}" for n, x, y in spots[:8] if 0 <= x <= 1000 and 0 <= y <= 1000)

    def do_read_window(self) -> str:
        if self.frame is None or not self.frame.width:
            raise Refused("no screen picture yet, try again in a second.")
        hwnd = self.window
        lines, seen = [], set()
        for e in self.reader.elements(hwnd, 3.0):
            x, y = self.frame.to_model(*e.center)
            key = (e.name, e.kind, x, y)
            if e.kind == "document" or not (0 <= x <= 1000 and 0 <= y <= 1000) or key in seen:
                continue
            if not e.name and e.kind != "field":
                continue
            seen.add(key)
            lines.append(f"{e.kind} “{e.name[:70]}” x={x} y={y}")
        if not lines:
            return "This app doesn't expose its controls. Go by the picture."
        return "\n".join(lines[:150])

    def do_point_out(self, x, y, note: str, shape: str = "circle") -> str:
        self.face.mark(*self._point(x, y), shape, note[:120])
        return "Shown on screen for a few seconds."

    def do_wait(self, seconds: float) -> str:
        self._sleep(max(0.2, min(float(seconds), 10)))
        return "Waited."
