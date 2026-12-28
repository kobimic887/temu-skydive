"""On-device text-to-speech for local mode: Kokoro for English, Phonikud with Piper for Hebrew."""

from __future__ import annotations

import json
import re

import httpx
import numpy as np

from .audio import OUT_RATE
from .config import DATA_DIR

FOLDER = DATA_DIR / "voices"
_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_HEBREW = "https://huggingface.co/thewh1teagle/phonikud-tts-checkpoints/resolve/main/"
FILES = {
    "kokoro-v1.0.onnx": _KOKORO + "kokoro-v1.0.onnx",
    "voices-v1.0.bin": _KOKORO + "voices-v1.0.bin",
    "shaul.onnx": _HEBREW + "shaul.onnx",
    "model.config.json": _HEBREW + "model.config.json",
    "phonikud-1.0.int8.onnx": "https://huggingface.co/thewh1teagle/phonikud-onnx/resolve/main/phonikud-1.0.int8.onnx",
}
_HE = r"\u0590-\u05ff"


def split_languages(text: str) -> list[tuple[str, str]]:
    """'פותח את Discord' -> [('he', 'פותח את'), ('en', 'Discord')]. Numbers stay with their neighbours."""
    if not re.search(f"[{_HE}]", text):
        return [("en", text.strip())] if re.search(r"\w", text) else []
    parts = re.split(r"([A-Za-z][A-Za-z0-9'’.&+-]*(?:\s+[A-Za-z][A-Za-z0-9'’.&+-]*)*)", text)
    out = [("en" if i % 2 else "he", p.strip()) for i, p in enumerate(parts)]
    return [(lang, p) for lang, p in out if re.search(r"\w", p)]


def download(progress) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        path = FOLDER / name
        if path.exists():
            continue
        part = path.with_suffix(".part")
        with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r, part.open("wb") as f:
            r.raise_for_status()
            total, done = int(r.headers.get("content-length", 0)), 0
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
                done += len(chunk)
                progress(name, 100 * done // total if total else 0)
        if total and done != total:
            raise OSError(f"{name} did not download completely")
        part.replace(path)


def windows_voice(text: str, instead: str = "I need your OK. Yes or no?") -> bytes:
    """The voice built into Windows. Used for approval questions while Gemini has to stay silent."""
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    hebrew = bool(re.search(f"[{_HE}]", text))
    voices = voice.GetVoices(f"Language={'40D' if hebrew else '409'}")
    if hebrew and not voices.Count:  # few PCs have a Hebrew voice, but the card shows the details anyway
        text, voices = instead, voice.GetVoices("Language=409")
    if voices.Count:
        voice.Voice = voices.Item(0)
    stream = comtypes.client.CreateObject("SAPI.SpMemoryStream")
    stream.Format.Type = 26  # 24 kHz, 16 bit, mono
    voice.AudioOutputStream = stream
    voice.Speak(text)
    return bytes(stream.GetData())


class Mouth:
    def __init__(self) -> None:
        from kokoro_onnx import Kokoro
        from phonikud_onnx import Phonikud
        from piper_onnx import Piper

        at = lambda name: str(FOLDER / name)  # noqa: E731
        self._english = Kokoro(at("kokoro-v1.0.onnx"), at("voices-v1.0.bin"))
        self._nikud = Phonikud(at("phonikud-1.0.int8.onnx"))
        # Piper opens this file with the Windows code page, so hand it a pure ASCII copy.
        plain = FOLDER / "model.config.ascii.json"
        plain.write_text(json.dumps(json.loads((FOLDER / "model.config.json").read_text("utf-8"))), "ascii")
        self._hebrew = Piper(at("shaul.onnx"), str(plain))
        self.say("Ready. מוכן.")  # the first run is slow, so get it over with

    def say(self, text: str) -> bytes:
        """24 kHz mono PCM."""
        return b"".join(self._one(lang, part) for lang, part in split_languages(text))

    def _one(self, lang: str, text: str) -> bytes:
        if lang == "he":
            from phonikud import phonemize

            phonemes = phonemize(self._nikud.add_diacritics(text))
            samples, rate = self._hebrew.create(phonemes, is_phonemes=True)
        else:
            samples, rate = self._english.create(text, voice="am_michael", speed=1.1)
        samples = np.asarray(samples)
        samples = samples.astype(np.float32) / (32768 if samples.dtype == np.int16 else 1)
        if rate != OUT_RATE:
            n = len(samples) * OUT_RATE // rate
            samples = np.interp(np.arange(n) * rate / OUT_RATE, np.arange(len(samples)), samples)
        return (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()
