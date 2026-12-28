# Temu Skydive

A Windows take on OpenAI's Skydive. You talk or type, it looks at your screen, moves its own cursor and does the thing,
and it answers out loud.

## Start

1. Double-click `Skydive.bat`. The first start installs everything it needs.
2. Paste a free Gemini key in Settings ([get one here](https://aistudio.google.com/apikey)).
3. Press **Start** or **Ctrl+Shift+Space** and talk.

Press **Esc twice** to stop everything. Hiding the panel leaves the parachute in the tray.

## Name and updates

Change what it's called under **Assistant's name** in Settings. When a new version is out, the panel shows an **Update**
button: click it, and the app updates and reopens by itself. Your key and settings stay.

## Two brains

| | Gemini (default) | Qwen on your GPU |
|---|---|---|
| Speed per step | under a second to about 2 s | about 2 s |
| Hears and speaks with | Gemini Live | Whisper, Kokoro (English), Phonikud (Hebrew) |
| Privacy | screen and mic go to Google, which may train on free-tier data | everything stays on the PC |
| Limits | free daily quota | needs an NVIDIA card with 8 GB or more |

For Qwen, run `install-local.bat` once and switch **Brain** in Settings. It picks the model by itself: Qwen3-VL 8B on
12 GB cards such as the RTX 4070, 4B on 8 GB cards such as the RTX 4060.

## What it asks before doing

Sending, posting, buying, deleting, installing, calling, and pressing Enter in chats and terminals. It shows what is
about to happen and waits 30 seconds for a click or a spoken "yes" or "כן". No answer means no. It never types into
password fields and refuses card numbers. This is enforced in `temu_skydive/guard.py` and `actions.py`, not in the
prompt.

It goes by the names Windows reports for buttons. An unlabeled icon that the model also describes wrongly could slip
through, so keep an eye on it around money and private chats.

## Good to know

- It can't control apps running as administrator. Windows blocks that, and it will tell you.
- It sees one monitor at a time: the one with the active window.
- Settings and a log of every action are in `%APPDATA%\TemuSkydive`. The Gemini key is in Windows Credential Manager.
- The Hebrew voice is licensed for non-commercial use only.

## Development

To publish an update, raise `__version__` in `temu_skydive/__init__.py`, commit, and run
`.venv\Scripts\python tools\release.py "What changed"`.

    uv sync --extra local
    .venv\Scripts\python -m pytest
    .venv\Scripts\python tests\simulate.py gemini    # or local: real model, make-believe desktop
