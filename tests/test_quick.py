import pytest

from temu_skydive import quick


@pytest.mark.parametrize("said,tool,value", [
    ("Turn it up", "set_volume", "+10"), ("Skydive, turn the volume down please.", "set_volume", "-10"),
    ("louder!", "set_volume", "+10"), ("set the volume to 40%", "set_volume", "40"), ("volume 25", "set_volume", "25"),
    ("next song", "music", "next"), ("skip this song", "music", "next"), ("pause the music", "music", "pause"),
    ("can you stop the music please", "music", "pause"), ("resume the music", "music", "play"),
    ("previous track", "music", "previous"), ("תגביר את הווליום", "set_volume", "+10"), ("שיר הבא", "music", "next"),
    ("תנמיך", "set_volume", "-10"), ("תעצור את המוזיקה", "music", "pause"),
])  # fmt: skip
def test_simple_commands(said, tool, value):
    ran, args, _ = quick.match(said, "Skydive", lambda n: False)
    assert (ran, *args.values()) == (tool, value)


def test_opening_only_an_exact_app():
    apps = {"discord", "google chrome"}
    match = lambda t: quick.match(t, "Skydive", lambda n: n.lower() in apps)  # noqa: E731
    assert match("open Discord")[:2] == ("open_app", {"name": "Discord"})
    assert match("Skydive, please open Google Chrome")[1] == {"name": "Google Chrome"}
    assert match("תפתח את Discord")[1] == {"name": "Discord"}
    assert match("open discord and message Dana") is None
    assert match("open the door") is None


@pytest.mark.parametrize("said", [
    "turn it up to eleven percent and open chrome", "don't pause the music", "what's the next song", "pause", "mute yourself",
    "play the music from yesterday", "skip", "why is the volume up", "",
])  # fmt: skip
def test_everything_else_goes_to_the_ai(said):
    assert quick.match(said, "Skydive", lambda n: False) is None
