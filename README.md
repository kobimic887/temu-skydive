# Temu Skydive

A Windows take on OpenAI's Skydive. You talk or type, it looks at your screen, moves its own cursor and does the thing,
and it answers out loud.

It sits as a slim, neon-blue HUD bar in the centre of the screen with the status orb in the middle. When it speaks, a
matching message window drops out from under the bar, grows with the reply, scrolls if it is long, and folds away again
when it stops talking. Approvals, reminders and errors open it too; click it to hide it. The keyboard button opens a box
for typing. The orb's colour tracks what it's doing: grey asleep, blue listening, purple thinking, cyan speaking, orange
acting or waiting for your OK.

## Start

1. Double-click `Skydive.bat`. The first start installs everything it needs.
2. Paste a free Gemini key in Settings ([get one here](https://aistudio.google.com/apikey)).
3. Press **Start** or **Ctrl+Shift+Space** and talk.

Press **Ctrl+Alt+M** to mute or unmute the microphone, also in a game: a low beep means muted, a high one means on. Both
shortcuts can be changed in Settings. Press **Esc twice** to stop everything. Hiding the panel leaves the parachute in the tray.

Turn on **Start with Windows** in Settings to have it launch at login.

## Name and updates

Change what it's called under **Assistant's name** in Settings. New versions install themselves: the app checks at startup and every few hours, swaps the files in when no session is
running, and restarts after a 10-second countdown you can postpone with **Later** (it then finishes next time you open
it). Your key and settings stay. Turn this off with **Update automatically** in Settings and a one-click **Update** button
appears instead.

## Two brains

| | Gemini (default) | Qwen on your GPU |
|---|---|---|
| Speed per step | under a second to about 2 s | about 2 s |
| Hears and speaks with | Gemini Live | Whisper, Kokoro (English), Phonikud (Hebrew) |
| Privacy | screen and mic go to Google, which may train on free-tier data | everything stays on the PC |
| Web search | Google | free search engines and Google News |
| Limits | free daily quota | needs an NVIDIA card with 8 GB or more |

For Qwen, run `install-local.bat` once and switch **Brain** in Settings. It picks the model by itself: Qwen3-VL 8B on
12 GB cards such as the RTX 4070, 4B on 8 GB cards such as the RTX 4060.

## What it asks before doing

Sending, posting, buying, deleting, installing, calling, and pressing Enter in chats and terminals. It shows what is
about to happen, asks out loud, and waits 30 seconds for a click or a spoken "yes" or "כן". No answer means no. It never types into
password fields and refuses card numbers. This is enforced in `temu_skydive/guard.py` and `actions.py`, not in the
prompt.

It goes by the names Windows reports for buttons. An unlabeled icon that the model also describes wrongly could slip
through, so keep an eye on it around money and private chats.

## Memory, reminders and his name

- "Remember that my sister is called Noa." "When I say work mode, open Discord and Chrome." See, edit or delete all of it
  under **Memory** in Settings. Passwords and card numbers are never saved.
- "Remind me in 20 minutes to check the oven." "Every day at 9, tell me to drink water." The app has to be open.
- "Mute yourself" turns its voice off; it keeps listening and answers in writing until you say "unmute". "Stop listening"
  turns the microphone off, and the button on the panel turns it back on.
- "Give me a briefing." "How's my PC doing?"
- Turn on **Only answer when I say the name** and it sleeps until it hears the name. The listening for the name happens on
  the PC, so nothing goes to Google before that. It stays awake for the whole job, then about 10 seconds for a follow-up (20 if it asked you something).

## Only your voice

In Settings press **Learn my voice**, talk for ten seconds, and tick **Only listen to my voice**. The TV, friends in the
room and other voices are then ignored. Your voice is learned and checked on this PC.

It is a filter, not a security lock. In a test with recordings of 26 people it let the owner through almost every time and
stopped most sentences from others, but part of about one in eight got through. Very short words like "yes" can't be told
apart, so anyone can say those.

## Instant commands

"Louder", "volume 40", "next song", "pause the music" and "open Discord" are done at once without the AI when you type them,
or say them with the Qwen brain. Speaking to Gemini, they go through Gemini as before.

## Using the PC together

It presses buttons and fills in fields directly through Windows, so your mouse stays yours. Click over to another window and
it carries on in its own one, even with yours in front. When something really needs the mouse or keyboard (some apps don't
allow anything else), it waits until you pause, does it, and puts your pointer and window back.

It can also switch, minimize and close windows, set an exact volume, and lock, sleep, restart or shut down the PC. The last
three ask first.

## Gmail, Calendar and other apps

In Settings press **Gmail, Calendar and more**, get a free Composio key, paste it, and press **Connect** next to an app. Then:

- "Any new mail?" "Read the one from Dana." "Reply that I'll be ten minutes late." "What's on my calendar tomorrow?"
- "Every day at 9, check my mail and give me a briefing." Scheduled tasks need a session to be on.

It reads in the background, also during a game. Sending, adding or changing anything shows you exactly what goes out and
waits for your yes. Composio holds the sign-in to your accounts and its free plan has a monthly limit. With the Gemini
brain, the mail it reads also goes to Google. Personal WhatsApp isn't available this way (only WhatsApp Business is), so for
that it uses the WhatsApp app on your screen.

## While you play

Music, volume, weather, news, mail and reminders all work in the background, without touching the game. "Pause", "next song"
and "what's playing" work with Spotify, browsers and anything else that shows up in Windows' own media controls. If the app it
needs is already open, it works in it behind the game. If you ask for an app or page that isn't open, it opens behind the game (you may
notice a flicker). A game in exclusive full screen would be minimized by that, so there it asks first, as it does for anything
that really needs the screen, such as shortcuts and right clicks. Clicks, typing, Enter and scrolling work behind the game in
browsers and in apps like Spotify and Discord. You can also set the volume of one app or only the game: "Spotify to 30". Pages that only work in a browser are read in a hidden one. Use the Gemini brain while gaming: Qwen shares the graphics card
with the game. In full-screen games a double Esc only stops it while it is controlling the PC, since Esc is the menu key.

## Good to know

- It can't control apps running as administrator. Windows blocks that, and it will tell you.
- It sees one monitor at a time: the one with the active window. Ask it to "look at my other screen" to switch (handy
  when a full-screen game holds the focus); "look at my active screen" switches back.
- Settings and a log of every action are in `%APPDATA%\TemuSkydive`. The Gemini key is in Windows Credential Manager.
- The Hebrew voice is licensed for non-commercial use only.

## Development

To publish an update, raise `__version__` in `temu_skydive/__init__.py`, commit, and run
`.venv\Scripts\python tools\release.py "What changed"`.

    uv sync --extra local
    .venv\Scripts\python -m pytest
    .venv\Scripts\python tests\simulate.py gemini    # or local: real model, make-believe desktop
    .venv\Scripts\python tests\hard.py gemini        # or 4b, 8b: harder jobs, to compare how clever a brain is

## Credits

The voice lock and instant commands are ideas from
[Open Ultron](https://github.com/codeWithNitish01/OpenUltron) (Apache 2.0); the code here is our own. The voice lock uses
the [WeSpeaker](https://github.com/wenet-e2e/wespeaker) ResNet34 model (CC BY 4.0) and
[Silero VAD](https://github.com/snakers4/silero-vad) (MIT), downloaded when you first use it.
