"""cg361: an unhandled request error leaves one content-free line in engine.log (where, not what)."""
import pytest
from starlette.testclient import TestClient

from canongraph import enginelog

TOKEN = "t0k"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path / "logs"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("larch")
    P.set_active_profile("larch")
    S._reset_backend()
    enginelog.shutdown()
    assert enginelog.init("engine")
    client = TestClient(S.build_http_app(), raise_server_exceptions=False)
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, S, tmp_path
    enginelog.shutdown()
    S._reset_backend()


def test_an_unhandled_error_is_logged_with_where_and_never_what(api, monkeypatch):
    client, S, tmp = api
    from canongraph import sources

    def boom(*a, **k):
        raise RuntimeError("Sorrel Holdings secret.pdf could not be opened")

    monkeypatch.setattr(sources, "list_sources", boom)
    r = client.get("/api/v1/sources", params={"doc_id": "Alder memo.docx"})
    assert r.status_code == 500 and r.json() == {"error": "internal error"}
    text = open(tmp / "logs" / "engine.log").read()
    line = [ln for ln in text.splitlines() if " error " in ln]
    assert len(line) == 1, text
    assert "kind=RuntimeError" in line[0] and "route=/api/v1/sources " in line[0], line[0]
    assert "test_cg361_error_line.py" not in line[0] or ":boom" in line[0]
    assert "sources.py:" in line[0], line[0]
    for secret in ("Sorrel", "secret", "Alder", "could not be opened"):
        assert secret not in text


def test_the_error_line_never_breaks_on_odd_input(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path))
    enginelog.shutdown()
    assert enginelog.init("engine")
    try:
        enginelog.error("/api/v1/x y z", ValueError("Birch"))
        enginelog.error(None, None)  # type: ignore[arg-type]
        text = open(tmp_path / "engine.log").read()
        assert "Birch" not in text and "kind=ValueError" in text
    finally:
        enginelog.shutdown()


def test_the_open_file_limit_is_raised_and_never_lowered():
    import resource
    soft0, hard0 = resource.getrlimit(resource.RLIMIT_NOFILE)
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard0))
        was, now = enginelog.raise_fd_limit()
        assert was == 256 and now >= 4096
        assert resource.getrlimit(resource.RLIMIT_NOFILE)[0] == now
        assert enginelog.raise_fd_limit(128) == (now, now), "never lowered"
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft0, hard0))


def test_open_files_counts_and_the_error_line_carries_a_sign_not_the_message(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path))
    enginelog.shutdown()
    assert enginelog.init("engine")
    try:
        n = enginelog.open_files()
        f = open(tmp_path / "x", "w")
        assert enginelog.open_files() == n + 1
        f.close()
        enginelog.error("/v1/memory_status", sqlite3.OperationalError("unable to open database file Rowan.sqlite"))
        enginelog.error("/v1/profiles", OSError(24, "Too many open files", "Juniper notes.docx"))
        enginelog.mem_line()
        text = open(tmp_path / "engine.log").read()
        assert "sign=cannot_open" in text and "sign=too_many_files" in text and "errno=24" in text
        assert " mem " in text and "fds=" in text
        assert "Rowan" not in text and "Juniper" not in text
    finally:
        enginelog.shutdown()
