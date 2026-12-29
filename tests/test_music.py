"""Music control with made-up players, so no test ever changes what somebody is listening to."""

from types import SimpleNamespace as N

import pytest

from temu_skydive import music


class Player:
    def __init__(self, app, playing, songs=("One", "Two"), obeys=True):
        self.source_app_user_model_id, self.playing, self.songs, self.at, self.obeys = app, playing, songs, 0, obeys
        self.calls = []

    def get_playback_info(self):
        return N(playback_status=music.PLAYING if self.playing else 5)

    async def try_get_media_properties_async(self):
        return N(title=self.songs[self.at], artist="Band")

    async def _do(self, name, **change):
        self.calls.append(name)
        if self.obeys:
            self.__dict__.update(change)
        return True

    def try_play_async(self):
        return self._do("play", playing=True)

    def try_pause_async(self):
        return self._do("pause", playing=False)

    def try_skip_next_async(self):
        return self._do("next", at=self.at + 1)

    def try_skip_previous_async(self):
        return self._do("previous", at=self.at - 1)


@pytest.fixture
def players(monkeypatch):
    here = []

    async def sessions():
        return here

    monkeypatch.setattr(music, "_sessions", sessions)
    return here


def test_the_right_app_is_controlled(players):
    chrome, spotify = Player("Chrome", False), Player("Spotify.exe", True)
    players += [chrome, spotify]
    assert music.control("pause") == "Paused in Spotify: One by Band." and not chrome.calls
    assert "Playing in Spotify" in music.control("resume", "spotify")
    assert music.control("next") == "Now playing in Spotify: Two by Band."
    assert "Playing in Spotify: Two" in music.control("now_playing")


def test_it_never_toggles_the_wrong_way(players):
    p = Player("Spotify.exe", True)
    players.append(p)
    assert "already playing" in music.control("play") and p.playing
    p.playing = False
    assert "nothing to pause" in music.control("pause") and not p.playing and not p.calls


def test_it_admits_when_nothing_happened(players):
    assert music.control("play").startswith("NOT done")
    players.append(Player("Spotify.exe", True, obeys=False))
    assert music.control("pause").startswith("NOT done")
    assert "hasn't changed" in music.control("next")
    assert music.control("explode").startswith("NOT done")


def test_app_names():
    assert music.app_of(N(source_app_user_model_id="SpotifyAB.SpotifyMusic_zpdn!Spotify")) == "Spotify"
