"""Sleep and wake logic, with a fake detector."""

import asyncio
import time

import pytest

from temu_skydive import wake
from temu_skydive.brain import Brain
from temu_skydive.config import Settings

NAME, CHAT = b"N" * 1280, b"c" * 1280


class Hands:
    asking = wants_yes = False


class UI:
    def __init__(self):
        self.states = []

    def status(self, s):
        self.states.append(s)


class Sound:
    talking = False


class Detector:
    def hear(self, pcm):
        return pcm == NAME


@pytest.fixture
def brain():
    b = Brain(Hands(), UI(), Settings(name="Jarvis", wake=True))
    b.audio, b._wake = Sound(), Detector()
    return b


def drain(b):
    out = []
    while not b.mic.empty():
        out.append(b.mic.get_nowait())
    return out


async def doze(b, seconds=0.35):
    job = asyncio.create_task(b._doze())
    await asyncio.sleep(seconds)
    job.cancel()


def test_nothing_passes_until_the_name_then_the_whole_sentence_does(brain):
    asyncio.run(doze(brain))
    assert brain.asleep and brain.ui.states[-1] == "asleep"
    drain(brain)
    for _ in range(100):
        brain._queue_mic(CHAT)
    assert drain(brain) == []
    brain._queue_mic(NAME)
    brain._queue_mic(CHAT)
    heard = drain(brain)
    assert not brain.asleep and heard[-2:] == [NAME, CHAT] and len(heard) <= 39


@pytest.mark.parametrize("why", ["asking", "wants_yes", "talking", "thinking"])
def test_it_stays_awake_while_it_matters(brain, why):
    if why == "thinking":
        brain.state("thinking")
        brain._until = 0
    else:
        setattr(brain.audio if why == "talking" else brain.hands, why, True)
    asyncio.run(doze(brain))
    assert not brain.asleep


def test_a_long_sentence_is_never_cut_off(brain):
    brain._woke = time.monotonic() - 20  # woken 20s ago and still talking
    for _ in range(5):
        brain.hearing()
    assert brain._awake()  # the old 25s cap would have let it doze here


def test_a_chatty_room_eventually_sleeps(brain):
    brain._woke = time.monotonic() - 1000  # woke long ago, nothing ever came of it
    brain.hearing()
    asyncio.run(doze(brain))
    assert brain.asleep


def test_typing_wakes_it(brain):
    brain.asleep = True
    brain._typed("hi")
    assert not brain.asleep and brain.texts.get_nowait() == "hi"


def test_without_the_toggle_it_always_listens():
    b = Brain(Hands(), UI(), Settings())
    b.audio = Sound()
    asyncio.run(doze(b))
    b._queue_mic(CHAT)
    assert not b.asleep and drain(b) == [CHAT]


def test_names():
    assert wake.usable("Jarvis") and wake.usable("Mr Stark")
    assert not any(map(wake.usable, ("ג'רוויס", "Al", "R2D2", "", "!!!")))
