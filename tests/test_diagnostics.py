"""CG 2.3 — Copy diagnostics: useful to a helper, and REDACTED before it leaves the engine.

The bundle is built from counts, statuses and the log lines the app passes in. Every name a person
could be identified or embarrassed by — entity names and property values, document ids / titles /
sources, memory names, file paths, e-mail addresses, tokens, the account and real name — must come
back as a placeholder, and no document text may appear at all."""
import logging
import os

import pytest
from starlette.testclient import TestClient

import canongraph.server as S
from canongraph import diagnostics as D

SECRET_TEXT = "the acquisition closes on the ninth and nobody at Harbor may know"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(D, "_user_terms", lambda: ["jqpublic", "Joanna Quinn Public"])
    from canongraph import profile as P
    P.create_profile("project-nightjar", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("project-nightjar")
    S._reset_backend()
    S.ingest_document("board-minutes-q3.md", f"Maya Okonkwo said {SECRET_TEXT}.",
                      source="/Users/jqpublic/Documents/board-minutes-q3.md")
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
               "payload": {"properties": {"name": "Harbor Analytics", "hq": "Lisbon Docks"}}},
              {"kind": "entity", "entity_type": "person", "entity_key": "Maya Okonkwo",
               "payload": {"properties": {"name": "Maya Okonkwo"}}}])
    yield TestClient(S.build_rest_app())
    S._reset_backend()


LEAKY_LOG = [
    "INFO ingest_file /Users/jqpublic/Documents/board-minutes-q3.md -> board-minutes-q3.md",
    "WARNING spotter: low confidence for 'Maya Okonkwo' at Harbor Analytics (hq Lisbon Docks)",
    "ERROR extraction failed for board-minutes-q3.md in memory project-nightjar",
    f'DEBUG chunk text: "{SECRET_TEXT}"',
    "auth: Bearer 3f9a0c1d2e4b5a6978877665544332211aabbccddeeff00112233",
    "contact jqpublic@example.com or Joanna Quinn Public",
    "ok: engine listening on 127.0.0.1:52011",
]
SENSITIVE = ["jqpublic", "Joanna", "board-minutes-q3", "/Users/", "Maya Okonkwo", "Okonkwo",
             "Harbor Analytics", "Lisbon Docks", "project-nightjar", "nightjar", "example.com",
             "3f9a0c1d2e4b5a69788776655", "acquisition closes"]


def test_the_bundle_is_useful_and_redacted(client):
    """DELIBERATE-BREAK (applied, failed, restored): skipping the entity names in
    `build_redactor` left 'Maya Okonkwo' in the output; removing `_PATH` left '/Users/'."""
    logging.getLogger("canongraph.test").warning("resolve failed for Harbor Analytics in "
                                                 "/Users/jqpublic/x.md")
    r = client.post("/v1/diagnostics", json={
        "engine_log": LEAKY_LOG,
        "app": {"version": "2.3.0", "hardware": {"chip": "Apple M3 Pro", "ram_gb": 36,
                                                 "free_disk_gb": 120, "tier": "standard"},
                "llm": {"status": "failed", "model_id": "qwen", "restarts": 3,
                        "detail": "llama-server exited reading /Users/jqpublic/models/q.gguf"}}})
    assert r.status_code == 200, r.text
    body = r.json()
    text = body["text"]
    for s in SENSITIVE:
        assert s.lower() not in text.lower(), f"{s!r} leaked into the diagnostics:\n{text}"
    # still useful: versions, tier, counts, the shape of what happened
    assert "2.3.0" in text and "Apple M3 Pro" in text and "standard" in text
    assert "entities: 2" in text and "documents" in text
    assert "<entity>" in text and "<path>" in text and "<doc>" in text and "<memory>" in text
    assert "<email>" in text and "<token>" in text and "<user>" in text and "<text>" in text
    assert "engine listening on 127.0.0.1:52011" in text
    assert "WARNING canongraph.test: resolve failed for <entity> in <path>" in text
    assert body["redactions"] >= 10


def test_diagnostics_is_a_read_that_rejects_bad_input(client, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert client.post("/v1/diagnostics", json={}).status_code == 200
    assert client.post("/v1/diagnostics", json={"engine_log": "x"}).status_code == 400


def test_redactor_matches_longest_first_and_ignores_case():
    r = D.Redactor()
    r.add(["Harbor", "Harbor Analytics Ltd"], "<entity>")
    assert r("met harbor analytics ltd today") == "met <entity> today"


def test_a_full_disk_is_named_not_scrubbed_to_internal_error(client, monkeypatch):
    """2.3 error-path sweep: ENOSPC / SQLite "database or disk is full" during a write → 507
    `disk_full` with advice; any other crash stays a generic, scrubbed 500."""
    import errno
    import sqlite3

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(S, "search", full)
    r = TestClient(S.build_rest_app(), raise_server_exceptions=False).post(
        "/v1/search", json={"query": "x"})
    assert r.status_code == 507 and r.json()["reason"] == "disk_full" and "Free" in r.json()["error"]

    def sqlite_full(*a, **k):
        try:
            raise sqlite3.OperationalError("database or disk is full")
        except sqlite3.OperationalError as e:
            raise RuntimeError("ingest failed") from e
    monkeypatch.setattr(S, "search", sqlite_full)
    r = TestClient(S.build_rest_app(), raise_server_exceptions=False).post(
        "/v1/search", json={"query": "x"})
    assert r.status_code == 507

    def boom(*a, **k):
        raise RuntimeError("secret /Users/x path")
    monkeypatch.setattr(S, "search", boom)
    r = TestClient(S.build_rest_app(), raise_server_exceptions=False).post(
        "/v1/search", json={"query": "x"})
    assert r.status_code == 500 and r.json() == {"error": "internal error"}


def test_an_unreadable_or_missing_file_says_which(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    locked = tmp_path / "locked.md"
    locked.write_text("hello")
    locked.chmod(0)
    try:
        r = client.post("/v1/ingest_file", json={"path": str(locked)})
        if os.geteuid() != 0:
            assert r.status_code == 400 and r.json()["reason"] == "unreadable"
    finally:
        locked.chmod(0o644)
    r = client.post("/v1/ingest_file", json={"path": str(tmp_path / "gone.md")})
    assert r.status_code == 400 and r.json()["reason"] == "not_found"


def test_the_onnx_reranker_is_preferred_over_torch(monkeypatch):
    """2.3: the torch/MPS cross-encoder SIGSEGV'd the dev engine under load; ONNX (identical
    ranking, pinned in test_onnx_rerank) is now tried first."""
    import sys
    import types
    from canongraph import onnx_rerank
    sentinel = object()
    monkeypatch.setattr(S, "_CROSS_ENCODER", None)
    monkeypatch.delenv("CG_RERANK_BACKEND", raising=False)
    monkeypatch.setattr(onnx_rerank, "cross_encoder", lambda: sentinel)
    fake = types.ModuleType("sentence_transformers")
    fake.CrossEncoder = lambda *a, **k: (_ for _ in ()).throw(AssertionError("torch was loaded"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake)
    assert S._cross_encoder() is sentinel
    monkeypatch.setattr(S, "_CROSS_ENCODER", None)


@pytest.mark.parametrize("broken", ["current_entities", "current_documents"])
def test_the_bundle_is_refused_when_the_names_cannot_be_listed(client, monkeypatch, broken):
    """A redactor built without the memory's names would leave them in the report. It must fail
    closed: no bundle, and a plain message the page can show."""
    store = S._store()

    def boom(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(type(store), broken, boom)
    r = client.post("/v1/diagnostics", json={"engine_log": LEAKY_LOG})
    assert r.status_code == 503
    body = r.json()
    assert "text" not in body
    assert "was not made" in body["error"]
    assert "database is locked" not in body["error"]          # no internals in the plain message
    with pytest.raises(D.DiagnosticsRefused):
        D.build(LEAKY_LOG)
