"""Simple commands that are done at once, without asking the AI. Anything unclear is left to it.

The idea comes from Open Ultron (github.com/codeWithNitish01/OpenUltron)."""

from __future__ import annotations

import re

from .guard import without_name

_SOUND = r"(?:the )?(?:volume|sound|music)"
_SONG = r"(?:the |this |my )?(?:music|song|track)"
SIMPLE = [
    (rf"(?:turn |crank )?(?:{_SOUND}|it) up|turn up {_SOUND}|louder|(?:תגביר|הגבר)(?: את)?(?: ה?(?:ווליום|מוזיקה|סאונד))?",
     "set_volume", {"percent": "+10"}, "Volume up.", "הגברתי."),
    (rf"(?:turn )?(?:{_SOUND}|it) down|turn down {_SOUND}|quieter|(?:תנמיך|הנמך)(?: את)?(?: ה?(?:ווליום|מוזיקה|סאונד))?",
     "set_volume", {"percent": "-10"}, "Volume down.", "הנמכתי."),
    (rf"(?:next|skip)(?: to the next)? {_SONG}|skip {_SONG}|(?:ה?שיר הבא|תעביר שיר)", "music", {"action": "next"}, "Next song.", "השיר הבא."),
    (r"(?:go back to )?(?:the )?previous (?:song|track)|ה?שיר ה?קודם", "music", {"action": "previous"}, "Previous song.", "השיר הקודם."),
    (rf"(?:pause|stop) {_SONG}|(?:תעצור|תפסיק|השהה)(?: את)? ה?(?:מוזיקה|שיר)", "music", {"action": "pause"}, "Paused.", "עצרתי."),
    (rf"(?:resume|unpause|continue|play) {_SONG}|(?:תמשיך|תנגן)(?: את)? ה?(?:מוזיקה|שיר)", "music", {"action": "play"}, "Playing.", "מנגן."),
]  # fmt: skip
LEVEL = re.compile(r"(?:(?:set|turn|put) )?(?:the )?(?:volume|sound)(?: up| down)?(?: to| at)? (\d{1,3})(?: ?percent)?|(?:ווליום|עוצמה)(?: ל| על)? ?(\d{1,3})", re.I)
OPEN = re.compile(r"(?:open|launch|(?:ת?פתח)(?: את)?) (.{2,40})", re.I)
POLITE = re.compile(r"^(?:(?:hey|ok|okay|please|can you|could you|תוכל|בבקשה)\s+)+|\s+(?:please|now|for me|בבקשה)$", re.I)


def match(text: str, name: str, installed) -> tuple[str, dict, str] | None:
    """The tool to run, its arguments and what to show afterwards. `installed` says whether an app has exactly that name."""
    said = re.sub(r"[^\w\s'+.-]", " ", without_name(text, name)).strip(" .")
    said = " ".join(said.split())
    while (shorter := POLITE.sub("", said)) != said:
        said = shorter
    hebrew = bool(re.search("[\u0590-\u05ff]", said))
    for pattern, tool, args, done, done_he in SIMPLE:
        if re.fullmatch(pattern, said, re.I):
            return tool, args, done_he if hebrew else done
    if m := LEVEL.fullmatch(said):
        level = min(100, int(m[1] or m[2]))
        return "set_volume", {"percent": str(level)}, f"{level}%"
    if (m := OPEN.fullmatch(said)) and installed(m[1]):
        return "open_app", {"name": m[1]}, f"פתחתי את {m[1]}." if hebrew else f"Opened {m[1]}."
    return None
