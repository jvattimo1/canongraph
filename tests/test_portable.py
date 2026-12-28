"""CG 2.3 — export a memory as a `.canongraph` archive and import it as a new one; plain export.

The replay-equality test is the contract: export → import → the imported memory holds the SAME
entities, relationships and evidence (ids included — they are derived from identity, not minted)."""
import json
import os
import zipfile

import pytest
from starlette.testclient import TestClient

import canongraph.server as S
from canongraph import portable as PT


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CANONGRAPH_EXPORT_DIR", str(tmp_path / "out"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("atlas", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("atlas")
    S._reset_backend()
    _fill()
    yield TestClient(S.build_rest_app())
    S._reset_backend()


def _ent(etype, name, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _fill():
    S.ingest_document("memo.md", "Maya Okonkwo is the CFO of Harbor Analytics. Harbor Analytics "
                      "runs on Postgres.", source="memo.md")
    S.ingest([_ent("organization", "Harbor Analytics"), _ent("technology", "Postgres"),
              {"kind": "relationship", "payload": {"rel_key": "uses", "from_type": "organization",
               "from_key": "Harbor Analytics", "to_type": "technology", "to_key": "Postgres"}}])
    p = S.search("Maya Okonkwo CFO", top_k=1)["passages"][0]
    start = p["text"].find("Maya Okonkwo")
    res = S.propose(origin="document_extraction",
                    change={"kind": "entity", "entity_type": "person",
                            "properties": {"name": "Maya Okonkwo", "role": "CFO"}},
                    evidence=[{"chunk_id": p["chunk_id"], "doc_id": p["doc_id"],
                               "char_start": p["char_start"] + start,
                               "char_end": p["char_start"] + start + len("Maya Okonkwo")}])
    S.accept_proposal(res["proposal_id"])


def _state():
    s = S._store()
    ents = sorted((e["entity_id"], e["entity_type"], json.dumps(e["properties"], sort_keys=True))
                  for e in s.current_entities())
    rels = sorted((r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                  for r in s.current_relationships())
    ev = sorted((r["entity_id"] or "", r["doc_id"], r["char_start"], r["char_end"])
                for r in s.query("SELECT * FROM assertion_evidence"))
    docs = sorted(d["doc_id"] for d in s.current_documents())
    return {"entities": ents, "relationships": rels, "evidence": ev, "documents": docs}


def test_export_import_roundtrip_is_replay_equal(client, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): dropping `log.sqlite` from `members` in
    `export_archive` failed the archive-contents assertion; and skipping the
    rebuild (with no watermark reset) left the imported memory with no vectors — the chunk_meta
    assertion failed (keyword search alone still passed: the FTS rows ride inside log.sqlite)."""
    before = _state()
    assert before["entities"] and before["relationships"] and before["evidence"]
    r = client.post("/v1/profiles/export", json={})
    assert r.status_code == 200, r.text
    out = r.json()
    path = out["path"]
    assert path.endswith(".canongraph") and os.path.dirname(path) == str(tmp_path / "out")
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read("manifest.json"))
    assert {"manifest.json", "log.sqlite", "topology.yaml"} <= names
    assert not names & {"chunk_vec.sqlite", "embed_cache.sqlite", "extraction_jobs.sqlite",
                        "document_sources.sqlite"}
    assert manifest["format"] == "canongraph-archive" and manifest["memory"] == "atlas"
    assert manifest["embedder"] and manifest["counts"]["entities"] == len(before["entities"])
    assert set(manifest["files"]) == names - {"manifest.json"}

    info = client.get("/v1/profiles/import/inspect", params={"path": path}).json()
    assert info["importable"] and info["suggested_name"] == "atlas-2"

    r = client.post("/v1/profiles/import", json={"path": path, "name": "atlas-copy"})
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == "atlas-copy" and r.json()["rebuilt"] is True
    with S._bind_profile("atlas-copy"):
        assert _state() == before
    # the vectors were rebuilt at import (chunk_vec.sqlite never travels in the archive)
    import sqlite3
    vec = tmp_path / "cg" / "atlas-copy" / "chunk_vec.sqlite"
    con = sqlite3.connect(str(vec))
    try:
        assert con.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()[0] > 0
    finally:
        con.close()
    # the derived stores were rebuilt: switch to it and search finds the document
    assert client.post("/v1/use_profile", json={"name": "atlas-copy"}).status_code == 200
    S._reset_backend()
    hits = S.search("Harbor Analytics Postgres", top_k=3)["passages"]
    assert hits and hits[0]["doc_id"] == "memo.md"
    assert _state() == before


def _rezip(src, dst, edit_manifest=None, replace=None, extra=None):
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(dst, "w") as out:
        for n in z.namelist():
            data = z.read(n)
            if n == "manifest.json" and edit_manifest:
                m = json.loads(data)
                edit_manifest(m)
                data = json.dumps(m).encode()
            if replace and n in replace:
                data = replace[n]
            out.writestr(n, data)
        for n, data in (extra or {}).items():
            out.writestr(n, data)
    return dst


def test_import_refuses_newer_schema_bad_checksums_unsafe_paths_and_taken_names(client, tmp_path):
    from canongraph.backends.log_base import SCHEMA_VERSION
    path = client.post("/v1/profiles/export", json={}).json()["path"]
    before = sorted(os.listdir(tmp_path / "cg"))

    newer = _rezip(path, str(tmp_path / "newer.canongraph"),
                   edit_manifest=lambda m: m.update(schema_version=SCHEMA_VERSION + 1))
    r = client.post("/v1/profiles/import", json={"path": newer})
    assert r.status_code == 400 and r.json()["reason"] == "newer_schema"
    assert "Update CanonGraph" in r.json()["error"]
    insp = client.get("/v1/profiles/import/inspect", params={"path": newer}).json()
    assert insp["importable"] is False and insp["reason"] == "newer_schema"

    damaged = _rezip(path, str(tmp_path / "damaged.canongraph"),
                     replace={"topology.yaml": b"entities: []\n"})
    r = client.post("/v1/profiles/import", json={"path": damaged})
    assert r.status_code == 400 and r.json()["reason"] == "checksum"

    def smuggle(m):
        m["files"]["../escape.txt"] = {"sha256": "0" * 64, "bytes": 1}
    unsafe = _rezip(path, str(tmp_path / "unsafe.canongraph"), edit_manifest=smuggle,
                    extra={"../escape.txt": b"x"})
    r = client.post("/v1/profiles/import", json={"path": unsafe})
    assert r.status_code == 400 and r.json()["reason"] == "unsafe_path"
    assert not (tmp_path / "escape.txt").exists()

    r = client.post("/v1/profiles/import", json={"path": path, "name": "atlas"})
    assert r.status_code == 400 and r.json()["reason"] == "name_taken"
    r = client.post("/v1/profiles/import", json={"path": str(tmp_path / "x.zip")})
    assert r.status_code == 400 and r.json()["reason"] == "not_an_archive"
    # every refusal left the home exactly as it was — no half-imported memory, no staging dir
    assert sorted(os.listdir(tmp_path / "cg")) == before


def test_plain_export_json_and_markdown_carry_facts_with_citations(client):
    r = client.post("/v1/export/graph", json={"format": "json"})
    assert r.status_code == 200, r.text
    dump = json.load(open(r.json()["path"], encoding="utf-8"))
    maya = next(e for e in dump["entities"] if e["name"] == "Maya Okonkwo")
    assert maya["properties"]["role"] == "CFO"
    assert maya["citations"] and maya["citations"][0]["quote"] == "Maya Okonkwo"
    assert any(x["type"] == "uses" and x["to_name"] == "Postgres" for x in dump["relationships"])
    md = client.post("/v1/export/graph", json={"format": "markdown"}).json()["path"]
    text = open(md, encoding="utf-8").read()
    assert "### Maya Okonkwo" in text and "“Maya Okonkwo” — *memo.md*" in text
    assert "uses → Postgres" in text
    assert client.post("/v1/export/graph", json={"format": "pdf"}).status_code == 400


def test_export_and_import_are_memory_admin(client, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    assert client.post("/v1/profiles/export", json={}).status_code == 403
    assert client.post("/v1/profiles/import", json={"path": "x.canongraph"}).status_code == 403
