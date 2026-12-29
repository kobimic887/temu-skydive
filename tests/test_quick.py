import pytest

from temu_skydive import quick


@pytest.mark.parametrize("said,key", [
    ("Turn it up", "volumeup"), ("Skydive, turn the volume down please.", "volumedown"), ("louder!", "volumeup"),
    ("next song", "nexttrack"), ("skip this song", "nexttrack"), ("pause the music", "playpause"),
    ("can you pause the music please", "playpause"), ("previous track", "prevtrack"), ("תגביר את הווליום", "volumeup"),
    ("שיר הבא", "nexttrack"), ("תנמיך", "volumedown"),
])  # fmt: skip
def test_simple_commands(said, key):
    tool, args, _ = quick.match(said, "Skydive", lambda n: False)
    assert (tool, args["keys"]) == ("press_keys", key)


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
