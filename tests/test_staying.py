"""It must not stop halfway: noise, a dropped connection, a forgetful model or room talk."""

import asyncio
import time
from types import SimpleNamespace as NS

import pytest

from temu_skydive import actions, gemini, guard, local, screen
from temu_skydive.brain import promises_more
from temu_skydive.config import Settings
from temu_skydive.screen import Frame


class Hands:
    asking = wants_yes = False
    frame = None

    def __init__(self):
        self.did, self.slow = [], 0.0

    def run(self, name, args):
        time.sleep(self.slow)
        self.did.append(name)
        return {"ok": True, "result": f"{name} worked"}

    def heard(self, *a):
        pass

    def installed(self, name):
        return False


class UI:
    def __getattr__(self, name):
        return lambda *a, **k: None


class Sound:
    talking = False

    def hush(self):
        pass

    def play(self, pcm):
        pass


def content(**kw):
    base = dict.fromkeys(("interrupted", "input_transcription", "output_transcription", "model_turn", "turn_complete"))
    return message(server_content=NS(**{**base, **kw}))


def message(**kw):
    return NS(**{**dict.fromkeys(("session_resumption_update", "go_away", "tool_call_cancellation", "tool_call", "server_content")), **kw})


def call(name="click", id="1"):
    return message(tool_call=NS(function_calls=[NS(id=id, name=name, args={})]))


def says(text):
    return content(output_transcription=NS(text=text))


def user(text):
    return content(input_transcription=NS(text=text))


NOISE, OVER = content(interrupted=True), content(turn_complete=True)


class Live:
    def __init__(self):
        self.inbox, self.notes, self.results = asyncio.Queue(), [], []

    async def receive(self):
        while True:
            yield await self.inbox.get()

    async def send_realtime_input(self, text=None, **kw):
        if text:
            self.notes.append(text)

    async def send_tool_response(self, function_responses):
        self.results += function_responses


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setattr(gemini, "STALL", 0.5)
    b = gemini.GeminiBrain(Hands(), UI(), Settings(name="Jarvis", wake=True))
    b.audio = Sound()
    b.look = lambda: (Frame(b"x", 0, 0, 100, 100), True)
    b.notes = []
    b._new_job("", False)
    b._approved = None
    return b


def play(b, *steps, after=1.2, live=None):
    """Steps are messages from Gemini, or a number of seconds to wait."""

    async def go():
        b.mic, b.texts = asyncio.Queue(200), asyncio.Queue()  # each call here is a new event loop
        lv = live or Live()
        job = asyncio.create_task(b._talk(lv))
        for s in steps:
            if isinstance(s, (int, float)):
                await asyncio.sleep(s)
            else:
                lv.inbox.put_nowait(s)
        await asyncio.wait([job], timeout=after)
        ended = job.done()
        if ended:
            job.result()
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        return lv, ended

    return asyncio.run(go())


def test_noise_in_the_middle_does_not_end_the_job(brain):
    live, _ = play(brain, user("open the settings"), call(), 0.2, NOISE, OVER, after=3)
    assert len(live.notes) == 1 and "open the settings" in live.notes[0]


def test_a_cancelled_step_is_reported_when_it_carries_on(brain):
    brain.hands.slow = 0.3
    live, _ = play(brain, call(), 0.1, message(tool_call_cancellation=NS(ids=["1"])), NOISE, after=1.5)
    assert not live.results and "click worked" in live.notes[0]


def test_it_carries_on_by_itself_without_a_reminder(brain):
    live, _ = play(brain, call(), 0.2, NOISE, 0.1, call(id="2"), 0.2, says("Done."), OVER)
    assert live.notes == [] and not brain._job


@pytest.mark.parametrize("words", ["stop", "Jarvis, stop it", "no wait"])
def test_stop_really_stops(brain, words):
    live, _ = play(brain, call(), 0.2, NOISE, user(words), after=3)
    assert live.notes == [] and not brain._job


def test_talk_in_a_game_call_does_not_stop_it(brain):
    live, _ = play(brain, call(), 0.2, NOISE, user("no way bro did you see that"), 2.1)
    assert len(live.notes) == 1


def test_a_promise_is_not_an_ending(brain):
    live, _ = play(brain, call(), 0.2, says("Okay. Now I'll search for the song."), OVER)
    assert len(live.notes) == 1


def test_a_finished_job_is_left_alone(brain):
    live, _ = play(brain, call(), 0.2, says("Dark mode is on."), OVER)
    assert live.notes == [] and not brain._job and not brain.working()


def test_reminding_gives_up(brain):
    live, _ = play(brain, call(), 0.2, NOISE, 1, NOISE, 1, NOISE)
    assert len(live.notes) == 2 and not brain._job


def test_a_dropped_connection_picks_the_job_up_again(brain):
    play(brain, user("open the settings"), call(), after=0.3)
    assert brain._job and brain.working()
    live, _ = play(brain, after=3)
    assert "open the settings" in live.notes[0]


def test_google_closing_waits_for_the_job(brain):
    brain.hands.slow = 0.4
    bye = message(go_away=NS(time_left="9s"))
    _, ended = play(brain, call(), 0.1, bye, after=0.6)
    assert not ended and brain.hands.did == ["click"]
    brain._finished()
    brain.state("listening")
    assert play(brain, bye, after=0.8)[1]


def test_time_to_answer_starts_when_it_stops_talking(brain):
    async def go():
        brain._wake, brain._linger, brain.audio.talking = object(), 1.0, True
        brain._until = 0.0
        job = asyncio.create_task(brain._doze())
        await asyncio.sleep(0.6)
        brain.audio.talking = False
        await asyncio.sleep(0.6)
        still = not brain.asleep
        await asyncio.sleep(1.0)
        job.cancel()
        return still, brain.asleep

    assert asyncio.run(go()) == (True, True)
    brain.replied("Which one?")
    assert brain._until - time.monotonic() > 15


def test_room_talk_does_not_replace_a_qwen_job():
    b = local.LocalBrain(Hands(), UI(), Settings(name="Jarvis", wake=True))
    b._wake, b._running, b._doing_since = NS(hear=lambda c: True), 1, time.monotonic()
    assert not b._for_me("did you see that guy")
    assert all(map(b._for_me, ("stop", "no", "Jarvis open Chrome instead", "mute yourself")))
    b._pass(b"")  # its name, heard by the detector even if Whisper spells it wrong
    assert b._for_me("open Chrome instead")
    b._running, b._called = 0, 0.0
    assert b._for_me("open Chrome")


def test_promises():
    for t in ("Now I'll open Spotify.", "Let me check that", "One moment.", "Found it. I’m going to click Play"):
        assert promises_more(t), t
    for t in ("Done.", "Let me know if you need anything.", "I'll remind you at five.", "Should I open it?", "I'll look, okay?",
              "I opened Chrome.", ""):  # fmt: skip
        assert not promises_more(t), t
    assert guard.calls_it_off("לא") and not guard.calls_it_off("no way dude")


def test_a_moment_without_a_screen_never_ends_the_session(monkeypatch):
    b = gemini.GeminiBrain(Hands(), UI(), Settings())
    b.hands.covered_window, b.hands.view_rect = lambda: 0, lambda: (0, 0, 0, 0)  # what Windows says while a game changes resolution
    frame, new = b.look()
    assert frame.jpeg and not frame.width and new and not b.look()[1]
    monkeypatch.setattr(screen.mss, "mss", lambda: (_ for _ in ()).throw(screen.mss.ScreenShotError("BitBlt failed")))
    b.hands.view_rect = lambda: (0, 0, 100, 100)
    assert not b.look()[0].width
    hands = actions.Hands(UI())
    hands.frame = frame
    assert "no screen picture" in hands.run("read_window", {})["result"]
    assert "no screen picture" in hands.run("click", {"target": "x", "x": 1, "y": 1})["result"]
