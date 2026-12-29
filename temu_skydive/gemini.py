"""Cloud brain: Gemini Live on the free tier. Hears, sees and speaks over one connection."""

from __future__ import annotations

import asyncio
import time

from google import genai
from google.genai import errors, types
from websockets.exceptions import ConnectionClosed

from . import guard, skills
from .actions import TOOLS
from .brain import CHECK, DO_IT, OWN_LOOKUP, Brain, only_explains, promises_more, unproven
from .config import MODELS, get_api_key


STALL = 4  # seconds of nothing after an interruption before it is told to carry on
SILENT = 25  # the same when nothing interrupted it and it just never answered


def _seconds(left: str | None) -> float:
    try:
        return float(str(left).rstrip("s"))
    except ValueError:
        return 5.0


def _kind(e: Exception) -> str:
    text = str(e).lower()
    if any(s in text for s in ("api key", "api_key", "unauthenticated", "permission_denied", "401", "403")):
        return "key"
    if any(s in text for s in ("quota", "resource_exhausted", "429", "rate limit", "rate_limit")):
        return "quota"
    if any(s in text for s in ("not found", "not_found", "404", "is not supported")):
        return "model"
    return "drop"


def same_action(done: tuple | None, name: str, args: dict) -> bool:
    if not done or done[0] != name or time.monotonic() - done[3] > 10:
        return False
    if name == "click":
        a, b = done[1], args
        return all(abs(float(a.get(k, 0)) - float(b.get(k, 0))) < 25 for k in ("x", "y"))
    same = ("keys", "to", "id", "title", "action", "arguments")  # a reworded mail to the same person is still a repeat
    return all(str(done[1].get(k)).lower() == str(args.get(k)).lower() for k in same)


class GeminiBrain(Brain):
    _search = True  # offer Google Search
    _told, _heard = False, ""  # told to act instead of explaining, and the last thing the user said
    _job, _request, _stalled, _calls, _leave_by = False, "", 0.0, None, 0.0
    lookup = "Use the weather tool for weather and Google Search for everything else. Use web_search and\n  read_page only if Google Search didn't answer it."

    def _config(self, handle: str | None) -> types.LiveConnectConfig:
        fns = [
            types.FunctionDeclaration(
                name=t["name"], description=t["description"], parameters_json_schema=t["parameters"],
                behavior=types.Behavior.BLOCKING,
            )
            for t in [*TOOLS, *self.hands.skills.tools()]
        ]  # fmt: skip
        voice = types.PrebuiltVoiceConfig(voice_name=self.settings.voice)
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            system_instruction=self.prompt,
            tools=[*([types.Tool(google_search=types.GoogleSearch())] if self._search else []), types.Tool(function_declarations=fns)],
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=voice)),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            session_resumption=types.SessionResumptionConfig(handle=handle),
        )

    async def session(self) -> None:
        self.notes: list[str] = []
        self._new_job("", False)
        self._approved: tuple | None = None
        key = get_api_key()
        if not key:
            self.ui.problem("Add your free Gemini key in settings first.")
            return
        client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        self.start_audio()
        models, drops = list(MODELS), 0
        handle: str | None = None
        while models:
            began = time.monotonic()
            try:
                async with client.aio.live.connect(model=models[0], config=self._config(handle)) as live:
                    print(f"connected to {models[0]}", flush=True)
                    self.state("listening")
                    self._handle = handle
                    await self._talk(live)
                error: Exception = ConnectionError("closed")
            except (errors.APIError, ConnectionClosed, OSError, TimeoutError) as e:
                error = e
                print(f"{models[0]}: {type(e).__name__}: {str(e)[:300]}", flush=True)
            kind = _kind(error)
            if kind == "key":
                self.ui.problem("Google refused the API key. Check it in settings.")
                return
            if kind == "quota" and self._search:
                # Google Search has its own small allowance, and once it is gone every connection that offers it is refused.
                self._search, self.lookup, handle = False, OWN_LOOKUP, None
                print("out of quota, trying again without Google Search", flush=True)
                continue
            if kind in ("quota", "model"):
                models.pop(0)
                handle = None
                if not models:
                    self.ui.problem("Today's free Gemini quota is used up. Try later, or switch to local Qwen in settings.")
                continue
            drops = 0 if time.monotonic() - began > 30 else drops + 1
            if drops > 3:
                self.ui.problem("Can't stay connected to Gemini. Check your internet.")
                return
            # A handle that fails right away is stale, so start clean.
            handle = None if drops > 1 else getattr(self, "_handle", None)
            self.state("connecting")
            await asyncio.sleep(0.4 * drops)

    # --- staying on the job ---

    def _new_job(self, request: str, on: bool = True) -> None:
        self._job, self._request = on, request  # on: it was given something to do and hasn't finished
        self._stalled = 0.0  # when it was cut off in the middle, 0 while all is well
        self._lost = ""  # the result of a step it never got to hear about
        self._row = self._nudges = 0  # reminders since its last step, and in the whole job
        self._why = ""  # said instead of the usual reminder
        self._steps.clear()
        self._last_step, self._checked = "", False
        self._words = ""  # what was said when it was cut off

    def working(self) -> bool:
        return super().working() or bool(self._stalled) or bool(self._calls and not self._calls.empty())

    def _finished(self) -> None:
        self._job, self._stalled, self._lost = False, 0.0, ""

    def _turn_over(self, said: str, silent: bool) -> None:
        """It thinks its turn is done. Decide whether the job is."""
        if self.working():
            return
        if silent or promises_more(said):
            self._job, self._stalled = True, time.monotonic()
            return
        if not self._told and only_explains(self._request if self._job else self._heard, said):
            self._told = True
            self._new_job(self._request if self._job else self._heard)
            self._stalled, self._why = time.monotonic() - STALL, DO_IT
            return
        if self._job and not self._checked and unproven(self._request, self._last_step, said):
            self._checked = True
            self._stalled, self._why = time.monotonic() - STALL, CHECK
            return
        self._finished()
        self.replied(said)
        self.state("listening")

    async def _stay_on_it(self, live) -> None:
        """Noise, a dropped connection or a forgetful model must not end a job halfway."""
        while True:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            if self._leave_by:
                busy = self.working() or self.hands.asking or self._doing in ("thinking", "acting", "searching", "speaking")
                if not busy or now > self._leave_by:
                    return  # reconnects, and picks the job up again if there is one
            if not self._job:
                continue
            if self._running or self.hands.asking:
                if self._stalled:
                    self._stalled = now
                continue
            if not self._stalled and self._doing == "thinking" and now - self._doing_since > SILENT:
                self._stalled = now - STALL
            if not self._stalled or now - self._stalled < STALL:
                continue
            if now < self._voice_until and now - self._stalled < 12:  # let them finish, but a chatty call can't hold it up
                continue
            if guard.calls_it_off(self._words, self.settings.name) or self._row >= 2 or self._nudges >= 12:
                self._finished()  # they said stop, or reminding it doesn't help
                self.state("listening")
                continue
            self._row, self._nudges = self._row + 1, self._nudges + 1
            note = "[From the app, not the user: you stopped before the job was finished. "
            if self._request:
                note += f"The request was: “{self._request[:500]}”. "
            if self._lost:
                note += f"The last step's result: {self._lost[:300]} "
            note += ("Look at the picture to see what is already done and never repeat a step that went through. If the user "
                     "just told you to stop or changed the plan, follow that. Otherwise carry on now until it is done. If it "
                     "is already done, say so in a few words.]")  # fmt: skip
            if self._why:
                note, self._why = f"{self._why} The request was: “{self._request[:500]}”", ""
            print(f"carrying on after a stop ({self._nudges})", flush=True)
            self._stalled, self._lost, self._words = 0.0, "", ""
            self.state("thinking")
            await self._see(live, force=True)
            await live.send_realtime_input(text=note)

    async def _talk(self, live) -> None:
        calls = self._calls = asyncio.Queue()
        self._cancelled: set[str] = set()
        self._leave_by = 0.0  # set when Google says it is about to close this connection
        if self._job:
            self._stalled = time.monotonic()
        self._push = asyncio.Lock()
        self._seen = time.monotonic()
        if not self.asleep:
            await self._see(live, force=True)
        jobs = [
            asyncio.create_task(c)
            for c in (self._hear(live), self._type(live), self._watch(live), self._work(live, calls),
                      self._listen(live, calls), self._stay_on_it(live))
        ]  # fmt: skip
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()
        finally:
            if self._job:
                self._stalled = time.monotonic()  # also keeps it awake while it reconnects
            for t in jobs:
                t.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)

    async def _see(self, live, force: bool = False) -> None:
        async with self._push:
            frame, changed = await asyncio.to_thread(self.look)
            if changed or force:
                await live.send_realtime_input(video=types.Blob(data=frame.jpeg, mime_type="image/jpeg"))
                self.hands.frame = frame
                self._seen = time.monotonic()

    async def _watch(self, live) -> None:
        while True:
            await asyncio.sleep(1)
            if self.asleep:  # nothing real is sent, just enough silence to keep the line open
                if time.monotonic() - self._seen > 25:
                    self._seen = time.monotonic()
                    await live.send_realtime_input(audio=types.Blob(data=bytes(1280), mime_type="audio/pcm;rate=16000"))
                continue
            # Resend a still screen now and then: it also keeps a muted session alive.
            await self._see(live, force=time.monotonic() - self._seen > 15)

    async def _hear(self, live) -> None:
        while True:
            chunk = await self.mic.get()
            if self.just_woke:
                self.just_woke = False
                await self._see(live, force=True)
            await live.send_realtime_input(audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000"))

    async def _type(self, live) -> None:
        while True:
            text = await self.texts.get()
            self.audio.hush()
            if text in self.notes:
                self.notes.remove(text)
            else:
                self.ui.caption("you", text, append=False)
                self.hands.heard(text, self.settings.name)
                if await self.quick(text):
                    continue
            self._new_job(text)
            self._told, self._heard = False, text
            self.state("thinking")
            await self._see(live, force=self.just_woke)
            self.just_woke = False
            await live.send_realtime_input(text=text)

    def announce(self, text: str) -> None:
        """In its own voice and the user's language."""
        self._call(self._app_note, f"[From the app, not the user: a reminder is due now. Tell the user: {text}]")

    def do_later(self, text: str) -> None:
        self._call(self._app_note, f"[From the app: the user scheduled this for now. Do it and tell them the result: {text}]")

    def _app_note(self, note: str) -> None:
        self.wake_up(listen=False)
        self.notes.append(note)
        self.texts.put_nowait(note)

    async def _work(self, live, calls: asyncio.Queue) -> None:
        held = None
        while True:
            call, held = held or await calls.get(), None
            if call.id in self._cancelled:
                continue
            args = dict(call.args or {})
            if same_action(self._approved, call.name, args):
                # Saying "yes" interrupted Gemini, so it is asking again for what was just done.
                result = {"ok": True, "result": f"Already done a moment ago, not repeated: {self._approved[2]}"}
            else:
                self._by_voice = False
                result = await self.act(call.name, args)
                if self._by_voice and result["ok"]:
                    self._approved = (call.name, args, result["result"], time.monotonic())
            if call.id in self._cancelled:
                # Saying "yes" out loud counts as interrupting, which cancels the call it approved.
                # It usually asks again by itself; only if it doesn't, tell it how things stand.
                if self._by_voice:
                    self._by_voice = False
                    await self._see(live, force=True)
                    try:
                        held = await asyncio.wait_for(calls.get(), 2.5)
                        continue
                    except TimeoutError:
                        pass
                    self._stalled = 0.0
                    self.state("thinking")
                    await live.send_realtime_input(text=f"[I approved it. App result: {result['result']} Continue.]")
                else:
                    self._lost = str(result["result"])
                continue
            if call.name not in skills.NAMES:
                await self._see(live, force=True)
            self.state("thinking")
            await live.send_tool_response(
                function_responses=[types.FunctionResponse(id=call.id, name=call.name, response=result)]
            )

    async def _listen(self, live, calls: asyncio.Queue) -> None:
        last = heard = said = ""
        silent = False  # the last thing it did was a step on the screen, with no word about it
        while True:
            got_any = False
            async for msg in live.receive():
                got_any = True
                if msg.session_resumption_update and msg.session_resumption_update.resumable:
                    self._handle = msg.session_resumption_update.new_handle or self._handle
                if msg.go_away is not None and not self._leave_by:
                    self._leave_by = time.monotonic() + max(_seconds(msg.go_away.time_left) - 2, 0.1)
                if msg.tool_call_cancellation:
                    self._cancelled.update(msg.tool_call_cancellation.ids or [])
                if msg.tool_call:
                    if not self._job:
                        self._new_job(heard)
                    elif last == "you" and guard.spoken_answer(heard, self.settings.name) is None:
                        self._request = f"{self._request[-300:]} … and then: {heard}"  # they changed or added something
                    self._stalled, self._row, last, said = 0.0, 0, "", ""
                    silent = any(call.name not in skills.NAMES for call in msg.tool_call.function_calls or [])
                    for call in msg.tool_call.function_calls or []:
                        calls.put_nowait(call)
                c = msg.server_content
                if not c:
                    continue
                if c.interrupted:
                    self.audio.hush()
                    if self._job:
                        self._stalled, self._words = time.monotonic(), heard if last == "you" else ""
                    if not self.working():
                        self.state("listening")
                    said = ""
                if c.input_transcription and c.input_transcription.text:
                    piece = c.input_transcription.text
                    self.ui.caption("you", piece, append=last == "you")
                    heard = heard + piece if last == "you" else piece
                    if last != "you":
                        self._told = False
                    last, self._heard = "you", heard
                    if self._stalled:
                        self._words = heard
                    self.hearing()
                    self.hands.heard(heard, self.settings.name)
                    if self.hands.asking and (answer := guard.spoken_answer(heard, self.settings.name)) is not None:
                        self._by_voice = answer
                        self.hands.answer(answer)
                if c.output_transcription and c.output_transcription.text:
                    self.ui.caption("it", c.output_transcription.text, append=last == "it")
                    last, silent = "it", False
                    said += c.output_transcription.text
                    self._stalled = 0.0
                for part in (c.model_turn.parts or []) if c.model_turn else []:
                    if part.inline_data and part.inline_data.data:
                        self._stalled = 0.0
                        self.audio.play(part.inline_data.data)
                        self.state("speaking")
                if c.turn_complete:
                    self._turn_over(said, silent)
                    last, said, silent = "", "", False
            if not got_any:
                return
