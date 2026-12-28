"""Reads real buttons and fields through Windows UI Automation, so clicks land on things, not guesses."""

from __future__ import annotations

import difflib
import re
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
