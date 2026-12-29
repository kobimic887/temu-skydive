"""The hands. Every tool call from either brain goes through Hands.run, one at a time."""

from __future__ import annotations

import difflib
import json
import subprocess
import threading
import time
import webbrowser
from typing import Protocol

from . import apps, guard, skills, uia, win
from .config import log_action
from .screen import Frame

APPROVAL_SECONDS = 30
TAKEOVER_SECONDS = 120
GRABBED = 40  # pixels the user moves the mouse before it counts as taking over
TAKEN = ("the user took the mouse, so this was stopped. Do nothing more on the screen. Say in a few words that you "
         "stopped, and go on only when they ask.")  # fmt: skip
HANDS_ON = {"click", "type_text", "press_keys", "scroll", "drag", "open_app", "open_url"}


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
    def covers(self, x: int, y: int) -> bool: ...
    def sound(self, what: str, on: bool) -> None: ...


def _p(kind: str, text: str, **extra) -> dict:
    return {"type": kind, "description": text, **extra}


_X = _p("number", "Horizontal position, 0 (left) to 1000 (right)")
_Y = _p("number", "Vertical position, 0 (top) to 1000 (bottom)")


def _tool(name: str, text: str, required: list[str], /, **props) -> dict:
    schema = {"type": "object", "properties": props, "required": required}
    return {"name": name, "description": text, "parameters": schema}


TOOLS = [
    _tool("click", "Click something on screen.", ["target", "x", "y"],
          target=_p("string", "The visible label or a short description of what you click, e.g. 'Save button'"),
          x=_X, y=_Y, button=_p("string", "Default left", enum=["left", "right"]),
          count=_p("integer", "2 for a double click. Default 1")),
    _tool("type_text", "Type into whatever has keyboard focus. Click the field first. Does not press Enter.",
          ["text"], text=_p("string", "Text to type")),
    _tool("press_keys", "Press one key or shortcut, e.g. 'enter', 'ctrl+t', 'alt+tab', 'playpause', 'volumeup'.", ["keys"],
          keys=_p("string", "Keys joined with +"), times=_p("integer", "Repeat count, default 1. One volume press is 2%"),
          sends=_p("boolean", "True if this sends a message, submits, buys or deletes something")),
    _tool("scroll", "Scroll at a point.", ["direction", "x", "y"],
          direction=_p("string", "Where to go", enum=["up", "down", "left", "right"]),
          amount=_p("integer", "Wheel notches, 1-20. Default 5"), x=_X, y=_Y),
    _tool("drag", "Drag from one point to another.", ["x1", "y1", "x2", "y2"], x1=_X, y1=_Y, x2=_X, y2=_Y),
    _tool("open_app", "Open an installed app from the Start menu.", ["name"], name=_p("string", "App name")),
    _tool("open_url", "Open a web page in front of the user. Only when they ask to open or see a page, never to look something up.", ["url"],
          url=_p("string", "Full http or https address")),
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
        self._expected_cursor = win.cursor_pos()
        self._user_moved = 0.0
        self._anchor = self._expected_cursor  # where the pointer was when we last had it
        self._acting = False  # inside an action that uses the mouse, keyboard or windows
        self._acted = -100.0  # when the last such action ended
        self._calm_until = 0.0
        self._taken = False  # the user grabbed the mouse; hands off until they ask for something
        self._typed = ""
        self._apps: dict[str, str] = {}
        self._screen: int | None = None  # a monitor the user pinned, or None to follow the active window

    # --- called by the watcher and the UI ---

    def watch(self) -> None:
        """Call often. Notices the user's mouse and remembers which window they work in."""
        pos = win.cursor_pos()
        now = time.monotonic()
        working = self._acting or now - self._acted < 5
        if not working or self.asking or now < self._calm_until or now - win.last_injected < 0.15 or self.face.covers(*pos):
            self._anchor = pos
        elif abs(pos[0] - self._anchor[0]) + abs(pos[1] - self._anchor[1]) > GRABBED:
            self._taken = True
        ex, ey = self._expected_cursor
        if abs(pos[0] - ex) + abs(pos[1] - ey) > 8:
            self._expected_cursor = pos
            if time.monotonic() - win.last_injected > 0.15 and not self.face.covers(*pos):
                self._user_moved = time.monotonic()
        hwnd = win.foreground()
        if hwnd and not win.is_ours(hwnd):
            self._target_window = hwnd

    def answer(self, yes: bool) -> None:
        self._answer = yes
        self._answered.set()

    def halt(self) -> None:
        self.stop.set()
        self.answer(False)

    def reset(self) -> None:
        self.stop.clear()
        self.go_on()
        self._typed = ""
        self._wants_screen = self._screen_until = 0.0
        self._screen = None

    def go_on(self) -> None:
        """The user asked for something, so it may use the mouse again."""
        self._taken = False

    def installed(self, name: str) -> bool:
        return name.lower().strip() in {n.lower() for n in self._apps}

    def view_rect(self) -> tuple[int, int, int, int]:
        """The monitor to capture: the one the user pinned, or the one with their active window."""
        mons = win.monitors()
        if self._screen is not None and mons:
            return mons[self._screen % len(mons)]
        return win.monitor_rect(self.window)

    @property
    def window(self) -> int:
        hwnd = win.foreground()
        return hwnd if hwnd and not win.is_ours(hwnd) else self._target_window

    @property
    def wants_yes(self) -> bool:
        return time.monotonic() - self._wants_screen < 20 and self._wants_screen > 0

    def heard(self, text: str, name: str = "") -> None:
        """Every request the user speaks or types. Only their own yes lets it interrupt a full-screen app."""
        self.go_on()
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
                self._acting = name in HANDS_ON and not self._media(args or {})
                self._check()
                if self._acting:
                    self._respect_game()
                result = {"ok": True, "result": fn(**(args or {}))}
            except Stopped:
                result = {"ok": False, "result": "The user pressed stop. Do nothing more."}
            except (Refused, ValueError, OSError) as e:
                result = {"ok": False, "result": f"NOT done: {e}"}
            except TypeError:
                result = {"ok": False, "result": f"NOT done: wrong arguments for {name}."}
            finally:
                self.busy = False
                if self._acting:
                    self._acting, self._acted = False, time.monotonic()
                self.face.pass_through(False)
            log_action(name, args or {}, str(result["result"])[:300])
            if not self.stop.is_set():
                result["active_window"] = win.title_of(self.window)[:120]
            return result

    def _check(self) -> None:
        if self.stop.is_set():
            raise Stopped
        if self._acting and self._taken:
            raise Refused(TAKEN)

    def _sleep(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise Stopped
        self._check()

    @staticmethod
    def _media(args: dict) -> bool:
        """Volume and music keys don't take focus, so they are fine at any time."""
        try:
            return bool(args.get("keys")) and set(win.parse_keys(str(args["keys"]))) <= win.MEDIA
        except ValueError:
            return False

    def _respect_game(self) -> None:
        """Never pull the user out of a full-screen game or video unless they said yes to that."""
        if not win.fullscreen(self.window):
            return
        waited = time.monotonic() + 1.2  # their yes may still be on its way from the microphone
        while self._wants_screen and time.monotonic() < waited:
            self._sleep(0.05)
        if time.monotonic() < self._screen_until:
            self._screen_until = time.monotonic() + TAKEOVER_SECONDS
            return
        self._wants_screen = time.monotonic()
        raise Refused(
            "the user is in a full-screen game or video, and this would pull them out of it. Nothing was touched. "
            "If a background lookup can answer, use that. Otherwise ask in one short sentence if you may take over "
            "the screen, then wait for a yes."
        )

    def _ready(self) -> int:
        """Wait out the user's own mouse use, then make sure input goes to their app and not our panel."""
        if time.monotonic() - self._user_moved < 0.8:
            deadline = time.monotonic() + 8
            while time.monotonic() - self._user_moved < 0.8:
                if time.monotonic() > deadline:
                    raise Refused("the user is using the mouse. Wait for them to finish or ask.")
                self._sleep(0.05)
            raise Refused("the user just moved the mouse, so the screen may have changed. Look again, then retry.")
        hwnd = win.foreground()
        if not hwnd or win.is_ours(hwnd):
            win.focus(self._target_window)
            hwnd = win.foreground()
            if win.is_ours(hwnd):
                raise Refused("no app window is active. Click the window you need first.")
        if win.outranks_us(hwnd):
            raise Refused("this window runs as administrator and Windows blocks control of it. Tell the user.")
        return hwnd

    def _point(self, x, y) -> tuple[int, int]:
        if self.frame is None:
            raise Refused("no screen picture yet, try again in a second.")
        return self.frame.to_pixels(float(x), float(y))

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
        self._calm_until = time.monotonic() + 1.5
        self._check()
        yes = self._answer
        self._user_moved = 0.0  # they had to move the mouse to answer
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
        hit = self.reader.at(x, y)
        if hit.name and hit.kind not in ("document", "other") and uia.similarity(target, hit.name) >= 0.6:
            return hit
        return uia.snap(self.reader.elements(hwnd, 1.0), target, x, y)

    def do_click(self, target: str, x, y, button: str = "left", count: int = 1) -> str:
        if button not in ("left", "right"):
            raise ValueError("button must be left or right")
        hwnd = self._ready()
        px, py = self._point(x, y)
        self.face.pass_through(True)  # look at, and click, what is behind our own panel
        found = self._find(hwnd, target, px, py)
        if found and not found.contains(px, py):
            px, py = found.center
        # Judge what is really under the pointer, whatever the model calls it.
        under = found or self.reader.at(px, py)
        label = under.name if under.kind != "document" else ""
        title = win.title_of(hwnd)
        reason = guard.click_reason(target, label, title) if button == "left" else None
        self._go(px, py)
        if reason:
            before = self.reader.at(px, py).name
            what = f"Click “{(label or target)[:80]}”"
            self._approve(what, self._context(title), reason)
            if win.foreground() != hwnd:
                win.focus(hwnd)
            now = self.reader.at(px, py).name
            if win.foreground() != hwnd or win.title_of(hwnd) != title or now != before:
                raise Refused("the screen changed while waiting for approval. Look again and ask again.")
        self._check()
        win.move_to(px, py)
        self._expected_cursor = (px, py)
        time.sleep(0.03)
        win.click(button, max(1, min(int(count), 3)))
        self.face.pulse()
        self._sleep(0.3)
        return f"Clicked {under.kind} “{label[:80]}”." if label else f"Clicked at the point you gave for “{target}”."

    def _context(self, title: str) -> str:
        typed = f"\nText: “{self._typed[-400:]}”" if self._typed else ""
        return f"In: {title[:100] or 'the active window'}{typed}"

    def do_type_text(self, text: str) -> str:
        hwnd = self._ready()
        focus = self.reader.focused()
        if refusal := guard.text_refusal(text, focus.password):
            raise Refused(refusal)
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
        if set(names) <= win.MEDIA:
            for _ in range(max(1, min(int(times), 50))):
                self._check()
                win.press(names)
            return f"Pressed {'+'.join(names)}."
        hwnd = self._ready()
        focus = self.reader.focused()
        process, title = win.process_of(hwnd), win.title_of(hwnd)
        reason = guard.keys_reason(set(names), process, title, focus.name, focus.kind, str(sends).lower() == "true")
        times = max(1, min(int(times), 30))
        if reason:
            times = 1
            self._approve(f"Press {'+'.join(names).title()}", self._context(title), reason)
            if win.foreground() != hwnd:
                win.focus(hwnd)
            if win.foreground() != hwnd or self.reader.focused().name != focus.name:
                raise Refused("the screen changed while waiting for approval. Look again and ask again.")
        for _ in range(times):
            self._check()
            win.press(names)
            time.sleep(0.03)
        if "enter" in names or "delete" in names:
            self._typed = ""
        self._sleep(0.3)
        return f"Pressed {'+'.join(names)}" + (f" {times} times." if times > 1 else ".")

    def do_scroll(self, direction: str, x, y, amount: int = 5) -> str:
        dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
        self._ready()
        px, py = self._point(x, y)
        n = max(1, min(int(amount), 20))
        self._go(px, py)
        self.face.pass_through(True)
        win.move_to(px, py)
        self._expected_cursor = (px, py)
        for _ in range(n):
            self._check()
            win.wheel(dx, dy)
            time.sleep(0.015)
        self._sleep(0.25)
        return f"Scrolled {direction}."

    def do_drag(self, x1, y1, x2, y2) -> str:
        hwnd = self._ready()
        a, b = self._point(x1, y1), self._point(x2, y2)
        drop = self.reader.at(*b)
        self._go(*a)
        if guard.RISKY.search(drop.name) or "recycle bin" in drop.name.lower() or "סל המיחזור" in drop.name:
            self._approve(f"Drag onto “{drop.name[:80]}”", self._context(win.title_of(hwnd)), "this may delete it")
        self.face.pass_through(True)
        self.face.glide(*b, 400)
        win.drag(*a, *b)
        self._expected_cursor = b
        self._sleep(0.3)
        return "Dragged."

    def do_open_url(self, url: str) -> str:
        if not url.lower().startswith(("http://", "https://")):
            raise Refused("only http and https addresses can be opened.")
        before = self.window, win.title_of(self.window)
        webbrowser.open(url)
        return "Page opened." if self._changed(before, 6) else "Asked the browser to open it; nothing visible yet."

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

    def do_open_app(self, name: str) -> str:
        if not self._apps:
            self.load_apps()
        app = self.match_app(name)
        if not app:
            near = difflib.get_close_matches(name, list(self._apps), 5, 0.3)
            raise Refused(f"no installed app matches “{name}”. Closest: {', '.join(near) or 'none'}.")
        if guard.RISKY.search(app) and not guard.RISKY.search(name):
            raise Refused(f"the closest match is “{app}”, which is not what was asked.")
        before = self.window, win.title_of(self.window)
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{self._apps[app]}"])
        if self._changed(before, 8):
            return f"Opened {app}."
        return f"Started {app}, but no new window has appeared yet."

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

    def do_read_window(self) -> str:
        if self.frame is None:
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
