"""Controls whatever is playing through Windows' own media controls. Never touches a window, so games don't notice."""

from __future__ import annotations

import asyncio
import re

PLAYING = 4  # GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
ACTIONS = {"play", "pause", "next", "previous", "now_playing"}


async def _sessions() -> list:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

    manager = await Manager.request_async()
    current = manager.get_current_session()
    first = current.source_app_user_model_id if current else ""
    return sorted(manager.get_sessions(), key=lambda s: s.source_app_user_model_id != first)


def _playing(s) -> bool:
    return int(s.get_playback_info().playback_status) == PLAYING


def app_of(s) -> str:
    """'SpotifyAB.SpotifyMusic_zpdn!Spotify' or 'Spotify.exe' -> 'Spotify'"""
    return re.sub(r"\.exe$", "", s.source_app_user_model_id.split("!")[-1].split("\\")[-1], flags=re.I)


async def _song(s) -> str:
    try:
        about = await s.try_get_media_properties_async()
    except OSError:
        return ""
    return " by ".join(t for t in (about.title, about.artist) if t)


def pick(sessions: list, action: str, app: str):
    """The app they mean: the one named, or else the one it makes sense for."""
    if app:
        sessions = [s for s in sessions if app.lower() in s.source_app_user_model_id.lower()]
    want = action != "play"  # you pause what is playing, and resume what isn't
    return next((s for s in sessions if _playing(s) == want), sessions[0] if sessions else None)


async def _control(action: str, app: str) -> str:
    s = pick(await _sessions(), action, app)
    if s is None:
        return (f"NOT done: {app or 'no music app'} has nothing loaded to control. To start something new, open the music app "
                "with open_app in the background and pick it there.")  # fmt: skip
    where, before = app_of(s), await _song(s)
    if action == "now_playing":
        return f"{'Playing' if _playing(s) else 'Paused'} in {where}: {before or 'something without a name'}."
    if action == "play" and _playing(s):
        return f"It is already playing in {where}: {before}."
    if action == "pause" and not _playing(s):
        return "Nothing is playing, so there was nothing to pause."
    call = {"play": s.try_play_async, "pause": s.try_pause_async, "next": s.try_skip_next_async,
            "previous": s.try_skip_previous_async}[action]  # fmt: skip
    if not await call():
        return f"NOT done: {where} didn't accept that."
    for _ in range(20):  # believe it only once it shows
        await asyncio.sleep(0.1)
        if action in ("play", "pause"):
            if _playing(s) == (action == "play"):
                return f"{'Playing' if action == 'play' else 'Paused'} in {where}: {before}."
        elif (now := await _song(s)) and now != before:
            return f"Now playing in {where}: {now}."
    if action in ("next", "previous"):
        return f"Asked {where} for the {action} song, but the title hasn't changed. It may have restarted the same one."
    return f"NOT done: asked {where} to {action}, but it didn't."


def control(action: str, app: str = "") -> str:
    action = {"resume": "play", "stop": "pause", "skip": "next", "prev": "previous"}.get(action.lower(), action.lower())
    if action not in ACTIONS:
        return f"NOT done: action must be one of {', '.join(sorted(ACTIONS))}."
    return asyncio.run(asyncio.wait_for(_control(action, app.strip()), 8))
