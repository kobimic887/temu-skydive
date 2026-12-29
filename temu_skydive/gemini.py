"""Cloud brain: Gemini Live on the free tier. Hears, sees and speaks over one connection."""

from __future__ import annotations

import asyncio
import time

from google import genai
from google.genai import errors, types
from websockets.exceptions import ConnectionClosed

from . import guard, skills
from .actions import TOOLS
from .brain import Brain
from .config import MODELS, get_api_key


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
            tools=[types.Tool(google_search=types.GoogleSearch()), types.Tool(function_declarations=fns)],
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=voice)),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            session_resumption=types.SessionResumptionConfig(handle=handle),
        )

    async def session(self) -> None:
        self.notes: list[str] = []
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

    async def _talk(self, live) -> None:
        calls: asyncio.Queue = asyncio.Queue()
        self._cancelled: set[str] = set()
        self._approved: tuple | None = None
        self._push = asyncio.Lock()
        self._seen = time.monotonic()
        if not self.asleep:
            await self._see(live, force=True)
        jobs = [
            asyncio.create_task(c)
            for c in (self._hear(live), self._type(live), self._watch(live), self._work(live, calls),
                      self._listen(live, calls))
        ]  # fmt: skip
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()
        finally:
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
            self.state("thinking")
            await self._see(live, force=self.just_woke)
            self.just_woke = False
            await live.send_realtime_input(text=text)

    def announce(self, text: str) -> None:
        """In its own voice and the user's language."""
        self._call(self._app_note, f"[From the app, not the user: a reminder is due now. Tell the user: {text}]")

    def do_later(self, text: str) -> None:
        self.hands.go_on()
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
                    await live.send_realtime_input(text=f"[I approved it. App result: {result['result']} Continue.]")
                continue
            if call.name not in skills.NAMES:
                await self._see(live, force=True)
            self.state("thinking")
            await live.send_tool_response(
                function_responses=[types.FunctionResponse(id=call.id, name=call.name, response=result)]
            )

    async def _listen(self, live, calls: asyncio.Queue) -> None:
        last = heard = ""
        while True:
            got_any = False
            async for msg in live.receive():
                got_any = True
                if msg.session_resumption_update and msg.session_resumption_update.resumable:
                    self._handle = msg.session_resumption_update.new_handle or self._handle
                if msg.go_away is not None:
                    return
                if msg.tool_call_cancellation:
                    self._cancelled.update(msg.tool_call_cancellation.ids or [])
                if msg.tool_call:
                    for call in msg.tool_call.function_calls or []:
                        calls.put_nowait(call)
                c = msg.server_content
                if not c:
                    continue
                if c.interrupted:
                    self.audio.hush()
                    self.state("listening")
                if c.input_transcription and c.input_transcription.text:
                    piece = c.input_transcription.text
                    self.ui.caption("you", piece, append=last == "you")
                    heard = heard + piece if last == "you" else piece
                    last = "you"
                    self.hearing()
                    self.hands.heard(heard, self.settings.name)
                    if self.hands.asking and (answer := guard.spoken_answer(heard, self.settings.name)) is not None:
                        self._by_voice = answer
                        self.hands.answer(answer)
                if c.output_transcription and c.output_transcription.text:
                    self.ui.caption("it", c.output_transcription.text, append=last == "it")
                    last = "it"
                for part in (c.model_turn.parts or []) if c.model_turn else []:
                    if part.inline_data and part.inline_data.data:
                        self.audio.play(part.inline_data.data)
                        self.state("speaking")
                if c.turn_complete:
                    last = ""
                    self.state("listening")
            if not got_any:
                return
