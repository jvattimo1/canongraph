"""D13 — the engine half of review filters: the `/v1/proposals` route filters by document and kind
BEFORE it applies the limit, counts every status, and carries threshold/confidence on the accepted
view. (The UI half of D13 — the bulk decision scoped to what is on screen, and "no bulk decision
reachable from document CONTENT" — lived in the retired desktop/ui/ and is now pinned by the
Svelte app's vitest suite: desktop/app/tests/review-keys.test.ts, stores.test.ts and
security-boundary.test.ts.)
"""
import pytest

# ══ the engine route that serves the filters ═════════════════════════════════════════════════

@pytest.fixture()
def served(tmp_path, monkeypatch):
    """A real memory behind the real REST app — the filters have to work against the engine, not
    only against the stub above."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("filters", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("filters")
    S._reset_backend()
    for name in ("sow.md", "msa.md"):
        doc = tmp_path / name
        doc.write_text(f"# {name}\n\nAcme is acquiring Beta for $40M in the {name} document.\n")
        S.ingest_file(str(doc))
    yield S
    S._reset_backend()


def _client(S):
    from starlette.testclient import TestClient
    return TestClient(S.build_rest_app(), raise_server_exceptions=False)


def _span(S, doc_id):
    """A real evidence span into `doc_id` — `propose` refuses one whose chunk does not exist."""
    passage = [p for p in S.search("acquiring", top_k=10)["passages"]
               if p["doc_id"] == doc_id][0]
    return {"chunk_id": passage["chunk_id"], "doc_id": doc_id, "char_start": 0, "char_end": 4}


def test_the_route_filters_by_document_before_it_applies_the_limit(served):
    """THE ORDERING PROPERTY, against the real engine. `limit` must cut the FILTERED set, not the
    other way round — otherwise "the proposals citing msa.md" silently means "whichever of the
    first N cite msa.md", which is indistinguishable on screen and arbitrarily wrong.

    DELIBERATE-BREAK (applied, failed, restored). In server._faceted_proposals, moved the cut
    ahead of the filters:

        -    if doc_id:
        -        rows = [r for r in rows if doc_id in _proposal_doc_ids(r)]
        -    if kind:
        -        rows = [r for r in rows if _proposal_kind(r) == kind]
        -    matched = len(rows)
        -    rows = rows[:int(limit)]
        +    rows = rows[:int(limit)]
        +    if doc_id:
        +        rows = [r for r in rows if doc_id in _proposal_doc_ids(r)]
        +    if kind:
        +        rows = [r for r in rows if _proposal_kind(r) == kind]
        +    matched = len(rows)

    FAILURE TEXT (verbatim) — a limit of 2 over a queue whose first two rows cite sow.md returns
    nothing at all for msa.md:
        E       AssertionError: {'proposals': [], 'count': 0, 'status': 'pending',
        E       'origin': None, ...}
        E       assert 0 == 2
    """
    S = served
    sow, msa = _span(S, "sow.md"), _span(S, "msa.md")
    for i in range(3):
        S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": f"Sow {i}"}},
                  evidence=[sow], confidence=0.10)
    for i in range(2):
        S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": f"Msa {i}"}},
                  evidence=[msa], confidence=0.10)

    c = _client(S)
    r = c.get("/v1/proposals", params={"status": "pending", "doc_id": "msa.md",
                                       "facets": "1", "limit": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["matched"] == 2, body
    assert len(body["proposals"]) == 2
    names = sorted(p["change"]["properties"]["name"] for p in body["proposals"])
    assert names == ["Msa 0", "Msa 1"], names
    # …and the same request without the filter really did have sow rows in the way, which is what
    # makes the ordering claim above non-vacuous.
    plain = c.get("/v1/proposals", params={"status": "pending", "facets": "1", "limit": 2}).json()
    assert plain["matched"] == 5
    assert len(plain["proposals"]) == 2


def test_the_route_counts_every_status_and_filters_by_kind(served):
    """The counts the filter bar renders. The STATUS facet is counted before the status filter (it
    is the whole picture — including what D9 accepted with nobody looking); the kind/document
    facets after it, because those describe the set being looked at.

    DELIBERATE-BREAK (applied, failed, restored). In server._faceted_proposals, counted the status
    facet AFTER the status filter:

        -    for r in rows: status_counts[...] += 1      # before the status filter
        +    (moved below `if status: rows = [...]`)

    FAILURE TEXT (verbatim) — the Accepted control would read (0) while an accepted proposal sat
    in the memory:
        E       AssertionError: {'status': {'pending': 2, 'accepted': 0, 'rejected': 0}, ...}
        E       assert {'pending': 2...'rejected': 0} == {'pending': 2...'rejected': 0}
    """
    S = served
    sow = _span(S, "sow.md")
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "company",
                      "properties": {"name": "Automatic Ltd"}},
              evidence=[sow], confidence=0.99)          # auto-accepted by D9's gate
    low = S.propose(origin="document_extraction",
                    change={"kind": "entity", "entity_type": "company",
                            "properties": {"name": "Waiting Ltd"}},
                    evidence=[sow], confidence=0.10)
    S.propose(origin="duplicate",
              change={"kind": "merge", "entity_type": "company",
                      "winner_key": "a", "loser_key": "b"},
              rationale="probable duplicate")
    assert low["status"] == "pending"

    c = _client(S)
    body = c.get("/v1/proposals", params={"status": "pending", "facets": "1"}).json()
    assert body["facets"]["status"] == {"pending": 2, "accepted": 1, "rejected": 0}, body["facets"]
    assert body["facets"]["kinds"] == [{"kind": "entity", "count": 1}, {"kind": "merge", "count": 1}]
    # The merge cites no document, so it belongs to none — and says so by absence rather than by
    # being filed under a document it never came from.
    assert body["facets"]["documents"] == [{"doc_id": "sow.md", "count": 1}]

    merges = c.get("/v1/proposals", params={"status": "pending", "kind": "merge",
                                            "facets": "1"}).json()
    assert merges["matched"] == 1
    assert merges["proposals"][0]["change"]["kind"] == "merge"


def test_the_accepted_view_carries_the_threshold_and_confidence(served):
    """D9's audit surface, end to end: the ACCEPTED filter is where a user sees what the gate let in,
    so the two numbers have to survive the new code path — `_faceted_proposals` must go through
    `list_proposals` rather than reading the table itself.

    DELIBERATE-BREAK (applied, failed, restored). In server._faceted_proposals, read the rows
    straight from the store instead of through list_proposals:

        -    rows = list_proposals(None, origin, max(...))
        +    rows = _store().proposals(status=None, origin=origin, limit=max(...))

    FAILURE TEXT (verbatim) — the decoration that says which acceptances nobody looked at is
    applied by list_proposals, not by the store:
        E       KeyError: 'auto_accepted'
    """
    S = served
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "company",
                      "properties": {"name": "Automatic Ltd"}},
              evidence=[_span(S, "sow.md")], confidence=0.99)

    body = _client(S).get("/v1/proposals", params={"status": "accepted", "facets": "1"}).json()
    assert body["matched"] == 1
    row = body["proposals"][0]
    assert row["auto_accepted"] is True
    assert row["resolved_by"] == "policy:auto-accept"
    assert row["confidence"] == 0.99
    assert row["auto_accept_threshold"] == 0.90


def test_the_unfiltered_call_is_byte_for_byte_what_it_always_was(served):
    """BLAST RADIUS (standing rule 4). `GET /v1/proposals` with no new params is what app.js asks
    for on every invalidation to draw the tab badge. It must stay on the CHEAP, UNFACETED path —
    the faceted keys appear only when they are asked for.

    DELIBERATE-BREAK (applied, failed, restored). In server._rest_proposals, sent every call down
    the faceted path:

        -    if q.get("facets") != "1" and doc_id is None and kind is None:
        +    if False:

    FAILURE TEXT (verbatim):
        E       AssertionError: {'proposals': [...], 'count': 1, 'status': 'pending',
        E       'origin': None, ...}
        E       assert {'count', 'do...'origin', ...} == {'count', 'or...ls', 'status'}
        E         Extra items in the left set:

    ⚠️ AMENDED — `total` WAS ADDED, AND THE COST CLAUSE WAS RELAXED FROM ONE QUERY TO TWO.
    This guard originally also said "must keep costing one indexed store query". It now costs two:
    the page, plus a `COUNT(*)` on the same indexed columns.

    That was not a slip, and it is not the accidental blast radius this test guards against. The
    badge was reading `count`, which is `len(rows)` AFTER `LIMIT 50` — so it displayed `50` against
    a real queue of `171`, and exactly `50` for ANY queue of 50 or more, which read as a frozen
    badge rather than a wrong number. A true total can only come from counting or from fetching
    every row, and fetching every row is far worse precisely on the large queues where this matters.
    Two indexed queries is therefore the minimum honest cost of a correct badge.

    What this test still pins, unchanged: the bare call does NOT go down the faceted path, and no
    facet keys leak into it. The key set is asserted EXACTLY (not with a subset check) so that a
    future addition has to come here and make its own argument, the way this one did.
    """
    S = served
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "company",
                      "properties": {"name": "Waiting Ltd"}},
              evidence=[_span(S, "sow.md")], confidence=0.10)

    c = _client(S)
    body = c.get("/v1/proposals").json()
    assert set(body) == {"proposals", "count", "status", "origin", "total"}, body
    assert body["status"] == "pending"
    assert body["count"] == 1
    # With one proposal the two agree — which is exactly why the badge bug survived so long, and
    # why tests/test_proposal_count_total.py deliberately builds a queue LARGER than the page limit.
    assert body["total"] == 1
    # …and `status=all` still means "no status filter", on both paths.
    assert c.get("/v1/proposals", params={"status": "all"}).json()["status"] is None
    assert c.get("/v1/proposals",
                 params={"status": "all", "facets": "1"}).json()["status"] is None
