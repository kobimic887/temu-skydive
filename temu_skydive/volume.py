"""The PC's main volume, and that of every app on its own."""

from __future__ import annotations

import re
from ctypes import HRESULT, POINTER, c_float, c_int, c_void_p, cast
from ctypes.wintypes import BOOL, DWORD, LPCWSTR

import comtypes
from comtypes import COMMETHOD, GUID, IUnknown

from . import win


class IAudioEndpointVolume(IUnknown):
    _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
    _methods_ = [
        COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_int))),
        COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], DWORD), (["in"], c_float), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], DWORD), (["in"], c_float), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], DWORD), (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], DWORD), (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL), (["in"], c_void_p)),
    ]


class IMMDevice(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [
        COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID)), (["in"], DWORD), (["in"], c_void_p),
                  (["out"], POINTER(c_void_p))),
    ]  # fmt: skip


class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [
        COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], DWORD), (["in"], DWORD), (["out"], POINTER(c_void_p))),
        COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], DWORD), (["in"], DWORD),
                  (["out"], POINTER(POINTER(IMMDevice)))),
        COMMETHOD([], HRESULT, "GetDevice", (["in"], LPCWSTR), (["out"], POINTER(POINTER(IMMDevice)))),
    ]  # fmt: skip


class ISimpleAudioVolume(IUnknown):
    _iid_ = GUID("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "SetMasterVolume", (["in"], c_float), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetMasterVolume", (["out"], POINTER(c_float))),
        COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL), (["in"], c_void_p)),
        COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL))),
    ]


class IAudioSessionControl2(IUnknown):
    """Only GetProcessId is used. The rest is here because the order matters."""

    _iid_ = GUID("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
    _methods_ = [
        *(COMMETHOD([], HRESULT, f"Unused{i}", (["in"], c_void_p)) for i in range(11)),
        COMMETHOD([], HRESULT, "GetProcessId", (["out"], POINTER(DWORD))),
    ]


class IAudioSessionEnumerator(IUnknown):
    _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_int))),
        COMMETHOD([], HRESULT, "GetSession", (["in"], c_int), (["out"], POINTER(POINTER(IUnknown)))),
    ]


class IAudioSessionManager2(IUnknown):
    _iid_ = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetAudioSessionControl", (["in"], c_void_p), (["in"], DWORD), (["out"], POINTER(c_void_p))),
        COMMETHOD([], HRESULT, "GetSimpleAudioVolume", (["in"], c_void_p), (["in"], DWORD), (["out"], POINTER(c_void_p))),
        COMMETHOD([], HRESULT, "GetSessionEnumerator", (["out"], POINTER(POINTER(IAudioSessionEnumerator)))),
    ]


def _speaker(kind=IAudioEndpointVolume):
    comtypes.CoInitialize()
    maker = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator, 23)
    raw = maker.GetDefaultAudioEndpoint(0, 1).Activate(kind._iid_, 23, None)
    return cast(raw, POINTER(kind))


def get() -> int:
    return round(_speaker().GetMasterVolumeLevelScalar() * 100)


def put(percent: int) -> None:
    speaker = _speaker()
    speaker.SetMasterVolumeLevelScalar(percent / 100, None)
    if percent:
        speaker.SetMute(False, None)


def mute(on: bool) -> None:
    _speaker().SetMute(on, None)


def apps() -> dict[str, list]:
    """Every program with sound: 'spotify' -> its volume controls."""
    import psutil

    found: dict[str, list] = {}
    sessions = _speaker(IAudioSessionManager2).GetSessionEnumerator()
    for i in range(sessions.GetCount()):
        one = sessions.GetSession(i)
        try:
            pid = one.QueryInterface(IAudioSessionControl2).GetProcessId()
            if not pid:
                continue  # Windows' own sounds
            name = psutil.Process(pid).name().lower().removesuffix(".exe")
        except (comtypes.COMError, psutil.Error, OSError):
            continue
        found.setdefault(name, []).append(one.QueryInterface(ISimpleAudioVolume))
    return found


def match(app: str, names: list[str]) -> str:
    """'Google Chrome' -> 'chrome', 'Edge' -> 'msedge'"""
    squeeze = lambda t: re.sub(r"\W", "", t.lower())  # noqa: E731
    want = squeeze(app)
    exact = [n for n in names if squeeze(n) == want]
    near = [n for n in names if len(want) > 2 and (want in squeeze(n) or len(squeeze(n)) > 2 and squeeze(n) in want)]
    return next(iter(exact or sorted(near, key=len)), "")


def for_app(app: str, change: str) -> str:
    every = apps()
    if app.lower() in ("game", "the game", "this game"):
        if not win.fullscreen(front := win.foreground()):
            return "NOT done: no full-screen game is in front. Use the game's name. With sound now: " + (", ".join(every) or "nothing") + "."
        app = win.process_of(front).lower().removesuffix(".exe")
    level = lambda one: round(one.GetMasterVolume() * 100)  # noqa: E731
    say = lambda n: f"{n} {level(every[n][0])}%{' (muted)' if every[n][0].GetMute() else ''}"  # noqa: E731
    if app.lower() == "list":
        return "; ".join(map(say, every)) or "No app has sound right now."
    name = match(app, list(every))
    if not name:
        return f"NOT done: {app} has no sound right now, and Windows only lists apps that do. These do: {', '.join(every) or 'none'}."
    if change:
        now = level(every[name][0])
        to = None if change in ("mute", "unmute") else max(0, min(100, int(float(change)) + (now if change[0] in "+-" else 0)))
        for one in every[name]:
            if to is not None:
                one.SetMasterVolume(to / 100, None)
            if to != 0:
                one.SetMute(change == "mute", None)
    return f"Volume of {say(name)}. Everything else is unchanged."
