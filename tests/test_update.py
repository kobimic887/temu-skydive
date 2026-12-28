import hashlib
import io
import zipfile

import pytest

from temu_skydive import config, guard, update

GOOD = {f"TemuSkydive/{n}": b"new" for n in
        ("temu_skydive/__init__.py", "temu_skydive/__main__.py", "pyproject.toml", "Skydive.bat")}  # fmt: skip


def packed(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue(), hashlib.sha256(b.getvalue()).hexdigest()


def release(tag, digest="sha256:ab", url=f"https://github.com/{update.REPO}/releases/download/x/{update.ASSET}"):
    return {"tag_name": tag, "assets": [{"name": update.ASSET, "digest": digest, "browser_download_url": url}]}


def test_only_newer_versions_count():
    assert update.pick(release("v0.10.0"), "0.9.0").version == "0.10.0"
    assert update.pick(release("v0.9.0"), "0.9.0") is None
    assert update.pick(release("v0.8.0"), "0.9.0") is None


@pytest.mark.parametrize("bad", [
    release("v9.0", digest=None), release("v9.0", url="https://evil.example/TemuSkydive.zip"), release("latest"),
])
def test_odd_releases_are_refused(bad):
    with pytest.raises(ValueError):
        update.pick(bad, "0.1.0")


def test_damaged_incomplete_or_escaping_downloads_are_refused():
    data, sha = packed(GOOD)
    assert update.unpack(data, sha)["Skydive.bat"] == b"new"
    with pytest.raises(ValueError):
        update.unpack(data, "0" * 64)
    for extra in ("TemuSkydive/../../evil.bat", "other/x.py", "TemuSkydive/C:/evil.bat"):
        with pytest.raises(ValueError):
            update.unpack(*packed(GOOD | {extra: b"x"}))
    with pytest.raises(ValueError):
        update.unpack(*packed({"TemuSkydive/Skydive.bat": b"x"}))


def test_write_replaces_files_and_undoes_a_failure(tmp_path):
    (tmp_path / "a.py").write_bytes(b"old")
    update.write({"a.py": b"new", "sub/b.py": b"b"}, tmp_path)
    assert (tmp_path / "a.py").read_bytes() == b"new" and (tmp_path / ".needs-sync").exists()
    (tmp_path / "blocked").mkdir()  # a folder in the way makes the swap fail
    with pytest.raises(OSError):
        update.write({"a.py": b"newer", "blocked": b"x"}, tmp_path)
    assert (tmp_path / "a.py").read_bytes() == b"new"
    assert not list(tmp_path.rglob("*.new"))


def test_names():
    assert config.clean_name("  Mr \n Jarvis ") == "Mr Jarvis"
    assert config.clean_name("   ") == "Skydive"
    assert guard.spoken_answer("Yes, Jarvis.", "Jarvis") is True
    assert guard.spoken_answer("כן ג'רוויס", "ג'רוויס") is True
    assert guard.spoken_answer("Jarvis", "Jarvis") is None
    assert guard.STOP.fullmatch(guard.without_name("Jarvis, stop!", "Jarvis"))
