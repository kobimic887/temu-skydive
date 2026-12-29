"""Simple commands that are done at once, without asking the AI. Anything unclear is left to it.

The idea comes from Open Ultron (github.com/codeWithNitish01/OpenUltron)."""

from __future__ import annotations

import re

from .guard import without_name

_SOUND = r"(?:the )?(?:volume|sound|music)"
_SONG = r"(?:the |this |my )?(?:music|song|track)"
KEYS = [
    (rf"(?:turn |crank )?(?:{_SOUND}|it) up|turn up {_SOUND}|louder|(?:תגביר|הגבר)(?: את)?(?: ה?(?:ווליום|מוזיקה|סאונד))?",
     "volumeup", 5, "Volume up.", "הגברתי."),
    (rf"(?:turn )?(?:{_SOUND}|it) down|turn down {_SOUND}|quieter|(?:תנמיך|הנמך)(?: את)?(?: ה?(?:ווליום|מוזיקה|סאונד))?",
     "volumedown", 5, "Volume down.", "הנמכתי."),
    (rf"(?:next|skip)(?: to the next)? {_SONG}|skip {_SONG}|(?:ה?שיר הבא|תעביר שיר)", "nexttrack", 1, "Next song.", "השיר הבא."),
    (r"(?:go back to )?(?:the )?previous (?:song|track)|ה?שיר ה?קודם", "prevtrack", 1, "Previous song.", "השיר הקודם."),
    (rf"(?:pause|resume|unpause) {_SONG}", "playpause", 1, "Done.", "בוצע."),
]  # fmt: skip
OPEN = re.compile(r"(?:open|launch|(?:ת?פתח)(?: את)?) (.{2,40})", re.I)
POLITE = re.compile(r"^(?:(?:hey|ok|okay|please|can you|could you|תוכל|בבקשה)\s+)+|\s+(?:please|now|for me|בבקשה)$", re.I)


def match(text: str, name: str, installed) -> tuple[str, dict, str] | None:
    """The tool to run, its arguments and what to show afterwards. `installed` says whether an app has exactly that name."""
    said = re.sub(r"[^\w\s'+.-]", " ", without_name(text, name)).strip(" .")
    said = " ".join(said.split())
    while (shorter := POLITE.sub("", said)) != said:
        said = shorter
    hebrew = bool(re.search("[\u0590-\u05ff]", said))
    for pattern, key, times, done, done_he in KEYS:
        if re.fullmatch(pattern, said, re.I):
            return "press_keys", {"keys": key, "times": times}, done_he if hebrew else done
    if (m := OPEN.fullmatch(said)) and installed(m[1]):
        return "open_app", {"name": m[1]}, f"פתחתי את {m[1]}." if hebrew else f"Opened {m[1]}."
    return None
