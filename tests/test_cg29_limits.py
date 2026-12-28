"""cg29 — big files are bounded, not refused; and `canongraph ingest-file` on an unchanged file.

Before: a 65 MB workbook (36 MB of cell text) failed its import with "document too large: … (max
1000000)", and the CLI crashed with KeyError: 'chunks_indexed' on a file already in the memory.
"""
import io
import os

import pytest

from canongraph.extract import office


@pytest.fixture
def mem(tmp_path, monkeypatch):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_SPOTTER",
              "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    P.create_profile("lim", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("lim")
    S._reset_backend()
    yield S, tmp_path
    S._reset_backend()


def test_a_file_over_the_text_limit_is_added_with_its_first_part(mem, monkeypatch):
    S, tmp = mem
    p = tmp / "long.txt"
    p.write_text("".join(f"Line {i}: Acme Corp shipped {i} containers.\n" for i in range(4000)))
    monkeypatch.setenv("CG_MAX_FILE_TEXT_BYTES", "20000")
    out = S.ingest_file(str(p))
    assert out["extracted"] is True and out["text_clipped"]["total_bytes"] > 20000
    assert out["text_clipped"]["kept_bytes"] <= 20000
    doc = S.get_document("long.txt")
    body = doc.get("text") or ""
    assert body.startswith("Line 0:") and "not in the text index" in body
    assert "Line 3999" not in body


def test_cli_ingest_file_says_unchanged(mem, monkeypatch, capsys):
    S, tmp = mem
    from canongraph import cli
    p = tmp / "a.txt"
    p.write_text("Acme Corp hired Dana Reyes.")
    assert cli.main(["ingest-file", str(p)]) == 0
    capsys.readouterr()
    assert cli.main(["ingest-file", str(p)]) == 0                     # used to raise KeyError
    assert "unchanged" in capsys.readouterr().out


def test_a_memory_another_process_keeps_write_locked_is_a_409_not_a_500(mem, monkeypatch):
    """Another process mid-write past the busy timeout: ingest answers 409 `memory_in_use` (the
    state the app renders), never the generic "internal error" 500.

    Deliberate break (applied, failed, reverted): removing the WriteLockTimeout handler and the
    busy check in `_rest_unhandled_handler` — the route answered 500 {"error": "internal error"}."""
    import sqlite3
    from starlette.testclient import TestClient
    S, tmp = mem
    monkeypatch.setenv("CG_SQLITE_BUSY_MS", "300")
    monkeypatch.setenv("CG_AUTH_TOKEN", "t0k")
    S._reset_backend()
    S._store()                                         # opened with the short busy timeout
    other = sqlite3.connect(os.path.join(S._resolved().data_dir, "log.sqlite"),
                            isolation_level=None, timeout=1)
    other.execute("BEGIN IMMEDIATE")
    try:
        client = TestClient(S.build_http_app(), raise_server_exceptions=False)
        r = client.post("/api/v1/ingest_document", headers={"Authorization": "Bearer t0k"},
                        json={"doc_id": "x.md", "text": "Acme Corp hired Dana Reyes."})
        assert r.status_code == 409, r.text
        assert r.json()["reason"] == "memory_in_use"
        assert "another CanonGraph process" in r.json()["error"]
        v = client.get("/api/v1/viewdata?limit=5", headers={"Authorization": "Bearer t0k"})
        assert v.status_code == 200                    # reads never wait on a writer (WAL)
    finally:
        other.execute("ROLLBACK")
        other.close()
