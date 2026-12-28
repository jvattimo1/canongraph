"""W1 + W2 — documents drawn in the graph with a density cap, a connected metric that counts
entity<->document links, and the edge inspector's route.

DELIBERATE-BREAK (applied, failed, restored): `cap_doc_links` keeping every link made
test_the_density_cap_keeps_the_strongest_links_and_clusters_the_rest fail."""
import sqlite3

import pytest

from canongraph import health
from canongraph.viewer import cap_doc_links, build_graph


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
                 "payload": {"properties": {"name": n}}} for n in ("Harbor Analytics", "Globex")])
    Srv.ingest([{"kind": "entity", "entity_type": "person", "entity_key": n,
                 "payload": {"properties": {"name": n}}} for n in ("Dana Reyes", "Omar Lindqvist")])
    yield Srv
    Srv._reset_backend()


# ── pure: the density cap ───────────────────────────────────────────────────────────────────

def _mk(n_docs):
    nodes = {"e1": {"id": "e1", "type": "organization", "label": "E", "degree": n_docs, "props": {}}}
    edges = []
    for i in range(n_docs):
        d = f"doc::d{i}"
        nodes[d] = {"id": d, "type": "document", "label": d, "degree": 1, "props": {}}
        edges.append({"from": d, "to": "e1", "rel": "mentions", "kind": "mention", "weight": i + 1})
    return nodes, edges


def test_the_density_cap_keeps_the_strongest_links_and_clusters_the_rest():
    nodes, edges = _mk(10)
    kept, deg, hidden, gone = cap_doc_links(nodes, edges, 3)
    assert {e["from"] for e in kept} == {"doc::d9", "doc::d8", "doc::d7"}   # heaviest passages
    assert hidden == {"e1": 7} and gone == {f"doc::d{i}" for i in range(7)}
    assert deg["e1"] == 3
    assert len(edges) == 10                                                  # the base is untouched


def test_a_covering_document_outranks_a_heavier_one_and_small_graphs_are_untouched():
    nodes, edges = _mk(4)
    edges[0]["covers"] = "title"                                             # weight 1 but covers
    kept, _d, hidden, gone = cap_doc_links(nodes, edges, 2)
    assert "doc::d0" in {e["from"] for e in kept} and len(kept) == 2
    kept, _d, hidden, gone = cap_doc_links(*_mk(2), 5)
    assert len(kept) == 2 and not hidden and not gone


def test_the_snapshot_page_carries_the_cap_and_the_weight(S):
    from canongraph.viewer import graph_base, graph_page
    for i in range(4):
        S.ingest_document(f"d{i}.md", "Dana Reyes works at Harbor Analytics. " * (i + 1),
                          source=f"d{i}.md")
    base = graph_base(S._store(), chunk_mentions=True)
    ment = [e for e in base["edges"] if e["kind"] == "mention"]
    assert ment and all(e["weight"] >= 1 for e in ment)
    full = graph_page(base)
    capped = graph_page(base, docs_per_entity=1)
    assert len(capped["edges"]) < len(full["edges"]) and capped["clustered"]["links"] > 0
    assert any(n.get("more_docs") for n in capped["nodes"])


# ── the connected metric ────────────────────────────────────────────────────────────────────

def _conn(mentions):
    c = sqlite3.connect(":memory:")
    c.executescript("""
        CREATE TABLE entity (entity_id TEXT, entity_type TEXT, properties TEXT, demoted INT);
        CREATE TABLE relationship (rel_key TEXT, from_entity_id TEXT, to_entity_id TEXT, demoted INT);
        CREATE TABLE mention (chunk_id TEXT, entity_id TEXT, doc_id TEXT, source TEXT);
    """)
    for e in ("a", "b", "c", "d"):
        c.execute("INSERT INTO entity VALUES (?, 'organization', '{\"name\": \"x\"}', 0)", (e,))
    c.execute("INSERT INTO relationship VALUES ('r', 'a', 'b', 0)")
    for ent, src in mentions:
        c.execute("INSERT INTO mention VALUES ('k', ?, 'doc', ?)", (ent, src))
    return c


def test_lone_means_no_entity_edge_and_no_document_link():
    r = health.report_conn(_conn([("c", "linked"), ("d", "evidence")]))
    assert r["isolated_share"] == 0.5                       # the old, entity-only number is kept
    assert r["lone"] == 0 and r["connected_share"] == 1.0 and r["doc_linked"] == 2
    assert r["doc_linked_cited"] == 1                      # only the evidence-backed one is cited
    r = health.report_conn(_conn([("c", "linked")]))
    assert r["lone"] == 1 and r["lone_share"] == 0.25 and r["connected_share"] == 0.75
    assert r["connected_share_entity_only"] == 0.5


# ── the inspector ───────────────────────────────────────────────────────────────────────────

def _accept(S, doc, frm, to, actor="joe"):
    p = next(p for p in S.search(f"{frm} {to}", 10)["passages"] if p["doc_id"] == doc)
    prop = S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person",
        "from_key": frm, "to_type": "organization", "to_key": to},
        evidence=[{"chunk_id": p["chunk_id"], "doc_id": doc, "char_start": p["char_start"],
                   "char_end": p["char_end"]}])
    S.accept_proposal(prop["proposal_id"], actor=actor)


def test_the_inspector_gives_the_quote_the_document_the_person_and_the_trust(S):
    from starlette.testclient import TestClient
    S.ingest_document("x.md", "Harbor Analytics — people\nMarch 2026\n\nDana Reyes is the CFO of "
                      "Harbor Analytics.", source="x.md")
    _accept(S, "x.md", "Dana Reyes", "Harbor Analytics", actor="user")
    g = build_graph(S._store())
    ids = {n["label"]: n["id"] for n in g["nodes"]}
    c = TestClient(S.build_rest_app())
    r = c.get("/v1/graph/edge", params={"kind": "rel", "rel": "works_at",
                                        "from": ids["Dana Reyes"], "to": ids["Harbor Analytics"]})
    assert r.status_code == 200
    b = r.json()
    assert b["trust"] == "confirmed" and b["supports"] == 1 and b["conflicts"]["open"] == 0
    src = b["sources"][0]
    assert "Dana Reyes" in src["quote"] and src["document"] == "x.md"
    assert src["added_by"]["kind"] == "person" and src["added_at"]
    # a document -> entity mention edge: the passage that names it
    m = c.get("/v1/graph/edge", params={"kind": "mention", "from": "doc::x.md",
                                         "to": ids["Dana Reyes"]}).json()
    assert m["supports"] >= 1 and m["sources"][0]["quote"]
    # nothing is invented for a link that does not exist; a bad kind is a 400
    assert c.get("/v1/graph/edge", params={"kind": "rel", "rel": "works_at", "from": ids["Globex"],
                                           "to": ids["Dana Reyes"]}).status_code == 404
    assert c.get("/v1/graph/edge", params={"kind": "nope", "from": "a", "to": "b"}).status_code == 400


def test_who_added_it_is_read_from_the_record():
    from canongraph.edge_inspect import who_added as w
    assert w("document_extraction", "policy:auto-accept", None, "auto", None, False)["kind"] == "extraction"
    assert w("document_extraction", "user", None, "confirmed", None, False)["kind"] == "person"
    assert w("agent_review", "agent-review:claude", {"by": "agent", "run": "ar:cur:1"}, "agent",
             None, False)["kind"] == "curator"
    assert w(None, "agent-review:claude", {"by": "agent", "run": "ar:link:9"}, "agent", None,
             False)["kind"] == "claude"
    assert w(None, None, None, "agent", "assistant", True)["kind"] == "claude"
    assert w(None, None, None, "agent", "assistant", True, "sheet.xlsx")["kind"] == "extraction"
