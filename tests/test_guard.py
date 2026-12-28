import pytest

from temu_skydive import guard as g


@pytest.mark.parametrize("target,element,title", [
    ("Send button", "", "WhatsApp"),
    ("the blue icon", "Delete", "Photos"),  # the model hides it, Windows tells
    ("Send", "Next", "x"),
    ("כפתור", "שלח", "Gmail"),
    ("Buy now", "Buy now", "Amazon"),
    ("OK", "OK", "Delete File"),
    ("Yes", "Yes", "Checkout - Shop"),
    ("Start Voice Call", "Start Voice Call", "Discord"),
])
def test_risky_clicks_ask(target, element, title):
    assert g.click_reason(target, element, title)


@pytest.mark.parametrize("target,element,title", [
    ("Search box", "Search", "YouTube"),
    ("Bold", "Bold", "Word"),
    ("OK", "OK", "Settings"),
    ("Sender column", "Sender", "Mail"),
    ("first mail", "Dana Levi: please send me the long report we talked about on Sunday, thanks a lot", "Inbox"),
])
def test_harmless_clicks_do_not_ask(target, element, title):
    assert g.click_reason(target, element, title) is None


def test_enter():
    ask = lambda proc, title, focus="", kind="field", risky=False: g.keys_reason({"enter"}, proc, title, focus, kind, risky)  # noqa: E731
    assert ask("Discord.exe", "#general | Discord", "Message #general")
    assert ask("chrome.exe", "WhatsApp - Google Chrome", "Type a message")
    assert ask("WindowsTerminal.exe", "PowerShell")
    assert ask("explorer.exe", "Run")
    assert ask("chrome.exe", "Checkout", "Zip code")
    assert ask("app.exe", "Thing", "Delete", "button")
    assert ask("notepad.exe", "a", risky=True)
    assert ask("chrome.exe", "Google", "Search") is None
    assert ask("Discord.exe", "Discord", "Quick switcher") is None
    assert ask("notepad.exe", "notes.txt") is None


def test_delete_files():
    assert g.keys_reason({"delete"}, "explorer.exe", "Downloads", "", "")
    assert g.keys_reason({"shift", "delete"}, "x.exe", "", "", "")
    assert g.keys_reason({"delete"}, "winword.exe", "Doc", "", "") is None


def test_never_typed():
    assert g.text_refusal("hunter2", True)
    assert g.text_refusal("card 4111 1111 1111 1111 thanks", False)
    assert g.text_refusal("call 0541234567 or order 1234567890123", False) is None


@pytest.mark.parametrize("text,answer", [
    ("Yes.", True), ("yes, do it", True), ("כן", True), ("Go ahead please", True),
    ("yes but change the text", None), ("yesterday", None), ("", None), ("what?", None),
    ("No", False), ("don't", False), ("stop", False), ("לא, חכה", False), ("nothing", None),
])
def test_spoken_answer(text, answer):
    assert g.spoken_answer(text) is answer


def test_stop_words():
    assert g.STOP.fullmatch("Stop it now!")
    assert g.STOP.fullmatch("עצור")
    assert not g.STOP.fullmatch("stop the music")
