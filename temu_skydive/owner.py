"""Voice lock: learns the owner's voice and keeps everyone else's away from the assistant. Runs only on this PC.

The idea comes from Open Ultron (github.com/codeWithNitish01/OpenUltron). The models are WeSpeaker ResNet34
(CC BY 4.0) and Silero VAD (MIT), run with sherpa-onnx, which the wake word already uses."""

from __future__ import annotations

import collections
import hashlib

import httpx
import numpy as np

from .config import DATA_DIR

FOLDER = DATA_DIR / "voice"
PRINT = FOLDER / "owner.npy"
_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
FILES = {
    "speaker.onnx": (_BASE + "speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",
                     "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b"),
    "vad.onnx": (_BASE + "asr-models/silero_vad.onnx",
                 "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
}  # fmt: skip
RATE = 16000
CHUNK = 0.04  # seconds in one microphone chunk
# Likeness needed to count as the owner. On 26 recorded speakers, 0.35 at 2 s never turned the owner away and let a
# stranger in 3% of the time. The quick first check is stricter, because failing it only means waiting for the second.
MATCH, MATCH_FIRST = 0.34, 0.42
TAIL = 0.4  # the detector calls it silence only after this long
FIRST, LAST = 1.2, 2.2  # seconds of speech before the first and the final verdict
TRUST = 3.0  # a pause this short is still the same person talking
SURE = 0.45  # to be heard over somebody who is already being ignored
LEARN = 10.0  # seconds of speech needed to learn a voice


def download() -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in FILES.items():
        path = FOLDER / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        r = httpx.get(url, follow_redirects=True, timeout=120)
        r.raise_for_status()
        if hashlib.sha256(r.content).hexdigest() != digest:
            raise ValueError("the voice model download is damaged")
        part = path.with_suffix(".part")
        part.write_bytes(r.content)
        part.replace(path)


def learned() -> bool:
    return PRINT.exists()


def forget() -> None:
    PRINT.unlink(missing_ok=True)


class Detector:
    """Is anybody speaking right now?"""

    def __init__(self) -> None:
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(FOLDER / "vad.onnx")
        config.silero_vad.min_silence_duration = TAIL
        config.silero_vad.min_speech_duration = 0.1
        config.sample_rate = RATE
        self._vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)

    def speech(self, pcm: bytes) -> bool:
        self._vad.accept_waveform(np.frombuffer(pcm, np.int16).astype(np.float32) / 32768)
        while not self._vad.empty():
            self._vad.pop()
        return self._vad.is_speech_detected()


class Voices:
    """Turns speech into a voiceprint, and compares it with the owner's."""

    def __init__(self) -> None:
        import sherpa_onnx

        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(FOLDER / "speaker.onnx"), num_threads=2)
        self._net = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        self.owner = np.load(PRINT) if learned() else None

    def print_of(self, pcm: bytes) -> np.ndarray:
        stream = self._net.create_stream()
        stream.accept_waveform(RATE, np.frombuffer(pcm, np.int16).astype(np.float32) / 32768)
        stream.input_finished()
        v = np.array(self._net.compute(stream), np.float32)
        return v / np.linalg.norm(v)

    def score(self, pcm: bytes) -> float:
        return float(self.print_of(pcm) @ self.owner)

    def learn(self, speech: bytes) -> None:
        third = len(speech) // 6 * 2
        parts = [self.print_of(speech[i * third : (i + 1) * third]) for i in range(3)]
        if min(parts[0] @ parts[1], parts[0] @ parts[2], parts[1] @ parts[2]) < MATCH:
            raise ValueError("that didn't sound like one person. Try again somewhere quiet, with only you talking")
        mean = np.mean(parts, axis=0)
        self.owner = mean / np.linalg.norm(mean)
        np.save(PRINT, self.owner)


class Gate:
    """Sits between the microphone and the brain. Other people's speech comes out as silence.

    A new sentence is held back until it is clear who is talking, then released in one go, so nothing is cut off.
    Something as short as "yes" can't be judged and is let through."""

    def __init__(self, speech, score) -> None:
        self._speech, self._score = speech, score
        self._held: collections.deque[bytes] = collections.deque()
        self._state = "quiet"  # quiet, judging, open, shut
        self._clip: list[bytes] = []  # the sentence so far, only while it still has to be judged
        self._since = TRUST  # seconds since the owner last spoke
        self._tried = False
        self._sure = False  # this sentence was recognised, so what follows it can be trusted for a moment

    def feed(self, chunk: bytes) -> list[bytes]:
        talking = self._speech(chunk)
        silence = bytes(len(chunk))
        if self._state == "quiet":
            self._since += CHUNK
            self._held.append(chunk)
            while len(self._held) > 10:
                self._held.popleft()
            if not talking:
                return [silence] if self._since >= TRUST else [chunk]
            self._clip, self._tried, self._sure = list(self._held), False, False
            self._state = "open" if self._since < TRUST else "judging"
            return [chunk] if self._state == "open" else [silence]
        if self._clip and self._state != "shut":
            self._clip.append(chunk)
        was = self._state
        if self._state == "shut":
            self._again(chunk)
        elif self._clip:
            self._judge(talking)
        if self._state == "open":
            out = list(self._clip) if was != "open" else [chunk]
            if was != "open":
                self._clip = []
        else:
            out = [silence]
        if not talking:
            self._since = 0.0 if self._sure else self._since + len(self._held) * CHUNK
            self._state, self._clip = "quiet", []
            self._held.clear()
        return out

    def _again(self, chunk: bytes) -> None:
        """A TV may never pause, so keep checking whether the owner is talking over it."""
        self._clip.append(chunk)
        if len(self._clip) * CHUNK >= FIRST + 0.4:
            if self._score(b"".join(self._clip)) >= SURE:
                self._state, self._sure = "open", True
            else:
                self._clip = self._clip[-10:]

    def _judge(self, talking: bool) -> None:
        length = (len(self._clip) - 10) * CHUNK
        if not talking and length < FIRST:
            self._state = "open"  # too short to tell
            return
        if talking and length < (LAST if self._tried else FIRST):
            return
        self._tried = True
        if self._score(b"".join(self._clip)) >= (MATCH if length >= LAST or not talking else MATCH_FIRST):
            if self._state == "open":
                self._clip = []  # already flowing, and it is still them
            self._state, self._sure = "open", True
        elif not talking or length >= LAST:
            self._state, self._clip, self._since = "shut", [], TRUST
            self._sure = False
