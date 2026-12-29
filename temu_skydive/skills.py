"""Everything it can do without the screen: lookups, memory, reminders and PC status."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta

from . import apps, guard, music, volume, web
from .config import DATA_DIR
from .web import _tool

TOOLS = [
    *web.TOOLS,
    _tool("remember", "Save a lasting fact, preference or routine the user told you themselves.", ["fact"],
          fact="One short sentence, e.g. 'Work mode means: open Discord and Chrome'"),
    _tool("forget", "Delete something you remember.", ["about"], about="A few words from it"),
    _tool("set_reminder", "Remind the user out loud later, or do a task for them later. Give minutes or at.", ["text"],
          text="What to say, or the task", task="'yes' if you should do it then, e.g. a daily mail briefing",
          minutes="Minutes from now, e.g. '10'", at="'HH:MM' or 'YYYY-MM-DD HH:MM'", daily="'yes' to repeat every day"),
    _tool("list_reminders", "List the reminders that are set.", []),
    _tool("cancel_reminder", "Cancel a reminder.", ["about"], about="A few words from it"),
    _tool("set_sound", "Mute or unmute yourself when the user asks. 'Mute', 'be quiet' or 'stop talking' means voice off: you still "
          "listen and answer in writing. Only 'stop listening' or 'mute my mic' means microphone off.", ["what", "on"],
          what="'voice' or 'microphone'", on="'yes' or 'no'"),
    _tool("music", "Control the music or video that is playing in any app, also during a game. Always use this for play, pause, "
          "skip and what's playing, never keys or the app's window.", ["action"],
          action="'play' (resume), 'pause', 'next', 'previous' or 'now_playing'", app="Only if they name one, e.g. 'Spotify'"),
    _tool("set_volume", "Set or read the volume of the PC, or of one app or the game only. Works during a game.", [],
          percent="'0' to '100', '+10' / '-10' to change it, 'mute' or 'unmute'. Empty to read it",
          app="Only if they mean one app: its name, 'game' for the game they are in, or 'list' for every app with sound"),
    _tool("pc_status", "The time, and how this PC is doing: processor, memory, graphics card, disk, battery.", []),
]  # fmt: skip
NAMES = {t["name"] for t in TOOLS} | apps.NAMES
SECRET = re.compile(r"password|passcode|\bpin\b|api key|secret key|סיסמ|קוד סודי", re.I)


class Store:
    """A small JSON list on disk. Written to a new file first, so a crash can't empty it."""

    def __init__(self, name: str) -> None:
        self.path, self.lock = DATA_DIR / name, threading.RLock()
        try:
            rows = json.loads(self.path.read_text("utf-8"))
            self.rows: list[dict] = [r for r in rows if isinstance(r, dict) and isinstance(r.get("text"), str)]
        except (OSError, ValueError, TypeError):
            self.rows = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_suffix(".tmp")
        fresh.write_text(json.dumps(self.rows, ensure_ascii=False, indent=1), "utf-8")
        fresh.replace(self.path)

    def find(self, about: str) -> dict | None:
        want = set(re.findall(r"\w+", about.lower()))
        score = lambda r: len(want & set(re.findall(r"\w+", r["text"].lower())))  # noqa: E731
        best = max(self.rows, key=score, default=None)
        return best if best and score(best) >= max(1, len(want) / 2) else None


class Memory(Store):
    LIMIT, LENGTH, PROMPT = 60, 200, 2500

    def __init__(self) -> None:
        super().__init__("memory.json")

    def add(self, fact: str) -> str:
        fact = " ".join(fact.split())[: self.LENGTH]
        if not fact:
            return "NOT done: nothing to remember."
        if SECRET.search(fact) or guard.text_refusal(fact, False):
            return "NOT done: passwords, PINs and card numbers are never saved. Tell the user."
        with self.lock:
            if any(r["text"].lower() == fact.lower() for r in self.rows):
                return "You already remember that."
            if len(self.rows) >= self.LIMIT:
                return "NOT done: memory is full. Ask the user what to forget."
            self.rows.append({"text": fact, "at": time.strftime("%Y-%m-%d")})
            self.save()
        return f"Remembered: {fact}"

    def replace(self, lines: list[str]) -> None:
        """From the memory window, where the user can edit everything."""
        old = {r["text"]: r for r in self.rows}
        lines = [t for line in lines if (t := " ".join(line.split())[: self.LENGTH])]
        with self.lock:
            self.rows = [old.get(t, {"text": t, "at": time.strftime("%Y-%m-%d")}) for t in dict.fromkeys(lines)][: self.LIMIT]
            self.save()

    def text(self) -> str:
        out, size = [], 0
        for r in reversed(self.rows):
            size += len(r["text"]) + 3
            if size > self.PROMPT:
                break
            out.append(f"- {r['text']}")
        return "\n".join(reversed(out)) or "- Nothing yet."


def when(now: datetime, minutes: str = "", at: str = "") -> datetime:
    if str(minutes).strip():
        value = float(minutes)
        if not 0 < value <= 60 * 24 * 366:
            raise ValueError("minutes must be more than 0")
        return now + timedelta(minutes=value)
    at = str(at).strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", at):
        hour, minute = map(int, at.split(":"))
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return due if due > now else due + timedelta(days=1)
    due = datetime.strptime(at.replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    if due <= now:
        raise ValueError("that time has passed")
    return due


class Reminders(Store):
    def __init__(self) -> None:
        super().__init__("reminders.json")
        self.rows = [r for r in self.rows if isinstance(r.get("due"), (int, float))]

    def due(self) -> list[tuple[str, bool]]:
        """Takes out what is due now. Missed ones from while the app was closed say so."""
        now, out = time.time(), []
        with self.lock:
            for r in [r for r in self.rows if r["due"] <= now]:
                late = now - r["due"] > 120
                note = f" (this was for {datetime.fromtimestamp(r['due']):%d/%m %H:%M})" if late else ""
                out.append((r["text"] + note, bool(r.get("task"))))
                if r.get("daily"):
                    due = datetime.fromtimestamp(r["due"])
                    while due.timestamp() <= now:
                        due += timedelta(days=1)
                    r["due"] = due.timestamp()
                else:
                    self.rows.remove(r)
            if out:
                self.save()
        return out


class Skills(web.Web):
    def __init__(self) -> None:
        super().__init__()
        self.memory, self.reminders, self.apps = Memory(), Reminders(), apps.Apps()
        self.sound = lambda what, on: None  # set by the panel

    def tools(self) -> list[dict]:
        return [*TOOLS, *self.apps.tools()]

    def run(self, name: str, args: dict) -> dict:
        if name in apps.NAMES:
            try:
                result = {"ok": True, "result": getattr(self.apps, name)(**args)}
            except apps.AppError as e:
                result = {"ok": False, "result": f"NOT done: {e}"}
            except TypeError:
                result = {"ok": False, "result": f"NOT done: wrong arguments for {name}."}
            except Exception as e:  # noqa: BLE001 - the model needs to know, whatever it was
                result = {"ok": False, "result": f"NOT done: {type(e).__name__}: {str(e)[:120]}"}
        else:
            result = super().run(name, args)
        if str(result["result"]).startswith("NOT done"):
            result["ok"] = False
        return result | {"time": time.strftime("%H:%M")}

    def remember(self, fact: str) -> str:
        return self.memory.add(fact)

    def forget(self, about: str) -> str:
        with self.memory.lock:
            row = self.memory.find(about)
            if not row:
                return "NOT done: nothing like that is remembered."
            self.memory.rows.remove(row)
            self.memory.save()
        return f"Forgot: {row['text']}"

    def set_reminder(self, text: str, minutes: str = "", at: str = "", daily: str = "", task: str = "") -> str:
        due = when(datetime.now(), minutes, at)
        repeat, act = (str(v).lower() in ("yes", "true") for v in (daily, task))
        with self.reminders.lock:
            self.reminders.rows.append({"text": " ".join(text.split())[:200], "due": due.timestamp(), "daily": repeat, "task": act})
            self.reminders.save()
        return f"{'Task' if act else 'Reminder'} set for {due:%A %d/%m at %H:%M}{', every day' if repeat else ''}. It only works while {'a session is on' if act else 'the app is open'}."

    def list_reminders(self) -> str:
        rows = sorted(self.reminders.rows, key=lambda r: r["due"])
        return "; ".join(f"{datetime.fromtimestamp(r['due']):%a %d/%m %H:%M}{' daily' if r.get('daily') else ''}: {r['text']}"
                         for r in rows) or "No reminders are set."  # fmt: skip

    def cancel_reminder(self, about: str) -> str:
        with self.reminders.lock:
            row = self.reminders.find(about)
            if not row:
                return "NOT done: no reminder like that."
            self.reminders.rows.remove(row)
            self.reminders.save()
        return f"Cancelled: {row['text']}"

    def set_sound(self, what: str, on: str) -> str:
        mic, on = "mic" in str(what).lower(), str(on).strip().lower() in ("yes", "true", "on", "1")
        self.sound("mic" if mic else "voice", on)
        if mic:
            return "The microphone is on." if on else "The microphone is off. The user turns it on again with the button on the panel."
        return "Your voice is on." if on else "Your voice is off. You still listen, and your answers show as text."

    def music(self, action: str, app: str = "") -> str:
        return music.control(str(action), str(app))

    def set_volume(self, percent: str = "", app: str = "") -> str:
        text = str(percent).strip().lower().rstrip("%")
        if app := str(app).strip():
            return volume.for_app(app, text)
        if text in ("mute", "unmute"):
            volume.mute(text == "mute")
            return "The PC is muted." if text == "mute" else f"The PC is unmuted, at {volume.get()}%."
        if text:
            level = volume.get() + int(float(text)) if text[0] in "+-" else int(float(text))
            volume.put(max(0, min(level, 100)))
        return f"The volume is {volume.get()}%."

    def pc_status(self) -> str:
        import psutil

        gb = 1024**3
        ram, disk, battery = psutil.virtual_memory(), psutil.disk_usage("C:\\"), psutil.sensors_battery()
        out = [
            time.strftime("%A %d/%m/%Y %H:%M"),
            f"processor {psutil.cpu_percent(0.4):.0f}% busy",
            f"memory {ram.used / gb:.0f} of {ram.total / gb:.0f} GB used",
            f"drive C {disk.free / gb:.0f} GB free",
            f"on for {(time.time() - psutil.boot_time()) / 3600:.0f} hours",
        ]
        if battery:
            out.append(f"battery {battery.percent:.0f}%{', charging' if battery.power_plugged else ''}")
        try:
            q = ["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"]  # fmt: skip
            row = subprocess.run(q, capture_output=True, text=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW)
            name, heat, load, used, total = (x.strip() for x in row.stdout.splitlines()[0].split(","))
            out.append(f"{name} at {heat}°C, {load}% busy, {int(used) / 1024:.0f} of {int(total) / 1024:.0f} GB used")
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
        return "; ".join(out) + "."
