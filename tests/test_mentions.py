"""The `mention` table (Phase 1, deliverable 3): which entities a chunk mentions.

Before this, "mentions" were Kùzu MENTIONS edges built ONLY from caller-supplied document `links`,
fanned out to every chunk of the document, and keyed by a chunk id nothing else used. An uploaded
file has no links, and accepted spotter facts wrote none — so for the product's main path mentions
were always empty and the graph prior (graph_prior.py) could never fire.

Now mentions come from (a) accepted facts' evidence spans — CHUNK-level, the entity is really named
there — and (b) document links (legacy, document-level), keyed by the one chunk id every index
shares. These tests drive the real server path: ingest a file, propose a fact with evidence taken
from a search passage, accept it, search again.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_GRAPH_PRIOR_W"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("mentions", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("mentions")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


DOC = ("# Parking\n\nThe parking operator runs four hundred garages across Europe.\n\n"
       "# Deal\n\nAcme Corporation is acquiring the parking operator this year.\n")


def _ingest(S, tmp_path, text=DOC, name="deal.md"):
    p = tmp_path / name
    p.write_text(text)
    S.ingest_file(str(p))


def _accept_company(S, name, query):
    passage = next(p for p in S.search(query, top_k=5)["passages"] if name in p["text"])
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company", "properties": {"name": name}},
                  evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                             "char_start": passage["char_start"], "char_end": passage["char_end"]}])
    S.accept_proposal(r["proposal_id"], actor="joe")
    return passage


def test_accepted_evidence_becomes_a_chunk_level_mention_and_the_graph_prior_fires(S, tmp_path):
    """THE JOIN, end to end: evidence chunk id == index chunk id == mention chunk id, so the
    passage that names the entity reports it and the graph prior scores it.

    DELIBERATE-BREAK (applied, failed, restored): `_entity_ids_of_change` returning [] (evidence
    no longer resolves to an entity) — mentions empty, no graph_score. Separately: joining
    `chunk_mentions` on the wrong column — the passage reported nothing and the prior went inert,
    exactly the pre-Phase-1 symptom."""
    _ingest(S, tmp_path)
    ev_passage = _accept_company(S, "Acme Corporation", "acquiring")
    eid = S._store().find_endpoint_id("company", "Acme Corporation")
    out = S.search("What is Acme Corporation acquiring?", top_k=5, detail=True)
    by_chunk = {p["chunk_id"]: p for p in out["passages"]}
    hit = by_chunk[ev_passage["chunk_id"]]
    # The mention grew (Phase 3a): it also says HOW the engine knows and WHERE in the passage.
    m = next(m for m in hit["mentions"] if m["id"] == eid)
    assert (m["name"], m["type"], m["source"]) == ("Acme Corporation", "company", "evidence")
    assert [hit["text"][a:b] for a, b in m["spans"]] == ["Acme Corporation"]
    assert hit.get("graph_score", 0) > 0, "the graph prior did not fire for the evidence chunk"
    # CHUNK-level, not document-level: the other chunk of the same document does not name Acme.
    others = [p for p in out["passages"] if p["doc_id"] == hit["doc_id"] and p is not hit]
    assert others and all(eid not in {m["id"] for m in p["mentions"]} for p in others)


def test_mentions_survive_a_full_rebuild_from_the_log_unchanged(S, tmp_path):
    _ingest(S, tmp_path)
    _accept_company(S, "Acme Corporation", "acquiring")
    store = S._store()
    before = sorted(tuple(r) for r in store.query("SELECT * FROM mention"))
    assert before
    with store.write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    after = sorted(tuple(r) for r in store.query("SELECT * FROM mention"))
    assert after == before


def test_evidence_follows_its_text_into_a_new_version(S, tmp_path):
    """A re-ingest that edits ONE paragraph mints a new version (new chunk ids for every chunk).
    Evidence cut against v1 must re-point at the v2 chunk carrying the same text, or every edit
    would silently orphan every citation. DELIBERATE-BREAK (applied, failed, restored): dropping
    evidence whose chunk is not in the current version — the mention vanished after the edit."""
    _ingest(S, tmp_path)
    _accept_company(S, "Acme Corporation", "acquiring")
    _ingest(S, tmp_path, DOC.replace("four hundred", "five hundred"))
    eid = S._store().find_endpoint_id("company", "Acme Corporation")
    rows = S._store().query("SELECT chunk_id, char_start, char_end FROM mention "
                            "WHERE entity_id=%s AND source='evidence'", (eid,))
    assert len(rows) == 1 and ":v2:" in rows[0]["chunk_id"]
    body = S.get_document("deal.md")["text"]
    assert "Acme Corporation" in body[rows[0]["char_start"]:rows[0]["char_end"]]


def test_document_links_mention_every_chunk_even_before_the_entity_exists(S):
    """Legacy links stay DOCUMENT-level (every chunk). Deterministic ids let the mention row be
    written before the linked entity is — it simply surfaces once the entity materializes, with
    no re-projection of the document."""
    S.ingest(events=[{"kind": "document", "payload": {
        "doc_id": "memo", "source": "memo.txt", "text": "Quarterly note on the portfolio.",
        "links": [{"entity_type": "company", "entity_key": "Beacon Labs"}]}}])
    cid = S._store().keyword_search("quarterly", 1)[0]["chunk_id"]
    assert S._store().chunk_mentions([cid]) == {cid: []}       # entity not asserted yet
    S.ingest(events=[{"kind": "entity", "entity_type": "company", "entity_key": "Beacon Labs",
                      "payload": {"properties": {"name": "Beacon Labs"}}}])
    got = S._store().chunk_mentions([cid])[cid]
    assert [m["name"] for m in got] == ["Beacon Labs"]
