"""Runs the real tool code against a fake Windows, so no test ever touches the mouse."""

import threading
import time

import pytest

from temu_skydive import actions, skills, uia, win
from temu_skydive.screen import Frame

SEND = uia.Element("Send", "button", 900, 900, 980, 940)
SEARCH = uia.Element("Search", "field", 100, 100, 400, 140)


class FakeFace:
    def __init__(self):
        self.asked, self.reply, self.hands = [], None, None

    def ask(self, title, detail, reason, seconds):
        self.asked.append((title, detail, reason))
        if self.reply is not None:
            threading.Timer(0.02, self.reply).start()

    def covers(self, x, y):
        return False

    def __getattr__(self, _name):
        return lambda *a: None


class FakeReader:
    def __init__(self, items):
        self.items, self.focus = items, uia.NOTHING

    def elements(self, hwnd, timeout=1):
        return self.items

    def at(self, x, y):
        return next((e for e in self.items if e.contains(x, y)), uia.NOTHING)

    def focused(self):
        return self.focus


@pytest.fixture
def rig(monkeypatch, tmp_path):
    monkeypatch.setattr(skills, "DATA_DIR", tmp_path)
    done = []
    state = {"title": "Chat | Discord", "process": "Discord.exe", "hwnd": 77}
    fake = {
        "foreground": lambda: state["hwnd"], "is_ours": lambda h: h == 1, "title_of": lambda h: state["title"],
        "process_of": lambda h: state["process"], "outranks_us": lambda h: state.get("admin", False),
        "fullscreen": lambda h: state.get("game", False), "cursor_pos": lambda: (0, 0), "focus": lambda h: True,
        "move_to": lambda x, y: done.append(("move", x, y)), "click": lambda b, n: done.append(("click", b, n)),
        "press": lambda k: done.append(("press", tuple(k))), "type_unicode": lambda t: done.append(("type", t)),
        "wheel": lambda x, y: done.append(("wheel", x, y)), "drag": lambda *a: done.append(("drag", *a)),
    }  # fmt: skip
    for k, v in fake.items():
        monkeypatch.setattr(win, k, v)
    monkeypatch.setattr(actions, "log_action", lambda *a: None)
    monkeypatch.setattr(actions, "APPROVAL_SECONDS", 0.3)
    monkeypatch.setattr(uia, "Reader", lambda: FakeReader([SEND, SEARCH]))
    face = FakeFace()
    hands = actions.Hands(face)
    hands.frame = Frame(b"", 0, 0, 1000, 1000)
    hands._user_moved = -100
    return hands, face, done, state


def acted(done):
    return [d for d in done if d[0] != "move"]


def test_harmless_click_snaps_to_the_real_control(rig):
    hands, face, done, _ = rig
    r = hands.run("click", {"target": "search field", "x": 420, "y": 150})
    assert r["ok"] and not face.asked
    assert done == [("move", 250, 120), ("click", "left", 1)]


@pytest.mark.parametrize("args", [
    {"target": "Send", "x": 940, "y": 920},
    {"target": "harmless icon", "x": 940, "y": 920},
])
@pytest.mark.parametrize("reply", ["silence", "no"])
def test_send_without_approval_never_clicks(rig, args, reply):
    hands, face, done, _ = rig
    face.reply = (lambda: hands.answer(False)) if reply == "no" else None
    r = hands.run("click", args)
    assert not r["ok"] and face.asked and not acted(done)


def test_send_with_approval_clicks_once(rig):
    hands, face, done, _ = rig
    face.reply = lambda: hands.answer(True)
    assert hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    assert acted(done) == [("click", "left", 1)]
    # The next one needs its own approval.
    face.reply = None
    assert not hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    assert len(acted(done)) == 1


def test_an_early_yes_does_not_carry_over(rig):
    hands, _, done, _ = rig
    hands.answer(True)
    assert not hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    assert not acted(done)


def test_approval_is_void_if_the_screen_changed(rig):
    hands, face, done, state = rig

    def change_then_yes():
        state["title"] = "Another chat | Discord"
        hands.answer(True)

    face.reply = change_then_yes
    assert not hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    assert not acted(done)


def test_enter_in_chat_shows_the_text_and_asks(rig):
    hands, face, done, _ = rig
    assert hands.run("type_text", {"text": "running late"})["ok"]
    assert not hands.run("press_keys", {"keys": "enter"})["ok"]
    assert "running late" in face.asked[0][1]
    assert ("press", ("enter",)) not in done


def test_line_breaks_in_chat_do_not_send(rig):
    hands, _, done, _ = rig
    hands.run("type_text", {"text": "a\nb"})
    assert acted(done) == [("type", "a"), ("press", ("shift", "enter")), ("type", "b")]


def test_terminal_line_breaks_and_passwords_refused(rig):
    hands, _, done, state = rig
    hands.reader.focus = uia.Element("Password", "field", 0, 0, 9, 9, password=True)
    assert not hands.run("type_text", {"text": "x"})["ok"]
    hands.reader.focus = uia.NOTHING
    state["process"] = "pwsh.exe"
    assert not hands.run("type_text", {"text": "del *\n"})["ok"]
    assert not acted(done)


def test_stop_cuts_a_wait_and_blocks_what_follows(rig):
    hands, _, done, _ = rig
    threading.Timer(0.1, hands.halt).start()
    began = time.monotonic()
    assert "stop" in hands.run("wait", {"seconds": 9})["result"]
    assert time.monotonic() - began < 1
    assert not hands.run("click", {"target": "Search", "x": 200, "y": 120})["ok"]
    assert not acted(done)


def test_admin_windows_and_user_mouse_are_reported(rig):
    hands, _, done, state = rig
    state["admin"] = True
    assert "administrator" in hands.run("click", {"target": "Search", "x": 200, "y": 120})["result"]
    state["admin"] = False
    hands._user_moved = time.monotonic()
    assert "mouse" in hands.run("click", {"target": "Search", "x": 200, "y": 120})["result"]
    assert not acted(done)


@pytest.mark.parametrize("name,args", [
    ("reset", {}), ("halt", {}), ("click", {}), ("click", {"target": "a", "x": 5000, "y": 1}),
    ("open_url", {"url": "file:///C:/Windows/System32/calc.exe"}), ("press_keys", {"keys": "banana"}),
    ("scroll", {"direction": "up", "x": "abc", "y": 1}),
])
def test_bad_calls_fail_cleanly(rig, name, args):
    hands, _, done, _ = rig
    assert not hands.run(name, args)["ok"]
    assert not acted(done)


def test_app_matching(rig):
    hands = rig[0]
    hands._apps = {"Discord": "d", "Uninstall Discord": "u", "Google Chrome": "c", "Notepad": "n"}
    assert hands.match_app("discord") == "Discord"
    assert hands.match_app("chrome") == "Google Chrome"
    assert hands.match_app("notepd") == "Notepad"
    assert hands.match_app("photoshop") is None


HANDS_ON = [
    ("click", {"target": "Search", "x": 200, "y": 120}), ("type_text", {"text": "x"}), ("press_keys", {"keys": "alt+tab"}),
    ("scroll", {"direction": "up", "x": 1, "y": 1}), ("drag", {"x1": 1, "y1": 1, "x2": 2, "y2": 2}),
    ("open_app", {"name": "Discord"}), ("open_url", {"url": "https://example.com"}),
]  # fmt: skip


@pytest.mark.parametrize("name,args", HANDS_ON)
def test_a_game_is_never_interrupted_without_a_yes(rig, name, args, monkeypatch):
    hands, _, done, state = rig
    monkeypatch.setattr(actions.webbrowser, "open", lambda u: done.append(("open", u)))
    monkeypatch.setattr(actions.subprocess, "Popen", lambda *a, **k: done.append(("popen",)))
    hands._apps = {"Discord": "d"}
    state["game"] = True
    assert "full-screen" in hands.run(name, args)["result"]
    hands.heard("what?")
    assert not hands.run(name, args)["ok"]
    assert not done


def test_a_yes_lets_it_take_over_and_only_after_asking(rig):
    hands, _, done, state = rig
    state["game"] = True
    click = ("click", {"target": "Search", "x": 200, "y": 120})
    hands.heard("yes")  # nobody asked yet, so this means nothing
    assert not hands.run(*click)["ok"]
    hands.heard("no")
    assert not hands.run(*click)["ok"]
    hands.heard("Yes, Jarvis", "Jarvis")
    assert hands.run(*click)["ok"] and acted(done)
    hands.reset()
    assert not hands.run(*click)["ok"]


def test_volume_and_lookups_work_during_a_game(rig, monkeypatch):
    hands, face, done, state = rig
    state["game"] = True
    assert hands.run("press_keys", {"keys": "volumeup", "times": 3})["ok"]
    assert done == [("press", ("volumeup",))] * 3
    done.clear()
    monkeypatch.setattr(hands.skills, "weather", lambda city: f"Sunny in {city}")
    for name in ("foreground", "focus", "move_to", "click", "press", "type_unicode"):
        monkeypatch.setattr(win, name, lambda *a: pytest.fail("touched the desktop"))
    assert hands.run("weather", {"city": "Haifa"}) ["result"] == "Sunny in Haifa"
    assert not done and not face.asked


def test_approval_is_asked_out_loud_and_answered_by_voice(rig):
    from temu_skydive import guard

    hands, _, done, _ = rig
    said = []

    def speak_then_hear(question):
        said.append(question)
        assert hands.asking and guard.spoken_answer(question) is None  # its own voice is never a yes
        threading.Timer(0.02, lambda: hands.answer(guard.spoken_answer("yes, do it"))).start()

    hands.ask_aloud = speak_then_hear
    assert hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    assert said == ["Click “Send”? Yes or no?"] and acted(done)


def test_look_at_screen_switches_the_captured_monitor(rig, monkeypatch):
    hands, _face, _done, _state = rig
    mons = [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)]
    monkeypatch.setattr(win, "monitors", lambda: mons)
    monkeypatch.setattr(win, "monitor_rect", lambda h: mons[0])  # the active window is on screen 1
    assert hands.view_rect() == mons[0]
    r = hands.run("look_at_screen", {"which": "next"})
    assert r["ok"] and "screen 2 of 2" in r["result"] and hands.view_rect() == mons[1]
    assert hands.run("look_at_screen", {"which": "1"})["ok"] and hands.view_rect() == mons[0]
    assert not hands.run("look_at_screen", {"which": "5"})["ok"]  # only two monitors
    hands.run("look_at_screen", {"which": "back"})
    assert hands._screen is None and hands.view_rect() == mons[0]
    hands.run("look_at_screen", {"which": "next"})
    hands.reset()  # a new session forgets the pin
    assert hands._screen is None


def test_look_at_screen_with_one_monitor(rig, monkeypatch):
    hands, _face, _done, _state = rig
    monkeypatch.setattr(win, "monitors", lambda: [(0, 0, 1920, 1080)])
    monkeypatch.setattr(win, "monitor_rect", lambda h: (0, 0, 1920, 1080))
    assert "only one monitor" in hands.run("look_at_screen", {"which": "next"})["result"]


def test_grabbing_the_mouse_stops_it_until_the_next_request(rig, monkeypatch):
    hands, _, done, _ = rig
    where = [0, 0]
    monkeypatch.setattr(win, "cursor_pos", lambda: tuple(where))
    monkeypatch.setattr(win, "last_injected", 0.0)
    click = {"target": "Search", "x": 200, "y": 120}
    where[0] = 500
    hands.watch()  # nothing is running, so this is just someone using their PC
    hands._user_moved = -100
    assert hands.run("click", click)["ok"]
    hands.watch()
    where[0] += 20
    hands.watch()  # a nudge
    assert not hands._taken
    where[0] += 60
    hands.watch()
    hands._user_moved = -100
    done.clear()
    assert "took the mouse" in hands.run("click", click)["result"] and not acted(done)
    assert hands.run("press_keys", {"keys": "volumeup"})["ok"]  # no mouse needed
    hands.heard("carry on")
    assert hands.run("click", click)["ok"]


def test_moving_the_mouse_to_answer_is_not_grabbing_it(rig, monkeypatch):
    hands, face, done, _ = rig
    where = [0, 0]
    monkeypatch.setattr(win, "cursor_pos", lambda: tuple(where))
    monkeypatch.setattr(win, "last_injected", 0.0)

    def reply():
        where[0] = 700
        hands.watch()
        hands.answer(True)

    face.reply = reply
    assert hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    where[0] = 760
    hands.watch()  # the hand is still leaving the button
    assert not hands._taken
