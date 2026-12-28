"""Reference resolution's third hook (CanonGraph 2.1): 'coref' chunk mentions, so the graph arm
and answers see a chunk that only says "the company" as about the company it refers to."""
import pytest


# ── hook 3: the linker's chunk mentions ────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_STRICT_PROPERTIES", "CG_GRAPH_PRIOR_W", "CG_GRAPH_ARM", "CG_COREF"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as Pr
    Pr.create_profile("coref", topology_src="canongraph/default_topology.yaml")
    Pr.set_active_profile("coref")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


# One paragraph long enough to be split across chunks: the name is in the first chunk only, the
# second chunk only says "The company".
FILLER = " ".join(f"Clause {i} describes routing detail number {i} for regional carriers."
                  for i in range(22))
LONG = (f"Ridgeline Analytics sells routing software to regional carriers. {FILLER} "
        "The company employs 214 people in Denver and Lisbon.")


def _rows(S, source):
    return sorted(tuple(r.values()) for r in S._store().query(
        "SELECT chunk_id, entity_id, doc_id, char_start, char_end FROM mention "
        f"WHERE source='{source}' ORDER BY chunk_id, entity_id"))


def test_a_chunk_that_only_says_the_company_is_about_the_company(S):
    """The second chunk never names Ridgeline Analytics; a 'coref' row says it is about it, with
    offsets that slice "The company" out of the document.

    DELIBERATE-BREAK (applied, failed, restored): `refresh_linked_mentions` not writing coref rows
    — no row; and `coref_mention_rows` requiring the antecedent inside the same chunk (what
    resolving per CHUNK instead of per document amounts to) — no row."""
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Ridgeline Analytics",
               "payload": {"properties": {"name": "Ridgeline Analytics"}}}])
    S.ingest_document("r", LONG, source="r")
    chunks = S._store().query("SELECT chunk_id, text FROM document_chunk ORDER BY chunk_id")
    assert len(chunks) >= 2, "the fixture must span chunks"
    rows = _rows(S, "coref")
    eid = S._store().find_endpoint_id("organization", "Ridgeline Analytics")
    assert [r[1] for r in rows] == [eid]
    body = S.get_document("r")["text"]
    assert body[rows[0][3]:rows[0][4]] == "The company"
    linked_chunks = {r[0] for r in _rows(S, "linked")}
    assert rows[0][0] not in linked_chunks
    from canongraph import graph_arm
    assert graph_arm.SOURCE_WEIGHT["coref"] < graph_arm.SOURCE_WEIGHT["linked"]


def test_coref_rows_are_reproduced_by_a_rebuild_and_follow_the_switch(S, monkeypatch):
    S.ingest_document("r", LONG, source="r")
    assert _rows(S, "coref") == []                     # no entity yet: nothing to refer to
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Ridgeline Analytics",
               "payload": {"properties": {"name": "Ridgeline Analytics"}}}])
    live = _rows(S, "coref")
    assert live                                          # the late entity arrived incrementally
    store = S._store()
    with store.write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _rows(S, "coref") == live
    monkeypatch.setenv("CG_COREF", "off")
    with store.write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _rows(S, "coref") == []
