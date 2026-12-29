"""It has to do things, not explain them, and must not believe a step that did nothing."""

import asyncio
import io
import json
from types import SimpleNamespace as NS

import pytest
from PIL import Image, ImageDraw
from test_staying import OVER, UI, Hands, brain, call, play, says, user  # noqa: F401 - brain is a fixture

from temu_skydive import actions, gemini, local, screen, uia, win
from temu_skydive.brain import CHECK, DO_IT, only_explains, promises_more, same_picture, unproven
from temu_skydive.config import Settings
from temu_skydive.screen import Frame


@pytest.mark.parametrize("ask, said, bad", [
    ("Turn on dark mode", "I can’t turn on dark mode from this screen. You can try right-clicking the taskbar.", True),
    ("I need my mouse slower", "To change it, go to Settings and open Mouse.", True),
    ("Uninstall Steam", "You need to open Settings first. Would you like me to guide you through it?", True),
    ("תפעיל מצב כהה", "אתה יכול לעשות את זה בהגדרות", True),
    ("How do I turn on dark mode?", "You can go to Settings.", False),
    ("Open my bank", "You need to enter your password yourself.", False),
    ("Turn on dark mode", "Dark mode is on.", False),
    ("Play a song", "Playing it. Let me know if you want help with anything else.", False),
])  # fmt: skip
def test_explaining_instead_of_doing(ask, said, bad):
    assert only_explains(ask, said) == bad


def test_a_step_that_changes_nothing_is_no_proof():
    assert unproven("Turn off notifications", "open_settings", "I turned them off.")
    assert not unproven("Turn off notifications", "click", "I turned them off.")
    assert not unproven("Open the mouse settings", "open_settings", "They are open.")
    assert not unproven("How do I do that?", "open_settings", "Like this.")
    assert unproven("Open Discord and message Maya", "type_text", "Sent.")
    assert promises_more("Night light is on. Now messaging Maya.")


def picture(x=0):
    im = Image.new("RGB", (1536, 864), "#f4f6f8")
    ImageDraw.Draw(im).ellipse((800 + x, 200, 818 + x, 218), "#2b8ae2")  # the knob of a small switch
    b = io.BytesIO()
    im.save(b, "JPEG", quality=78)
    return Frame(b.getvalue(), 0, 0, 1536, 864)


def test_a_small_switch_counts_as_a_change():
    assert same_picture(picture().jpeg, picture().jpeg) and not same_picture(picture().jpeg, picture(25).jpeg)


def test_a_click_that_did_nothing_says_so(brain):  # noqa: F811
    brain.hands.frame, brain.look = picture(), lambda: (picture(), False)
    brain.hands.near = lambda args: "button “Save” x=5 y=6"
    act = lambda: asyncio.run(brain.act("click", {"target": "Save", "x": 1, "y": 2}))["result"]  # noqa: E731
    assert "exactly the same" in (first := act()) and "“Save” x=5" in first and "2 times" not in first
    assert "2 times" in act()
    brain.look = lambda: (picture(25), True)
    assert act() == "click worked"


def test_gemini_is_told_to_do_it_once(brain):  # noqa: F811
    live, _ = play(brain, user("turn on dark mode"), says("You can go to Settings for that."), OVER, 2.6, says("You can go to Settings."), OVER, after=1.5)
    assert len(live.notes) == 1 and DO_IT in live.notes[0] and "turn on dark mode" in live.notes[0]


def test_gemini_has_to_prove_it(brain):  # noqa: F811
    live, _ = play(brain, user("turn off notifications"), call("open_settings"), 0.2, says("I turned them off."), OVER, 2.6, says("They are off."), OVER)
    assert len(live.notes) == 1 and CHECK in live.notes[0] and not brain._job


def test_no_google_search_left_is_not_the_end(brain, monkeypatch):  # noqa: F811
    tried = []

    class Refuses:
        def __init__(self, **kw):
            self.aio = NS(live=NS(connect=self.connect))

        def connect(self, model, config):
            tried.append((model, any(t.google_search for t in config.tools)))
            raise OSError("1011 You exceeded your current quota")

    monkeypatch.setattr(gemini.genai, "Client", Refuses)
    monkeypatch.setattr(gemini, "get_api_key", lambda: "x")
    brain.start_audio = lambda: None
    brain.hands.skills = NS(tools=lambda: [], memory=NS(text=lambda: ""), apps=NS(prompt=lambda: ""))
    asyncio.run(brain.session())
    a, b, c = gemini.MODELS
    assert tried == [(a, True), (a, False), (b, False), (c, False)] and "web_search" in brain.prompt


def qwen(*answers):
    """A Qwen that says these things in turn. Returns it and the pictures' notes it was shown."""
    b, notes = local.LocalBrain(Hands(), UI(), Settings()), []
    b.look, b.history, b.mouth, b.audio, answers = lambda: (picture(), True), [], None, NS(talking=False), list(answers)

    async def ask(speech, request="", hold=False):
        notes.append(b._messages(b"")[-1]["content"])
        said, calls = answers.pop(0)
        return said, [{"function": {"name": n, "arguments": {}}} for n in calls], []

    b.hands.skills = NS(tools=lambda: [], memory=NS(text=lambda: ""), apps=NS(prompt=lambda: ""))
    b._ask = ask
    return b, notes


def test_qwen_is_corrected_and_does_not_believe_itself():
    b, notes = qwen(("You can go to Settings.", []), ("", ["open_settings"]), ("I turned it off.", []), ("", ["click"]), ("Off.", []))
    asyncio.run(b._turn("Turn off notifications"))
    assert b.hands.did == ["open_settings", "click"]
    assert DO_IT in notes[1] and local.NOT_YET in notes[3]
    assert "I turned it off." not in json.dumps(b.history) and "Turn off notifications" in notes[2]


def test_a_long_job_never_loses_the_request():
    b, _ = qwen()
    b.history = [{"role": "user", "content": "THE REQUEST"}]
    for i in range(20):
        b.history += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "click", "arguments": {"x": i}}}]},
                      {"role": "tool", "tool_name": "click", "content": "x" * 3000}]  # fmt: skip
    rows = b._recent()
    assert rows[0]["content"] == "THE REQUEST" and rows[1]["role"] == "assistant" and rows[-1]["content"] == "x" * 3000
    assert len(json.dumps(rows)) < local.ROOM + 500
    b.history = b.history[:3] + [b.history[1], b.history[2]] * 4
    assert len(b._recent()) == 3  # the same step over and over is shown once


def test_settings_pages(monkeypatch):
    hands, opened = actions.Hands(UI()), []
    monkeypatch.setattr(actions.os, "startfile", opened.append)
    monkeypatch.setattr(actions.Hands, "in_game", False)
    monkeypatch.setattr(hands, "_changed", lambda *a: True)
    for page in ("mouse", "Dark-Mode page", "startup_apps", "wall paper"):
        hands.run("open_settings", {"page": page})
    assert opened == ["ms-settings:mousetouchpad", "ms-settings:startupapps", "ms-settings:personalization-background"]


def test_dark_mode_and_screenshot(monkeypatch, tmp_path):
    hands, set_to = actions.Hands(UI()), []
    monkeypatch.setattr(win, "dark_mode", set_to.append)
    hands.run("dark_mode", {"on": True}), hands.run("dark_mode", {"on": "false"})
    assert set_to == [True, False]
    monkeypatch.setattr(screen, "pictures_folder", lambda: tmp_path)
    monkeypatch.setattr(hands, "view_rect", lambda: (0, 0, 40, 30))
    assert hands.run("screenshot", {})["ok"] and Image.open(next((tmp_path / "Screenshots").iterdir())).size == (40, 30)


def test_it_does_not_type_into_a_button(monkeypatch):
    hands = actions.Hands(UI())
    hands.reader = NS(focused=lambda: uia.Element("Send", "button", 0, 0, 9, 9))
    with pytest.raises(actions.Refused, match="Click the field first"):
        hands._type_here(0, "hello")
