"""Decides which actions need the user's OK. Pure code: the model cannot talk its way past it."""

from __future__ import annotations

import re

_RISKY_EN = (
    r"send|post|publish|tweet|submit|share|delete|remove|erase|discard|uninstall|install|"
    r"buy|purchase|pay|order|checkout|check out|subscribe|donate|transfer|withdraw|"
    r"call|voice call|video call|sign out|log out|shut ?down|restart|reset|format|"
    r"empty recycle bin|unfriend|block|unsubscribe|bid"
)
_RISKY_HE = (
    r"שלח|שלחו|שליחה|פרסם|פרסום|שתף|שיתוף|מחק|מחיקה|הסר|הסרה|התקן|התקנה|קנה|קנו|קנייה|"
    r"שלם|תשלום|לתשלום|הזמן|הזמנה|רכישה|התקשר|חייג|כיבוי|הפעלה מחדש|התנתק|חסום"
)
RISKY = re.compile(rf"(?<!\w)(?:{_RISKY_EN}|{_RISKY_HE})(?!\w)", re.I)
AFFIRM = re.compile(r"^\W*(ok|okay|yes|confirm|continue|proceed|agree|accept|allow|run|כן|אישור|אשר|המשך)\W*$", re.I)
PAY_TITLE = re.compile(r"checkout|payment|your cart|place order|תשלום|קופה", re.I)
MESSAGING = re.compile(
    r"discord|whatsapp|telegram|slack|teams|messenger|signal|outlook|gmail|instagram|"
    r"\binbox\b|proton mail|skype|messages|claude|chatgpt",
    re.I,
)
SEARCHY = re.compile(r"search|find|filter|address|quick switcher|where would you like|url|חיפוש|חפש|כתובת", re.I)
TERMINALS = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "openconsole.exe", "conhost.exe",
    "wsl.exe", "bash.exe", "mintty.exe", "alacritty.exe", "wezterm-gui.exe", "python.exe",
}  # fmt: skip


_POLITE = r"\W*(?:(?:please|can you|could you|now|ok|okay|hey|בבקשה|אתה יכול|עכשיו)\W+)*"
_END = r"\W*(?:(?:please|now|for now|בבקשה|עכשיו)\W*)*"
_MUTE = re.compile(_POLITE + r"(?:mute(?: yourself| your voice)?|be quiet|shut up|stop talking|תשתיק את עצמך|תהיה בשקט|שקט|תשתוק)" + _END, re.I)
_UNMUTE = re.compile(_POLITE + r"(?:unmute(?: yourself| your voice)?|(?:you can )?(?:talk|speak)(?: again)?|תדבר(?: שוב)?|תחזור לדבר)" + _END, re.I)


def voice_request(text: str, name: str = "") -> bool | None:
    """'Mute yourself' -> False, 'unmute' -> True, anything else -> None."""
    text = without_name(text, name)
    return False if _MUTE.fullmatch(text) else True if _UNMUTE.fullmatch(text) else None


def is_terminal(process: str, title: str) -> bool:
    if process.lower() == "explorer.exe" and title.strip().lower() in {"run", "הפעלה"}:
        return True  # the Win+R box runs commands too
    return process.lower() in TERMINALS


def is_messaging(process: str, title: str) -> bool:
    return bool(MESSAGING.search(process) or MESSAGING.search(title))


def click_reason(target: str, element: str, title: str) -> str | None:
    """target is what the model says it clicks, element is what Windows says is there."""
    for label in (element, target):
        # Long labels are content (an email subject, a chat row), not a button caption.
        if label and len(label) <= 60 and (m := RISKY.search(label)):
            return f"this looks like a “{m.group(0)}” button"
    if any(AFFIRM.match(label or "") for label in (element, target)):
        if RISKY.search(title) or PAY_TITLE.search(title):
            return "this confirms a dialog that can't be undone"
    return None


def keys_reason(
    keys: set[str], process: str, title: str, focus_name: str, focus_kind: str, model_says_risky: bool = False
) -> str | None:
    if model_says_risky:
        return "this sends or changes something for real"
    if "delete" in keys and ("shift" in keys or process.lower() == "explorer.exe"):
        return "this deletes the selected files"
    if keys & {"backspace"} and "ctrl" not in keys and process.lower() == "olk.exe":
        return "this can delete mail"
    if keys & {"enter", "space"} and focus_kind == "button":
        if reason := click_reason("", focus_name, title):
            return reason
    if "enter" not in keys:
        return None
    if is_terminal(process, title):
        return "this runs a command"
    if PAY_TITLE.search(title):
        return "this page takes payments"
    if is_messaging(process, title) and not SEARCHY.search(focus_name):
        return "this sends a message"
    return None


def text_refusal(text: str, focus_is_password: bool) -> str | None:
    """Things that are never typed, approval or not."""
    if focus_is_password:
        return "That is a password field. The user has to type it."
    for m in re.finditer(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)", text):
        digits = [int(c) for c in m.group() if c.isdigit()]
        total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(reversed(digits)))
        if total % 10 == 0:
            return "That looks like a card number. The user has to type it."
    return None


_YES = r"yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|go for it|approve|approved|send it|כן|בצע|אשר|מאשר|מאשרת|יאללה|תעשה את זה|קדימה|take over"
_NO = r"no|nope|nah|stop|cancel|don't|do not|wait|abort|לא|עצור|תעצור|בטל|תבטל|די|חכה"
YES = re.compile(rf"\W*(?:{_YES})(?:\W+(?:{_YES}|please|בבקשה))*\W*", re.I)
NO = re.compile(rf"\W*(?:{_NO})(?!\w)", re.I)
STOP = re.compile(r"\W*(?:(?:please\s+)?(?:stop|cancel|abort)(?:\W+(?:it|that|everything|now|please|stop))*|עצור|תעצור|די|בטל|תפסיק)\W*", re.I)


def without_name(text: str, name: str) -> str:
    """'Yes, Jarvis' -> 'Yes, '"""
    return re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "", text, flags=re.I) if name else text


def calls_it_off(text: str, name: str = "") -> bool:
    """'Stop' or a bare 'no, wait'. Not 'no way, did you see that', which is somebody talking."""
    text = without_name(text, name)
    return bool(STOP.fullmatch(text) or (len(text.split()) <= 3 and re.fullmatch(rf"\W*(?:{_NO})(?:\W+(?:{_NO}|it|that|now|please|thanks))*\W*", text, re.I)))


def spoken_answer(text: str, name: str = "") -> bool | None:
    """Only a clear yes counts as yes. 'Yes but change the text' is not one."""
    text = without_name(text, name)
    if YES.fullmatch(text):
        return True
    return False if NO.match(text) else None
