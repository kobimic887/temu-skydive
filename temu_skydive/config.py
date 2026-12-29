"""Settings on disk, API key in Windows Credential Manager, and the action log."""

from __future__ import annotations

import json
import os
import subprocess
import time
import winreg
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import keyring

APP = "Temu Skydive"
DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "TemuSkydive"
SETTINGS = DATA_DIR / "settings.json"
ACTION_LOG = DATA_DIR / "actions.jsonl"
ROOT = Path(__file__).resolve().parent.parent


def _startup_dir() -> Path:
    """The real Startup folder, which OneDrive often redirects away from %APPDATA%."""
    try:
        key = r"Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "Startup")[0]))
    except OSError:
        return Path(os.environ.get("APPDATA", Path.home())) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


STARTUP = _startup_dir()
START_LINK = STARTUP / f"{APP}.lnk"

# All of these have a free tier. If one is out of quota the next is tried.
MODELS = ["gemini-live-1", "gemini-4-live", "gemini-3.8-live"]
VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede", "Orus", "Leda", "Zephyr"]


@dataclass
class Settings:
    name: str = "Skydive"  # what the assistant is called
    user: str = ""  # what it calls the person using it
    city: str = ""  # for "what's the weather"
    wake: bool = False  # only answer after hearing the name
    only_me: bool = False  # ignore every voice but the owner's
    voice: str = "Charon"
    speak: bool = True
    mic: str = ""  # device name, empty = Windows default
    speaker: str = ""
    auto_update: bool = True  # apply new versions on their own, with a chance to postpone
    hotkey: str = "ctrl+shift+space"
    mute_key: str = "ctrl+alt+m"  # not ctrl+shift+m: Discord uses that. Empty = none
    brain: str = "gemini"  # or "local"

    @classmethod
    def load(cls) -> Settings:
        try:
            raw = json.loads(SETTINGS.read_text("utf-8"))
            known = {f.name: type(f.default) for f in fields(cls)}
            return cls(**{k: v for k, v in raw.items() if k in known and isinstance(v, known[k])})
        except (OSError, ValueError, AttributeError):
            return cls()

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), "utf-8")


def autostart_on() -> bool:
    return START_LINK.exists()


def set_autostart(on: bool) -> None:
    """A shortcut in the Startup folder. No admin rights, and the user can delete it there by hand too."""
    if not on:
        START_LINK.unlink(missing_ok=True)
        return
    STARTUP.mkdir(parents=True, exist_ok=True)
    # The paths go through the environment, not the command line: PowerShell's -Command does not fill $args.
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:SD_LINK);"
        "$s.TargetPath=$env:SD_TARGET;$s.WorkingDirectory=$env:SD_DIR;"
        "$s.WindowStyle=7;$s.Description=$env:SD_DESC;$s.Save()"
    )
    env = {**os.environ, "SD_LINK": str(START_LINK), "SD_TARGET": str(ROOT / "Skydive.bat"), "SD_DIR": str(ROOT), "SD_DESC": APP}
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env, capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[:200] or "PowerShell could not create the shortcut")


def clean_name(name: str) -> str:
    return " ".join(name.split())[:24].strip() or Settings.name


def get_api_key(service: str = "gemini") -> str:
    env = os.environ.get(f"{service.upper()}_API_KEY", "").strip()
    if env:
        return env
    try:
        return (keyring.get_password(APP, service) or "").strip()
    except keyring.errors.KeyringError:
        return ""


def set_api_key(key: str, service: str = "gemini") -> None:
    keyring.set_password(APP, service, key.strip())


def log_action(tool: str, args: dict, outcome: str) -> None:
    """Append one action. Typed text and messages are logged by length only: they may be private."""
    private = {"text", "body", "subject", "arguments"}
    args = {k: (f"<{len(str(v))} chars>" if k in private else v) for k, v in args.items()}
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with ACTION_LOG.open("a", encoding="utf-8") as f:
            row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, "args": args, "outcome": outcome}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
