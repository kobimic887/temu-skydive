import time
from datetime import datetime

import pytest

from temu_skydive import skills


@pytest.fixture
def kit(monkeypatch, tmp_path):
    monkeypatch.setattr(skills, "DATA_DIR", tmp_path)
    return skills.Skills()


def test_memory_survives_a_restart_and_can_be_forgotten(kit):
    assert kit.run("remember", {"fact": "אחותי קוראים לה נועה"})["ok"]
    kit.run("remember", {"fact": "Work mode means: open Discord and Chrome"})
    kit.run("remember", {"fact": "work mode means: open discord and chrome"})
    again = skills.Skills()
    assert [r["text"] for r in again.memory.rows] == ["אחותי קוראים לה נועה", "Work mode means: open Discord and Chrome"]
    assert "Forgot: Work mode" in again.run("forget", {"about": "work mode"})["result"]
    assert not again.run("forget", {"about": "pizza"})["ok"]
    assert len(skills.Skills().memory.rows) == 1


@pytest.mark.parametrize("fact", ["my password is hunter2", "הסיסמה שלי היא 1234", "card 4111 1111 1111 1111", "  "])
def test_secrets_are_not_remembered(kit, fact):
    assert not kit.run("remember", {"fact": fact})["ok"] and not kit.memory.rows


def test_memory_is_bounded_and_editable(kit):
    for i in range(80):
        kit.run("remember", {"fact": f"fact number {i} " + "x" * 300})
    assert len(kit.memory.rows) == 60 and len(kit.memory.text()) <= 2600
    kit.memory.replace(["one", "", "  two  ", "one"])
    assert [r["text"] for r in skills.Skills().memory.rows] == ["one", "two"]


def test_damaged_files_do_not_stop_the_app(kit, tmp_path):
    (tmp_path / "memory.json").write_text('{"a": [')
    (tmp_path / "reminders.json").write_text('[{"text": "x"}, 5, {"text": "y", "due": "soon"}]')
    again = skills.Skills()
    assert again.memory.rows == [] and again.reminders.rows == []


def test_when():
    now = datetime(2026, 12, 28, 22, 0)
    assert skills.when(now, minutes="10") == datetime(2026, 12, 28, 22, 10)
    assert skills.when(now, at="23:15") == datetime(2026, 12, 28, 23, 15)
    assert skills.when(now, at="9:00") == datetime(2026, 12, 29, 9, 0)
    assert skills.when(now, at="2027-01-02 08:30") == datetime(2027, 1, 2, 8, 30)
    for bad in ({"minutes": "-5"}, {"at": "2020-01-01 10:00"}, {"at": "soon"}, {}):
        with pytest.raises(ValueError):
            skills.when(now, **bad)


def test_reminders_fire_once_and_daily_ones_come_back(kit, monkeypatch):
    kit.run("set_reminder", {"text": "oven", "minutes": 1})
    kit.run("set_reminder", {"text": "water", "minutes": "1", "daily": "yes", "task": "yes"})
    assert kit.reminders.due() == []
    later = time.time() + 65
    monkeypatch.setattr(skills.time, "time", lambda: later)
    assert kit.reminders.due() == [("oven", False), ("water", True)]
    assert kit.reminders.due() == []
    assert [r["text"] for r in skills.Skills().reminders.rows] == ["water"]
    assert "Cancelled" in kit.run("cancel_reminder", {"about": "water"})["result"]


def test_mute_by_asking(kit):
    heard = []
    kit.sound = lambda *a: heard.append(a)
    assert "off" in kit.run("set_sound", {"what": "voice", "on": "no"})["result"]
    assert "button" in kit.run("set_sound", {"what": "microphone", "on": "no"})["result"]
    kit.run("set_sound", {"what": "voice", "on": "yes"})
    assert heard == [("voice", False), ("mic", False), ("voice", True)]


def test_pc_status(kit):
    assert "GB free" in kit.run("pc_status", {})["result"]


def test_autostart_toggle(monkeypatch, tmp_path):
    import types

    from temu_skydive import config

    link = tmp_path / "Temu Skydive.lnk"
    monkeypatch.setattr(config, "STARTUP", tmp_path)
    monkeypatch.setattr(config, "START_LINK", link)
    calls = []

    def fake_run(cmd, **kw):
        calls.append(kw)
        return types.SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(config.subprocess, "run", fake_run)
    assert not config.autostart_on()
    config.set_autostart(True)
    env = calls[0]["env"]  # the values go through the environment, not argv
    assert env["SD_LINK"] == str(link) and "Skydive.bat" in env["SD_TARGET"] and env["SD_DESC"] == config.APP
    link.write_text("")  # the shortcut powershell would have made
    assert config.autostart_on()
    config.set_autostart(False)
    assert not link.exists()


def test_autostart_failure_is_reported(monkeypatch, tmp_path):
    import types

    import pytest

    from temu_skydive import config

    monkeypatch.setattr(config, "STARTUP", tmp_path)
    monkeypatch.setattr(config, "START_LINK", tmp_path / "x.lnk")
    monkeypatch.setattr(config.subprocess, "run",
                        lambda cmd, **kw: types.SimpleNamespace(returncode=1, stderr="nope", stdout=""))
    with pytest.raises(RuntimeError, match="nope"):
        config.set_autostart(True)
