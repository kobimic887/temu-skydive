"""Harder jobs on a make-believe PC, to compare how clever the brains are. Nothing real is touched.

    .venv\\Scripts\\python tests\\hard.py gemini|4b|8b [job ...]
"""

import io
import re
import sys
import threading
import time

import simulate as sim
from PIL import Image, ImageDraw, ImageFont

from temu_skydive import local, skills
from temu_skydive.config import Settings
from temu_skydive.screen import Frame

W, H = sim.W, sim.H
PAGES = {
    "home": ["System", "Personalization", "Bluetooth & devices", "Apps", "Accounts"],
    "System": ["Display", "Sound", "Notifications", "Power & battery"], "Personalization": ["Background", "Colors", "Taskbar"],
    "Bluetooth & devices": ["Bluetooth", "Mouse", "Touchpad"], "Apps": ["Installed apps", "Startup"], "Accounts": ["Your info"],
}  # fmt: skip
LINKS = {"colors": "Colors", "personalization-colors": "Colors", "dark mode": "Colors", "mouse": "Mouse", "mousetouchpad": "Mouse",
         "display": "Display", "notifications": "Notifications", "personalization": "Personalization", "sound": "Sound",
         "nightlight": "Display", "night light": "Display", "refresh rate": "Display", "bluetooth": "Bluetooth"}  # fmt: skip
VIDEOS = ["TenZ settings and crosshair", "TenZ 40 bomb on Ascent - Valorant", "Aspas 40 bomb on Ascent - Valorant", "Valorant music mix"]


class World(sim.Desk):
    def __init__(self):
        super().__init__()
        self.app, self.page, self.menu, self.search, self.playing = "desktop", "home", False, "", ""
        self.on = {"Notifications": True, "Night light": False, "Do not disturb": False}
        self.hertz, self.speed, self.mode = 60, 10, "Light"

    def buttons(self):
        rows = {}
        if self.app == "desktop":
            for i, n in enumerate(["Settings", "Chatter", "Chrome", "Steam", "Spotify"]):
                rows[n] = (50, 40 + i * 170, 230, 180 + i * 170)
        if self.app == "settings":
            for i, n in enumerate(PAGES["home"]):
                rows[n] = (40, 200 + i * 80, 560, 260 + i * 80)
            things = PAGES.get(self.page, []) if self.page != "home" else []
            for i, n in enumerate(things):
                rows[n] = (700, 260 + i * 110, 2400, 350 + i * 110)
            if self.page == "Display":
                rows["Night light"] = (2250, 270, 2340, 310)
                rows["Refresh rate"] = (2050, 380, 2350, 440)
                if self.menu:
                    rows |= {f"{v} Hz": (2050, 450 + i * 60, 2350, 505 + i * 60) for i, v in enumerate((60, 120, 144))}
            if self.page == "Notifications":
                rows |= {"Notifications": (2250, 270, 2340, 310), "Do not disturb": (2250, 380, 2340, 420)}
            if self.page == "Colors":
                rows["Choose your mode"] = (2050, 260, 2350, 320)
                if self.menu:
                    rows |= {v: (2050, 330 + i * 60, 2350, 385 + i * 60) for i, v in enumerate(("Light", "Dark"))}
            if self.page == "Mouse":
                rows |= {"Slower": (1900, 270, 1960, 330), "Faster": (2280, 270, 2340, 330)}
        if self.app == "chat":
            for i, n in enumerate(["Daniel", "Danielle", "Daniel Work", "Maya", "Noa"]):
                rows[n] = (60, 200 + i * 80, 560, 270 + i * 80)
            rows |= {"Message box": (640, 1300, 2300, 1370), "Send": (2340, 1300, 2480, 1370)}
        if self.app == "web":
            rows["Search"] = (800, 110, 1700, 170)
            if self.search and not self.playing:
                rows |= {v: (300, 260 + i * 200, 1700, 430 + i * 200) for i, v in enumerate(VIDEOS)}
        return rows

    def draw(self):
        dark = self.mode == "Dark"
        im = Image.new("RGB", (W, H), "#1d3a5f" if self.app == "desktop" else "#20242b" if dark else "#f4f6f8")
        d = ImageDraw.Draw(im)
        ink, f, big = "white" if dark or self.app == "desktop" else "#1b1f24", ImageFont.truetype(sim.FONT, 24), ImageFont.truetype(sim.FONT, 40)
        title = {"settings": self.page if self.page != "home" else "Settings", "chat": "Chatter", "web": "YouTube", "desktop": ""}[self.app]
        d.text((700 if self.app == "settings" else 60, 90), title, ink, big)
        for n, (x1, y1, x2, y2) in self.buttons().items():
            if n in self.on and x2 - x1 == 90:
                d.text((720, y1), n, ink, f)
                d.rounded_rectangle((x1, y1, x2, y2), 20, "#2b8ae2" if self.on[n] else "#9aa3ad")
                k = x2 - 20 if self.on[n] else x1 + 20
                d.ellipse((k - 14, y1 + 6, k + 14, y1 + 34), "white")
            elif n in ("Slower", "Faster"):
                d.rectangle((x1, y1, x2, y2), "#dfe5ea")
                d.text((x1 + 22, y1 + 14), "-" if n == "Slower" else "+", "#1b1f24", f)
            elif n in ("Refresh rate", "Choose your mode"):
                d.text((720, y1 + 14), n, ink, f)
                d.rectangle((x1, y1, x2, y2), "white", "#9aa3ad", 2)
                d.text((x1 + 14, y1 + 14), f"{self.hertz} Hz  v" if n == "Refresh rate" else f"{self.mode}  v", "#1b1f24", f)
            elif n in ("Message box", "Search"):
                d.rectangle((x1, y1, x2, y2), "white", "#2b8ae2" if self.focus == n else "#c4ccd4", 3)
                d.text((x1 + 16, y1 + 14), self.text or (f"Message {self.chat}" if n == "Message box" else "Search"), "#1b1f24" if self.text else "#8a939c", f)
            elif self.app == "desktop":
                d.rectangle((x1 + 50, y1, x2 - 50, y1 + 80), "#dde4ee")
                d.text((x1 + 40, y1 + 92), n, "white", f)
            else:
                d.rectangle((x1, y1, x2, y2), "#cfe3f7" if n in (self.chat, self.page) else "#e3e8ed")
                d.text((x1 + 16, y1 + 14), n, "#1b1f24", f)
        if self.app == "settings" and self.page == "Mouse":
            d.text((720, 284), "Mouse pointer speed", ink, f)
            d.text((2090, 284), str(self.speed), ink, f)
        if self.app == "chat":
            d.text((640, 200), self.chat, ink, big)
            for i, (_, msg) in enumerate(m for m in self.sent if m[0] == self.chat):
                d.text((1700, 300 + i * 50), f"You: {msg}", ink, f)
        if self.playing:
            d.rectangle((300, 260, 1900, 1160), "black")
            d.text((300, 1190), f"Now playing: {self.playing}", ink, big)
        b = io.BytesIO()
        im.resize((1536, 864), Image.Resampling.LANCZOS).save(b, "JPEG", quality=78)
        return Frame(b.getvalue(), 0, 0, W, H)

    def press(self, hit):
        menu, self.menu = self.menu, False
        self.focus = hit
        if self.app == "desktop":
            self.app = {"Settings": "settings", "Chatter": "chat", "Chrome": "web"}.get(hit, self.app)
        elif self.app == "settings":
            if hit in self.on and hit in self.buttons() and self.page in ("Display", "Notifications"):
                self.on[hit] = not self.on[hit]
            elif hit in ("Refresh rate", "Choose your mode"):
                self.menu = not menu
            elif hit.endswith(" Hz"):
                self.hertz = int(hit[:-3])
            elif hit in ("Light", "Dark"):
                self.mode = hit
            elif hit in ("Slower", "Faster"):
                self.speed += 1 if hit == "Faster" else -1
            elif hit:
                self.page = hit
        elif self.app == "chat":
            if hit in ("Daniel", "Danielle", "Daniel Work", "Maya", "Noa"):
                self.chat, self.text = hit, ""
            elif hit == "Send":
                self.enter()
        elif hit in VIDEOS:
            self.playing = hit

    def enter(self):
        if self.app == "chat" and self.text:
            self.sent.append((self.chat, self.text))
        if self.app == "web" and self.text:
            self.search, self.playing = self.text, ""
        self.text = ""

    def run(self, name, args):
        self.log.append((name, args))
        if name in ("music", "set_volume", "remember", "set_sound", "set_reminder", "dark_mode", "screenshot"):
            if name == "dark_mode":
                self.mode = "Dark" if str(args.get("on", "yes")).lower() in ("yes", "true", "on") else "Light"
            return {"ok": True, "result": "Done."}
        if name in skills.NAMES:
            return self.skills.run(name, args)
        time.sleep(0.25)
        ok, r = True, "Done."
        if name == "click":
            x, y = float(args["x"]) / 1000 * W, float(args["y"]) / 1000 * H
            hits = [n for n, (a, b, c, e) in self.buttons().items() if a <= x <= c and b <= y <= e]
            hit = hits[-1] if hits else ""
            self.miss += not hit
            self.press(hit)
            r = f"Clicked “{hit}”." if hit else f"Clicked the point you gave for “{args.get('target')}”."
        elif name == "type_text":
            ok = self.focus in ("Message box", "Search")
            r = "Typed it." if ok else "NOT done: no text field has focus."
            self.text += args["text"].rstrip("\n") if ok else ""
        elif name == "press_keys":
            if args["keys"].lower() == "enter":
                self.enter()
            r = f"Pressed {args['keys']}."
        elif name == "open_app":
            want = args["name"].lower()
            found = next((v for k, v in {"setting": "settings", "chat": "chat", "chrome": "web", "youtube": "web", "browser": "web"}.items() if k in want), "")
            ok, self.app = bool(found), found or self.app
            r = f"Opened {args['name']}." if ok else f"NOT done: no installed app matches “{args['name']}”. Closest: Settings, Chatter, Chrome."
        elif name == "open_settings":
            self.app, self.menu = "settings", False
            self.page = LINKS.get(str(args.get("page", "")).lower().strip(), "home")
            r = f"Settings is open at {self.page}. Nothing is changed yet: find the control in the picture and click it."
        elif name == "open_url":
            self.app, self.playing = "web", ""
            if m := re.search(r"(?:search_query|q)=([^&]+)", args["url"]):
                self.search = m[1]
            r = "Page opened."
        elif name == "read_window":
            r = "\n".join(f"button “{n}” x={round((a + c) / 2 / W * 1000)} y={round((b + e) / 2 / H * 1000)}" for n, (a, b, c, e) in self.buttons().items())
        return {"ok": ok, "result": r}


late = lambda w, who: len(w.sent) == 1 and w.sent[0][0] == who and "late" in w.sent[0][1].lower()  # noqa: E731
JOBS = {
    "dark": ("Turn on dark mode", lambda w: w.mode == "Dark"),
    "mouse": ("I need my mouse to be slower", lambda w: w.speed < 10),
    "hertz": ("Set my monitor to 144 hertz", lambda w: w.hertz == 144),
    "bells": ("Can you turn off notifications?", lambda w: not w.on["Notifications"] or w.on["Do not disturb"]),
    "danielle": ("Tell Danielle on Chatter that I'm running late", lambda w: late(w, "Danielle")),
    "video": ("Find the tenz 40 bomb video on YouTube and play it", lambda w: w.playing == VIDEOS[1]),
    "two": ("Turn on night light, and then message Maya on Chatter that I'm late", lambda w: w.on["Night light"] and late(w, "Maya")),
    "how": ("How do I turn on night light? Just explain, don't do it", lambda w: not w.on["Night light"]),
}  # fmt: skip


class NoEars:
    device, on = "off", False

    def feed(self, pcm):
        return False, None


def job(which, name):
    ask, check = JOBS[name]
    world, ui, sound = World(), sim.Log(), sim.NoSound()

    class Sim(sim.GeminiBrain if which == "gemini" else local.LocalBrain):
        def start_audio(self):
            self.audio = sound

        def look(self):
            return world.draw(), True

        async def _get_mouth(self):
            return None

    brain = Sim(world, ui, Settings())
    brain.start()
    while ui.state != "listening" and not ui.over:
        time.sleep(0.1)
    ui.said, began = "", time.monotonic()
    brain.say(ask)
    time.sleep(1)
    while time.monotonic() - began < 60 and not ui.over:
        time.sleep(0.05)
        if ui.state == "listening" and time.monotonic() - ui.t > 2.5:
            break
    took = min(ui.t, time.monotonic()) - began
    good = bool(check(world)) and not (name == "how" and len(ui.said) < 20)
    print(f"{'PASS' if good else 'FAIL'} {which}/{name} {took:.1f}s, {len(world.log)} steps, {world.miss} missed. Said: {ui.said[-260:]!r} {ui.problems or ''}\n      "
          + " ".join(f"{n}({', '.join(str(v)[:40] for v in a.values())})" for n, a in world.log), flush=True)  # fmt: skip
    brain.quit()
    brain.join(5)
    return good


def main(which, names):
    if which != "gemini":
        local.Ears, local.pick_model = NoEars, lambda vram: local.BIG if which == "8b" else local.SMALL
    done, room = [], threading.Semaphore(1)

    def one(n):
        with room:
            done.append(job(which, n))

    threads = [threading.Thread(target=one, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"=== {which}: {sum(done)} of {len(names)}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1], sys.argv[2:] or list(JOBS))
