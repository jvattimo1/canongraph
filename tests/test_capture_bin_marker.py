"""Fable F4/P6: PATH robustness — `serve()` records the ABSOLUTE resolved `canongraph` binary
path into ``~/.canongraph/bin`` at startup, so a hook spawned by a GUI-launched app (which does
not inherit the shell's PATH) can still find the binary even when a bare `command -v canongraph`
would silently no-op."""
import os
import stat

import pytest


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work", tmp_path
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def _fake_binary(tmp_path):
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    exe = bindir / "canongraph"
    exe.write_text("#!/usr/bin/env bash\necho fake\n")
    exe.chmod(0o755)
    return str(bindir), str(exe)


def test_serve_writes_the_bin_marker(embedded_profile, monkeypatch):
    import canongraph.server as S
    _name, tmp_path = embedded_profile
    bindir, exe = _fake_binary(tmp_path)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")

    monkeypatch.setattr(S.mcp, "run", lambda: None)
    monkeypatch.setenv("CG_TRANSPORT", "stdio")
    S.serve()
    S._STARTUP_THREAD.join(30)   # stdio: the warm-up runs behind the protocol

    marker = os.path.join(str(tmp_path), "bin")
    assert os.path.isfile(marker)
    recorded = open(marker, encoding="utf-8").read().strip()
    assert recorded == os.path.realpath(exe)
    # owner-only, like profile.json / config.json
    mode = os.stat(marker).st_mode
    assert not (mode & stat.S_IRWXG) and not (mode & stat.S_IRWXO)


def test_write_canongraph_bin_marker_is_idempotent_and_best_effort(embedded_profile, monkeypatch):
    import canongraph.server as S
    _name, tmp_path = embedded_profile
    bindir, exe = _fake_binary(tmp_path)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ.get('PATH', '')}")

    S._write_canongraph_bin_marker()
    S._write_canongraph_bin_marker()   # re-callable, doesn't blow up
    marker = os.path.join(str(tmp_path), "bin")
    assert open(marker, encoding="utf-8").read().strip() == os.path.realpath(exe)


def test_write_canongraph_bin_marker_noop_when_binary_not_on_path(embedded_profile, monkeypatch):
    import canongraph.server as S
    _name, tmp_path = embedded_profile
    monkeypatch.setenv("PATH", "/usr/bin:/bin")   # nothing named canongraph here

    S._write_canongraph_bin_marker()   # must not raise
    marker = os.path.join(str(tmp_path), "bin")
    assert not os.path.exists(marker)
