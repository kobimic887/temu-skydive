"""One-click updates from this project's GitHub releases.

The app replaces its own source files, then Skydive.bat installs any changed packages and starts it again.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import httpx

from . import __version__

REPO = "kobimic887/temu-skydive"
ASSET = "TemuSkydive.zip"
ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 30_000_000


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    sha256: str


def parse(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"v?\d+(\.\d+){1,3}", version):
        raise ValueError(f"odd version: {version!r}")
    return tuple(int(p) for p in version.lstrip("v").split("."))


def is_checkout() -> bool:
    """The developer's own copy is updated with git, never overwritten."""
    return (ROOT / ".git").exists()


def pick(release: dict, current: str) -> Update | None:
    if parse(release["tag_name"]) <= parse(current):
        return None
    asset = next(a for a in release["assets"] if a["name"] == ASSET)
    kind, _, digest = (asset.get("digest") or "").partition(":")
    if kind != "sha256" or not asset["browser_download_url"].startswith(f"https://github.com/{REPO}/"):
        raise ValueError("release has no usable checksum or address")
    return Update(release["tag_name"].lstrip("v"), asset["browser_download_url"], digest.lower())


def check() -> Update | None:
    r = httpx.get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=10, follow_redirects=True)
    r.raise_for_status()
    return pick(r.json(), __version__)


def unpack(data: bytes, sha256: str) -> dict[str, bytes]:
    """Checks everything before a single file is touched."""
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError("the download is damaged")
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_BYTES:
            raise ValueError("the download is too big")
        for info in z.infolist():
            if info.is_dir():
                continue
            path = PurePosixPath(info.filename)
            if path.parts[0] != "TemuSkydive" or ".." in path.parts or re.search(r"[\\:]", info.filename):
                raise ValueError(f"unexpected file: {info.filename}")
            files[str(PurePosixPath(*path.parts[1:]))] = z.read(info)
    if not {"temu_skydive/__init__.py", "temu_skydive/__main__.py", "pyproject.toml", "Skydive.bat"} <= files.keys():
        raise ValueError("the download is incomplete")
    return files


def write(files: dict[str, bytes], root: Path) -> None:
    """Writes all new files next to the old ones first, then swaps them in; undoes the swap if one is locked."""
    old: dict[Path, bytes | None] = {}
    ready = []
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_name(path.name + ".new")
        fresh.write_bytes(data)
        ready.append((fresh, path))
    try:
        for fresh, path in ready:
            old[path] = path.read_bytes() if path.exists() else None
            fresh.replace(path)
        (root / ".needs-sync").write_text("")
    except OSError:
        for path, data in old.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(data)
        for fresh, _ in ready:
            fresh.unlink(missing_ok=True)
        raise


def install(update: Update) -> None:
    if is_checkout():
        raise RuntimeError("this is the developer copy")
    data = bytearray()
    with httpx.stream("GET", update.url, timeout=60, follow_redirects=True) as r:
        r.raise_for_status()
        for chunk in r.iter_bytes():
            data += chunk
            if len(data) > MAX_BYTES:
                raise ValueError("the download is too big")
    write(unpack(bytes(data), update.sha256), ROOT)


def restart() -> None:
    """Skydive.bat waits for this process to close before it touches the packages."""
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")}
    subprocess.Popen(["cmd.exe", "/c", str(ROOT / "Skydive.bat")], cwd=ROOT, env=env,
                     creationflags=subprocess.CREATE_NEW_CONSOLE)  # fmt: skip
