"""The eleven REST gaps the app hit when driven against the real engine (Phase 3a, deliverable 5).
One test (or a small group) per gap, each against the real router."""
import pytest
from starlette.testclient import TestClient

import canongraph.server as S


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES",
              "CG_AUTO_ACCEPT_MIN"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("rest3", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("rest3")
    S._reset_backend()
    yield TestClient(S.build_rest_app())
    S._reset_backend()


def _ent(etype, name, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


# ── 1. viewdata: no 300 cap, server-side filters, whole-memory counts ────────────────────────

def test_viewdata_serves_past_the_viewer_cap_with_filters_and_whole_memory_counts(client):
    """DELIBERATE-BREAK (applied, failed, restored): `_rest_viewdata` passing the viewer's default
    cap — 300 of 352 nodes came back and the first assertion failed."""
    S.ingest([_ent("technology", f"System {i:03d}") for i in range(340)]
             + [_ent("organization", f"Firm {i}") for i in range(11)])
    S.ingest_document("memo", "Firm 3 runs System 007 and System 008.", source="memo")
    body = client.get("/v1/viewdata").json()
    g = body["graph"]
    assert g["total_nodes"] == 352 and len(g["nodes"]) == 352 and not g["truncated"]
    assert g["counts"]["by_type"] == {"document": 1, "organization": 11, "technology": 340}
    # linked mentions connect the uploaded document to the entities its text names
    mention = {(e["from"], e["to"], e.get("source")) for e in g["edges"] if e["kind"] == "mention"}
    firm3 = S._store().find_endpoint_id("organization", "Firm 3")
    assert ("doc::memo", firm3, "linked") in mention

    orgs = client.get("/v1/viewdata?types=organization").json()["graph"]
    assert {n["type"] for n in orgs["nodes"]} == {"organization"} and orgs["matched_nodes"] == 11
    assert orgs["counts"]["by_type"]["technology"] == 340          # counts stay whole-memory
    connected = client.get("/v1/viewdata?min_degree=1").json()["graph"]
    assert {n["id"] for n in connected["nodes"]} >= {"doc::memo", firm3}
    assert all(n["degree"] >= 1 for n in connected["nodes"])
    p1 = client.get("/v1/viewdata?limit=100&offset=0").json()["graph"]
    p2 = client.get("/v1/viewdata?limit=100&offset=100").json()["graph"]
    assert len(p1["nodes"]) == len(p2["nodes"]) == 100 and p1["truncated"]
    assert not {n["id"] for n in p1["nodes"]} & {n["id"] for n in p2["nodes"]}


# ── 2. topology: descriptions + counts ────────────────────────────────────────────────────────

def test_topology_carries_descriptions_and_live_counts(client):
    S.ingest([_ent("organization", "Harbor Analytics"), _ent("person", "Maya Okonkwo"),
              {"kind": "relationship", "payload": {"rel_key": "works_at", "from_type": "person",
               "from_key": "Maya Okonkwo", "to_type": "organization",
               "to_key": "Harbor Analytics"}}])
    body = client.get("/v1/topology").json()
    org = next(e for e in body["entities"] if e["key"] == "organization")
    assert org["description"] and "company" in org["description"] and org["count"] == 1
    works = next(r for r in body["relationships"] if r["key"] == "works_at")
    assert works["description"] and works["count"] == 1
    assert body["totals"]["entities"] == 2 and body["totals"]["relationships"] == 1


# ── 3. documents: paging, page_count, findings, kind/mime ─────────────────────────────────────

def test_documents_pages_and_carries_library_fields(client):
    for i in range(5):
        S.ingest_document(f"doc{i}.md", f"Note {i} about Harbor Analytics.", source=f"doc{i}.md")
    passage = S.search("Note 2", top_k=1)["passages"][0]
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "Harbor Analytics"}},
              evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                         "char_start": passage["char_start"], "char_end": passage["char_end"]}])
    first = client.get("/v1/documents?limit=2").json()
    assert [d["doc_id"] for d in first["documents"]] == ["doc0.md", "doc1.md"]
    assert first["truncated"] and first["total"] == 5
    second = client.get(f"/v1/documents?limit=2&cursor={first['cursor']}").json()
    assert [d["doc_id"] for d in second["documents"]] == ["doc2.md", "doc3.md"]
    d2 = second["documents"][0]
    assert d2["kind"] == "markdown" and d2["mime"] == "text/markdown"
    assert d2["findings"] == {"pending": 1, "accepted": 0, "rejected": 0, "total": 1}
    assert "page_count" in d2 and d2["extraction"]["state"] == "none"
    assert client.get("/v1/documents?query=doc4").json()["total"] == 1


# ── 4. search: matched terms (and the richer mentions) over REST ─────────────────────────────

def test_search_returns_matched_terms_and_mention_sources(client):
    S.ingest([_ent("organization", "Harbor Analytics")])
    S.ingest_document("hq", "Harbor Analytics is headquartered in Boston.", source="hq")
    (p,) = client.post("/v1/search", json={"query": "Harbor headquarters", "top_k": 1}).json()[
        "passages"]
    assert {t["term"] for t in p["matched_terms"]} == {"harbor", "headquarters"}
    (m,) = p["mentions"]
    assert m["source"] == "linked" and [p["text"][a:b] for a, b in m["spans"]] == \
        ["Harbor Analytics"]


# ── 5 + 7 + 10. proposals: confidence/score, quoted evidence, offset paging ──────────────────

def _five_proposals():
    S.ingest_document("n.md", "Alpha Corp and Beta Corp and Gamma Corp and Delta Corp.",
                      source="n.md")
    p = S.search("Alpha Corp", top_k=1)["passages"][0]
    ids = []
    for i, name in enumerate(["Alpha Corp", "Beta Corp", "Gamma Corp", "Delta Corp", "Echo Corp"]):
        start = p["text"].find(name)
        ev = ([{"chunk_id": p["chunk_id"], "doc_id": p["doc_id"],
                "char_start": p["char_start"] + start,
                "char_end": p["char_start"] + start + len(name)}] if start >= 0 else [])
        ids.append(S.propose(origin="document_extraction",
                             change={"kind": "entity", "entity_type": "organization",
                                     "properties": {"name": name}},
                             evidence=ev, confidence=0.3 + 0.1 * i)["proposal_id"])
    return ids


def test_pending_rows_carry_confidence_score_and_quoted_evidence(client):
    """DELIBERATE-BREAK (applied, failed, restored): `_attach_scores` skipped — every pending row's
    confidence was null again."""
    _five_proposals()
    rows = {r["change"]["properties"]["name"]: r for r in
            client.get("/v1/proposals?limit=10").json()["proposals"]}
    assert rows["Alpha Corp"]["confidence"] == pytest.approx(0.3)
    assert rows["Alpha Corp"]["evidence"][0]["quote"] == "Alpha Corp"
    assert rows["Echo Corp"]["evidence"] == []
    # an extractor's raw score rides beside the (gated) confidence
    r = S._prepare_proposal("document_extraction",
                            {"kind": "entity", "entity_type": "organization",
                             "properties": {"name": "Zeta Corp"}}, [], None, None, 0.87)[1]
    assert r["score"] == 0.87 and "confidence" not in r


def test_proposals_page_by_offset(client):
    _five_proposals()
    a = client.get("/v1/proposals?limit=2&offset=0").json()
    b = client.get("/v1/proposals?limit=2&offset=2").json()
    c = client.get("/v1/proposals?limit=2&offset=4").json()
    ids = [r["proposal_id"] for body in (a, b, c) for r in body["proposals"]]
    assert len(ids) == 5 == len(set(ids))
    assert a["next_offset"] == 2 and b["next_offset"] == 4 and "next_offset" not in c
    fa = client.get("/v1/proposals?facets=1&limit=3&offset=3").json()
    assert fa["offset"] == 3 and len(fa["proposals"]) == 2 and "next_offset" not in fa


# ── 8. bulk decisions over an explicit id list; memory rename/delete ─────────────────────────

def test_bulk_accept_and_reject_decide_exactly_the_listed_ids(client):
    """D13: only the ids the person saw. DELIBERATE-BREAK (applied, failed, restored): `_bulk_ids`
    without the cap — 201 ids were accepted into one decision."""
    ids = _five_proposals()
    r = client.post("/v1/proposals/accept", json={"ids": ids[:2] + ids[:1]}).json()
    assert r["counts"]["accepted"] == 2 and r["requested"] == 2
    r2 = client.post("/v1/proposals/reject", json={"ids": ids[1:3], "reason": "dup"}).json()
    assert r2["counts"] == {"accepted": 0, "rejected": 1, "already_resolved": 1, "skipped": 0,
                            "failed": 0}
    pending = {p["proposal_id"] for p in client.get("/v1/proposals").json()["proposals"]}
    assert pending == set(ids[3:])
    assert client.post("/v1/proposals/accept", json={"ids": ["x"] * 1 + [f"p{i}" for i in
                                                                          range(200)]}
                       ).status_code == 400
    assert client.post("/v1/proposals/accept", json={"ids": ids[3:], "edit": {}}).status_code \
        == 400
    assert client.post("/v1/proposals/accept", json={"ids": []}).status_code == 400
    ext = S.propose(origin="drift", change={"kind": "extend", "entity_type": "organization",
                                            "property": "ticker"})
    got = client.post("/v1/proposals/accept", json={"ids": [ext["proposal_id"]]}).json()
    assert got["counts"]["skipped"] == 1


def test_memory_rename_and_delete_over_rest(client, monkeypatch):
    from canongraph import profile as P
    P.create_profile("scratch", topology_src="topologies/personal.yaml")
    r = client.post("/v1/profiles/rename", json={"old": "scratch", "new": "scratch2"})
    assert r.status_code == 200 and r.json() == {"renamed": "scratch", "to": "scratch2"}
    dry = client.post("/v1/profiles/delete", json={"name": "scratch2"}).json()
    assert dry["confirm_required"] is True and "scratch2" in P.list_profiles()
    gone = client.post("/v1/profiles/delete", json={"name": "scratch2", "confirm": True})
    assert gone.status_code == 200 and "scratch2" not in P.list_profiles()
    assert client.post("/v1/profiles/delete",
                       json={"name": "default", "confirm": True}).status_code == 400
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    assert client.post("/v1/profiles/rename",
                       json={"old": "rest3", "new": "x"}).status_code == 403


def test_memory_admin_routes_need_the_admin_role(tmp_path, monkeypatch, client):
    """Two gates, deliberately (see `_rest_use_profile`): the route's own role check AND the
    callee's `_require_memory_admin`. DELIBERATE-BREAK (applied, failed, restored): removing the
    route check alone still 403s (the callee holds — that is the point of defence in depth);
    removing BOTH let a writer token rename the memory, and this failed."""
    monkeypatch.setenv("CG_TOKENS", "wendy:tokW:writer")
    app = TestClient(S.build_http_app())
    for path, body in (("/api/v1/profiles/rename", {"old": "rest3", "new": "x"}),
                       ("/api/v1/profiles/delete", {"name": "rest3", "confirm": True})):
        r = app.post(path, json=body, headers={"Authorization": "Bearer tokW"})
        assert r.status_code == 403, (path, r.status_code)


# ── 9. memory_status names the models ─────────────────────────────────────────────────────────

def test_memory_status_reports_the_models(client):
    m = client.get("/v1/memory_status").json()["models"]
    assert set(m) == {"embedder", "reranker", "extractor"}
    assert m["extractor"]["enabled"] is False and "backend" in m["extractor"]
    assert "loaded" in m["embedder"] and "loaded" in m["reranker"]


# ── 11. what changed since an event id ────────────────────────────────────────────────────────

def test_changes_since_is_a_cheap_incremental_delta(client):
    """DELIBERATE-BREAK (applied, failed, restored): ignoring `has_marker` — a merge reported a
    two-entity delta instead of `full_refresh`, and a client would have kept the loser node."""
    head0 = client.get("/v1/changes").json()["head"]
    assert client.get(f"/v1/changes?since={head0}").json()["changed"] is False
    S.ingest([_ent("organization", "Acme"), _ent("organization", "Acme Inc")])
    d = client.get(f"/v1/changes?since={head0}").json()
    assert d["changed"] and not d["full_refresh"] and len(d["entity_ids"]) == 2
    head1 = d["head"]
    S.merge("organization", "Acme", "Acme Inc")
    assert client.get(f"/v1/changes?since={head1}").json()["full_refresh"] is True
    assert client.get(f"/v1/changes?since={head1 + 10_000}").json()["full_refresh"] is True
