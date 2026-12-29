"""Local brain: Whisper hears, Qwen3-VL (through Ollama) sees and decides, Kokoro and Phonikud speak. Nothing leaves the PC."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np

from . import apps, guard, skills
from .actions import TOOLS
from .audio import MIC_RATE
from .brain import DO_IT, OWN_LOOKUP, Brain, only_explains, promises_more, unproven
from .voices import Mouth, download

OLLAMA = "http://127.0.0.1:11434"
BIG, SMALL = "qwen3-vl:8b-instruct", "qwen3-vl:4b-instruct"
MAX_STEPS = 30
ROOM = 5000  # characters of conversation that fit next to the instructions, the tools and the picture
ALL_TOOLS = [*skills.TOOLS, *apps.TOOLS, *TOOLS]  # what it may name; it is only offered what is connected
SENTENCE = re.compile(r"(?<=[.!?…。])\s+|\n+")


def vram_mb() -> int:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout  # fmt: skip
        return max(int(x) for x in out.split())
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def pick_model(vram: int) -> str:
    """12 GB cards (4070) get 8B. 8 GB cards (4060) get 4B, which leaves room for Whisper."""
    return BIG if vram >= 11000 else SMALL


class Ears:
    """Finds where speech starts and stops, then transcribes it."""

    START, STOP, QUIET_MS = 0.6, 0.35, 650

    def __init__(self) -> None:
        # Whisper on the GPU needs NVIDIA's DLLs, which pip puts inside site-packages.
        for pkg in ("cublas", "cudnn"):
            for base in sys.path:
                folder = Path(base) / "nvidia" / pkg / "bin"
                if folder.is_dir():
                    os.add_dll_directory(str(folder))
                    os.environ["PATH"] = f"{folder};{os.environ['PATH']}"
        from faster_whisper import WhisperModel
        from faster_whisper.vad import get_vad_model

        self._vad = get_vad_model()
        try:
            self.whisper = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
            list(self.whisper.transcribe(np.zeros(MIC_RATE, np.float32), language="en")[0])
            self.device = "GPU"
        except (RuntimeError, ValueError, OSError) as e:
            print(f"whisper falls back to the CPU: {e}", flush=True)
            self.whisper = WhisperModel("small", device="cpu", compute_type="int8")
            self.device = "CPU"
        self.reset()

    def reset(self) -> None:
        self.recent = np.zeros(0, np.float32)
        self.speech: list[np.ndarray] = []
        self.on = False
        self.quiet = 0

    def feed(self, pcm: bytes) -> tuple[bool, np.ndarray | None]:
        """Give it ~120 ms at a time. Returns (speech just started, finished utterance)."""
        new = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        self.recent = np.concatenate([self.recent, new])[-MIC_RATE // 2 :]
        window = self.recent[-(len(self.recent) // 512) * 512 :] if len(self.recent) >= 512 else None
        if window is None:
            return False, None
        probs = np.asarray(self._vad(window)).ravel()[-4:]
        p = float(probs.max())
        if not self.on:
            if p < self.START:
                return False, None
            self.on, self.quiet = True, 0
            self.speech = [self.recent.copy()]
            return True, None
        self.speech.append(new)
        self.quiet = 0 if p > self.STOP else self.quiet + len(new) * 1000 // MIC_RATE
        total = sum(map(len, self.speech))
        if self.quiet < self.QUIET_MS and total < 30 * MIC_RATE:
            return False, None
        audio = np.concatenate(self.speech)
        self.on, self.speech = False, []
        return False, audio if total > 0.7 * MIC_RATE else None

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.whisper.transcribe(audio, beam_size=3, vad_filter=True, condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.7).strip()


_CALL = re.compile(rf"^\W*(?:tool_call\W+)?({'|'.join(t['name'] for t in ALL_TOOLS)})\b(.*)", re.S)


def rescue_call(text: str) -> dict | None:
    """Small models sometimes write a tool call as text. Read it instead of saying it out loud."""
    if m := re.search(r"\{.*\}", text, re.S):
        try:
            row = json.loads(m.group())
            if row.get("name") in {t["name"] for t in ALL_TOOLS}:
                return {"function": {"name": row["name"], "arguments": row.get("arguments") or {}}}
        except (ValueError, AttributeError):
            pass
    if not (m := _CALL.match(text)):
        return None
    pairs = re.findall(r'(\w+)\s*[=:]\s*(?:"([^"]*)"|([-\w.]+))', m.group(2))
    if not pairs and "tool_call" not in text:
        return None
    return {"function": {"name": m.group(1), "arguments": {k: a or b for k, a, b in pairs}}}


CLAIM = re.compile(
    r"\b(?:I(?:'m| am|'ve| have|'ll| will) (?:now |just )?(?:open|activat|launch|start|clos|send|sent|sett|set|add|click|typ|turn|play|paus|"
    r"check|look)\w*|(?:opening|launching|activating|sending|starting|closing|is (?:now )?(?:open|opening|active|activated))\b)|"
    r"(?:^|\s)(?:פותח|פתחתי|שולח|שלחתי|מפעיל|הפעלתי|סוגר|סגרתי|בודק)",
    re.I,
)
NUDGE = ("[From the app: you called no tool, so nothing has happened yet. If you said you would do something, call the tools "
         "for it now. If you can't, say so.]")  # fmt: skip


CARRY_ON = ("[From the app: you stopped, but it looks unfinished. Don't say what you will do. If there are steps left, call the tool "
            "for the next one now. If it is all done, say so in a few words.]")  # fmt: skip
SAID_ONLY = ("[From the app: you said “{}” but called no tool, so that has NOT happened. It is the only thing left to do. Answer with a "
             "tool call for its first step, such as open_app or click, and no words.]")  # fmt: skip
NOT_YET = ("[From the app: it is NOT done. You only opened, read or typed something and clicked nothing after that, so nothing has "
           "changed yet. Call the tool for the next step now: click the switch, button or field that does it, or press enter. Only if "
           "the picture shows it was already that way before you came, say that it was.]")  # fmt: skip


def empty_claim(said: str) -> bool:
    """Small models sometimes say they are doing something and then don't."""
    return bool(CLAIM.search(said.replace("’", "'"))) and not said.rstrip().endswith("?")


def looks_like_call(text: str) -> bool:
    """Decided on the first characters, so real speech is not held back."""
    head = text.lstrip()
    names = [t["name"] for t in ALL_TOOLS]
    return head[:1] in ("<", "{") or any(n.startswith(head) or re.match(rf"{n}\s+\w+\s*=", head) or head.strip() == n
                                         for n in names)


class LocalBrain(Brain):
    lookup = OWN_LOOKUP

    async def session(self) -> None:
        try:
            import faster_whisper  # noqa: F401
            import kokoro_onnx  # noqa: F401
        except ImportError:
            self.ui.problem("Local mode isn't installed. Close the app and run install-local.bat.")
            return
        self.history: list[dict] = []
        self.turn: asyncio.Task | None = None
        vram = await asyncio.to_thread(vram_mb)
        self.model = pick_model(vram)
        async with httpx.AsyncClient(base_url=OLLAMA, timeout=httpx.Timeout(120, connect=5)) as self.http:
            if not await self._model_ready():
                return
            self.ui.caption("it", "Loading Qwen and Whisper onto your GPU…", False)
            self.ears, self.mouth = await asyncio.gather(asyncio.to_thread(Ears), self._get_mouth())
            await self._warm()
            print(f"local: {self.model}, {vram} MB, whisper on {self.ears.device}", flush=True)
            self.start_audio()
            self.ui.caption("it", "Ready.", False)
            self.state("listening")
            jobs = [asyncio.create_task(self._hear()), asyncio.create_task(self._type())]
            try:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
            finally:
                for t in [*jobs, *([self.turn] if self.turn else [])]:
                    t.cancel()

    async def _model_ready(self) -> bool:
        try:
            tags = (await self.http.get("/api/tags")).json()
        except (httpx.HTTPError, ValueError):
            self.ui.problem("Ollama isn't running. Start it, or run install-local.bat once.")
            return False
        if any(m["name"] == self.model for m in tags.get("models", [])):
            return True
        shown = -1
        async with self.http.stream("POST", "/api/pull", json={"model": self.model}, timeout=None) as r:
            async for line in r.aiter_lines():
                row = json.loads(line)
                if row.get("error"):
                    self.ui.problem(f"Couldn't download {self.model}: {row['error']}")
                    return False
                if row.get("total"):
                    pct = 100 * row.get("completed", 0) // row["total"]
                    if pct != shown:
                        shown = pct
                        self.ui.caption("it", f"Downloading {self.model}, first time only: {pct}%", False)
        return True

    def do_later(self, text: str) -> None:
        self.say(text)

    def voice(self, text: str) -> bytes:
        return self.mouth.say(text) if self.mouth else super().voice(text)

    async def _get_mouth(self) -> Mouth | None:
        def progress(name: str, pct: int) -> None:
            self.ui.caption("it", f"Downloading voices, first time only: {name} {pct}%", False)

        try:
            await asyncio.to_thread(download, progress)
            return await asyncio.to_thread(Mouth)
        except Exception as e:  # noqa: BLE001 - no voice is no reason to have no assistant
            print(f"no voice: {type(e).__name__}: {e}", flush=True)
            self.ui.problem("The voice couldn't be loaded, so I'll answer in text.")
            return None

    def _body(self, messages: list[dict]) -> dict:
        return {
            "model": self.model, "messages": messages, "stream": True, "keep_alive": "20m",
            "tools": [{"type": "function", "function": t} for t in [*self.hands.skills.tools(), *TOOLS]],
            "options": {"num_ctx": 8192, "temperature": 0.2, "num_predict": 600},
        }  # fmt: skip

    async def _warm(self) -> None:
        """One throwaway request loads the model and lets Ollama keep the fixed part of the prompt."""
        frame, _ = await asyncio.to_thread(self.look)
        body = self._body(self._messages(frame.jpeg))
        body["options"]["num_predict"] = 1
        body["stream"] = False
        r = await self.http.post("/api/chat", json=body)
        r.raise_for_status()

    # --- hearing ---

    async def _hear(self) -> None:
        while True:
            pcm = b"".join([await self.mic.get() for _ in range(3)])
            started, audio = await asyncio.to_thread(self.ears.feed, pcm)
            if self.ears.on:
                self.hearing()
            if started:
                self.audio.hush()  # let the user cut in
            if audio is None:
                continue
            self.state("thinking")
            text = await asyncio.to_thread(self.ears.transcribe, audio)
            if len(re.sub(r"\W", "", text)) > 1:
                if not self._for_me(text):
                    print("heard talk that wasn't for it, carrying on", flush=True)
                    self.state("thinking")
                    continue
                self.followups += 1
                if self._wake and self.followups > 3 and not self.working() and not self.hands.asking and not self.hands.wants_yes:
                    self._until = 0.0  # probably other people talking, so wait for the name again
                    self.state("listening")
                    continue
                await self._begin(text)
            elif not self.turn or self.turn.done():
                self.state("listening")

    _note = ""  # a correction from the app that goes with the next picture
    _called = 0.0  # when its name was last heard while awake

    def _pass(self, chunk: bytes) -> None:
        if self._wake and self._wake.hear(chunk):
            self._called, self.followups = time.monotonic(), 0
        super()._pass(chunk)

    def working(self) -> bool:
        turn = getattr(self, "turn", None)
        return super().working() or bool(turn and not turn.done())

    def _for_me(self, text: str) -> bool:
        """In the middle of a job, talk in the room must not replace it. Its name, a stop, a yes or a no still get through."""
        if not self._wake or self._gate or not self.working() or self.hands.asking or self.hands.wants_yes:
            return True
        name = self.settings.name
        return (time.monotonic() - self._called < 15 or guard.without_name(text, name) != text
                or guard.calls_it_off(text, name) or guard.voice_request(text, name) is not None)  # fmt: skip

    async def _type(self) -> None:
        while True:
            await self._begin(await self.texts.get())

    async def _begin(self, text: str) -> None:
        """A new request replaces the running one, but never cuts an action in half."""
        if self.hands.asking and (answer := guard.spoken_answer(text, self.settings.name)) is not None:
            self.ui.caption("you", text, append=False)
            self.hands.answer(answer)
            return
        self.hands.heard(text, self.settings.name)
        stopping = guard.STOP.fullmatch(guard.without_name(text, self.settings.name))
        if self.turn and not self.turn.done():
            self.turn.cancel()
            self.hands.answer(False)
            await asyncio.gather(self.turn, return_exceptions=True)
        self.audio.hush()
        self.ui.caption("you", text, append=False)
        if (voice := guard.voice_request(text, self.settings.name)) is not None:
            self.hands.skills.sound("voice", voice)
            self.ui.caption("it", "My voice is on." if voice else "My voice is off. I still listen and answer here.", append=False)
            stopping = True
        if stopping:
            self.state("listening")
            return
        if await self.quick(text):
            self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": "Done."}]
            return
        self.turn = asyncio.create_task(self._turn(text))

    # --- thinking ---

    async def _turn(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})
        speech: asyncio.Queue[str | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._speak(speech))
        acted = nudged = told = checked = False
        self._steps.clear()
        self._last_step, self._stuck, self._note = "", 0, ""
        reminded = 0
        said = ""
        try:
            for _ in range(MAX_STEPS):
                self.state("thinking")
                said, calls, held = await self._ask(speech, "" if acted or told else text, acted and not checked and unproven(text, self._last_step, ""))
                message = {"role": "assistant", "content": said}
                if calls:
                    message["tool_calls"] = calls
                self.history.append(message)
                if not calls:
                    if not told and only_explains(text, said):
                        told = True
                        self._correct(DO_IT)
                        continue
                    if acted and not checked and not promises_more(said) and unproven(text, self._last_step, said):
                        checked = True
                        self._correct(NOT_YET)
                        continue
                    for s in held:
                        speech.put_nowait(s)
                    if acted and reminded < 3 and (not said.strip() or promises_more(said)):
                        reminded += 1
                        self._correct(SAID_ONLY.format(re.split(r"(?<=[.!?…])\s+", said.strip())[-1][:200]) if promises_more(said) else CARRY_ON)
                        continue
                    if acted or not empty_claim(said):
                        break
                    if nudged:
                        self.ui.problem("It said that, but didn't actually do anything. Try saying it another way.")
                        break
                    nudged = True
                    self._correct(NUDGE)
                    continue
                acted = True
                for call in calls:
                    fn = call["function"]
                    result = await asyncio.shield(self.act(fn["name"], fn.get("arguments") or {}))
                    self.history.append(
                        {"role": "tool", "tool_name": fn["name"], "content": json.dumps(result, ensure_ascii=False)}
                    )
            else:
                speech.put_nowait("I've taken a lot of steps without finishing, so I stopped. What should I do?")
            speech.put_nowait(None)
            await speaker
            self.replied(said)
            self.state("listening")
        except httpx.HTTPError as e:
            self.ui.problem(f"Qwen stopped answering ({type(e).__name__}). Is Ollama still running?")
        finally:
            speaker.cancel()
            self._trim()

    def _correct(self, note: str) -> None:
        """What it just said was wrong. Left in the conversation it would believe itself, so only the correction stays."""
        self.history.pop()
        self._note = note

    def _trim(self) -> None:
        """Keep the last few requests. Always cut at a user message so tool calls stay paired."""
        starts = [i for i, m in enumerate(self.history) if m["role"] == "user"]
        if len(starts) > 5:
            self.history = self.history[starts[-5] :]

    @staticmethod
    def _once(rows: list[dict]) -> list[dict]:
        """A step repeated in vain is shown once. Seeing it over and over makes small models do it again."""
        out: list[dict] = []
        for m in rows:
            if (m.get("tool_calls") and len(out) >= 2 and out[-1]["role"] == "tool" and out[-2].get("tool_calls") == m["tool_calls"]):
                del out[-2:]
            out.append(m)
        return out

    def _recent(self) -> list[dict]:
        """What fits. The newest request always does, or it forgets in the middle of a job what it is doing."""
        size = lambda rows: len(json.dumps(rows, ensure_ascii=False))  # noqa: E731
        last = len(self.history) - 1
        rows = [m | {"content": m["content"][:250] + "…"} if m["role"] == "tool" and i < last and len(m["content"]) > 250 else m
                for i, m in enumerate(self.history)]  # fmt: skip
        if rows and rows[-1]["role"] == "tool":
            rows[-1] = rows[-1] | {"content": rows[-1]["content"][:4000]}  # a long list of buttons must not push out the rest
        rows = self._once(rows)
        start = max((i for i, m in enumerate(rows) if m["role"] == "user"), default=0)
        before, job = rows[:start], rows[start:]
        while size(job) > ROOM and len(job) > 3:
            del job[1]  # the oldest step after the request
            while len(job) > 2 and job[1]["role"] == "tool":
                del job[1]
        while before and size(before) + size(job) > ROOM:
            before = before[1:]
        while before and before[0]["role"] == "tool":
            before = before[1:]
        return [*before, *job]

    def _messages(self, jpeg: bytes) -> list[dict]:
        """Only the newest picture is sent: old ones cost memory and mislead."""
        asked = next((m["content"] for m in reversed(self.history) if m["role"] == "user"), "")
        acted = bool(self.history) and self.history[-1]["role"] == "tool"
        note = "[The screen right now. "
        if acted and self.history[-1].get("tool_name") in skills.NAMES:
            note = "[The tool result above came from the background, not from the screen. Answer from it now, in a sentence or two. "
        elif acted:
            note += "This is after your action. If the request is done, say briefly that you did it. "
        if asked and not (acted and self.history[-1].get("tool_name") in skills.NAMES):
            note += f"My request was: “{asked[:300]}”. "
            note += "Check in the picture what is done and what is left. " if acted else "If that is something to do, start doing it now with a tool. "
        if self._note:
            note, self._note = f"[The screen right now.]\n{self._note} [", ""
        note += "Speak Hebrew.]" if re.search("[\u0590-\u05ff]", asked) else "Speak the language of my request.]"
        look = {"role": "user", "content": note,
                "images": [base64.b64encode(jpeg).decode()]}  # fmt: skip
        return [{"role": "system", "content": self.prompt}, *self._recent(), look]

    async def _ask(self, speech: asyncio.Queue, request: str = "", hold: bool = False) -> tuple[str, list[dict], list[str]]:
        """What it said, what it wants to do, and what wasn't spoken yet because it is only an explanation or excuse, or may not be true."""
        frame, _ = await asyncio.to_thread(self.look)
        self.hands.frame, corrected = frame, bool(self._note)
        body = self._body(self._messages(frame.jpeg))
        if self._stuck or corrected:
            body["options"]["temperature"] = 0.8  # or it keeps choosing the same thing
        began = time.monotonic()
        said, pending, calls = "", "", []
        held: list[str] = []

        def speak(sentence: str) -> None:
            if hold or held or only_explains(request, sentence):
                held.append(sentence)
            else:
                speech.put_nowait(sentence)

        shown = False
        async with self.http.stream("POST", "/api/chat", json=body) as r:
            if r.status_code != 200:
                raise httpx.HTTPError((await r.aread()).decode()[:200])
            async for line in r.aiter_lines():
                message = json.loads(line).get("message", {})
                calls += message.get("tool_calls") or []
                if piece := message.get("content"):
                    said += piece
                    pending += piece
                    if not shown and looks_like_call(said):
                        continue
                    self.ui.caption("it", piece if shown else said, append=shown)
                    shown = True
                    *whole, pending = SENTENCE.split(pending)
                    for s in whole:
                        speak(s)
        if said and not shown:
            if not calls and (call := rescue_call(said)):
                calls, said, pending = [call], "", ""
            elif not calls:
                self.ui.caption("it", said, append=False)
        if pending.strip():
            speak(pending)
        print(f"[qwen] {time.monotonic() - began:.2f}s {[c['function'].get('name') for c in calls]}", flush=True)
        return said, calls, held

    async def _speak(self, speech: asyncio.Queue) -> None:
        while (text := await speech.get()) is not None:
            if not self.mouth or not self.settings.speak or not re.search(r"\w", text):
                continue
            try:
                self.audio.play(await asyncio.to_thread(self.mouth.say, text))
                self.state("speaking")
            except Exception as e:  # noqa: BLE001 - captions still show the answer
                print(f"speech failed: {e}", flush=True)
                self.ui.problem("No voice available right now, so I'm answering in text.")
                return
        while self.audio.talking:
            await asyncio.sleep(0.05)
