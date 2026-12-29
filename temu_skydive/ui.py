"""The HUD bar at the centre of the screen, the assistant's own cursor, on-screen marks and settings."""

from __future__ import annotations

import io
import math
import queue
import threading
import time
import wave
import webbrowser
import winsound

from PySide6.QtCore import QEasingCurve, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QAction, QColor, QFont, QGuiApplication, QIcon, QKeySequence, QLinearGradient, QPainter,
    QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit,
    QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget,
)  # fmt: skip

from . import __version__, apps, config, owner, update, win
from .actions import Hands
from .skills import Memory, Skills
from .audio import OUT_RATE, Audio, devices
from .voices import windows_voice
from .wake import usable

INK, SOFT, SKY, PAPER, ORANGE = "#12263a", "#587086", "#2b8ae2", "#f8fbfe", "#ea580c"
VIOLET, CYAN = "#7b5cff", "#15c6d4"
EDGE, TXT, TXT2 = "#2b3342", "#eef2f8", "#9fabbd"
NEON, NEON2, NEON_DK = "#35d6ff", "#a9f0ff", "#0c88b4"  # the electric-blue HUD outline, from bright to dim
GLOW = 16  # a transparent margin around the bar so the neon glow is not clipped
NECK = 12  # height of the angled join between the bar and the message window
MAXMSG = 220  # the message panel grows with the reply, then scrolls once it passes this
# The orb's colour for each state. A second, lighter tint gives it depth.
ORB = {
    "off": (SOFT, "#9fb4c6"), "asleep": (SOFT, "#9fb4c6"), "connecting": (SKY, "#7ac0ff"),
    "listening": (SKY, "#7ac0ff"), "thinking": (VIOLET, "#b4a5ff"), "searching": (VIOLET, "#b4a5ff"),
    "speaking": (CYAN, "#8fe9f2"), "acting": (ORANGE, "#ffb37a"), "asking": (ORANGE, "#ffb37a"),
}
TOPMOST = (
    Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
    | Qt.WindowType.NoDropShadowWindowHint
)  # fmt: skip
STATES = {
    "off": "Ready",
    "connecting": "Connecting…",
    "listening": "Listening",
    "asleep": "Asleep",
    "thinking": "Thinking…",
    "speaking": "Speaking",
    "acting": "Working…",
    "searching": "Looking it up…",
    "asking": "Waiting for your OK",
}
STYLE = f"""
#bar {{ background: transparent; }}
QLabel {{ color: {TXT}; background: transparent; }}
#state {{ color: {NEON2}; font-weight: 700; font-size: 8.5pt; letter-spacing: 1.5px; }}
#you {{ color: {TXT2}; }}
#it {{ color: #ffffff; }}
#problem {{ color: #ff9f7a; }}
QScrollArea {{ background: transparent; border: none; }}
#scrollbody {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 7px; margin: 1px; }}
QScrollBar::handle:vertical {{ background: {NEON_DK}; border-radius: 3px; min-height: 26px; }}
QScrollBar::handle:vertical:hover {{ background: {NEON}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QLineEdit#ask {{ background: rgba(255,255,255,0.05); color: {TXT}; border: 1px solid {NEON_DK};
  border-radius: 12px; padding: 8px 13px; selection-background-color: {NEON}; }}
QLineEdit#ask:focus {{ border-color: {NEON}; background: rgba(53,214,255,0.08); }}
QToolButton {{ border: none; border-radius: 10px; color: {NEON2}; padding: 6px;
  font-family: "Segoe Fluent Icons","Segoe MDL2 Assets"; font-size: 15px; background: transparent; }}
QToolButton:hover {{ background: rgba(53,214,255,0.18); }}
QToolButton:focus {{ border: 1px solid {NEON}; }}
QToolButton:checked {{ color: #ffb37a; background: rgba(234,88,12,0.26); }}
#review {{ background: rgba(234,88,12,0.12); border: 1px solid #7c451f; border-radius: 14px; }}
#review QLabel {{ color: #ffdcc6; }}
#reviewTitle {{ font-weight: 700; color: #ffe9da; }}
QPushButton {{ border-radius: 11px; padding: 7px 15px; font-weight: 600; color: {TXT};
  background: rgba(53,214,255,0.12); border: 1px solid {NEON_DK}; }}
QPushButton:hover {{ background: rgba(53,214,255,0.22); }}
QPushButton:focus {{ border: 1px solid {NEON}; }}
QPushButton#go {{ background: {ORANGE}; color: white; border: none; }}
QPushButton#go:hover {{ background: #c94a08; }}
"""

# The windows are light, and would otherwise inherit the bar's pale text.
DIALOG = f"""
QDialog {{ background: {PAPER}; }}
QLabel, QCheckBox {{ color: {INK}; }}
QCheckBox:disabled {{ color: {SOFT}; }}
QPushButton {{ color: {INK}; background: white; border: 1px solid #b9cbdc; border-radius: 8px; padding: 6px 14px; }}
QPushButton:hover {{ background: #e6f1fb; }}
QPushButton:focus {{ border: 1px solid {SKY}; }}
QPushButton:disabled {{ color: {SOFT}; background: #eef3f8; }}
"""

def draw_chute(p: QPainter, box: QRectF, color: str, sway: float = 0.0, puff: float = 1.0) -> None:
    """The mark: a parachute. puff 0 is packed, 1 is open."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(box.center().x(), box.top())
    p.rotate(sway)
    w, h = box.width() / 2 * (0.5 + 0.5 * puff), box.height()
    top = QPainterPath(QPointF(-w, h * 0.46))
    top.cubicTo(-w, -h * 0.13, w, -h * 0.13, w, h * 0.46)
    for a, b in ((w, w / 3), (w / 3, -w / 3), (-w / 3, -w)):
        top.quadTo((a + b) / 2, h * 0.33, b, h * 0.46)
    p.setPen(QPen(QColor(color), max(1.0, h / 24)))
    for x in (-w, -w / 3, w / 3, w):
        p.drawLine(QPointF(x, h * 0.45), QPointF(0, h * 0.86))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(top)
    p.drawEllipse(QPointF(0, h * 0.9), h * 0.09, h * 0.09)
    p.restore()


def app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw_chute(p, QRectF(4, 4, 56, 56), ORANGE)
    p.end()
    return QIcon(pm)


def to_qt(x: int, y: int) -> QPoint:
    """Physical pixels to Qt's scaled coordinates. Qt keeps each screen's physical origin."""
    for s in QGuiApplication.screens():
        g, r = s.geometry(), s.devicePixelRatio()
        if g.x() <= x < g.x() + g.width() * r and g.y() <= y < g.y() + g.height() * r:
            return QPoint(round(g.x() + (x - g.x()) / r), round(g.y() + (y - g.y()) / r))
    return QPoint(x, y)


class Ghost(QWidget):
    """Base for things drawn over the desktop that nobody can click, capture or focus."""

    def __init__(self) -> None:
        super().__init__(None, TOPMOST | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        win.hide_from_capture(int(self.winId()))


class Cursor(Ghost):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(84, 84)
        self._ring = 0.0
        self._move = QVariantAnimation(self, easingCurve=QEasingCurve(QEasingCurve.Type.InOutCubic))
        self._move.valueChanged.connect(lambda p: self.move(p - QPoint(42, 42)))
        self._pulse = QVariantAnimation(self, startValue=1.0, endValue=0.0, duration=380)
        self._pulse.valueChanged.connect(self._set_ring)
        self._hide = QTimer(self, singleShot=True, interval=5000)
        self._hide.timeout.connect(self.hide)

    def _set_ring(self, v: float) -> None:
        self._ring = v
        self.update()

    def glide(self, x: int, y: int, ms: int) -> None:
        end = to_qt(x, y)
        start = self.pos() + QPoint(42, 42) if self.isVisible() else to_qt(*win.cursor_pos())
        self._move.stop()
        self._move.setStartValue(start)
        self._move.setEndValue(end)
        self._move.setDuration(ms)
        self.show()
        self._move.start()
        self._hide.start()

    def pulse(self) -> None:
        self._pulse.stop()
        self._pulse.start()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._ring:
            c = QColor(ORANGE)
            c.setAlphaF(self._ring)
            p.setPen(QPen(c, 3))
            r = 10 + 28 * (1 - self._ring)
            p.drawEllipse(QPointF(42, 42), r, r)
        arrow = QPainterPath(QPointF(42, 42))
        for x, y in ((42, 64), (47.5, 59), (51.5, 67.5), (55.5, 65.7), (51.6, 57.4), (59, 57)):
            arrow.lineTo(x, y)
        arrow.closeSubpath()
        p.setPen(QPen(QColor("white"), 2.2, j=Qt.PenJoinStyle.RoundJoin))
        p.setBrush(QColor(ORANGE))
        p.drawPath(arrow)


class Mark(Ghost):
    def __init__(self, x: int, y: int, shape: str, note: str) -> None:
        super().__init__()
        self.shape, self.note = shape, note
        self.setFont(QFont("Segoe UI", 11, QFont.Weight.DemiBold))
        self.text = self.fontMetrics().boundingRect(QRect(0, 0, 260, 400), Qt.TextFlag.TextWordWrap, note)
        width, height = max(140, self.text.width() + 34), 128 + self.text.height() + 22
        at = to_qt(x, y)
        screen = (QGuiApplication.screenAt(at) or QGuiApplication.primaryScreen()).geometry()
        self.below = at.y() + height - 64 < screen.bottom()
        left = max(screen.left(), min(at.x() - width // 2, screen.right() - width))
        self.setGeometry(left, at.y() - 64 if self.below else at.y() + 64 - height, width, height)
        self.spot = QPointF(at - self.pos())
        self.show()
        QTimer.singleShot(7000, self.close)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(ORANGE), 4, c=Qt.PenCapStyle.RoundCap))
        way = 1 if self.below else -1
        if self.shape == "arrow":
            tail = self.spot + QPointF(0, 58 * way)
            p.drawLine(tail, self.spot + QPointF(0, 6 * way))
            for dx in (-12, 12):
                p.drawLine(self.spot + QPointF(0, 6 * way), self.spot + QPointF(dx, 20 * way))
        else:
            p.drawEllipse(self.spot, 44, 44)
        box = QRectF(0, 0, self.text.width() + 28, self.text.height() + 16)
        box.moveCenter(QPointF(self.width() / 2, 0))
        box.moveTop(self.spot.y() + 62) if self.below else box.moveBottom(self.spot.y() - 62)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(INK))
        p.drawRoundedRect(box, 10, 10)
        p.setPen(QColor("white"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.note)


def tint(color, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


class Orb(QWidget):
    """A Siri-style bubble. It breathes, swells with your voice, and ripples while it talks."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(54, 54)
        self.state, self.level, self._shown = "off", 0.0, 0.0
        self._timer = QTimer(self, interval=30)
        self._timer.timeout.connect(self._tick)

    def set_state(self, state: str) -> None:
        self.state = state
        self._timer.stop() if state == "off" else self._timer.start()
        if state == "off":
            self._shown = 0.0
        self.update()

    def _tick(self) -> None:
        if self.state == "asleep":
            goal = 0.08
        elif self.state == "listening":
            goal = 0.30 + 0.70 * min(1.0, self.level * 1.7)  # grows with your voice
        elif self.state == "speaking":
            goal = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(time.monotonic() * 7.5))  # pulses as it talks
        else:
            goal = 0.6
        self._shown += (goal - self._shown) * 0.22
        self.update()

    def _blob(self, c: QPointF, r: float, amp: float, t: float) -> QPainterPath:
        """A near-circle whose edge wobbles a little, so it looks alive rather than drawn."""
        path = QPainterPath()
        for i in range(49):
            a = i / 48 * 2 * math.pi
            rr = r * (1 + amp * (0.6 * math.sin(3 * a + t * 1.3) + 0.4 * math.sin(2 * a - t * 0.9)))
            pt = c + QPointF(rr * math.cos(a), rr * math.sin(a))
            path.lineTo(pt) if i else path.moveTo(pt)
        path.closeSubpath()
        return path

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        edge = min(self.width(), self.height()) / 2
        main, light = (QColor(x) for x in ORB.get(self.state, (SKY, "#7ac0ff")))
        t = time.monotonic()
        busy = self.state in ("thinking", "acting", "searching", "speaking", "connecting")
        r = edge * (0.40 + 0.34 * self._shown)  # the orb swells with your voice and while it talks

        # Soft glow halo behind it.
        halo = QRadialGradient(c, edge)
        for stop, alpha in ((0.0, 150), (0.55, 55), (1.0, 0)):
            halo.setColorAt(stop, tint(main, alpha))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(c, edge, edge)

        # Ripples spreading outward while it listens or speaks.
        if self.state in ("listening", "speaking"):
            p.setBrush(Qt.BrushStyle.NoBrush)
            for k in (0, 1):
                phase = (t * 0.9 + k * 0.5) % 1.0
                p.setPen(QPen(tint(light, int(90 * (1 - phase))), 2))
                reach = r + phase * (edge - r)
                p.drawEllipse(c, reach, reach)

        # The bubble: a softly wobbling blob, lit from the top for a glassy look.
        p.setPen(Qt.PenStyle.NoPen)
        body = QLinearGradient(c.x(), c.y() - r, c.x(), c.y() + r)
        body.setColorAt(0.0, light)
        body.setColorAt(1.0, main)
        p.setBrush(body)
        p.drawPath(self._blob(c, r, 0.11 if busy else 0.05, t))

        # A bright highlight, up and to the left, so it reads as a sphere.
        spec = QRadialGradient(c + QPointF(-r * 0.32, -r * 0.40), r * 0.9)
        spec.setColorAt(0.0, tint("white", 200))
        spec.setColorAt(1.0, tint("white", 0))
        p.setBrush(spec)
        p.drawEllipse(c + QPointF(-r * 0.30, -r * 0.36), r * 0.46, r * 0.40)


def hud_path(r: QRectF, pod: QRectF) -> QPainterPath:
    """A long, symmetric sci-fi bar: a flat top across the side rails, with a lowered
    central section (the pod) that wraps around `pod`. Every corner is angled."""
    k = 11  # the chamfer that gives each corner its angled, futuristic cut
    cx = r.center().x()
    rail = r.top() + r.height() * 0.46  # the side rails stop here; the pod drops below
    half = max(pod.width() / 2 + 22, 60)
    top, bot, left, right = r.top(), r.bottom(), r.left(), r.right()
    pts = [
        (left + k, top), (right - k, top), (right, top + k), (right, rail - k), (right - k, rail),
        (cx + half + k, rail), (cx + half, rail + k), (cx + half, bot - k), (cx + half - k, bot),
        (cx - half + k, bot), (cx - half, bot - k), (cx - half, rail + k), (cx - half - k, rail),
        (left + k, rail), (left, rail - k), (left, top + k),
    ]  # fmt: skip
    path = QPainterPath(QPointF(*pts[0]))
    for x, y in pts[1:]:
        path.lineTo(x, y)
    path.closeSubpath()
    return path


class HudBar(QFrame):
    """The futuristic bar. It paints a black, neon-outlined console behind its controls,
    with a lowered pod drawn around whatever widget is handed to `center_of`."""

    def __init__(self) -> None:
        super().__init__(objectName="bar")
        self.center_of: QWidget | None = None

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(GLOW, GLOW, -GLOW, -1)
        path = hud_path(r, QRectF(self.center_of.geometry()) if self.center_of else QRectF(0, 0, 120, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0))
        p.drawPath(path)
        # The neon edge, built up from a wide soft glow to a crisp line.
        p.setBrush(Qt.BrushStyle.NoBrush)
        for width, alpha in ((11, 26), (7, 55), (4, 95)):
            p.setPen(QPen(tint(NEON, alpha), width))
            p.drawPath(path)
        p.setPen(QPen(QColor(NEON), 1.4))
        p.drawPath(path)
        # A soft reflection down the top rail.
        sheen = QLinearGradient(0, r.top(), 0, r.top() + r.height() * 0.42)
        sheen.setColorAt(0.0, tint(NEON2, 42))
        sheen.setColorAt(1.0, tint(NEON2, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sheen)
        p.drawPath(path)


class Drop(QFrame):
    """The message window. A neck as wide as the pod joins it to the bar, then it widens."""

    def __init__(self, bar: HudBar) -> None:
        super().__init__(objectName="panel")
        self.bar = bar

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height() - 3
        left, right, cx = 3, w - 3, w / 2
        neck = max(self.bar.center_of.width() / 2 + 22, 60) - 11  # the pod's bottom edge, see hud_path
        s, r = min(NECK, h / 4), min(20, h / 4)
        path = QPainterPath(QPointF(cx - neck, 0))
        for x, y in ((cx - neck - s, s), (left + s, s), (left, 2 * s), (left, h - r)):
            path.lineTo(x, y)
        path.quadTo(left, h, left + r, h)
        path.lineTo(right - r, h)
        path.quadTo(right, h, right, h - r)
        for x, y in ((right, 2 * s), (right - s, s), (cx + neck + s, s), (cx + neck, 0)):
            path.lineTo(x, y)
        p.setBrush(QColor(0, 0, 0, 228))
        p.setPen(QPen(tint(NEON, 38), 5))
        p.drawPath(path)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(tint(NEON, 190), 1.2))
        p.drawPath(path)


class Bridge(QObject):
    """Turns calls from worker threads into Qt signals. Implements both UI and Face."""

    s_status = Signal(str)
    s_caption = Signal(str, str, bool)
    s_problem = Signal(str)
    s_level = Signal(float)
    s_ended = Signal()
    s_glide = Signal(int, int, int)
    s_pulse = Signal()
    s_mark = Signal(int, int, str, str)
    s_ask = Signal(str, str, str, int)
    s_ask_done = Signal()
    s_toggle = Signal()
    s_halt = Signal()
    s_update = Signal(object)
    s_updated = Signal(str)
    s_reminder = Signal(str, bool)
    s_sound = Signal(str, bool)
    s_mute_key = Signal()
    s_apps = Signal(object, str)  # connected apps, or what went wrong
    s_learn = Signal(float, str)  # how much of the voice is learned, and what to say about it

    def __init__(self) -> None:
        super().__init__()
        self.panel_hwnd = 0
        self.status, self.problem = self.s_status.emit, self.s_problem.emit
        self.level, self.ended = self.s_level.emit, self.s_ended.emit
        self.glide, self.pulse, self.mark = self.s_glide.emit, self.s_pulse.emit, self.s_mark.emit
        self.ask, self.ask_done = self.s_ask.emit, self.s_ask_done.emit
        self.sound = self.s_sound.emit

    def caption(self, who: str, text: str, append: bool) -> None:
        self.s_caption.emit(who, text, append)  # emit itself takes no keyword arguments

    def pass_through(self, on: bool) -> None:
        if self.panel_hwnd:
            win.set_click_through(self.panel_hwnd, on)

    def covers(self, x: int, y: int) -> bool:
        r = win.w.RECT()
        return bool(
            self.panel_hwnd and win.user32.IsWindowVisible(self.panel_hwnd)
            and win.user32.GetWindowRect(self.panel_hwnd, win.ctypes.byref(r))
            and r.left <= x < r.right and r.top <= y < r.bottom
        )  # fmt: skip


class Panel(QWidget):
    def __init__(self, bridge: Bridge, hands: Hands, settings: config.Settings, make_brain) -> None:
        super().__init__(None, TOPMOST)
        self.bridge, self.hands, self.settings, self.make_brain = bridge, hands, settings, make_brain
        self.brain = None
        self._drag: QPoint | None = None
        self._deadline = 0.0
        self._news = ""  # "", offer, staging, updating, countdown, done
        self._left = 0
        self._raw = "off"  # the brain's own state; the orb keeps showing "speaking" until the sound ends
        self._until = 0.0  # the message window stays open until then
        self._spoke = self._stale = False  # this reply was heard aloud; what is on show is finished with
        self._drop = -1  # the height the message window has or is moving to
        self._top = 0  # the bar's fixed top, so it stays centred while the panel grows below it
        self.setWindowTitle(config.APP)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.setFont(QFont("Segoe UI", 10))
        self.setFixedWidth(560)
        self._build()
        self.cursor_ = Cursor()
        self.marks: list[Mark] = []
        hwnd = int(self.winId())
        win.hide_from_capture(hwnd)
        bridge.panel_hwnd = hwnd
        for signal, slot in (
            (bridge.s_status, self._status), (bridge.s_caption, self._caption), (bridge.s_problem, self._problem),
            (bridge.s_level, self._level), (bridge.s_ended, self._ended), (bridge.s_glide, self.cursor_.glide),
            (bridge.s_pulse, self.cursor_.pulse), (bridge.s_mark, self._mark), (bridge.s_ask, self._ask),
            (bridge.s_ask_done, self._ask_done), (bridge.s_toggle, self.toggle), (bridge.s_halt, self.stop),
            (bridge.s_update, self._offer), (bridge.s_updated, self._updated),
            (bridge.s_reminder, self._remind), (bridge.s_sound, self._sound),
            (bridge.s_mute_key, self._mute_key),
        ):  # fmt: skip
            signal.connect(slot)
        fail = lambda combo: bridge.problem(f"{combo} is taken by another app. Pick another shortcut in settings.")  # noqa: E731
        self.keys = win.Hotkey(bridge.s_toggle.emit, fail), win.Hotkey(bridge.s_mute_key.emit, fail)
        self._status("off")
        self._place()

    def set_shortcuts(self) -> None:
        for key, combo in zip(self.keys, (self.settings.hotkey, self.settings.mute_key), strict=True):
            key.set(combo)

    def _button(self, icon: str, tip: str, slot, checkable: bool = False) -> QToolButton:
        b = QToolButton(text=icon, toolTip=tip, checkable=checkable)
        b.setAccessibleName(tip)
        (b.toggled if checkable else b.clicked).connect(slot)
        return b

    def _label(self, name: str) -> QLabel:
        label = QLabel(objectName=name, wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        label.hide()
        return label

    def _build(self) -> None:
        # The controls, reused from the old panel so nothing about the behaviour changes.
        self.glyph = Orb()
        self.state = QLabel(objectName="state", alignment=Qt.AlignmentFlag.AlignCenter)
        self.start = QPushButton("Start", objectName="go", clicked=self.toggle)
        self.mic = self._button("\ue720", "Mute microphone", self._mute, True)
        self.voice = self._button("\ue767", "Turn voice off", self._speak, True)
        self.voice.setChecked(not self.settings.speak)
        self.typing = self._button("\ue765", "Type instead of talking", self._type, True)
        self.halt = self._button("\ue71a", "Stop (Esc twice)", self.stop)
        self.gear = self._button("\ue713", "Settings", self.open_settings)
        self.close_ = self._button("\ue711", "Hide", self._dismiss)
        self.you, self.it, self.trouble = self._label("you"), self._label("it"), self._label("problem")

        # The HUD bar: orb dead-centre in the lowered pod, controls on the side rails.
        self.bar = HudBar()
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(GLOW + 18, GLOW + 3, GLOW + 18, 3)
        bar.setSpacing(6)
        left = QWidget()
        ll = QHBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)
        for b in (self.typing, self.mic, self.voice):
            ll.addWidget(b)
        ll.addStretch(1)
        centre = QWidget()
        cc = QVBoxLayout(centre)
        cc.setContentsMargins(0, 0, 0, 0)
        cc.setSpacing(1)
        cc.addWidget(self.glyph, 0, Qt.AlignmentFlag.AlignHCenter)
        cc.addWidget(self.state, 0, Qt.AlignmentFlag.AlignHCenter)
        right = QWidget()
        rr = QHBoxLayout(right)
        rr.setContentsMargins(0, 0, 0, 0)
        rr.setSpacing(4)
        rr.addStretch(1)
        for b in (self.start, self.halt, self.gear, self.close_):
            rr.addWidget(b)
        bar.addWidget(left, 1, Qt.AlignmentFlag.AlignTop)
        bar.addWidget(centre, 0, Qt.AlignmentFlag.AlignBottom)
        bar.addWidget(right, 1, Qt.AlignmentFlag.AlignTop)
        self.bar.center_of = centre

        # The message window that drops out from under the bar when there is something to show.
        # Its contents always have their full size and are only uncovered, so nothing gets squashed while it moves.
        self.bar.setParent(self)
        self.msg = Drop(self.bar)
        self.msg.setParent(self)
        self.msg.setToolTip("Click to hide")
        self.clip = QWidget(self.msg)
        self.body = QWidget(self.clip)
        mcol = QVBoxLayout(self.body)
        mcol.setContentsMargins(0, 0, 0, 0)
        mcol.setSpacing(8)
        self.scroll = QScrollArea(widgetResizable=False)  # we size the inner widget ourselves, so text never squashes
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cap = QWidget(objectName="scrollbody")
        capcol = QVBoxLayout(self.cap)
        capcol.setContentsMargins(0, 0, 0, 0)
        capcol.setSpacing(4)
        for label in (self.you, self.it, self.trouble):
            capcol.addWidget(label)
        capcol.addStretch(1)
        self.scroll.setWidget(self.cap)
        mcol.addWidget(self.scroll)
        self.news = QFrame()
        line = QHBoxLayout(self.news)
        line.setContentsMargins(0, 0, 0, 0)
        self.news_text = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.news_go = QPushButton("Update", clicked=self._news_click)
        line.addWidget(self.news_text, 1)
        line.addWidget(self.news_go)
        self.news.hide()
        mcol.addWidget(self.news)
        self.review = QFrame(objectName="review")
        box = QVBoxLayout(self.review)
        self.r_title = QLabel(objectName="reviewTitle", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        self.r_detail = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        row = QHBoxLayout()
        self.r_time = QLabel()
        self.r_no = QPushButton("Don't", clicked=lambda: self.hands.answer(False))
        self.r_yes = QPushButton("Do it", objectName="go", clicked=lambda: self.hands.answer(True))
        row.addWidget(self.r_time, 1)
        row.addWidget(self.r_no)
        row.addWidget(self.r_yes)
        box.addWidget(self.r_title)
        box.addWidget(self.r_detail)
        box.addLayout(row)
        self.review.hide()
        mcol.addWidget(self.review)
        self.input = QLineEdit(objectName="ask", placeholderText="Tell me what to do, or just talk")
        self.input.returnPressed.connect(self._send)
        mcol.addWidget(self.input)
        self.input.hide()
        self.msg.hide()

        self._count = QTimer(self, interval=250)
        self._count.timeout.connect(self._tick)
        self._clock = QTimer(self, interval=1000)
        self._clock.timeout.connect(self._countdown)
        self._morph = QVariantAnimation(self, duration=200, easingCurve=QEasingCurve.Type.OutCubic)
        self._morph.valueChanged.connect(self._uncover)
        self._watcher = QTimer(self, interval=150)
        self._watcher.timeout.connect(self._watch)

    # --- window ---

    def _place(self) -> None:
        """Centre the bar on the screen. The message window opens downward, so the bar stays where it is."""
        tall = self.bar.sizeHint().height()
        self.bar.setGeometry(0, 0, self.width(), tall)
        area = QGuiApplication.primaryScreen().availableGeometry()
        self._top = area.center().y() - (tall + GLOW) // 2
        self.move(area.center().x() - self.width() // 2, self._top)
        self._fit()

    def _want_panel(self) -> bool:
        loading = self._raw == "connecting" and not self.it.isHidden()  # e.g. "Downloading voices: 40%"
        return (
            loading or self.typing.isChecked() or time.monotonic() < self._until
            or not self.review.isHidden() or not self.news.isHidden()
        )  # fmt: skip

    def _size_captions(self, inner: int) -> None:
        """Short reply, short window; long reply, it scrolls. Never cut off."""
        bar = self.scroll.verticalScrollBar()
        follow = bar.value() >= bar.maximum() - 4  # unless they scrolled up to read something again
        shown = any(not label.isHidden() and label.text() for label in (self.you, self.it, self.trouble))
        self.scroll.setVisible(shown)
        if not shown:
            return
        lay = self.cap.layout()
        width = inner
        if lay.totalHeightForWidth(inner) > MAXMSG:
            width -= 9  # room for the scrollbar
        need = lay.totalHeightForWidth(width)
        self.cap.resize(width, need)
        self.scroll.setFixedHeight(min(need, MAXMSG))
        if follow:
            bar.setMaximum(max(0, need - MAXMSG))
            bar.setValue(bar.maximum())

    def _fit(self) -> None:
        """Open, resize or close the message window to match what there is to show."""
        target = 0
        if self._want_panel():
            inner = self.width() - 2 * GLOW - 36
            self._size_captions(inner)
            lay = self.body.layout()
            lay.invalidate()
            need = lay.totalHeightForWidth(inner) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
            self.body.setGeometry(0, 0, inner, need)
            lay.activate()
            target = need + NECK + 10 + 17
            self._watcher.start()
        if target == self._drop:
            return
        self._drop = target
        self._morph.stop()
        if not self.isVisible():
            self._uncover(target)
            return
        self._morph.setStartValue(self.msg.height() if not self.msg.isHidden() else 0)
        self._morph.setEndValue(target)
        self._morph.start()

    def _uncover(self, h: int) -> None:
        wide, tall = self.width() - 2 * GLOW, self.bar.height()
        self.msg.setVisible(h > 0)
        self.msg.setGeometry(GLOW, tall, wide, h)
        self.clip.setGeometry(18, NECK + 10, wide - 36, max(0, h - NECK - 10 - 10))
        self.resize(self.width(), tall + h + GLOW)
        screen = self.screen() or QGuiApplication.primaryScreen()
        self.move(self.x(), min(self._top, max(screen.availableGeometry().top(), screen.availableGeometry().bottom() - self.height())))
        if h == 0 and self._drop == 0:
            self.it.hide()
            self.trouble.hide()
            if self._stale:
                self.you.hide()

    def _talking(self) -> bool:
        return bool(getattr(getattr(self.brain, "audio", None), "talking", False))

    def _watch(self) -> None:
        """Follows the sound itself: the window closes shortly after the voice stops, not while it is talking."""
        now = time.monotonic()
        if self._talking():
            self._spoke = True
            self._until = now + 1.5 if self.trouble.isHidden() else max(self._until, now + 1.5)
        elif self.glyph.state == "speaking" and self._raw != "speaking":
            self._status(self._raw)
        if self.scroll.underMouse():
            self._until = max(self._until, now + 1.5)  # they are reading or scrolling
        self._fit()
        if self._drop == 0 and not self._talking():
            self._watcher.stop()

    def _fold(self) -> None:
        """They clicked it away."""
        self._until = 0.0
        if self._news in ("offer", "done"):
            self.news.hide()
        self.typing.setChecked(False)
        self._fit()

    def mousePressEvent(self, e) -> None:
        self._drag = e.globalPosition().toPoint() - self.pos()
        self._from = self.pos()

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)
            self._top = self.y()  # remember where it was dragged, so the panel still grows downward

    def mouseReleaseEvent(self, e) -> None:
        clicked = self._drag is not None and (self.pos() - self._from).manhattanLength() < 5
        self._drag = None
        if clicked and not self.msg.isHidden() and self.msg.geometry().contains(e.position().toPoint()):
            self._fold()

    def _dismiss(self) -> None:
        self.stop()
        self.hide()

    # --- session ---

    def toggle(self) -> None:
        if self.brain:
            self.stop()
            return
        self.show()
        self.raise_()
        self.begin()

    def begin(self) -> None:
        self._until = 0.0
        for label in (self.you, self.it, self.trouble):
            label.hide()
        self._fit()
        if self.settings.brain == "gemini" and not config.get_api_key():
            self.open_settings()
            if not config.get_api_key() and self.settings.brain == "gemini":
                return
        self.hands.reset()
        self.brain = self.make_brain()
        self.brain.muted = self.mic.isChecked()
        self._status("connecting")
        self.brain.start()

    def stop(self) -> None:
        if self.brain:
            self.brain.quit()
        self.cursor_.hide()

    def _type(self, on: bool) -> None:
        self.input.setVisible(on)
        self._fit()
        if on:
            self.activateWindow()
            self.input.setFocus()

    def _send(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        if not self.brain:
            self.begin()
        if self.brain:
            self.input.clear()
            self.brain.say(text)

    def _mute(self, on: bool) -> None:
        self.mic.setText("\uf781" if on else "\ue720")
        self.mic.setToolTip("Unmute microphone" if on else "Mute microphone")
        if self.brain:
            self.brain.mute(on)

    def _speak(self, off: bool) -> None:
        self.voice.setText("\ue74f" if off else "\ue767")
        self.voice.setToolTip("Turn voice on" if off else "Turn voice off")
        self.settings.speak = not off
        self.settings.save()
        if self.brain:
            self.brain.speak(not off)

    def _mute_key(self) -> None:
        """Works from inside a game, so it has to be heard rather than seen."""
        if not self.brain:
            return
        self.mic.toggle()
        tone = 440 if self.mic.isChecked() else 880
        threading.Thread(target=winsound.Beep, args=(tone, 120), daemon=True).start()

    def _sound(self, what: str, on: bool) -> None:
        (self.mic if what == "mic" else self.voice).setChecked(not on)  # same as pressing the button

    # --- signals from the brain ---

    def _status(self, state: str) -> None:
        self._raw = state
        if not self.review.isHidden() and state != "off":
            state = "asking"
        elif state == "listening" and self._talking():
            state = "speaking"  # the whole reply has arrived, but it is still being said
            self._watcher.start()
        running = state != "off"
        self.glyph.set_state(state)
        name = self.settings.name
        text = {"off": f"{name} is ready", "asleep": f"Say “{name}”"}.get(state, STATES[state])
        if state in ("listening", "asleep") and self.mic.isChecked():
            text = "Mic off"
        self.state.setText(text)
        self.start.setVisible(not running)
        for b in (self.mic, self.voice, self.halt):
            b.setVisible(running)
        self.bar.update()
        self.msg.update()  # its neck follows the width of the pod
        self._fit()

    def _caption(self, who: str, text: str, append: bool) -> None:
        label = self.you if who == "you" else self.it
        full = (label.property("full") or "") + text if append else text
        label.setProperty("full", full)
        shown = full.strip()
        label.setText(shown)
        rtl = any("\u0590" <= c <= "\u06ff" for c in shown)
        label.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
        label.show()
        now = time.monotonic()
        if who == "you":  # their turn: the last reply is over
            self._stale = False
            if not append:
                self.it.setProperty("full", "")
                if self.trouble.isHidden():
                    self._until = 0.0
                if self._want_panel():
                    self.it.hide()
        else:
            self._stale = True
            if not append:
                self._spoke = False
            # If it turns out not to be said aloud, leave time to read it.
            read = 3.0 if self._spoke else min(max(4.0, len(shown) / 14), 60.0)
            self._until = max(self._until, now + read)
        self._fit()

    def _problem(self, text: str) -> None:
        self.trouble.setText(text)
        self.trouble.show()
        self._until = max(self._until, time.monotonic() + 20) if self.brain else math.inf
        self.show()
        self._fit()

    def _level(self, v: float) -> None:
        self.glyph.level = v

    def _ended(self) -> None:
        self.brain = None
        if not self.trouble.isHidden():
            self._until = math.inf  # why it stopped stays up until they click it or start again
        self._ask_done()
        self._status("off")

    def _mark(self, x: int, y: int, shape: str, note: str) -> None:
        self.marks = [m for m in self.marks if m.isVisible()]
        self.marks.append(Mark(x, y, shape, note))

    def _ask(self, title: str, detail: str, reason: str, seconds: int) -> None:
        self.r_title.setText(f"{title}?")
        self.r_detail.setText(f"{detail}\nAsking because {reason}.")
        self._deadline = time.monotonic() + seconds
        self.review.show()
        self.show()
        self.raise_()
        self._status(self._raw)  # the open card makes it "asking"
        self._tick()
        self._count.start()
        self._fit()
        QApplication.beep()

    def _tick(self) -> None:
        left = max(0, math.ceil(self._deadline - time.monotonic()))
        self.r_time.setText(f"Say yes or no. Skipping in {left}s")

    def _ask_done(self) -> None:
        self._count.stop()
        if not self.review.isHidden():
            self.review.hide()
            self._status(self._raw)

    def open_settings(self) -> None:
        if not SettingsDialog(self.settings, self, self.hands.skills, self.bridge).exec():
            return
        self.set_shortcuts()
        if self.brain:
            self._problem("Saved. Press stop and start again to use the new settings.")
        else:
            self._status("off")

    # --- reminders ---

    def _remind(self, text: str, task: bool = False) -> None:
        self.show()  # never takes focus, so a game keeps running
        self.you.hide()
        self._caption("it", f"{'Scheduled' if task else 'Reminder'}: {text}", False)
        self._until = math.inf  # they may be away; it stays until they click it or say something
        self._fit()
        QApplication.beep()
        if self.brain:
            (self.brain.do_later if task else self.brain.announce)(text)
        elif self.settings.speak:
            threading.Thread(target=say_without_session, args=(text,), daemon=True).start()

    # --- updates ---

    def _offer(self, found: update.Update) -> None:
        self.found = found
        if self.settings.auto_update:
            self._news, self._left = "staging", 0
            self.news_go.hide()
            self.news_text.setText(f"Version {found.version} is out, updating…")
            self.news.show()
            self._fit()
            self._stage()
        else:
            self._news = "offer"
            self.news_go.setText("Update")
            self.news_go.setEnabled(True)
            self.news_go.show()
            self.news_text.setText(f"Version {found.version} is out.")
            self.news.show()
            self._fit()

    def _news_click(self) -> None:
        if self._news == "countdown":
            self._postpone()
        else:
            self._update()

    def _stage(self) -> None:
        """Download and swap in the files, but only while no session is on, so nothing is overwritten mid-use."""
        if self.brain:
            QTimer.singleShot(5000, self._stage)
            return

        def work() -> None:
            try:
                update.install(self.found)
                self.bridge.s_updated.emit("")
            except Exception as e:  # noqa: BLE001 - whatever failed, the old version is still in place
                print(f"update failed: {type(e).__name__}: {e}", flush=True)
                self.bridge.s_updated.emit(str(e)[:120] or type(e).__name__)

        threading.Thread(target=work, daemon=True).start()

    def _update(self) -> None:
        self.stop()
        self._news = "updating"
        self.news_go.setEnabled(False)
        self.news_text.setText("Updating…")

        def work() -> None:
            try:
                update.install(self.found)
                self.bridge.s_updated.emit("")
            except Exception as e:  # noqa: BLE001 - whatever failed, the old version is still in place
                print(f"update failed: {type(e).__name__}: {e}", flush=True)
                self.bridge.s_updated.emit(str(e)[:120] or type(e).__name__)

        threading.Thread(target=work, daemon=True).start()

    def _updated(self, error: str) -> None:
        if error:
            # The files are untouched, so offer it again as a button instead of retrying forever.
            self._news = "offer"
            self.news_go.setText("Update")
            self.news_go.setEnabled(True)
            self.news_go.show()
            self.news_text.setText(f"The update didn't work: {error}. Nothing was changed.")
            self._fit()
            return
        if self._news == "staging":  # it updated itself; let them finish what they're doing first
            self._news, self._left = "countdown", 10
            self.news_go.setText("Later")
            self.news_go.setEnabled(True)
            self.news_go.show()
            self._clock.start()
            self._countdown()
        else:  # they pressed Update, so go now
            self._apply()

    def _countdown(self) -> None:
        if self.brain or self.hands.asking:  # mid-session: wait, never yank them out
            self.news_text.setText(f"Version {self.found.version} is ready. It restarts when you're done.")
            return
        if self._left <= 0:
            self._apply()
            return
        self.news_text.setText(f"Updating to {self.found.version} in {self._left}s…")
        self._left -= 1

    def _postpone(self) -> None:
        """The files are already in place; the next launch finishes the install."""
        self._clock.stop()
        self._news = "done"
        self.news_go.hide()
        self.news_text.setText(f"Version {self.found.version} is ready. It finishes next time you open the app.")
        self._fit()

    def _apply(self) -> None:
        self._clock.stop()
        update.restart()
        QApplication.quit()


class MemoryDialog(QDialog):
    def __init__(self, memory: Memory, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Memory")
        self.setStyleSheet(DIALOG)
        self.resize(460, 340)
        self.memory = memory
        col = QVBoxLayout(self)
        col.addWidget(QLabel("One thing per line. Change or delete anything. It is stored only on this PC, but the\n"
                             "Gemini brain sends it to Google so it can use it."))  # fmt: skip
        self.box = QPlainTextEdit("\n".join(r["text"] for r in memory.rows))
        self.box.setPlaceholderText("Nothing yet. Say “remember that…”")
        col.addWidget(self.box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)

    def _save(self) -> None:
        self.memory.replace(self.box.toPlainText().split("\n"))
        self.accept()


class AppsDialog(QDialog):
    """Connecting accounts. All network work happens on threads and comes back through the bridge."""

    def __init__(self, link: apps.Apps, bridge: Bridge, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Connected apps")
        self.setStyleSheet(DIALOG)
        self.setMinimumWidth(460)
        self.apps, self.bridge, self.stop = link, bridge, threading.Event()
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 20, 20, 20)
        col.setSpacing(10)
        about = QLabel(
            "Uses Composio, a free service that holds the sign-in to your accounts. Mail and events it reads for you go "
            "through Composio, and to Google too with the Gemini brain. Sending or changing anything always asks you first.",
            wordWrap=True,
        )
        col.addWidget(about)
        row = QHBoxLayout()
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        saved = bool(config.get_api_key("composio"))
        self.key.setPlaceholderText("Saved. Paste a new one to replace it" if saved else "Paste your Composio key")
        self.save = QPushButton("Save key", clicked=self._save)
        row.addWidget(self.key)
        row.addWidget(self.save)
        col.addLayout(row)
        page = QLabel(f'<a href="{apps.KEYS_PAGE}">Get a free Composio key</a>')
        page.setOpenExternalLinks(True)
        col.addWidget(page)
        grid = QGridLayout()
        self.buttons: dict[str, QPushButton] = {}
        for i, (slug, name) in enumerate(apps.APPS.items()):
            grid.addWidget(QLabel(name), i, 0)
            self.buttons[slug] = QPushButton("Connect", clicked=lambda _=False, s=slug: self._toggle(s))
            grid.addWidget(self.buttons[slug], i, 1)
        col.addLayout(grid)
        self.note = QLabel(wordWrap=True)
        col.addWidget(self.note)
        bridge.s_apps.connect(self._show)
        self._show(dict(link.connected), "")
        self._usable(saved)
        if saved:
            self._work(link.refresh, "Checking what is connected…")

    def _usable(self, on: bool) -> None:
        for b in self.buttons.values():
            b.setEnabled(on)

    def _work(self, fn, note: str) -> None:
        self.note.setText(note)

        def run() -> None:
            try:
                fn()
                self.bridge.s_apps.emit(dict(self.apps.connected), "")
            except Exception as e:  # noqa: BLE001 - shown in the window
                self.bridge.s_apps.emit(None, str(e)[:240])

        threading.Thread(target=run, daemon=True).start()

    def _show(self, connected: dict | None, error: str) -> None:
        if connected is not None:
            for slug, b in self.buttons.items():
                b.setText("Disconnect" if slug in connected else "Connect")
        self.note.setText(error[:1].upper() + error[1:])
        self._usable(bool(config.get_api_key("composio")))

    def _save(self) -> None:
        key = self.key.text().strip()
        if not key:
            return
        try:
            config.set_api_key(key, "composio")
        except Exception as e:  # noqa: BLE001 - keyring backends raise their own types
            self.note.setText(f"Windows couldn't store the key: {e}")
            return
        self.key.clear()
        self.key.setPlaceholderText("Saved. Paste a new one to replace it")
        self._work(self.apps.refresh, "Checking the key…")

    def _toggle(self, slug: str) -> None:
        self._usable(False)
        if slug in self.apps.connected:
            self._work(lambda: self.apps.disconnect(slug), "Disconnecting…")
            return

        def connect() -> None:
            webbrowser.open(self.apps.link(slug))
            if not apps.wait_until_connected(self.apps, slug, self.stop) and not self.stop.is_set():
                raise apps.AppError(f"{apps.APPS[slug]} wasn't connected. Press Connect to try again.")

        self._work(connect, "Finish signing in in your browser. This window notices by itself.")

    def done(self, code: int) -> None:
        self.stop.set()
        self.bridge.s_apps.disconnect(self._show)
        super().done(code)


class VoiceDialog(QDialog):
    """Learns the owner's voice. Needs about ten seconds of talking, in any language."""

    def __init__(self, settings: config.Settings, bridge: Bridge, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Learn my voice")
        self.setStyleSheet(DIALOG)
        self.setMinimumWidth(460)
        self.s, self.bridge, self.stop = settings, bridge, threading.Event()
        col = QVBoxLayout(self)
        col.setContentsMargins(20, 20, 20, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(
            "Press Start and talk normally for about ten seconds, in any language, with nobody else talking. "
            "For example, say what you did today, or read this out loud:\n\n"
            f"“{settings.name}, open Discord and turn the music down. What's the weather tomorrow, and do I have any new "
            "mail? Remind me at seven to call home, and then find me something good to watch tonight.”\n\n"
            "Your voice is learned and kept only on this PC.", wordWrap=True))  # fmt: skip
        self.bar = QProgressBar(maximum=100, textVisible=False)
        col.addWidget(self.bar)
        self.note = QLabel(wordWrap=True)
        col.addWidget(self.note)
        self.go = QPushButton("Start", clicked=self._start)
        col.addWidget(self.go)
        bridge.s_learn.connect(self._show)

    def _start(self) -> None:
        self.go.setEnabled(False)
        self.bar.setValue(0)
        self.note.setText("Getting ready. The first time downloads 27 MB…")
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        say = self.bridge.s_learn.emit
        audio = None
        try:
            owner.download()
            detector, voices = owner.Detector(), owner.Voices()
            heard: queue.Queue[bytes] = queue.Queue()
            audio = Audio(heard.put, lambda _level: None, self.s.mic, self.s.speaker)
            if any("microphone" in p for p in audio.start()):
                raise ValueError("no microphone was found")
            say(0, "Talk now…")
            speech, need, end = bytearray(), int(owner.LEARN * owner.RATE) * 2, time.monotonic() + 60
            while len(speech) < need and not self.stop.is_set():
                if time.monotonic() > end:
                    raise ValueError("I didn't hear enough talking. Check the microphone in Settings")
                try:
                    chunk = heard.get(timeout=1)
                except queue.Empty:
                    continue
                if detector.speech(chunk):
                    speech += chunk
                    say(99 * len(speech) / need, "Talk now…")
            if not self.stop.is_set():
                voices.learn(bytes(speech))
                say(100, "Done, I know your voice now.")
        except Exception as e:  # noqa: BLE001 - shown in the window
            say(-1, f"That didn't work: {str(e)[:160]}.")
        finally:
            if audio:
                audio.stop()

    def _show(self, percent: float, note: str) -> None:
        self.note.setText(note)
        self.bar.setValue(max(0, int(percent)))
        if percent < 0:
            self.go.setEnabled(True)
        elif percent >= 100:
            self.go.setText("Close")
            self.go.setEnabled(True)
            self.go.clicked.disconnect()
            self.go.clicked.connect(self.accept)

    def done(self, code: int) -> None:
        self.stop.set()
        self.bridge.s_learn.disconnect(self._show)
        super().done(code)


class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, parent: QWidget, skills: Skills, bridge: Bridge) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle(f"{config.APP} settings")
        self.setStyleSheet(DIALOG)
        self.setMinimumWidth(460)
        self.s = settings
        form = QFormLayout(self)
        form.setSpacing(12)
        form.setContentsMargins(20, 20, 20, 20)
        self.name = QLineEdit(settings.name, maxLength=24)
        form.addRow("Assistant's name", self.name)
        self.wake = QCheckBox("Only answer when I say the name")
        self.wake.setChecked(settings.wake)
        form.addRow("", self.wake)
        self.only_me = QCheckBox("Only listen to my voice")
        row = QHBoxLayout()
        self.learn = QPushButton("Learn my voice", clicked=lambda: self._learn(bridge))
        self.forget = QPushButton("Forget it", clicked=self._forget)
        for w in (self.only_me, self.learn, self.forget):
            row.addWidget(w)
        form.addRow("Voice lock", row)
        self._lock_shown(settings.only_me)
        self.auto = QCheckBox("Update automatically")
        self.auto.setChecked(settings.auto_update)
        form.addRow("Updates", self.auto)
        self.startup = QCheckBox("Start with Windows")
        self.startup.setChecked(config.autostart_on())
        form.addRow("", self.startup)
        remembers = QPushButton("See and edit memory", clicked=lambda: MemoryDialog(skills.memory, self).exec())
        form.addRow("Memory", remembers)
        accounts = QPushButton("Gmail, Calendar and more", clicked=lambda: AppsDialog(skills.apps, bridge, self).exec())
        form.addRow("Connected apps", accounts)
        self.user = QLineEdit(settings.user, maxLength=24, placeholderText="What it calls you")
        form.addRow("Your name", self.user)
        self.city = QLineEdit(settings.city, maxLength=60, placeholderText="For weather, e.g. Haifa")
        form.addRow("Your city", self.city)
        self.brain = QComboBox()
        self.brain.addItem("Gemini, free cloud (fastest)", "gemini")
        self.brain.addItem("Qwen on my NVIDIA GPU (private)", "local")
        self.brain.setCurrentIndex(self.brain.findData(settings.brain))
        form.addRow("Brain", self.brain)
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Saved. Paste a new one to replace it" if config.get_api_key() else "Paste your key")
        form.addRow("Gemini key", self.key)
        link = QLabel('<a href="https://aistudio.google.com/apikey">Get a free key from Google</a>')
        link.setOpenExternalLinks(True)
        form.addRow("", link)
        self.voice = QComboBox()
        self.voice.addItems(config.VOICES)
        self.voice.setCurrentText(settings.voice)
        form.addRow("Gemini voice", self.voice)
        self.hotkey, self.mute_key = self._shortcut(settings.hotkey), self._shortcut(settings.mute_key)
        form.addRow("Start and stop key", self.hotkey)
        form.addRow("Mute key", self.mute_key)
        self.mic = self._devices("input", settings.mic)
        self.speaker = self._devices("output", settings.speaker)
        form.addRow("Microphone", self.mic)
        form.addRow("Speaker", self.speaker)
        self.note = QLabel(wordWrap=True)
        form.addRow(self.note)
        self.brain.currentIndexChanged.connect(self._explain)
        self._explain()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        version = QLabel(f"Version {__version__}")
        form.addRow("", version)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _lock_shown(self, on: bool) -> None:
        known = owner.learned()
        self.only_me.setEnabled(known)
        self.only_me.setChecked(known and on)
        self.learn.setText("Learn it again" if known else "Learn my voice")
        self.forget.setVisible(known)

    def _learn(self, bridge: Bridge) -> None:
        if VoiceDialog(self.s, bridge, self).exec():
            self._lock_shown(True)

    def _forget(self) -> None:
        owner.forget()
        self.s.only_me = False
        self.s.save()
        self._lock_shown(False)

    @staticmethod
    def _shortcut(combo: str) -> QKeySequenceEdit:
        box = QKeySequenceEdit(QKeySequence(combo))
        box.setMaximumSequenceLength(1)
        box.setClearButtonEnabled(True)
        return box

    @staticmethod
    def _devices(kind: str, chosen: str) -> QComboBox:
        box = QComboBox()
        box.addItem("Windows default", "")
        for name in devices(kind):
            box.addItem(name, name)
        box.setCurrentIndex(max(0, box.findData(chosen)))
        return box

    def _explain(self) -> None:
        self.note.setText(
            "While a session is on, your screen and microphone go to Google. On the free tier Google may use them to "
            "improve its products, so close private things first."
            if self.brain.currentData() == "gemini" else
            "Your screen, microphone and voice stay on this PC; only web and weather lookups go online. The first start "
            "downloads about 5 to 9 GB."
        )  # fmt: skip

    def _save(self) -> None:
        if self.wake.isChecked() and not usable(config.clean_name(self.name.text())):
            QMessageBox.warning(self, config.APP, "To listen for the name, write it in English letters, at least 3 of them.")
            return
        combos = [b.keySequence().toString().lower().replace("meta", "win") for b in (self.hotkey, self.mute_key)]
        try:
            for combo in filter(None, combos):
                win.shortcut(combo)
            if combos[0] and combos[0] == combos[1]:
                raise ValueError("start and mute need different keys")
        except ValueError as e:
            QMessageBox.warning(self, config.APP, f"That shortcut won't work: {e}.")
            return
        key = self.key.text().strip()
        if key:
            try:
                config.set_api_key(key)
            except Exception as e:  # noqa: BLE001 - keyring backends raise their own types
                QMessageBox.warning(self, config.APP, f"Windows couldn't store the key: {e}")
                return
        self.s.name = config.clean_name(self.name.text())
        self.s.hotkey, self.s.mute_key = combos
        self.s.wake = self.wake.isChecked()
        self.s.only_me = self.only_me.isChecked()
        self.s.auto_update = self.auto.isChecked()
        try:
            config.set_autostart(self.startup.isChecked())
        except Exception as e:  # noqa: BLE001 - subprocess/COM raise their own types
            QMessageBox.warning(self, config.APP, f"Couldn't change the Windows startup setting: {e}")
        self.s.user = " ".join(self.user.text().split())
        self.s.city = " ".join(self.city.text().split())
        self.s.brain, self.s.voice = self.brain.currentData(), self.voice.currentText()
        self.s.mic, self.s.speaker = self.mic.currentData(), self.speaker.currentData()
        self.s.save()
        self.accept()


def say_without_session(text: str) -> None:
    try:
        pcm = windows_voice(f"Reminder: {text}", "You have a reminder.")
        box = io.BytesIO()
        with wave.open(box, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(OUT_RATE)
            w.writeframes(pcm)
        winsound.PlaySound(box.getvalue(), winsound.SND_MEMORY)
    except Exception as e:  # noqa: BLE001 - it is on the panel too
        print(f"couldn't say the reminder: {type(e).__name__}: {e}", flush=True)


def tray(app: QApplication, panel: Panel, hotkey: str) -> QSystemTrayIcon:
    icon = QSystemTrayIcon(app_icon(), app)
    icon.setToolTip(f"{config.APP} ({hotkey})")
    menu = QMenu()
    for text, slot in (
        ("Start or stop", panel.toggle), ("Show panel", panel.show), ("Settings", panel.open_settings), ("Quit", app.quit)
    ):  # fmt: skip
        action = QAction(text, menu)
        action.triggered.connect(slot)
        menu.addAction(action)
    icon.setContextMenu(menu)
    icon.activated.connect(lambda why: why == QSystemTrayIcon.ActivationReason.Trigger and panel.show())
    icon.menu = menu  # keep it alive
    icon.show()
    return icon


def watch(hands: Hands, bridge: Bridge) -> None:
    """Runs on its own thread: the user's mouse, and Esc pressed twice within a second."""
    was_down, last = False, 0.0
    while True:
        time.sleep(0.03)
        hands.watch()
        down = win.key_down("esc")
        if down and not was_down and time.monotonic() - win.last_injected > 0.15:
            now = time.monotonic()
            if win.fullscreen(hands.window) and not hands.busy:
                last = 0.0  # in a game Esc is the menu key, and there is nothing to stop
            elif now - last < 1.0:
                hands.halt()  # right now, without waiting for the UI thread
                bridge.s_halt.emit()
                last = 0.0
            else:
                last = now
        was_down = down


def look_for_updates(bridge: Bridge) -> None:
    """At start and every few hours. Failing is fine: being offline is not an error."""
    while not update.is_checkout():
        try:
            if found := update.check():
                bridge.s_update.emit(found)
                return
        except Exception as e:  # noqa: BLE001
            print(f"no update check: {type(e).__name__}: {e}", flush=True)
        time.sleep(4 * 3600)


def watch_reminders(hands: Hands, bridge: Bridge) -> None:
    while True:
        time.sleep(1)
        for text, task in hands.skills.reminders.due():
            bridge.s_reminder.emit(text, task)


def start_threads(hands: Hands, bridge: Bridge) -> None:
    for fn, args in (
        (watch, (hands, bridge)), (look_for_updates, (bridge,)), (watch_reminders, (hands, bridge)), (hands.load_apps, ()),
    ):  # fmt: skip
        threading.Thread(target=fn, args=args, daemon=True).start()
