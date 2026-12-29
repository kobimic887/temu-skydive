"""The voice lock's decisions, with a fake detector and fake voices: M is the owner, T the TV, . is silence."""

import pytest

from temu_skydive import owner


def run(script, scores=None):
    """Feeds e.g. 'M50 .20 T80' and returns what came out, one letter per chunk."""
    level = {"M": 0.6, "T": 0.1, "B": 0.5, **(scores or {})}
    quiet = 0

    def speech(chunk):  # like the real one, it notices silence only after 0.4 s
        nonlocal quiet
        quiet = quiet + 1 if chunk[:1] == b"." else 0
        talked[0] |= quiet == 0
        if quiet >= 10:
            talked[0] = False
        return talked[0]

    def score(clip):
        letters = clip[::1280].decode().replace(".", "")
        return sum(level[c] for c in letters) / len(letters)

    talked = [False]
    gate, out = owner.Gate(speech, score), ""
    for part in script.split():
        for _ in range(int(part[1:])):
            for chunk in gate.feed(part[0].encode() * 1280):
                out += chunk[:1].decode().replace("\0", "_")
    return out


def test_the_owner_is_heard_from_the_first_word():
    assert run(".20 M100 .30").count("M") == 100


def test_the_tv_is_not():
    assert "T" not in run(".20 T300 .30 T60 .30")


def test_short_words_cannot_be_judged_so_they_pass():
    assert run(".20 T12 .30").count("T") == 12


def test_a_short_noise_does_not_open_the_door_for_what_follows():
    assert run(".20 T12 .20 T100 .20").count("T") == 12


def test_a_pause_in_the_middle_does_not_hold_the_rest_back():
    out = run(".20 M60 .20 M60 .20")
    assert out.count("M") == 120 and "_" not in out[out.index("M") :]


def test_a_tv_right_after_the_owner_is_cut_off_soon():
    assert run(".20 M60 .15 T200 .20").count("T") * owner.CHUNK <= 2.5


def test_the_owner_gets_through_a_tv_that_never_pauses():
    out = run(".20 T200 M200 .20")
    assert out.count("M") > 100


def test_a_sentence_that_starts_unclear_gets_a_second_chance():
    assert run(".20 T20 M70 .20").count("M") == 70


@pytest.mark.parametrize("script", [".20 M100 .100 T100 .20", ".20 T100 .20 M100 .20"])
def test_only_the_tv_disappears_when_they_take_turns(script):
    out = run(script)
    assert out.count("M") == 100 and "T" not in out
