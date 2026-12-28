"""Screen capture. The model sees one monitor: the one with the active window."""

from __future__ import annotations

import io
from dataclasses import dataclass

import mss
from PIL import Image, ImageChops


@dataclass(frozen=True)
class Frame:
    jpeg: bytes
    left: int
    top: int
    width: int
    height: int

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


class Camera:
    """Use from one thread at a time."""

    def __init__(self, max_width: int = 1536) -> None:
        self._max = max_width
        self._last: Image.Image | None = None

    def grab(self, rect: tuple[int, int, int, int]) -> tuple[Frame, bool]:
        """Returns the frame and whether it visibly differs from the previous one."""
        left, top, width, height = rect
        with mss.mss() as sct:
            shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if img.width > self._max:
            img = img.resize((self._max, round(img.height * self._max / img.width)), Image.Resampling.LANCZOS)
        thumb = img.resize((192, 108), Image.Resampling.BOX).convert("L")
        changed = self._last is None or (ImageChops.difference(thumb, self._last).getextrema()[1] > 10)
        if changed:
            self._last = thumb
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=78)
        return Frame(buf.getvalue(), left, top, width, height), changed
