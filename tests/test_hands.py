"""Runs the real tool code against a fake Windows, so no test ever touches the mouse."""

import threading
import time

import pytest

from temu_skydive import actions, skills, uia, volume, win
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

    def __getattr__(self, _name):
        return lambda *a: None


class FakeReader:
    def __init__(self, items):
        items = [*items, uia.Element("Song row", "list item", 100, 150, 400, 190)]
        self.items, self.focus = items, uia.NOTHING
        self.scrolled = "no"
        self.direct, self.wrote, self.pressed, self.written = False, "yes", [], []

    def elements(self, hwnd, timeout=1):
        return self.items

    def at(self, x, y):
        return next((e for e in self.items if e.contains(x, y)), uia.NOTHING)

    def focused(self):
        return self.focus

    def press(self, hwnd, e, twice=False):
        self.pressed.append(e.name)
        return self.direct and e.kind == "button"

    def write(self, hwnd, e, text, post=None):
        self.written.append(text)
        return self.wrote

    def focus_on(self, hwnd, e):
        return True

    def focus_in(self, hwnd, want=None):
        return want or self.focus

    def scroll(self, hwnd, x, y, direction, pages, inner=False):
        return "no" if inner else self.scrolled


@pytest.fixture
def rig(monkeypatch, tmp_path):
    monkeypatch.setattr(skills, "DATA_DIR", tmp_path)
    done = []
    state = {"title": "Chat | Discord", "process": "Discord.exe", "hwnd": 77}
    fake = {
        "foreground": lambda: state["hwnd"], "is_ours": lambda h: h == 1, "title_of": lambda h: state["title"],
        "process_of": lambda h: state["process"], "outranks_us": lambda h: state.get("admin", False),
        "fullscreen": lambda h: state.get("game", False), "cursor_pos": lambda: (0, 0),
        "focus": lambda h: bool(state.update(hwnd=h) or done.append(("focus", h)) or True), "user_idle": lambda: state.get("idle", 9),
        "window_at": lambda x, y: state.get("under", state["hwnd"]), "usable": bool, "is_chromium": lambda h: state.get("web", False),
        "exclusive": lambda: state.get("exclusive", True), "post_key": lambda h, k, n=1: done.append(("key", h, k, n)),
        "post_click": lambda h, x, y, n=1: done.append(("post", h, x, y, n)),
        "switching": lambda: state.get("switching", False), "covered": lambda h: True,
        "windows": lambda: state.get("windows", []), "show_behind": lambda h: done.append(("behind", h)),
        "move_to": lambda x, y: done.append(("move", x, y)), "click": lambda b, n: done.append(("click", b, n)),
        "press": lambda k: done.append(("press", tuple(k))), "type_unicode": lambda t: done.append(("type", t)),
        "wheel": lambda x, y: done.append(("wheel", x, y)), "drag": lambda *a: done.append(("drag", *a)),
    }  # fmt: skip
    for k, v in fake.items():
        monkeypatch.setattr(win, k, v)
    monkeypatch.setattr(actions, "log_action", lambda *a: None)
    monkeypatch.setattr(actions, "APPROVAL_SECONDS", 0.3)
    monkeypatch.setattr(actions, "LOADING_SECONDS", 0.3)
    monkeypatch.setattr(uia, "Reader", lambda: FakeReader([SEND, SEARCH]))
    face = FakeFace()
    hands = actions.Hands(face)
    hands.frame = Frame(b"", 0, 0, 1000, 1000)
    return hands, face, done, state


def acted(done):
    return [d for d in done if d[0] not in ("move", "focus")]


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
    assert not acted(done)


def test_it_waits_for_a_pause_and_puts_the_pointer_back(rig):
    hands, _, done, state = rig
    state["idle"], hands._mouse_used = 0.0, time.monotonic()
    threading.Timer(0.3, lambda: state.update(idle=1)).start()
    began = time.monotonic()
    assert hands.run("click", {"target": "Search", "x": 200, "y": 120})["ok"]
    assert time.monotonic() - began > 0.3 and done[-1] == ("move", 0, 0)


def test_buttons_are_pressed_without_the_mouse(rig):
    hands, face, done, _ = rig
    hands.reader.items, hands.reader.direct = [uia.Element("Play", "button", 500, 500, 600, 540)], True
    play = {"target": "Play", "x": 550, "y": 520}
    assert hands.run("click", play)["ok"] and hands.reader.pressed == ["Play"] and done == []
    assert hands.run("click", play)["ok"]  # once more means it didn't work, so now with the mouse
    assert hands.reader.pressed == ["Play"] and acted(done) == [("click", "left", 1)]


def test_pressing_directly_still_asks_first(rig):
    hands, face, done, _ = rig
    hands.reader.direct = True
    assert not hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"]
    assert face.asked and not hands.reader.pressed
    face.reply = lambda: hands.answer(True)
    assert hands.run("click", {"target": "Send", "x": 940, "y": 920})["ok"] and hands.reader.pressed == ["Send"]


@pytest.fixture
def apart(rig):
    """It works in window 77 and the user has clicked over to 88."""
    hands, face, done, state = rig
    hands.watch()
    hands.run("scroll", {"direction": "down", "x": 500, "y": 700})
    state.update(hwnd=88, switching=True)
    hands.watch()
    state["switching"] = False
    hands.watch()
    done.clear()
    hands.frame = Frame(b"", 0, 0, 1000, 1000, 77)
    return rig


def test_it_stays_in_its_window_while_the_user_works_in_another(apart):
    hands, _, done, state = apart
    assert (hands.window, hands.user_window, hands.covered_window()) == (77, 88, 77)
    assert hands.run("click", {"target": "Search", "x": 200, "y": 120})["ok"]
    assert hands.run("type_text", {"text": "lofi"})["ok"]
    assert hands.reader.written == ["lofi"] and done == [] and state["hwnd"] == 88


def test_keys_borrow_the_keyboard_and_give_the_window_back(apart):
    hands, _, done, state = apart
    assert hands.run("press_keys", {"keys": "tab"})["ok"]
    assert done == [("focus", 77), ("press", ("tab",)), ("focus", 88)] and state["hwnd"] == 88


def test_unconfirmed_text_is_never_typed_twice(apart):
    hands, _, done, _ = apart
    hands.reader.wrote = "unsure"
    hands.run("click", {"target": "Search", "x": 200, "y": 120})
    assert not hands.run("type_text", {"text": "lofi"})["ok"] and done == []


def test_a_password_field_is_refused_in_the_background_too(apart):
    hands, _, done, _ = apart
    hands.reader.items = [uia.Element("Password", "field", 100, 100, 400, 140, password=True)]
    hands.run("click", {"target": "Password", "x": 200, "y": 120})
    assert not hands.run("type_text", {"text": "x"})["ok"] and not hands.reader.written and done == []


def test_an_old_picture_never_leads_to_a_click_in_the_users_window(apart):
    hands, _, done, _ = apart
    hands.frame = Frame(b"", 0, 0, 1000, 1000)  # taken before they put their window on top
    for name, args in (("click", {"target": "Search", "x": 200, "y": 120}), ("scroll", {"direction": "up", "x": 5, "y": 5})):
        assert "new picture" in hands.run(name, args)["result"]
    assert done == []


def test_a_new_request_is_about_what_the_user_looks_at(apart):
    hands = apart[0]
    hands._acted = time.monotonic() - 9
    hands.heard("what is this")
    assert hands.window == 88 and not hands.covered_window()


def test_in_a_game_it_works_behind_it(rig):
    hands, face, done, state = rig
    state.update(game=True, windows=[(77, "Game"), (99, "Spotify Premium")])
    hands._apps = {"Spotify": "s"}
    assert "behind" in hands.run("open_app", {"name": "Spotify"})["result"]
    assert done == [("behind", 99)] and state["hwnd"] == 77 and hands.window == 99
    hands.frame = Frame(b"", 0, 0, 1000, 1000, 99)
    hands.reader.direct, hands.reader.items = True, [uia.Element("Play", "button", 500, 500, 600, 540), SEARCH]
    done.clear()
    assert hands.run("click", {"target": "Search", "x": 200, "y": 120})["ok"]
    assert hands.run("type_text", {"text": "lofi"})["ok"]
    assert hands.run("click", {"target": "Play", "x": 550, "y": 520})["ok"]
    assert done == [] and state["hwnd"] == 77 and not face.asked
    # Whatever does need the screen leaves the game alone and asks.
    for name, args in (("press_keys", {"keys": "enter"}), ("scroll", {"direction": "up", "x": 5, "y": 5}),
                       ("open_url", {"url": "https://example.com"}), ("manage_window", {"action": "switch", "name": "Spotify"})):
        assert "full-screen game" in hands.run(name, args)["result"]
    assert done == [] and state["hwnd"] == 77


def test_windows_and_power(rig, monkeypatch):
    hands, face, done, state = rig
    state["windows"] = [(77, "Chat | Discord"), (99, "Notes")]
    assert hands.run("manage_window", {"action": "list"})["result"] == "Chat | Discord\nNotes"
    assert hands.run("manage_window", {"action": "switch", "name": "notes"})["ok"] and state["hwnd"] == 99
    assert "no open window" in hands.run("manage_window", {"action": "close", "name": "Paint"})["result"]
    ran = []
    monkeypatch.setattr(actions.subprocess, "Popen", lambda *a, **k: ran.append(a))
    assert not hands.run("pc_power", {"action": "shutdown"})["ok"] and face.asked and not ran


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


def test_a_window_on_the_second_screen_can_be_used_during_a_game(rig):
    hands, _, done, state = rig
    state.update(game=True, under=99, windows=[(77, "Game"), (99, "Spotify")])
    hands.reader.direct, hands.reader.items = True, [uia.Element("Play", "button", 500, 500, 600, 540)]
    assert hands.run("click", {"target": "Play", "x": 550, "y": 520})["ok"]
    assert hands.reader.pressed == ["Play"] and acted(done) == [] and state["hwnd"] == 77


def test_the_taskbar_still_brings_things_forward(rig):
    hands, _, done, state = rig
    state.update(under=5, windows=[(77, "Chat")])
    hands.reader.direct, hands.reader.items = True, [uia.Element("Notes", "button", 500, 500, 600, 540)]
    hands.reader.press = lambda *a: bool(state.update(hwnd=99)) or True
    assert hands.run("click", {"target": "Notes", "x": 550, "y": 520})["ok"] and state["hwnd"] == 99


@pytest.fixture
def behind(rig):
    """In a game, working in Spotify behind it."""
    hands, face, done, state = rig
    state.update(game=True, web=True, title="Spotify", process="Spotify.exe", windows=[(77, "Game"), (99, "Spotify Premium")])
    hands._apps = {"Spotify": "s"}
    hands.watch()
    assert hands.run("open_app", {"name": "Spotify"})["ok"]
    hands.frame = Frame(b"", 0, 0, 1000, 1000, 99)
    done.clear()
    return rig


def test_search_and_play_a_song_behind_a_game(behind):
    hands, face, done, _ = behind
    assert hands.run("click", {"target": "Search", "x": 200, "y": 120})["ok"]
    assert hands.run("type_text", {"text": "one more time"})["ok"]
    assert hands.run("press_keys", {"keys": "enter"})["ok"]
    assert hands.run("click", {"target": "first song", "x": 500, "y": 500, "count": 2})["ok"]
    assert hands.run("scroll", {"direction": "down", "x": 200, "y": 160})["ok"]
    assert hands.reader.written == ["one more time"] and not face.asked
    assert done == [("key", 99, "enter", 1), ("post", 99, 500, 500, 2), ("key", 99, "pagedown", 1)]  # no mouse, no keyboard, no window change


@pytest.mark.parametrize("reply", [None, True])
def test_sending_behind_a_game_still_asks(behind, reply):
    hands, face, done, state = behind
    state.update(title="Maya - Discord", process="Discord.exe")
    hands.reader.focus = uia.Element("Message Maya", "field", 0, 0, 9, 9)
    face.reply = reply and (lambda: hands.answer(True))
    r = hands.run("press_keys", {"keys": "enter"})
    assert face.asked and r["ok"] == bool(reply) and done == ([("key", 99, "enter", 1)] if reply else [])


def test_keys_behind_a_game_need_to_know_what_they_reach(behind):
    hands, face, done, _ = behind
    assert "full-screen game" in hands.run("press_keys", {"keys": "enter"})["result"]
    hands.reader.focus = uia.Element("Buy now", "other", 0, 0, 9, 9)
    hands._wants_screen = 0
    assert not hands.run("press_keys", {"keys": "space"})["ok"] and face.asked and not done


def test_right_clicks_and_shortcuts_never_go_to_the_game(behind):
    hands, _, done, _ = behind
    hands.reader.focus = SEARCH
    for name, args in (("press_keys", {"keys": "ctrl+l"}), ("click", {"target": "x", "x": 5, "y": 5, "button": "right"})):
        hands._wants_screen = 0
        assert "full-screen game" in hands.run(name, args)["result"]
    assert not done


def test_a_risky_click_without_a_label_works_once_approved(behind):
    hands, face, done, _ = behind
    face.reply = lambda: hands.answer(True)
    assert hands.run("click", {"target": "Send", "x": 500, "y": 500})["ok"] and face.asked and done == [("post", 99, 500, 500, 1)]


def test_other_apps_scroll_behind_a_game_too(behind):
    hands, _, done, state = behind
    state["web"], hands.reader.scrolled = False, "yes"
    assert hands.run("scroll", {"direction": "down", "x": 500, "y": 500})["ok"] and not done


def test_pages_and_new_apps_open_behind_a_borderless_game(rig, monkeypatch):
    hands, _, done, state = rig
    state.update(game=True, exclusive=False, process="firefox.exe", windows=[(77, "Game")])
    hands.watch()

    def appear(*_a):
        state.update(hwnd=88, windows=[(88, "Spotify"), (77, "Game")])  # it pushes itself in front

    monkeypatch.setattr(actions.webbrowser, "open", appear)
    r = hands.run("open_url", {"url": "https://example.com"})
    assert r["ok"] and "behind" in r["result"] and state["hwnd"] == 77 and hands.window == 88
    state.update(windows=[(77, "Game")])
    hands._apps = {"Spotify": "s"}
    monkeypatch.setattr(actions, "LOADING_SECONDS", 1)
    monkeypatch.setattr(actions.subprocess, "Popen", appear)
    r = hands.run("open_app", {"name": "Spotify"})
    assert r["ok"] and state["hwnd"] == 77 and hands.window == 88


def test_one_apps_volume(monkeypatch):
    class One:
        def __init__(self):
            self.v, self.m = 0.8, 0

        def GetMasterVolume(self):
            return self.v

        def SetMasterVolume(self, v, _):
            self.v = v

        def GetMute(self):
            return self.m

        def SetMute(self, m, _):
            self.m = int(m)

    every = {"spotify": [One(), One()], "msedge": [One()], "cs2": [One()]}
    monkeypatch.setattr(volume, "apps", lambda: every)
    run = lambda **a: skills.Skills.set_volume(None, **a)  # noqa: E731
    assert "spotify 30%" in run(percent="30", app="Spotify") and [o.v for o in every["spotify"]] == [0.3, 0.3]
    assert "msedge 70%" in run(percent="-10", app="Edge")
    assert "(muted)" in run(percent="mute", app="spotify") and "(muted)" not in run(percent="40%", app="spotify")
    monkeypatch.setattr(win, "foreground", lambda: 5)
    monkeypatch.setattr(win, "fullscreen", lambda h: True)
    monkeypatch.setattr(win, "process_of", lambda h: "cs2.exe")
    assert "cs2 20%" in run(percent="20", app="the game")
    assert run(percent="5", app="Discord").startswith("NOT done") and every["cs2"][0].v == 0.2
