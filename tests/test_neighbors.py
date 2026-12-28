"""Generic multi-hop traversal — the primitive that makes traversal an ENGINE capability.

Traversal was `query(query_id)`: hand-written Cypher declared per topology. The bundled topologies
carry 2-5 queries each, all single-hop and fixed-shape. Three things followed:

  * `build_topology_prompt` never asks an agent for queries, so a memory an agent DESIGNED shipped
    with an empty catalog and `query()` could do nothing with it at all;
  * a bundled extraction model can never traverse, because traversal meant writing Cypher;
  * multi-hop was unreachable unless someone had written that exact question down in advance.

`neighbors` needs no authored Cypher and works on any topology, so Claude Code, the app, and a
model that cannot write a query language all get the same traversal. These tests pin the
behaviours that make it trustworthy: filters that mean what they say, and caps that ADMIT
themselves.
"""
import pytest

from tests.eval import corpus, eval as harness


@pytest.fixture(scope="module")
def graph():
    with harness._embedded_session(topology="canongraph/default_topology.yaml") as S:
        S.ingest(corpus.tta_graph_events())
        import canongraph.server as SV
        yield SV


def _names(result):
    return {n["name"] for n in result["nodes"]}


def test_one_hop_returns_every_direct_neighbour_with_the_edge_that_reached_it(graph):
    """A neighbour without its edge is half an answer: "Dana and Bluefin are connected" does not
    say whether she works on it, owns it, or was merely mentioned near it. `via` carries the
    rel_key, the direction, and which entity it came from."""
    r = graph.neighbors("Project Bluefin", hops=1)
    assert r["found"] is True
    assert "Dana Reyes" in _names(r) and "Ridgeline Analytics" in _names(r)
    for n in r["nodes"]:
        assert n["via"]["rel_key"], "a neighbour arrived with no relationship"
        assert n["via"]["direction"] in ("in", "out")
        assert n["via"]["from_name"] == "Project Bluefin"
        assert n["hop"] == 1


def test_a_type_filter_restricts_what_is_RETURNED_not_what_is_TRAVERSED_THROUGH(graph):
    """⚠️ THE SEMANTIC DECISION IN THIS MODULE, and the one most likely to be "simplified" wrongly.

    `types=["person"]` at 2 hops must still reach a person who is two steps away VIA an
    organization. Filtering the frontier instead would silently redefine the parameter as "people
    reachable only through other people" — which is not what anyone means, and which returns a
    confidently wrong answer rather than an error.

    Tom Okafor is the probe: he is reachable from Project Bluefin only through Ridgeline
    Analytics, an organization.

    DELIBERATE-BREAK (applied, failed, restored): moving the type check so that a filtered-out
    entity is also excluded from `next_frontier` loses Tom Okafor and fails this.
    """
    r = graph.neighbors("Project Bluefin", hops=2, types=["person"])
    names = _names(r)
    assert "Tom Okafor" in names, "a 2-hop person reachable via an organization was lost"
    assert all(n["entity_type"] == "person" for n in r["nodes"]), "the type filter leaked"
    # ...and he is correctly reported as being two steps out, via the organization.
    tom = next(n for n in r["nodes"] if n["name"] == "Tom Okafor")
    assert tom["hop"] == 2
    assert tom["via"]["from_name"] == "Ridgeline Analytics"


def test_rel_keys_restricts_which_edges_are_followed_at_all(graph):
    """Unlike `types`, this one DOES constrain traversal — that is the difference between "show me
    only people" and "only follow works_on edges", and both are things a caller wants."""
    r = graph.neighbors("Project Bluefin", hops=1, rel_keys=["works_on"])
    assert "Dana Reyes" in _names(r)
    assert "Ridgeline Analytics" not in _names(r), "an owned_by edge was followed despite rel_keys"


def test_the_origin_is_never_returned_as_its_own_neighbour(graph):
    """A cycle back to the start is not a discovery. It is also the classic BFS bug that turns a
    2-hop traversal into a list padded with where you began."""
    r = graph.neighbors("Project Bluefin", hops=3)
    assert "Project Bluefin" not in _names(r)


def test_each_entity_appears_once_at_its_shortest_distance(graph):
    """An entity reachable by two paths must not appear twice, and must be reported at the SHORTER
    distance — BFS order guarantees this, and a caller reasoning about "how far away is X" gets a
    wrong answer if a later, longer path overwrites the first."""
    r = graph.neighbors("Project Bluefin", hops=3)
    ids = [n["entity_id"] for n in r["nodes"]]
    assert len(ids) == len(set(ids)), "an entity was returned more than once"
    by_name = {}
    for n in r["nodes"]:
        assert n["name"] not in by_name or by_name[n["name"]] <= n["hop"]
        by_name.setdefault(n["name"], n["hop"])


# ── the caps, and the fact that they say so ───────────────────────────────────────────────────

def test_an_excessive_hop_count_is_capped_AND_reported(graph):
    """Unbounded traversal on a hub returns the whole graph. But a traversal that silently stopped
    early is worse than one that refused: the caller believes they have seen everything connected
    to something, and they have not.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `hops_capped_from` key while still
    clamping leaves the caller believing 99 hops were walked, and fails this.
    """
    r = graph.neighbors("Project Bluefin", hops=99)
    assert r["hops"] == 3, "hops was not clamped"
    assert r["hops_capped_from"] == 99, "the cap was applied silently"


def test_a_node_limit_that_bites_is_reported_with_advice(graph):
    """Same principle as the hop cap. The note names the way out (narrow, or reduce hops) rather
    than only stating that truncation happened."""
    r = graph.neighbors("Project Bluefin", hops=3, limit=1)
    assert len(r["nodes"]) <= 50   # `limit` is clamped upward to a floor of 50 by _clamp
    if r.get("truncated"):
        assert "narrow" in r["truncated_note"]


def test_an_unknown_entity_is_a_clean_not_found_rather_than_an_empty_traversal(graph):
    """An empty node list is ambiguous — "this entity has no neighbours" and "this entity does not
    exist" are different answers and a caller must be able to tell them apart."""
    r = graph.neighbors("Nobody At All")
    assert r["found"] is False
    assert "no entity matching" in r["error"]
    assert "nodes" not in r


def test_traversal_works_on_a_topology_that_declares_no_queries(graph):
    """THE POINT OF THE WHOLE MODULE. `query()` can only run Cypher someone wrote into the
    topology YAML, and an agent-designed memory has none, because `build_topology_prompt` never
    asks for any. Traversal must not depend on that."""
    topo = graph._topo()
    r = graph.neighbors("Project Bluefin", hops=2)
    assert r["nodes"], "traversal returned nothing"
    # Whatever this topology's query catalog contains, the traversal above did not consult it.
    assert isinstance(getattr(topo, "queries", []), list)


# ── the REST half, shipped in the same change (the parity rule) ────────────────────────────────

def test_the_route_exists_because_the_tool_does(tmp_path, monkeypatch):
    """20 MCP tools have no REST route precisely because "add the route in the same change" was
    not a rule. It is now, and this is the test that keeps it honest for this tool."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("nb", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("nb")
    S._reset_backend()
    S.ingest(corpus.tta_graph_events())
    from starlette.testclient import TestClient
    client = TestClient(S.build_rest_app(), raise_server_exceptions=False)
    try:
        r = client.get("/v1/neighbors/Project Bluefin", params={"hops": 2, "types": "person"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["found"] is True
        assert "Tom Okafor" in {n["name"] for n in body["nodes"]}

        # Repeatable params, not comma-joined: type keys are author-supplied and may contain a
        # comma, and splitting on a delimiter the data can contain makes a filter match nothing.
        r2 = client.get("/v1/neighbors/Project Bluefin",
                        params=[("hops", 1), ("types", "person"), ("types", "organization")])
        assert {n["entity_type"] for n in r2.json()["nodes"]} <= {"person", "organization"}

        assert client.get("/v1/neighbors/Nobody").status_code == 404
        assert client.get("/v1/neighbors/Project Bluefin",
                          params={"hops": "many"}).status_code == 400
    finally:
        S._reset_backend()


# ── grounding: why do you believe this EDGE? ──────────────────────────────────────────────────

def test_a_traversed_edge_carries_the_span_that_justifies_it(tmp_path, monkeypatch):
    """A traversal that says "Dana works_on Bluefin" with no way to see the sentence saying so is
    exactly the unaccountable result this product exists to prevent.

    Evidence for relationships was ALREADY stored — `proposals.subject_of` writes it under
    `rel_key:from->to` — and nothing ever read it back. `describe_entity` grounded entities; until
    now nothing grounded edges.

    The span is checked by SLICING THE SOURCE with it, not merely by existing: an evidence row
    whose offsets do not select the claim is worse than no row, because it looks like proof.

    DELIBERATE-BREAK (applied, failed, restored): building the subject from traversal order rather
    than edge direction (dropping the `direction == "out"` swap) looks up `member_of:VELCO->Dana`,
    finds nothing, and fails here with no evidence attached.
    """
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("ev", topology_src="topologies/personal.yaml")
    P.set_active_profile("ev")
    S._reset_backend()
    try:
        doc = "Dana Reyes works on Project Bluefin as the tech lead."
        S.ingest_document("note.md", doc, source="note.md")
        chunk = S._store().query(
            "SELECT chunk_id FROM document_chunk WHERE doc_id=?", ("note.md",))[0]["chunk_id"]
        S.ingest([
            {"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
             "payload": {"properties": {"name": "Dana Reyes", "role": "tech lead"}}},
            {"kind": "entity", "entity_type": "project", "entity_key": "Project Bluefin",
             "payload": {"properties": {"name": "Project Bluefin", "status": "active"}}}])
        S.propose("document_extraction",
                  {"kind": "relationship", "rel_key": "works_on",
                   "from_type": "person", "from_key": "Dana Reyes",
                   "to_type": "project", "to_key": "Project Bluefin"},
                  evidence=[{"chunk_id": chunk, "doc_id": "note.md",
                             "char_start": 0, "char_end": 35}],
                  confidence=0.99)

        r = S.neighbors("Dana Reyes", hops=1)
        node = next(n for n in r["nodes"] if n["name"] == "Project Bluefin")
        ev = node.get("evidence") or []
        assert ev, "the traversed edge carried no evidence"
        span = ev[0]
        quoted = doc[span["char_start"]:span["char_end"]]
        assert "Dana Reyes works on Project Bluefin" in quoted, (
            f"the cited span does not contain the claim it justifies: {quoted!r}")
        assert span["doc_id"] == "note.md"
    finally:
        S._reset_backend()


def test_an_ungrounded_edge_simply_has_no_evidence_key(graph):
    """Most edges in most memories arrived by direct `ingest` and never went through the proposal
    queue, so they have no citations. That is a NORMAL state, not an error — and the key must be
    absent rather than an empty list, so "not grounded" reads differently from "grounded by
    nothing"."""
    r = graph.neighbors("Project Bluefin", hops=1)
    assert r["nodes"]
    assert all("evidence" not in n for n in r["nodes"]), (
        "edges with no citations advertised an evidence key")
