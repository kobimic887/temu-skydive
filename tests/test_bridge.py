"""The brains against the real Bridge and Panel, with the network, screen and sound faked."""

import asyncio
import json
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from temu_skydive import config, gemini, local, ui
from temu_skydive.screen import Frame


class Sound:
    talking = False

    def hush(self):
        pass

    def play(self, pcm):
        pass


class FakeHands:
    asking, frame = False, None

    def answer(self, yes):
        pass


@pytest.fixture
def panel():
    app = QApplication.instance() or QApplication([])
    bridge = ui.Bridge()
    p = ui.Panel(bridge, FakeHands(), config.Settings(speak=False), lambda: None)
    p.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    p.app = app
    yield p
    p.close()


def brain_for(cls, panel):
    b = cls(panel.hands, panel.bridge, panel.settings)
    b.audio = Sound()
    b.look = lambda: (Frame(b"x", 0, 0, 100, 100), True)
    return b


def test_gemini_typed_text_reaches_the_panel(panel):
    b = brain_for(gemini.GeminiBrain, panel)
    sent = []

    class Live:
        async def send_realtime_input(self, **kw):
            sent.append(kw)

    async def go():
        b._push = asyncio.Lock()
        b.texts.put_nowait("שלום")
        job = asyncio.create_task(b._type(Live()))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if job.done() or any("text" in s for s in sent):
                break
        if job.done():
            job.result()
        job.cancel()

    asyncio.run(go())
    panel.app.processEvents()
    assert sent[-1] == {"text": "שלום"}
    assert panel.you.text() == "שלום"


def test_local_request_and_reply_reach_the_panel(panel):
    b = brain_for(local.LocalBrain, panel)
    b.model, b.history, b.turn, b.mouth = "m", [], None, None

    class Reply:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def aiter_lines(self):
            for piece in ("Hello ", "there."):
                yield json.dumps({"message": {"content": piece}})

    class Http:
        def stream(self, *a, **kw):
            return Reply()

    b.http = Http()

    async def go():
        await b._begin("hi")
        await b.turn

    asyncio.run(go())
    panel.app.processEvents()
    assert (panel.you.text(), panel.it.text()) == ("hi", "Hello there.")
    assert not panel.trouble.text()


def test_every_other_signal_is_delivered(panel):
    b = panel.bridge
    b.status("listening")
    b.level(0.5)
    b.problem("oops")
    b.ask("Press Enter", "In: chat", "this sends", 30)
    panel.app.processEvents()
    assert panel.trouble.text() == "oops" and panel.r_title.text() == "Press Enter?"
    b.ask_done()
    b.mark(50, 50, "arrow", "here")
    b.glide(10, 10, 1)
    b.pulse()
    b.ended()
    time.sleep(0.02)
    panel.app.processEvents()
    assert panel.state.text() == "Skydive is ready"
