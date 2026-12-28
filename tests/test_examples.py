"""Tests for the reference connector examples under `examples/` (pre-launch #58).

These exercise the LOGIC of the two example scripts WITHOUT a live server: file
discovery + payload building are pure functions, and the HTTP send is injected so
`--dry-run` can be asserted to POST nothing and error paths can be simulated by a
fake opener that raises. Fast, no network, no Postgres/Neo4j.
"""
import importlib
import sys
from pathlib import Path

import pytest

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture(scope="module")
def ex():
    """Import the two example modules (examples/ is not a package — add it to sys.path)."""
    sys.path.insert(0, str(EXAMPLES_DIR))
    try:
        folder = importlib.import_module("ingest_folder")
        facts = importlib.import_module("ingest_facts")
    finally:
        # Leave it on the path for the module's lifetime; the import is cached anyway.
        pass
    return folder, facts


# ── ingest_folder: discovery + payload building ───────────────────────────────────────────────

def test_iter_text_files_skips_non_text(ex, tmp_path):
    folder, _ = ex
    (tmp_path / "a.md").write_text("# A")
    (tmp_path / "b.txt").write_text("bee")
    (tmp_path / "c.png").write_bytes(b"\x89PNG")
    (tmp_path / "d.pdf").write_bytes(b"%PDF")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "e.md").write_text("nested")
    found = folder.iter_text_files(tmp_path)
    names = sorted(p.name for p in found)
    assert names == ["a.md", "b.txt", "e.md"]


def test_build_payload_derives_doc_id_and_source(ex, tmp_path):
    folder, _ = ex
    (tmp_path / "notes").mkdir()
    f = tmp_path / "notes" / "meeting.md"
    f.write_text("hello world")
    payload = folder.build_payload(f, tmp_path)
    assert payload["doc_id"] == "notes/meeting.md"   # relative POSIX path
    assert payload["source"] == "meeting.md"          # the filename
    assert payload["text"] == "hello world"


def test_run_dry_run_posts_nothing(ex, tmp_path):
    folder, _ = ex
    (tmp_path / "a.md").write_text("alpha")
    (tmp_path / "b.txt").write_text("beta")
    calls = []

    def spy_sender(url, token, body):
        calls.append((url, body))
        return {}

    summary = folder.run(tmp_path, "http://127.0.0.1:8000", "tok",
                         dry_run=True, sender=spy_sender, out=lambda *a, **k: None)
    assert calls == []                      # dry-run POSTs nothing
    assert summary["would_send"] == 2       # but it counted both docs
    assert summary["sent"] == 0


def test_run_posts_each_document(ex, tmp_path):
    folder, _ = ex
    (tmp_path / "a.md").write_text("alpha")
    (tmp_path / "b.txt").write_text("beta")
    sent = []

    def spy_sender(url, token, body):
        sent.append((url, token, body))
        return {"doc_id": body["doc_id"], "chunks_indexed": 1}

    summary = folder.run(tmp_path, "http://127.0.0.1:8000", "tok",
                         dry_run=False, sender=spy_sender, out=lambda *a, **k: None)
    assert summary["sent"] == 2
    urls = {c[0] for c in sent}
    assert urls == {"http://127.0.0.1:8000/api/v1/ingest_document"}
    assert all(c[1] == "tok" for c in sent)
    doc_ids = sorted(c[2]["doc_id"] for c in sent)
    assert doc_ids == ["a.md", "b.txt"]


def test_post_json_bad_token_is_clean_error(ex):
    folder, _ = ex
    import urllib.error

    def opener(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    with pytest.raises(folder.ConnectorError) as e:
        folder.post_json("http://127.0.0.1:8000/api/v1/ingest_document",
                         "bad", {"doc_id": "x", "text": "y"}, opener=opener)
    msg = str(e.value).lower()
    assert "401" in msg and "cg_auth_token" in msg


def test_post_json_unreachable_is_clean_error(ex):
    folder, _ = ex
    import urllib.error

    def opener(req, timeout=None):
        raise urllib.error.URLError("Connection refused")

    with pytest.raises(folder.ConnectorError) as e:
        folder.post_json("http://127.0.0.1:8000/api/v1/ingest_document",
                         "tok", {"doc_id": "x", "text": "y"}, opener=opener)
    msg = str(e.value).lower()
    assert "reach" in msg and "serve" in msg


def test_post_json_builds_bearer_request(ex):
    folder, _ = ex
    captured = {}

    class FakeResp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"ok": true}'

    def opener(req, timeout=None):
        captured["url"] = req.full_url
        captured["method"] = req.get_method()
        captured["auth"] = req.get_header("Authorization")
        captured["ctype"] = req.get_header("Content-type")
        captured["body"] = req.data
        return FakeResp()

    out = folder.post_json("http://127.0.0.1:8000/api/v1/ingest_document",
                           "sekret", {"doc_id": "x", "text": "y"}, opener=opener)
    assert out == {"ok": True}
    assert captured["method"] == "POST"
    assert captured["auth"] == "Bearer sekret"
    assert "application/json" in captured["ctype"]
    import json
    assert json.loads(captured["body"]) == {"doc_id": "x", "text": "y"}


# ── ingest_facts: event shape + dry-run ───────────────────────────────────────────────────────

def test_build_events_matches_ingest_shape(ex):
    _, facts = ex
    events = facts.build_events()
    kinds = [e["kind"] for e in events]
    assert kinds.count("entity") >= 2
    assert kinds.count("relationship") == 1
    for e in events:
        if e["kind"] == "entity":
            assert e["entity_type"] and e["entity_key"]
            assert "properties" in e["payload"]
        else:  # relationship
            p = e["payload"]
            assert p["rel_key"]
            assert p["from_type"] and p["from_key"]
            assert p["to_type"] and p["to_key"]
    # The relationship's endpoints must refer to entities declared in the same batch.
    entity_keys = {(e["entity_type"], e["entity_key"]) for e in events if e["kind"] == "entity"}
    rel = next(e for e in events if e["kind"] == "relationship")["payload"]
    assert (rel["from_type"], rel["from_key"]) in entity_keys
    assert (rel["to_type"], rel["to_key"]) in entity_keys


def test_facts_run_dry_run_posts_nothing(ex):
    _, facts = ex
    calls = []

    def spy_sender(url, token, body):
        calls.append((url, body))
        return {}

    summary = facts.run("http://127.0.0.1:8000", "tok",
                        dry_run=True, sender=spy_sender, out=lambda *a, **k: None)
    assert calls == []
    assert summary["would_send"] == len(facts.build_events())
    assert summary["sent"] == 0


def test_facts_run_posts_events_batch(ex):
    _, facts = ex
    sent = []

    def spy_sender(url, token, body):
        sent.append((url, token, body))
        return {"appended": len(body["events"]), "entities": 2, "relationships": 1}

    summary = facts.run("http://127.0.0.1:8000", "tok",
                        dry_run=False, sender=spy_sender, out=lambda *a, **k: None)
    assert len(sent) == 1                                     # a single batch POST
    url, token, body = sent[0]
    assert url == "http://127.0.0.1:8000/api/v1/ingest"
    assert token == "tok"
    assert body == {"events": facts.build_events()}
    assert summary["sent"] == len(facts.build_events())
