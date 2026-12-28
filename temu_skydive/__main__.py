from __future__ import annotations

import ctypes
import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from . import config
from .actions import Hands
from .gemini import GeminiBrain
from .local import LocalBrain
from .ui import Bridge, Panel, app_icon, start_threads, tray


def main() -> int:
    if sys.stdout is None:  # started without a console
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(config.DATA_DIR / "log.txt", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    ctypes.windll.kernel32.CreateMutexW(None, False, "TemuSkydive")
    if ctypes.windll.kernel32.GetLastError() == 183:
        print("Already running. Look for the parachute in the tray.")
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName(config.APP)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)  # the panel is light, so dark-mode widgets would vanish
    settings = config.Settings.load()
    bridge = Bridge()
    hands = Hands(bridge)

    def make_brain():
        return (LocalBrain if settings.brain == "local" else GeminiBrain)(hands, bridge, settings)

    panel = Panel(bridge, hands, settings, make_brain)
    app.tray = tray(app, panel, settings.hotkey)
    start_threads(hands, bridge)
    panel.set_shortcuts()
    app.aboutToQuit.connect(panel.stop)
    panel.show()
    code = app.exec()
    os._exit(code)  # a hung COM call must not keep the app alive


if __name__ == "__main__":
    sys.exit(main())
