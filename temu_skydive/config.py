"""Settings on disk, API key in Windows Credential Manager, and the action log."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path

import keyring

APP = "Temu Skydive"
DATA_DIR = Path(os.environ.get("APPDATA", Path.home())) / "TemuSkydive"
SETTINGS = DATA_DIR / "settings.json"
ACTION_LOG = DATA_DIR / "actions.jsonl"

# All of these have a free tier. If one is out of quota the next is tried.
MODELS = ["gemini-live-1", "gemini-4-live", "gemini-3.8-live"]
VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede", "Orus", "Leda", "Zephyr"]


@dataclass
class Settings:
    name: str = "Skydive"  # what the assistant is called
    voice: str = "Charon"
    speak: bool = True
    mic: str = ""  # device name, empty = Windows default
    speaker: str = ""
    hotkey: str = "ctrl+shift+space"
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


def clean_name(name: str) -> str:
    return " ".join(name.split())[:24].strip() or Settings.name


def get_api_key() -> str:
    env = os.environ.get("GEMINI_API_KEY", "").strip()
    if env:
        return env
    try:
        return (keyring.get_password(APP, "gemini") or "").strip()
    except keyring.errors.KeyringError:
        return ""


def set_api_key(key: str) -> None:
    keyring.set_password(APP, "gemini", key.strip())


def log_action(tool: str, args: dict, outcome: str) -> None:
    """Append one action. Typed text is logged by length only: it may be private."""
    args = {k: (f"<{len(v)} chars>" if k == "text" else v) for k, v in args.items()}
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with ACTION_LOG.open("a", encoding="utf-8") as f:
            row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, "args": args, "outcome": outcome}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
