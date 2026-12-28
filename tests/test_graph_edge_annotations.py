"""CG 2.7 — the graph snapshot's relationship edges carry what the app's edge hover and HISTORY
style read: `ended` (docdates.relations.edge_status), `trust`, `as_of`, `source_count`, and
`counts.ended`.

DELIBERATE-BREAK (applied, failed, restored): `_annotate_edges` skipping `edge_status` — the
"former CFO of Harbor Analytics" edge came back without `ended` and
test_an_ended_relationship_is_marked_and_a_current_one_is_not failed."""
import pytest

from canongraph.viewer import build_graph


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_OLDER_MONTHS"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as Pr
    import canongraph.server as Srv
    Pr.create_profile("g", topology_src="canongraph/topologies/universal.yaml")
    Pr.set_active_profile("g")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for n in ("Harbor Analytics", "Globex")])
    Srv.ingest([{"kind": "entity", "entity_type": "person", "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for n in ("Dana Reyes", "Omar Lindqvist")])
    yield Srv
    Srv._reset_backend()


def _accept(S, doc, frm, to, actor="joe"):
    p = next(p for p in S.search(f"{frm} {to}", 10)["passages"] if p["doc_id"] == doc)
    prop = S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person",
        "from_key": frm, "to_type": "organization", "to_key": to},
        evidence=[{"chunk_id": p["chunk_id"], "doc_id": doc, "char_start": p["char_start"],
                   "char_end": p["char_end"]}])
    S.accept_proposal(prop["proposal_id"], actor=actor)


def _edge(g, frm, to):
    ids = {n["label"]: n["id"] for n in g["nodes"]}
    return next(e for e in g["edges"] if e["kind"] == "rel" and e["from"] == ids[frm]
                and e["to"] == ids[to])


def test_an_ended_relationship_is_marked_and_a_current_one_is_not(S):
    S.ingest_document("x.md", "Harbor Analytics — people\nMarch 2026\n\nDana Reyes, former CFO "
                      "of Harbor Analytics, now advises Globex.", source="x.md")
    S.ingest_document("y.md", "Globex — team\nMay 2026\n\nOmar Lindqvist is the CFO of Globex.",
                      source="y.md")
    _accept(S, "x.md", "Dana Reyes", "Harbor Analytics")
    _accept(S, "y.md", "Omar Lindqvist", "Globex")
    g = build_graph(S._store())
    ended = _edge(g, "Dana Reyes", "Harbor Analytics")
    assert ended["ended"]["text"] == "former" and ended["ended"]["as_of"] == "Mar 2026"
    assert ended["as_of"] == "Mar 2026" and ended["source_count"] == 1
    assert ended["trust"] == "confirmed"
    current = _edge(g, "Omar Lindqvist", "Globex")
    assert "ended" not in current
    assert current["as_of"] == "May 2026" and current["trust"] == "confirmed"
    assert g["counts"]["ended"] == 1
    assert g["counts"]["relationships"] == 2           # backward compatible: still counted


def test_an_edge_without_sources_stays_plain_and_the_snapshot_reads_it(S):
    S.ingest([{"kind": "relationship", "payload": {
        "rel_key": "works_at", "from_type": "person", "from_key": "Dana Reyes",
        "to_type": "organization", "to_key": "Globex"}}])
    g = build_graph(S._store())
    e = _edge(g, "Dana Reyes", "Globex")
    assert e["kind"] == "rel" and "ended" not in e
    assert e.get("trust") in (None, "confirmed", "agent", "auto", "tentative")
    assert g["counts"]["ended"] == 0


def test_read_view_data_carries_the_annotations(S):
    from canongraph.profile import resolve_profile
    S.ingest_document("x.md", "Harbor Analytics — people\nMarch 2026\n\nDana Reyes, former CFO "
                      "of Harbor Analytics, now advises Globex.", source="x.md")
    _accept(S, "x.md", "Dana Reyes", "Harbor Analytics")
    from canongraph.viewer import read_view_data
    data = read_view_data(resolve_profile("g"))
    e = _edge(data["graph"], "Dana Reyes", "Harbor Analytics")
    assert e["ended"]["text"] == "former" and e["trust"] == "confirmed"
    assert data["graph"]["counts"]["ended"] == 1


def test_the_rest_snapshot_carries_them_from_the_servers_store(S):
    from starlette.testclient import TestClient
    S.ingest_document("x.md", "Harbor Analytics — people\nMarch 2026\n\nDana Reyes, former CFO "
                      "of Harbor Analytics, now advises Globex.", source="x.md")
    _accept(S, "x.md", "Dana Reyes", "Harbor Analytics")
    body = TestClient(S.build_rest_app()).get("/v1/viewdata").json()
    e = _edge(body["graph"], "Dana Reyes", "Harbor Analytics")
    assert e["ended"]["text"] == "former" and e["as_of"] == "Mar 2026"
    assert e["trust"] == "confirmed" and e["source_count"] == 1
    assert body["graph"]["counts"]["ended"] == 1
