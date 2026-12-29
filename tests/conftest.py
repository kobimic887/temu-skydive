import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(autouse=True)
def silence(monkeypatch):
    """Tests may run while somebody is using this PC."""
    monkeypatch.setattr(QApplication, "beep", lambda: None)
