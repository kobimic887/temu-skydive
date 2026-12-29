"""Screen capture. The model sees one monitor: the one with the active window."""

from __future__ import annotations

import ctypes
import io
import os
import struct
import time
import winreg
from dataclasses import dataclass
from pathlib import Path

import mss
from PIL import Image, ImageChops, ImageDraw


@dataclass(frozen=True)
class Frame:
    jpeg: bytes
    left: int
    top: int
    width: int
    height: int
    hwnd: int = 0  # set if this is one window, seen even though others cover it

    def to_pixels(self, x: float, y: float) -> tuple[int, int]:
        """The models point in 0-1000 on both axes."""
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError("x and y must be between 0 and 1000")
        return (
            self.left + min(self.width - 1, round(x / 1000 * self.width)),
            self.top + min(self.height - 1, round(y / 1000 * self.height)),
        )

    def to_model(self, px: int, py: int) -> tuple[int, int]:
        return round((px - self.left) * 1000 / self.width), round((py - self.top) * 1000 / self.height)


def no_picture() -> Frame:
    """Stands in while Windows has no screen to show: a game changing resolution, a locked PC, a monitor waking up."""
    img = Image.new("RGB", (640, 360), "black")
    ImageDraw.Draw(img).text((40, 160), "The screen can't be seen right now. Wait a moment.", "white")
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return Frame(buf.getvalue(), 0, 0, 0, 0)


def window_picture(hwnd: int, width: int, height: int) -> Image.Image | None:
    """A window's own contents, whatever is in front of it. None if the app doesn't allow that."""
    user, gdi, ptr = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32"), ctypes.c_void_p
    user.GetDC.restype = gdi.CreateCompatibleDC.restype = gdi.CreateCompatibleBitmap.restype = gdi.SelectObject.restype = ptr
    screen = ptr(user.GetDC(None))
    dc, bitmap = ptr(gdi.CreateCompatibleDC(screen)), ptr(gdi.CreateCompatibleBitmap(screen, width, height))
    try:
        old = ptr(gdi.SelectObject(dc, bitmap))
        done = user.PrintWindow(ptr(hwnd), dc, 2)
        gdi.SelectObject(dc, old)
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(width * height * 4)
        if not done or not gdi.GetDIBits(dc, bitmap, 0, height, pixels, header, 0):
            return None
        img = Image.frombytes("RGB", (width, height), pixels.raw, "raw", "BGRX")
        return img if max(high for _, high in img.getextrema()) > 8 else None  # all black: it refused
    finally:
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)
        user.ReleaseDC(None, screen)


def save_picture(rect: tuple[int, int, int, int]) -> Path:
    """Full size, where Windows keeps its own screenshots."""
    left, top, width, height = rect
    if width <= 0 or height <= 0:
        raise OSError("there is no screen right now")
    try:
        with mss.mss() as sct:
            shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
    except mss.ScreenShotError as e:
        raise OSError(str(e)) from e
    folder = pictures_folder() / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("Skydive %Y-%m-%d %H-%M-%S.png")
    Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").save(path)
    return path


def pictures_folder() -> Path:
    """The real one, which OneDrive often moves."""
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "My Pictures")[0]))
    except OSError:
        return Path.home() / "Pictures"


class Camera:
    """Use from one thread at a time."""

    def __init__(self, max_width: int = 1536) -> None:
        self._max = max_width
        self._last: Image.Image | None = None

    def grab(self, rect: tuple[int, int, int, int], hwnd: int = 0) -> tuple[Frame, bool]:
        """Returns the frame and whether it visibly differs from the previous one."""
        left, top, width, height = rect
        if width <= 0 or height <= 0:
            raise OSError("there is no screen right now")
        if hwnd:
            img = window_picture(hwnd, width, height)
            if img is None:
                raise OSError("this window can't be seen while it is covered")
        else:
            try:
                with mss.mss() as sct:
                    shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
            except mss.ScreenShotError as e:
                raise OSError(str(e)) from e
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if img.width > self._max:
            img = img.resize((self._max, round(img.height * self._max / img.width)), Image.Resampling.LANCZOS)
        thumb = img.resize((192, 108), Image.Resampling.BOX).convert("L")
        changed = self._last is None or (ImageChops.difference(thumb, self._last).getextrema()[1] > 10)
        if changed:
            self._last = thumb
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=78)
        return Frame(buf.getvalue(), left, top, width, height, hwnd), changed
