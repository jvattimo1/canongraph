"""The embedder is built once, and its native libraries' real failure reason is reported.

DELIBERATE-BREAK (applied, failed, restored): dropping the double-checked `_EMBED_LOCK` in
server._embedder builds the embedder more than once under concurrent first calls
(test_concurrent_first_calls_build_the_embedder_once); making available() swallow the reason
fails test_the_real_reason_reaches_the_error.
"""
import threading
import time

import pytest

import canongraph.server as S
from canongraph import embed, onnx_embed


def test_concurrent_first_calls_build_the_embedder_once(monkeypatch):
    built = []

    class Slow:
        def embed(self, texts):
            return [[0.0] for _ in texts]

    def make(name=None):
        built.append(name)
        time.sleep(0.2)            # wide window: every thread arrives while the first builds
        return Slow()

    monkeypatch.setattr(S, "_EMBED", None)
    monkeypatch.setattr(S, "make_embedder", make)
    got = []
    ts = [threading.Thread(target=lambda: got.append(S._embedder())) for _ in range(8)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert len(built) == 1, built
    assert len(got) == 8 and len({id(x) for x in got}) == 1


def test_the_real_reason_reaches_the_error(monkeypatch):
    import builtins
    real = builtins.__import__

    def boom(name, *a, **k):
        if name == "tokenizers":
            raise RuntimeError("deadlock detected by _ModuleLock('tokenizers')")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", boom)
    assert onnx_embed.available() is False
    assert "deadlock detected" in (onnx_embed.unavailable_reason() or "")
    with pytest.raises(RuntimeError) as e:
        embed.make_embedder("onnx:bge-small-en-v1.5")
    msg = str(e.value)
    assert "deadlock detected" in msg and "not installed" not in msg


def test_a_missing_library_still_says_not_installed(monkeypatch):
    import builtins
    real = builtins.__import__

    def missing(name, *a, **k):
        if name == "tokenizers":
            raise ModuleNotFoundError("No module named 'tokenizers'")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", missing)
    with pytest.raises(RuntimeError) as e:
        embed.make_embedder("onnx:bge-small-en-v1.5")
    assert "not installed" in str(e.value)
