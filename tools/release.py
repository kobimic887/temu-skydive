"""Publish a new version. Everyone's app then offers it as a one-click update.

    .venv\\Scripts\\python tools\\release.py "What changed, in one line"

Set __version__ in temu_skydive/__init__.py and commit first.
"""

import hashlib
import json
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from temu_skydive import __version__, update  # noqa: E402

SKIP = {".gitattributes", "tools/release.py"}


def run(*cmd: str) -> str:
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        sys.exit(f"{' '.join(cmd[:3])} failed:\n{r.stdout}{r.stderr}")
    return r.stdout.strip()


def build() -> Path:
    out = ROOT / "dist" / update.ASSET
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in run("git", "ls-files").splitlines():
            if name in SKIP:
                continue
            data = (ROOT / name).read_bytes()
            if re.search(rb"AIza[\w-]{30,}", data):
                sys.exit(f"{name} contains an API key. Not publishing.")
            z.writestr(f"TemuSkydive/{name}", data)
    data = out.read_bytes()
    update.unpack(data, hashlib.sha256(data).hexdigest())  # the same checks the app will make
    return out


def main() -> None:
    notes = sys.argv[1] if len(sys.argv) > 1 else sys.exit(__doc__)
    if run("git", "status", "--porcelain"):
        sys.exit("Commit your changes first.")
    run(sys.executable, "-m", "pytest", "-q")
    out = build()
    run("git", "push", "origin", "HEAD:main")
    run("gh", "release", "create", f"v{__version__}", str(out), "--repo", update.REPO, "--target",
        run("git", "rev-parse", "HEAD"), "--title", f"v{__version__}", "--notes", notes)  # fmt: skip
    want = hashlib.sha256(out.read_bytes()).hexdigest()
    for _ in range(10):
        found = update.pick(json.loads(run("gh", "api", f"repos/{update.REPO}/releases/latest")), "0.0")
        if found and (found.version, found.sha256) == (__version__, want):
            print(f"v{__version__} is live: https://github.com/{update.REPO}/releases/latest")
            return
        time.sleep(2)
    sys.exit("Published, but the latest release doesn't match yet. Check GitHub.")


if __name__ == "__main__":
    main()
