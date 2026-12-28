"""The brains against the real Bridge and Panel, with the network, screen and sound faked."""

import asyncio
import json
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from temu_skydive import apps, config, gemini, local, ui
from temu_skydive.screen import Frame


class Sound:
    talking = False

    def hush(self):
        pass

    def play(self, pcm):
        pass


class Memory:
    rows = []

    def text(self):
        return ""


class FakeSkills:
    memory = Memory()
    apps = apps.Apps()

    def tools(self):
        return []


class FakeHands:
    skills, wants_yes = FakeSkills(), False
    asking, frame = False, None

    def answer(self, yes):
        pass

    def heard(self, text, name=""):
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
        b._push, b.notes, b._seen = asyncio.Lock(), [], 0.0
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


def test_reminder_and_memory_windows(panel):
    panel.settings.speak = False
    panel.bridge.s_reminder.emit("check the oven", False)
    panel.app.processEvents()
    assert panel.it.text() == "Reminder: check the oven"
    assert ui.SettingsDialog(panel.settings, panel, panel.hands.skills, panel.bridge).wake.isChecked() is False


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


def test_connected_apps_window(panel, monkeypatch):
    monkeypatch.setattr(config, "get_api_key", lambda service="gemini": "k")
    link = apps.Apps()
    monkeypatch.setattr(link, "refresh", lambda: link.connected)
    d = ui.AppsDialog(link, panel.bridge, panel)
    panel.bridge.s_apps.emit({"gmail": "ca_1"}, "")
    assert d.buttons["gmail"].text() == "Disconnect" and d.buttons["slack"].text() == "Connect"
    panel.bridge.s_apps.emit(None, "composio refused the key.")
    assert d.note.text() == "Composio refused the key." and d.buttons["gmail"].isEnabled()
    d.done(0)
    panel.bridge.s_apps.emit({}, "")
    assert d.buttons["gmail"].text() == "Disconnect"


def test_muting_by_voice_presses_the_buttons(panel, monkeypatch):
    monkeypatch.setattr(panel.settings, "save", lambda: None, raising=False)
    panel.bridge.sound("voice", True)
    assert panel.settings.speak and not panel.voice.isChecked()
    panel.bridge.sound("voice", False)
    assert not panel.settings.speak and panel.voice.isChecked()
    panel.bridge.sound("mic", False)
    assert panel.mic.isChecked()


def test_mute_key(panel, monkeypatch):
    monkeypatch.setattr(ui.winsound, "Beep", lambda *a: None)
    panel.bridge.s_mute_key.emit()
    assert not panel.mic.isChecked()  # nothing to mute without a session
    muted = []
    panel.brain = type("B", (), {"mute": lambda self, on: muted.append(on), "quit": lambda self: None})()
    panel.bridge.s_mute_key.emit()
    panel.bridge.s_mute_key.emit()
    assert muted == [True, False]


def test_shortcuts():
    assert ui.win.shortcut("ctrl+alt+m") == (0x4003, 0x4D) and ui.win.shortcut("f9")
    for bad in ("m", "shift+m", "ctrl+alt", "ctrl+nope"):
        with pytest.raises(ValueError):
            ui.win.shortcut(bad)


def test_shortcut_can_change_while_running():
    failed = []
    first, second = ui.win.Hotkey(lambda: None, failed.append), ui.win.Hotkey(lambda: None, failed.append)
    first.set("ctrl+alt+shift+f11")
    second.set("ctrl+alt+shift+f11")
    assert failed == ["ctrl+alt+shift+f11"]
    first.set("")
    second.set("")
    second.set("ctrl+alt+shift+f11")
    assert len(failed) == 1  # it was free again
    second.set("")


def test_settings_keep_the_shortcuts(panel, monkeypatch):
    monkeypatch.setattr(config.Settings, "save", lambda self: None)
    d = ui.SettingsDialog(panel.settings, panel, panel.hands.skills, panel.bridge)
    d.mute_key.setKeySequence("Ctrl+Alt+K")
    d._save()
    assert (panel.settings.hotkey, panel.settings.mute_key) == ("ctrl+shift+space", "ctrl+alt+k")
