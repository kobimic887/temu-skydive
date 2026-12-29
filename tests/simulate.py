"""Try a real model on a make-believe desktop. Nothing real is clicked, typed, captured or recorded.

    .venv\\Scripts\\python tests\\simulate.py gemini|local [scenario]
"""

import io
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from temu_skydive import config, local, skills, voices
from temu_skydive.gemini import GeminiBrain
from temu_skydive.screen import Frame

skills.DATA_DIR = Path(tempfile.mkdtemp())  # never the real memory
W, H = 2560, 1440
FONT = "C:/Windows/Fonts/segoeui.ttf"


class Desk:
    """A fake settings app, chat app and browser."""

    def __init__(self):
        self.app, self.dark, self.chat, self.text, self.sent, self.focus = "settings", False, "Maya", "", [], ""
        self.log, self.miss = [], 0
        self.wants_yes, self.skills = False, skills.Skills()
        self.stop, self.asking, self.frame = threading.Event(), False, None

    def buttons(self):
        if self.app == "settings":
            return {"Dark mode": (1500, 420, 1590, 460), "System": (120, 300, 520, 350), "Display": (120, 360, 520, 410),
                    "Night light": (1500, 520, 1590, 560), "Bluetooth": (120, 420, 520, 470)}  # fmt: skip
        if self.app == "chat":
            return {"Maya": (60, 200, 560, 270), "Daniel": (60, 280, 560, 350), "Noa": (60, 360, 560, 430),
                    "Message box": (640, 1300, 2300, 1370), "Send": (2340, 1300, 2480, 1370)}  # fmt: skip
        return {}

    def draw(self):
        im = Image.new("RGB", (W, H), "#20242b" if self.dark else "#f4f6f8")
        d = ImageDraw.Draw(im)
        ink = "white" if self.dark else "#1b1f24"
        f, big = ImageFont.truetype(FONT, 26), ImageFont.truetype(FONT, 40)
        d.text((60, 90), {"settings": "Settings", "chat": "Chatter", "web": "Browser"}[self.app], ink, big)
        for name, (x1, y1, x2, y2) in self.buttons().items():
            if name in ("Dark mode", "Night light"):
                on = name == "Dark mode" and self.dark
                d.text((700, y1), f"{name}", ink, f)
                d.rounded_rectangle((x1, y1, x2, y2), 20, "#2b8ae2" if on else "#9aa3ad")
                k = x2 - 20 if on else x1 + 20
                d.ellipse((k - 14, y1 + 6, k + 14, y1 + 34), "white")
            elif name == "Message box":
                edge = "#2b8ae2" if self.focus == name else "#c4ccd4"
                d.rectangle((x1, y1, x2, y2), "white", edge, 3)
                shown = self.text or f"Message {self.chat}"
                d.text((x1 + 16, y1 + 16), shown, "#1b1f24" if self.text else "#8a939c", f)
            else:
                d.rectangle((x1, y1, x2, y2), "#cfe3f7" if name == self.chat else "#e3e8ed")
                d.text((x1 + 16, y1 + 12), name, "#1b1f24", f)
        if self.app == "chat":
            d.text((640, 200), self.chat, ink, big)
            for i, (_, msg) in enumerate(m for m in self.sent if m[0] == self.chat):
                d.text((1700, 300 + i * 50), f"You: {msg}", ink, f)
        if self.app == "web":
            d.text((640, 300), "Weather in Haifa: 17 degrees, light rain", ink, big)
        b = io.BytesIO()
        im.resize((1536, 864), Image.Resampling.LANCZOS).save(b, "JPEG", quality=78)
        return Frame(b.getvalue(), 0, 0, W, H)

    def answer(self, yes):
        pass

    def heard(self, text, name=""):
        pass

    def halt(self):
        self.stop.set()

    def near(self, args):
        return ""

    def fields(self):
        return "; ".join(f"“{n}” x={round((a + c) / 2 / W * 1000)} y={round((b + e) / 2 / H * 1000)}"
                         for n, (a, b, c, e) in self.buttons().items() if n in ("Message box", "Search"))  # fmt: skip

    def installed(self, name):
        return False

    def run(self, name, args):
        self.log.append((name, args))
        if name in skills.NAMES:
            return self.skills.run(name, args)
        time.sleep(0.35)
        ok, r = True, "Done."
        if name == "click":
            x, y = float(args["x"]) / 1000 * W, float(args["y"]) / 1000 * H
            hit = next((n for n, (a, b, c, e) in self.buttons().items() if a <= x <= c and b <= y <= e), None)
            if hit is None:
                self.miss += 1
            r = f"Clicked “{hit}”." if hit else "Clicked empty space."
            self.focus = hit or ""
            if hit == "Dark mode":
                self.dark = not self.dark
            elif hit in ("Maya", "Daniel", "Noa"):
                self.chat = hit
            elif hit == "Send" and self.text:
                self.sent.append((self.chat, self.text))
                self.text = ""
        elif name == "type_text":
            ok = self.focus == "Message box"
            r = "Typed it." if ok else "NOT done: no text field has focus."
            self.text += args["text"] if ok else ""
        elif name == "press_keys" and args["keys"].lower() == "enter" and self.text:
            self.sent.append((self.chat, self.text))
            self.text = ""
        elif name == "open_app":
            self.app = "chat" if "chat" in args["name"].lower() else self.app
            ok = self.app == "chat"
            r = "Opened Chatter." if ok else "NOT done: no such app."
        elif name == "open_url":
            self.app = "web"
        elif name == "read_window":
            r = "\n".join(f"{n} x={round((a + c) / 2 / W * 1000)} y={round((b + e) / 2 / H * 1000)}"
                          for n, (a, b, c, e) in self.buttons().items())  # fmt: skip
        return {"ok": ok, "result": r}


class Log:
    def __init__(self):
        self.said, self.heard, self.problems, self.state, self.t = "", "", [], "", time.monotonic()
        self.over = False

    def status(self, s):
        self.state, self.t = s, time.monotonic()

    def caption(self, who, text, append):
        if who == "you":
            self.heard = (self.heard if append else "") + text
        else:
            self.said = (self.said if append else self.said + " | ") + text

    def problem(self, text):
        self.problems.append(text)

    def level(self, v):
        pass

    def ended(self):
        self.over = True


class NoSound:
    muted, speak, talking = False, True, False

    def __init__(self):
        self.bytes = 0

    def play(self, pcm):
        self.bytes += len(pcm)

    def hush(self):
        pass

    def stop(self):
        pass


SCENARIOS = {
    "dark": ("Turn on dark mode", False, lambda d: d.dark),
    "message": ("Open the Chatter app and send Daniel: running ten minutes late", False,
                lambda d: any(t == "Daniel" and "ten" in m.lower() or "10" in m for t, m in d.sent)),
    "voice": ("Please turn on dark mode for me.", True, lambda d: d.dark),
    "hebrew": ("תפעיל בבקשה מצב כהה", True, lambda d: d.dark),
}  # fmt: skip


def speech(text):
    voices.download(lambda *a: None)
    pcm = voices.Mouth().say(text)
    import numpy as np

    a = np.frombuffer(pcm, np.int16).astype(float)
    n = len(a) * 2 // 3
    return np.interp(np.arange(n) * 1.5, np.arange(len(a)), a).astype(np.int16).tobytes()


def main(which, names):
    desk, ui, sound = Desk(), Log(), NoSound()
    cls = {"gemini": GeminiBrain, "local": local.LocalBrain}[which]

    class Sim(cls):
        def start_audio(self):
            self.audio = sound

        def look(self):
            return desk.draw(), True

    brain = Sim(desk, ui, config.Settings())
    brain.start()
    while ui.state != "listening" and not ui.over:
        time.sleep(0.1)
    failed = 0
    for name in names:
        ask, aloud, check = SCENARIOS[name]
        fresh = Desk()
        for k in ("app", "dark", "chat", "text", "sent", "focus", "log", "miss"):
            setattr(desk, k, getattr(fresh, k))
        ui.said, ui.heard, sound.bytes = "", "", 0
        pcm = speech(ask) if aloud else b""
        began = time.monotonic()
        if aloud:
            for i in range(0, len(pcm) + 48000, 1280):
                brain._call(brain._queue_mic, pcm[i : i + 1280].ljust(1280, b"\0"))
                time.sleep(0.04)
            began = time.monotonic() - 1.5
        else:
            brain.say(ask)
        solved = None
        while time.monotonic() - began < 75 and not ui.over:
            time.sleep(0.05)
            if aloud and which == "gemini":
                brain._call(brain._queue_mic, bytes(1280))
            if solved is None and check(desk):
                solved = time.monotonic() - began
            if desk.log and ui.state == "listening" and time.monotonic() - ui.t > 3:
                break
        failed += solved is None
        print(f"\n=== {which}/{name}: {'PASS' if solved else 'FAIL'} in {solved or 0:.1f}s, misses {desk.miss}, "
              f"spoke {sound.bytes / 48000:.1f}s\n heard: {ui.heard!r}\n said: {ui.said!r}\n problems: {ui.problems}")  # fmt: skip
        for c in desk.log:
            print("  ", c)
    brain.quit()
    brain.join(5)
    return failed


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1], sys.argv[2:] or list(SCENARIOS)))
