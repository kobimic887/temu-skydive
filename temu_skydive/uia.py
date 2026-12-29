"""Reads real buttons and fields through Windows UI Automation, so clicks land on things, not guesses."""

from __future__ import annotations

import difflib
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass

KINDS = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "field", 50005: "link", 50007: "list item",
    50011: "menu item", 50013: "radio", 50015: "slider", 50019: "tab", 50024: "tree item", 50030: "document",
    50031: "split button",
}  # fmt: skip


@dataclass(frozen=True)
class Element:
    name: str
    kind: str
    left: int
    top: int
    right: int
    bottom: int
    password: bool = False

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def distance(self, x: int, y: int) -> float:
        dx = max(self.left - x, 0, x - self.right)
        dy = max(self.top - y, 0, y - self.bottom)
        return (dx * dx + dy * dy) ** 0.5


PRESSABLE = {"button", "checkbox", "combobox", "link", "list item", "menu item", "radio", "tab", "tree item", "split button"}
NOTHING = Element("", "", 0, 0, 0, 0)
_FILLER = {"the", "a", "an", "button", "icon", "link", "tab", "field", "box", "menu", "item", "in", "on", "of", "to"}


def similarity(target: str, name: str) -> float:
    a = [t for t in re.findall(r"\w+", target.lower()) if t not in _FILLER]
    b = [t for t in re.findall(r"\w+", name.lower()) if t not in _FILLER]
    if not a or not b:
        return 0.0
    overlap = len(set(a) & set(b)) / min(len(set(a)), len(set(b)))
    ratio = difflib.SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    return max(ratio, overlap * 0.9 if len(b) <= len(a) * 3 else overlap * 0.5)


def snap(elements: list[Element], target: str, x: int, y: int, reach: float = 90) -> Element | None:
    """The element the model most likely means: name matches and it is at or near the point."""
    best, best_score = None, 0.0
    for e in elements:
        d = e.distance(x, y)
        if d > reach or e.kind == "document":
            continue
        s = similarity(target, e.name)
        if s < 0.6:
            continue
        score = s - 0.5 * d / reach
        if score > best_score:
            best, best_score = e, score
    return best


class Reader:
    """COM lives on one thread. A hung app costs a timeout, never the whole assistant."""

    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="uia", initializer=self._init)
        self._busy: Future | None = None

    def _init(self) -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U

        self.uia = uia = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
        uia.ConnectionTimeout = 1500
        uia.TransactionTimeout = 1500
        uia.AutoSetFocus = False  # or every press first tries to bring its window forward, for two seconds
        cond = uia.CreatePropertyCondition(30003, 50000)
        for kind in list(KINDS)[1:]:
            cond = uia.CreateOrCondition(cond, uia.CreatePropertyCondition(30003, kind))
        self.cond = uia.CreateAndCondition(cond, uia.CreatePropertyCondition(30022, False))
        self.cache = uia.CreateCacheRequest()
        for prop in (30001, 30003, 30005, 30019):  # rect, kind, name, is password
            self.cache.AddProperty(prop)

    def _run(self, fn, *args, timeout: float, default):
        if self._busy and not self._busy.done():
            return default
        self._busy = self._pool.submit(fn, *args)
        try:
            return self._busy.result(timeout)
        except (FutureTimeout, Exception):  # noqa: B014 - COM raises anything; pixels still work without UIA
            return default

    @staticmethod
    def _element(e) -> Element:
        r = e.CachedBoundingRectangle
        kind = KINDS.get(e.CachedControlType, "other")
        name = " ".join((e.CachedName or "").split())
        return Element(name, kind, r.left, r.top, r.right, r.bottom, bool(e.CachedIsPassword))

    def _list(self, hwnd: int) -> list[Element]:
        found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(4, self.cond, self.cache)
        out = [self._element(found.GetElement(i)) for i in range(min(found.Length, 1500))]
        return [e for e in out if e.right > e.left and e.bottom > e.top]

    def _at(self, x: int, y: int) -> Element:
        from ctypes.wintypes import POINT

        return self._element(self.uia.ElementFromPointBuildCache(POINT(x, y), self.cache))

    def elements(self, hwnd: int, timeout: float = 1.5) -> list[Element]:
        return self._run(self._list, hwnd, timeout=timeout, default=[])

    def at(self, x: int, y: int) -> Element:
        return self._run(self._at, x, y, timeout=0.6, default=NOTHING)

    def focused(self) -> Element:
        fn = lambda: self._element(self.uia.GetFocusedElementBuildCache(self.cache))  # noqa: E731
        return self._run(fn, timeout=0.6, default=NOTHING)

    # --- acting without the mouse ---

    def _live(self, hwnd: int, e: Element):
        """The same control again: right name and kind, and about where it was."""
        found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(4, self.cond, self.cache)
        best, near = None, 60.0
        for i in range(min(found.Length, 1500)):
            x = found.GetElement(i)
            seen = self._element(x)
            if (seen.name, seen.kind) == (e.name, e.kind) and (far := abs(seen.left - e.left) + abs(seen.top - e.top)) < near:
                best, near = x, far
        return best

    def _pattern(self, e, name: str):
        from comtypes.gen import UIAutomationClient as U

        number, kind = {
            "Invoke": (10000, U.IUIAutomationInvokePattern), "Value": (10002, U.IUIAutomationValuePattern),
            "Expand": (10005, U.IUIAutomationExpandCollapsePattern),
            "Select": (10010, U.IUIAutomationSelectionItemPattern), "Toggle": (10015, U.IUIAutomationTogglePattern),
            "Scroll": (10004, U.IUIAutomationScrollPattern), "Legacy": (10018, U.IUIAutomationLegacyIAccessiblePattern),
        }[name]  # fmt: skip
        found = e.GetCurrentPattern(number)
        return found.QueryInterface(kind) if found else None

    def _press(self, hwnd: int, e: Element, twice: bool) -> bool:
        live = self._live(hwnd, e)
        if not live:
            return False
        rows = e.kind in ("list item", "tree item")
        # Invoking a file opens it, which is what a double click does. One click only selects.
        order = ["Invoke"] if twice else ["Select", "Invoke"] if rows else ["Invoke", "Toggle", "Select", "Expand"]
        for name in order:
            if p := self._pattern(live, name):
                if name == "Expand" and p.CurrentExpandCollapseState == 1:
                    p.Collapse()
                else:
                    getattr(p, name)()
                return True
        return False

    def press(self, hwnd: int, e: Element, twice: bool = False) -> bool:
        """Press a control directly. False only if nothing happened, so the mouse may be used instead."""
        if e.kind not in PRESSABLE or (twice and e.kind not in ("list item", "tree item")):
            return False
        if self._busy and not self._busy.done():
            return False
        self._busy = self._pool.submit(self._press, hwnd, e, twice)
        try:
            return self._busy.result(2)
        except FutureTimeout:
            return True  # some apps answer only once the window they opened is closed
        except Exception:  # noqa: BLE001 - COM raises anything
            return False

    def _focus_on(self, hwnd: int, e: Element) -> bool:
        live = self._live(hwnd, e)
        if live:
            live.SetFocus()
        return bool(live)

    def focus_on(self, hwnd: int, e: Element) -> bool:
        return self._run(self._focus_on, hwnd, e, timeout=1.5, default=False)

    def _settle(self, live) -> bool:
        """The caret goes there, but unlike SetFocus the window stays where it is."""
        for turn in range(20 if not live.CurrentHasKeyboardFocus else 0):
            if turn % 5 == 0:
                if not (old := self._pattern(live, "Legacy")):
                    return False
                old.Select(1)
            time.sleep(0.1)
            if live.CurrentHasKeyboardFocus:
                time.sleep(0.1)
                break
        return bool(live.CurrentHasKeyboardFocus)

    def _focus_in(self, hwnd: int, want: Element | None) -> Element:
        if want and not ((live := self._live(hwnd, want)) and self._settle(live)):
            return NOTHING
        cond = self.uia.CreatePropertyCondition(30008, True)  # has the keyboard focus
        found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(4, cond, self.cache)
        return self._element(found.GetElement(found.Length - 1)) if found.Length else NOTHING  # the innermost one

    def focus_in(self, hwnd: int, want: Element | None = None) -> Element:
        """What keys would reach in a window that isn't active, after moving there first if asked."""
        return self._run(self._focus_in, hwnd, want, timeout=4, default=NOTHING)

    def _scroll(self, hwnd: int, x: int, y: int, direction: str, pages: int, inner: bool) -> str:
        across = direction in ("left", "right")
        cond = self.uia.CreatePropertyCondition(30034, True)  # can scroll
        found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(7, cond, self.cache)
        size = lambda e: (e.right - e.left) * (e.bottom - e.top)  # noqa: E731
        spots = [(size(seen), i) for i in range(min(found.Length, 200)) if (seen := self._element(found.GetElement(i))).contains(x, y)
                 and not (inner and seen.kind == "document")]
        for _, i in sorted(spots):  # the innermost list under the point, as with a wheel
            p = self._pattern(found.GetElement(i), "Scroll")
            if not p or not (p.CurrentHorizontallyScrollable if across else p.CurrentVerticallyScrollable):
                continue
            where = lambda p=p: p.CurrentHorizontalScrollPercent if across else p.CurrentVerticalScrollPercent  # noqa: E731
            before, step = where(), 3 if direction in ("down", "right") else 0
            for _ in range(pages):
                p.Scroll(*((step, 2) if across else (2, step)))
                time.sleep(0.05)
            for _ in range(10):
                if abs(where() - before) > 0.01:
                    return "yes"
                time.sleep(0.1)
            return "end" if (before > 99 if step else before < 1) else "no"
        return "no"

    def scroll(self, hwnd: int, x: int, y: int, direction: str, pages: int, inner: bool = False) -> str:
        """Without the wheel: 'yes', 'end' (it can't go further) or 'no'. inner: only a list or pane, not the whole page."""
        return self._run(self._scroll, hwnd, x, y, direction, pages, inner, timeout=4, default="no")

    def _write(self, hwnd: int, e: Element, text: str, post) -> str:
        live = self._live(hwnd, e)
        box = live and self._pattern(live, "Value")
        if not box or box.CurrentIsReadOnly or live.CurrentIsPassword:
            return "no"
        before = box.CurrentValue or ""
        if post:  # web pages only notice real typing
            there = bool(live.CurrentHasKeyboardFocus)  # then the caret is already where they or we left it
            if not self._settle(live):
                return "no"  # it would end up somewhere else
            post(hwnd, text, not there and bool(before))
        else:
            box.SetValue(before + text)
        squeeze = lambda t: re.sub(r"\s+", "", t or "")  # noqa: E731
        now = before
        for _ in range(30):  # a covered window may be slow to tell
            time.sleep(0.1)
            now = box.CurrentValue or ""
            if squeeze(now).count(squeeze(text)) > squeeze(before).count(squeeze(text)):
                return "yes"
        return "no" if now == before and not post else "unsure"

    def write(self, hwnd: int, e: Element, text: str, post=None) -> str:
        """Type into a field of a window that isn't active: 'yes', 'no' (surely nothing was typed) or 'unsure'."""
        return self._run(self._write, hwnd, e, text, post, timeout=6, default="unsure")
