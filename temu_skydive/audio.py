"""Microphone in, voice out, with echo cancellation so it doesn't hear itself on speakers."""

from __future__ import annotations

import threading

import numpy as np
import sounddevice as sd
from livekit import rtc

MIC_RATE = 16000
OUT_RATE = 24000


def devices(kind: str) -> list[str]:
    """Names of WASAPI devices. kind is 'input' or 'output'."""
    try:
        api = next(i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"])
        return [d["name"] for d in sd.query_devices() if d["hostapi"] == api and d[f"max_{kind}_channels"] > 0]
    except (StopIteration, sd.PortAudioError):
        return []


def _find(kind: str, name: str) -> int | None:
    for i, d in enumerate(sd.query_devices()):
        api = sd.query_hostapis(d["hostapi"])
        if "WASAPI" not in api["name"] or d[f"max_{kind}_channels"] == 0:
            continue
        if d["name"] == name or (not name and api[f"default_{kind}_device"] == i):
            return i
    return None


class Echo:
    """WebRTC echo cancellation. Both sides must be fed exact 10 ms frames."""

    def __init__(self) -> None:
        self._apm = rtc.AudioProcessingModule(
            echo_cancellation=True, noise_suppression=True, high_pass_filter=True, auto_gain_control=True
        )
        self._lock = threading.Lock()

    def delay(self, ms: int) -> None:
        with self._lock:
            self._apm.set_stream_delay_ms(ms)

    def played(self, pcm: bytes) -> None:
        frame = rtc.AudioFrame(bytearray(pcm), OUT_RATE, 1, len(pcm) // 2)
        with self._lock:
            self._apm.process_reverse_stream(frame)

    def clean(self, pcm: bytes) -> bytes:
        frame = rtc.AudioFrame(bytearray(pcm), MIC_RATE, 1, len(pcm) // 2)
        with self._lock:
            self._apm.process_stream(frame)
        return bytes(frame.data.cast("b"))


class Audio:
    def __init__(self, on_mic, on_level, mic: str = "", speaker: str = "") -> None:
        self._on_mic, self._on_level = on_mic, on_level  # called on audio threads
        self._mic_name, self._speaker_name = mic, speaker
        self.muted = False
        self.speak = True
        self._echo = Echo()
        self._out = bytearray()
        self._lock = threading.Lock()
        self._chunk = bytearray()
        self._ticks = 0
        self._in_stream: sd.RawInputStream | None = None
        self._out_stream: sd.RawOutputStream | None = None

    def start(self) -> list[str]:
        """Returns problems in plain words. Typing still works without a mic."""
        problems = []
        wasapi = sd.WasapiSettings(auto_convert=True)
        try:
            self._out_stream = sd.RawOutputStream(
                OUT_RATE, OUT_RATE // 100, _find("output", self._speaker_name), 1, "int16",
                callback=self._play_cb, extra_settings=wasapi,
            )  # fmt: skip
            self._out_stream.start()
        except (sd.PortAudioError, ValueError):
            self._out_stream = None
            problems.append("No speaker found, so I'll answer in text.")
        try:
            self._in_stream = sd.RawInputStream(
                MIC_RATE, MIC_RATE // 100, _find("input", self._mic_name), 1, "int16",
                callback=self._mic_cb, extra_settings=wasapi,
            )  # fmt: skip
            self._in_stream.start()
        except (sd.PortAudioError, ValueError):
            self._in_stream = None
            problems.append("No microphone found. You can type instead.")
        latency = sum(s.latency for s in (self._in_stream, self._out_stream) if s)
        self._echo.delay(min(int(latency * 1000), 400))
        return problems

    def _mic_cb(self, data, frames, _time, _status) -> None:
        pcm = self._echo.clean(bytes(data))
        if self.muted:
            pcm = bytes(len(pcm))
        self._ticks += 1
        if self._ticks % 5 == 0:
            samples = np.frombuffer(pcm, np.int16).astype(np.float32)
            self._on_level(min(1.0, float(np.sqrt((samples**2).mean())) / 3500))
        self._chunk += pcm
        if len(self._chunk) >= 1280:  # 40 ms
            chunk, self._chunk = bytes(self._chunk), bytearray()
            if not self.muted:
                self._on_mic(chunk)

    def _play_cb(self, out, frames, _time, _status) -> None:
        need = frames * 2
        with self._lock:
            data = bytes(self._out[:need])
            del self._out[:need]
        data += bytes(need - len(data))
        out[:] = data
        self._echo.played(data)

    def play(self, pcm: bytes) -> None:
        if self.speak and self._out_stream:
            with self._lock:
                self._out += pcm

    def hush(self) -> None:
        with self._lock:
            self._out.clear()

    @property
    def talking(self) -> bool:
        return bool(self._out)

    def stop(self) -> None:
        self.hush()
        for s in (self._in_stream, self._out_stream):
            if s:
                s.abort(ignore_errors=True)
                s.close(ignore_errors=True)
        self._in_stream = self._out_stream = None
