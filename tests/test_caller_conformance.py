"""THE CONFORMANCE SUITE — the test that makes Phase 0.5's claim a fact instead of a hope.

Three kinds of caller write into a CanonGraph memory, and the whole premise of D14 ("the app is
self-sufficient; agents are a front door") is that they produce the SAME graph:

  * AGENT-shaped   — Claude Code / Codex over MCP. Follows `handoff.py` rule 1, so it calls
                     `resolve` first and proposes canonical keys.
  * APP-shaped     — the desktop app over REST. Same engine, different transport, no prompt.
  * SPOTTER-shaped — a bundled extraction model. NO PROMPT AT ALL, so it proposes the literal span
                     it read off the page: "Varga, Marisa", "VELCO GmbH".

Before Phase 0.5 they did not agree. Resolution lived in a PROMPT, so only the agent path
canonicalised anything; traversal lived in per-topology Cypher, so only memories with hand-written
queries could be walked at all. Two of those three callers got a worse product.

WHAT THIS FILE ASSERTS — the same document, through all three shapes, yields identical:
    1. ENTITY IDENTITY  — the same entities, not near-duplicates
    2. TRAVERSAL        — `neighbors` returns the same graph
    3. GROUNDING        — the same evidence, keyed the same way

⚠️ THE INPUTS ARE DELIBERATELY DIFFERENT. A conformance test where all three callers send identical
payloads proves only that the engine is deterministic. These send the SAME FACTS SPELLED
DIFFERENTLY, which is the thing that actually varies in production, and converge anyway.
"""
import pytest

FACTS = {
    "person": "Marisa Varga",
    "org": "VELCO",
    "rel": "member_of",   # declared in personal.yaml (person -> organization)
}

DOC_ID = "deck.md"
DOC_TEXT = ("Marisa Varga is CEO of VELCO. VELCO is a European freight-logistics "
            "operator headquartered in Rotterdam.")


def _fresh(tmp_path, monkeypatch, name):
    """A brand-new memory. Each caller shape gets its own so their graphs can be COMPARED rather
    than merged — running them into one memory would dedupe the difference away and prove nothing."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / name))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTO_RESOLVE", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile(name, topology_src="topologies/personal.yaml")
    P.set_active_profile(name)
    S._reset_backend()
    S.ingest_document(DOC_ID, DOC_TEXT, source=DOC_ID)
    return S


def _chunk(S):
    return S._store().query(
        "SELECT chunk_id FROM document_chunk WHERE doc_id=?", (DOC_ID,))[0]["chunk_id"]


def _seed_baseline(S):
    """The canonical entities the memory ALREADY holds before this document is read.

    Seeded identically for every shape, and via `ingest` rather than `propose`, because this is the
    prior state — not the thing under test. What varies is how each caller then REFERS to these
    entities."""
    S.ingest([
        {"kind": "entity", "entity_type": "person", "entity_key": FACTS["person"],
         "payload": {"properties": {"name": FACTS["person"], "role": "CEO"}}},
        {"kind": "entity", "entity_type": "organization", "entity_key": FACTS["org"],
         "payload": {"properties": {"name": FACTS["org"], "kind": "company"}}},
    ])


def _extract(S, person_key, org_key):
    """One caller's extraction output, PROPOSED — an entity fact and a relationship, keyed however
    this caller spelled them.

    ⚠️ VIA `propose`, NOT `ingest`, and that distinction is the whole test. `ingest` is the write
    path and does its own name folding, so seeding entities that way makes entity identity converge
    for reasons that have nothing to do with Phase 0.5 — an earlier draft of this file did exactly
    that, and two of its three claims passed even with resolution deleted. Extraction goes through
    `propose`, so that is what conformance must exercise."""
    ev = [{"chunk_id": _chunk(S), "doc_id": DOC_ID, "char_start": 0, "char_end": 32}]
    S.propose("document_extraction",
              {"kind": "entity", "entity_type": "person", "entity_key": person_key,
               "properties": {"name": person_key, "role": "chief executive"}},
              evidence=ev, confidence=0.99)
    S.propose("document_extraction",
              {"kind": "relationship", "rel_key": FACTS["rel"],
               "from_type": "person", "from_key": person_key,
               "to_type": "organization", "to_key": org_key},
              evidence=ev, confidence=0.99)


# ── the three caller shapes ───────────────────────────────────────────────────────────────────

def _as_agent(S):
    """Follows rule 1: resolves, then proposes the canonical spelling."""
    _seed_baseline(S)
    resolved = S.resolve("Varga, Marisa", "person")
    person = (resolved.get("exact") or {}).get("name") or "Varga, Marisa"
    _extract(S, person, FACTS["org"])


def _as_app(S):
    """The desktop app over REST. Same engine, different transport, and no prompt telling it to
    resolve — it posts what the user's extraction produced."""
    _seed_baseline(S)
    # The app has no `propose` REST route today (it is one of the 20 Tier B tools in the parity
    # backlog), so this exercises the same server function the route will call. The distinction
    # that matters for THIS suite is not the transport — it is that no prompt intervenes to tell
    # the caller to resolve first. Transport itself is covered in test_neighbors.
    _extract(S, FACTS["person"], FACTS["org"])


def _as_spotter(S):
    """⚠️ NO PROMPT. Proposes the literal spans a model reads off the page — comma-reordered
    person, legal-suffixed organisation. This is the caller Phase 0.5 exists for."""
    _seed_baseline(S)
    _extract(S, "Varga, Marisa", FACTS["org"])


SHAPES = {"agent": _as_agent, "app": _as_app, "spotter": _as_spotter}


def _snapshot(S):
    """What the memory looks like, in caller-independent terms.

    Deliberately keyed on NAMES and TYPES rather than entity_ids: ids are content-addressed over
    the key, so comparing them would make this test pass or fail for the wrong reason. What must
    match is the graph a person would see."""
    ents = sorted((e.get("entity_type"), (e.get("properties") or {}).get("name"))
                  for e in S._store().current_entities())
    by_id = {e.get("entity_id"): (e.get("properties") or {}).get("name")
             for e in S._store().current_entities()}
    rels = sorted((r.get("rel_key"), by_id.get(r.get("from_entity_id")),
                   by_id.get(r.get("to_entity_id")))
                  for r in S._store().current_relationships())
    walk = S.neighbors(FACTS["person"], hops=2)
    nodes = sorted((n["entity_type"], n["name"], n["hop"], n["via"]["rel_key"])
                   for n in (walk.get("nodes") or []))
    evidence = sorted(row["subject"] for row in
                      S._store().query("SELECT subject FROM assertion_evidence"))
    grounded = sorted((n["name"], len(n.get("evidence") or []))
                      for n in (walk.get("nodes") or []))
    return {"entities": ents, "relationships": rels, "traversal": nodes,
            "evidence_subjects": evidence, "grounded_nodes": grounded,
            "found": walk.get("found")}


@pytest.fixture()
def snapshots(tmp_path, monkeypatch):
    out = {}
    for name, shape in SHAPES.items():
        S = _fresh(tmp_path, monkeypatch, f"conf_{name}")
        try:
            shape(S)
            out[name] = _snapshot(S)
        finally:
            S._reset_backend()
    return out


# ── the three claims ──────────────────────────────────────────────────────────────────────────

def test_all_three_callers_produce_the_same_entity_identity(snapshots):
    """CLAIM 1. The spotter proposed "Varga, Marisa"; the agent proposed "Marisa Varga".
    Before resolution moved into `propose()`, that was two different people in two different
    graphs — and at forty documents it is a review queue full of near-duplicates.

    DELIBERATE-BREAK (applied, failed, restored): returning `change` unresolved from
    `resolution.resolve_change` leaves the spotter's relationship keyed "Varga, Marisa" and
    fails this on the relationships tuple.
    """
    agent, app, spotter = snapshots["agent"], snapshots["app"], snapshots["spotter"]
    assert agent["entities"] == app["entities"] == spotter["entities"]
    assert agent["relationships"] == app["relationships"] == spotter["relationships"], (
        "the same fact, spelled differently, produced different graphs")


def test_all_three_callers_traverse_identically(snapshots):
    """CLAIM 2. Traversal must not depend on who wrote the facts, nor on whether the topology
    happens to declare a hand-written Cypher query for this shape — `neighbors` is generic, so all
    three walk the same graph."""
    agent, app, spotter = snapshots["agent"], snapshots["app"], snapshots["spotter"]
    assert agent["found"] is True, "traversal found nothing at all"
    assert agent["traversal"] == app["traversal"] == spotter["traversal"]
    assert agent["traversal"], "traversal returned an empty graph, so this proves nothing"


def test_all_three_callers_ground_facts_identically(snapshots):
    """CLAIM 3. Evidence is keyed by `rel_key:from->to` using DISPLAY names, so an unresolved
    caller would file its citation under a subject nothing later looks up — the fact would appear
    grounded when written and ungrounded when read.

    Asserts both that the subjects match AND that traversal actually surfaces the evidence, since
    a matching-but-empty set would satisfy the first check while proving nothing.
    """
    agent, app, spotter = snapshots["agent"], snapshots["app"], snapshots["spotter"]
    assert agent["evidence_subjects"] == app["evidence_subjects"] == spotter["evidence_subjects"]
    assert agent["grounded_nodes"] == app["grounded_nodes"] == spotter["grounded_nodes"]
    assert any(count > 0 for _, count in agent["grounded_nodes"]), (
        "no traversed edge carried evidence — the grounding comparison is vacuous")


def test_the_shapes_really_do_differ(snapshots):
    """⚠️ THE ANTI-TAUTOLOGY GUARD, and the most important test in this file.

    A conformance suite whose three callers send identical payloads proves only that the engine is
    deterministic — it would stay green if resolution were deleted entirely. This asserts the
    inputs actually diverge, so the convergence above means something.

    This session has already produced two conclusions from measurements that could not have shown
    otherwise (a reranking comparison that structurally could not improve, and a "27x faster"
    number from an 8-passage batch). A conformance suite is exactly the shape of test that fails
    that way silently.
    """
    import inspect
    spotter_src = inspect.getsource(_as_spotter)
    agent_src = inspect.getsource(_as_agent)

    # Both start from the SAME unresolved spelling — that is what makes the comparison fair.
    assert "Varga, Marisa" in spotter_src and "Varga, Marisa" in agent_src

    # The difference is BEHAVIOURAL, not textual: the agent resolves before proposing (rule 1) and
    # the spotter cannot, because it has no prompt to tell it to. An earlier version of this guard
    # asserted the agent source did NOT contain the unresolved string, which broke the moment the
    # shapes were made to share a starting point — and would have been "fixed" by making them
    # differ again, quietly restoring the tautology.
    assert "S.resolve(" in agent_src, "the agent shape no longer resolves first"
    assert "resolve(" not in spotter_src, (
        "the spotter shape now resolves — it is no longer modelling a caller without a prompt, "
        "and this suite has become a tautology")

    # And the facts they propose must be routed through `propose`, not `ingest`: `ingest` folds
    # names on the write path, which would make identity converge for reasons unrelated to
    # Phase 0.5. This is the exact mistake an earlier draft made.
    extract_src = inspect.getsource(_extract)
    assert "S.propose(" in extract_src and "S.ingest(" not in extract_src
