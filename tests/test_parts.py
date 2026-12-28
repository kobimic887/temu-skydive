import time

import numpy as np

from temu_skydive import win
from temu_skydive.audio import Echo
from temu_skydive.gemini import same_action
from temu_skydive.local import BIG, SMALL, looks_like_call, pick_model, rescue_call
from temu_skydive.screen import Frame
from temu_skydive.voices import split_languages


def test_keys():
    assert win.parse_keys("T+Shift+Control") == ["ctrl", "shift", "t"]
    assert win.parse_keys("Return") == ["enter"]
    assert win.parse_keys("ctrl++") == ["ctrl", "="]


def test_coordinates_on_a_second_monitor():
    f = Frame(b"", -1920, 100, 1920, 1080)
    assert f.to_pixels(0, 0) == (-1920, 100)
    assert f.to_pixels(1000, 1000) == (-1, 1179)
    assert f.to_model(*f.to_pixels(500, 250)) == (500, 250)


def test_model_fits_the_card():
    assert pick_model(12282) == BIG  # RTX 4070
    assert pick_model(8188) == SMALL  # RTX 4060


def test_voice_language():
    assert split_languages("Opened it.") == [("en", "Opened it.")]
    assert split_languages("פותח את Google Chrome עכשיו") == [("he", "פותח את"), ("en", "Google Chrome"), ("he", "עכשיו")]
    assert split_languages("...") == []


def test_tool_calls_written_as_text():
    seen = 'click target="Daniel\'s chat option" x="112" y="214"\n</tool_call>'  # real output from the 8B model
    assert looks_like_call(seen[:3]) and looks_like_call(seen)
    want = {"name": "click", "arguments": {"target": "Daniel's chat option", "x": "112", "y": "214"}}
    assert rescue_call(seen)["function"] == want
    assert rescue_call('<tool_call>{"name": "wait", "arguments": {"seconds": 1}}')["function"]["name"] == "wait"
    for talk in ("Click the blue button to save.", "Done.", "click on it yourself", "I can wait for you"):
        assert rescue_call(talk) is None
        assert not looks_like_call(talk)


def test_echo_is_removed_and_the_user_is_not():
    rng = np.random.default_rng(1)
    seconds = 6
    env = np.repeat(rng.uniform(0.1, 1, seconds * 10), 2400)
    out = rng.normal(0, 4000, 24000 * seconds) * env
    kernel = np.hanning(9)
    out = np.convolve(out, kernel / kernel.sum(), "same")
    t24, t16 = np.arange(len(out)) / 24000, np.arange(16000 * seconds) / 16000
    echo = 0.4 * np.interp(t16 - 0.06, t24, out, left=0)
    voice = np.where(t16 > 5, 5000 * np.sin(2 * np.pi * 220 * t16) * (np.sin(2 * np.pi * 3 * t16) > 0), 0)
    mic = (echo + voice).astype(np.int16)
    e = Echo()
    e.delay(60)
    got = []
    for i in range(seconds * 100):
        e.played(out[i * 240 : (i + 1) * 240].astype(np.int16).tobytes())
        got.append(np.frombuffer(e.clean(mic[i * 160 : (i + 1) * 160].tobytes()), np.int16))
    clean = np.concatenate(got).astype(float)
    rms = lambda a: float(np.sqrt((np.asarray(a, float) ** 2).mean()))  # noqa: E731
    only_echo = slice(3 * 16000, int(4.8 * 16000))
    assert rms(clean[only_echo]) < 0.15 * rms(mic[only_echo])
    assert rms(clean[5 * 16000 :]) > 5 * rms(clean[only_echo])


def test_a_voice_approved_action_is_not_repeated():
    done = ("click", {"target": "Send", "x": 941, "y": 927}, "Clicked.", time.monotonic())
    assert same_action(done, "click", {"target": "Send button", "x": 940, "y": 925})
    assert not same_action(done, "click", {"target": "Maya", "x": 121, "y": 163})
    assert not same_action(done, "press_keys", {"keys": "enter"})
    assert not same_action((*done[:3], time.monotonic() - 30), "click", done[1])
    assert not same_action(None, "click", done[1])


def test_claims_without_a_tool_call_are_noticed():
    from temu_skydive.local import empty_claim

    for said in ("I'm activating work mode. Opening Discord and Chrome for you.", "I’ll open Discord.", "פותח את דיסקורד."):
        assert empty_claim(said), said
    for said in ("Your sister's name is Noa.", "It's 15 degrees in Haifa.", "Should I open Discord?", "The shop opens at nine."):
        assert not empty_claim(said), said


def test_mute_requests():
    from temu_skydive.guard import voice_request

    for text in ("Mute yourself", "Jarvis, mute.", "please be quiet", "Jarvis, shut up please", "תהיה בשקט"):
        assert voice_request(text, "Jarvis") is False, text
    for text in ("unmute", "Jarvis, unmute yourself", "you can talk again"):
        assert voice_request(text, "Jarvis") is True, text
    for text in ("mute the video", "mute Discord", "talk to Dana for me", "what's the weather"):
        assert voice_request(text, "Jarvis") is None, text


def test_page_keys_have_friendly_aliases():
    from temu_skydive.win import parse_keys

    for spelling in ("pgdown", "pgdn", "pagedown", "page_down"):
        assert parse_keys(f"ctrl+{spelling}") == ["ctrl", "pagedown"]
    for spelling in ("pgup", "pageup"):
        assert parse_keys(spelling) == ["pageup"]
