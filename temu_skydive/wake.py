"""Waits for the assistant's name on this PC, so nothing is sent or answered before it is said. Any name works."""

from __future__ import annotations

import hashlib
import io
import re
import tarfile

import httpx
import numpy as np

from .config import DATA_DIR

FOLDER = DATA_DIR / "wake"
URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
       "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2")  # fmt: skip
SHA256 = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
_PART = "-epoch-12-avg-2-chunk-16-left-64.onnx"
FILES = ["tokens.txt", "bpe.model", *(p + _PART for p in ("encoder", "decoder", "joiner"))]


def usable(name: str) -> bool:
    """The detector knows English letters only, and very short names go off by accident."""
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z' ]*", name)) and len(re.sub(r"[^A-Za-z]", "", name)) >= 3


def download() -> None:
    if all((FOLDER / f).exists() for f in FILES):
        return
    r = httpx.get(URL, follow_redirects=True, timeout=60)
    r.raise_for_status()
    if hashlib.sha256(r.content).hexdigest() != SHA256:
        raise ValueError("the wake word download is damaged")
    FOLDER.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:bz2") as tar:
        for member in tar:
            name = member.name.rsplit("/", 1)[-1]
            if name in FILES and member.isfile():
                (FOLDER / name).write_bytes(tar.extractfile(member).read())


class Wake:
    def __init__(self, name: str) -> None:
        import sentencepiece
        import sherpa_onnx

        if not usable(name):
            raise ValueError("the name must be at least 3 English letters")
        download()
        at = lambda f: str(FOLDER / f)  # noqa: E731
        pieces = sentencepiece.SentencePieceProcessor(model_file=at("bpe.model")).encode(name.upper(), out_type=str)
        (FOLDER / "name.txt").write_text(" ".join(pieces) + "\n", "utf-8")
        self._spotter = sherpa_onnx.KeywordSpotter(
            tokens=at("tokens.txt"), encoder=at("encoder" + _PART), decoder=at("decoder" + _PART),
            joiner=at("joiner" + _PART), keywords_file=at("name.txt"), num_threads=1, provider="cpu",
            keywords_score=1.5, keywords_threshold=0.15,
        )  # fmt: skip
        self._stream = self._spotter.create_stream()

    def hear(self, pcm: bytes) -> bool:
        """16 kHz mono PCM. True when the name was just said."""
        self._stream.accept_waveform(16000, np.frombuffer(pcm, np.int16).astype(np.float32) / 32768)
        while self._spotter.is_ready(self._stream):
            self._spotter.decode_stream(self._stream)
            if self._spotter.get_result(self._stream):
                self._stream = self._spotter.create_stream()
                return True
        return False
