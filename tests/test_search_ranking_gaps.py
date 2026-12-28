"""Ranking-side gaps from the gate-1 retrieval review: F-4/D8 (rerank ran AFTER the top_k cut,
and left a stale `score` behind it), F-7 (cross-profile search dropped `top_k` and returned
unranked results), F-5 (`mentions` is document-level while the docstring claimed chunk-level).

Every test here follows STANDING RULE 3 — assert the VALUE, not the status. Ranking tests are the
easiest place in this repo to write a guard that does not guard: "the right doc is in the top 5"
passes on a five-document corpus no matter what the ranker does. So each test pins an exact
position, an exact count, or an exact score, and each carries the verbatim mutation that was
applied to prove it fails without the fix.
"""
import pytest

import canongraph.server as S
from canongraph.server import _RRF_K, _rerank, search


# ── fixtures ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    """Isolated embedded (SQLite + Kùzu, model2vec) profile — no external services."""
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    log, graph = S._backend()
    log.close(); graph.close()
    S._reset_backend()


class _KeywordCE:
    """A deterministic stand-in for the cross-encoder: it scores a (query, passage) pair by how
    many of `wanted` appear in the passage, so the expected ranking is arithmetic rather than a
    model's opinion. Using the real ms-marco model here would make the assertion a claim about
    that checkpoint's weights instead of a claim about this repo's plumbing."""

    def __init__(self, wanted):
        self.wanted = list(wanted)
        self.pairs_seen = []

    def predict(self, pairs):
        self.pairs_seen.append(list(pairs))
        return [float(sum(w.lower() in text.lower() for w in self.wanted))
                for _, text in pairs]


def _decoy_docs(n):
    """`n` near-identical decoys that all match the probe query lexically and semantically, so the
    needle has to be found by RANKING rather than by being the only thing in the corpus."""
    return [(f"decoy{i:02d}",
             "Quarterly platform review notes. The platform migration status was discussed "
             "at length, along with platform staffing, platform budget and the platform "
             f"roadmap for the next quarter. Filed as review note {i:02d}.")
            for i in range(n)]


# ── F-4 / D8 · rerank must see the whole pool, not the already-cut top_k ─────────────────────

def test_rerank_promotes_a_candidate_from_below_top_k_to_rank_1(embedded_profile, monkeypatch):
    """D8's whole point: a reranker's value is promoting rank 8 to rank 1. Before the fix
    `_rrf_fuse` was handed `top_k` and the cross-encoder only ever saw the survivors, so a
    promotion from outside top_k was structurally impossible.

    The test first PINS that the needle really is outside top_k under plain fusion (otherwise it
    would pass on a corpus where the needle was already first), then asserts the reranked call
    puts it at position 0.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py, then reverted):
        fused = _rrf_fuse(vector_rows or [], keyword_rows, pool if rerank else top_k,
                          recency=recency, tier=tier)
      ->
        fused = _rrf_fuse(vector_rows or [], keyword_rows, top_k,
                          recency=recency, tier=tier)
    Observed failure:
        E       AssertionError: the reranker never saw the needle; got 'decoy02'
        E       assert 'decoy02' == 'needle'
        E         - needle
        E         + decoy02
    """
    for doc_id, text in _decoy_docs(12):
        S.ingest_document(doc_id, text, source=doc_id)
    S.ingest_document(
        "needle",
        "Platform review addendum. The escalation pager for the platform rotation is carried "
        "by Wendeline Okonkwo-Barrastraat this quarter.",
        source="needle")

    query = "platform review"
    top_k = 3

    # 1. Pin the premise: under plain fusion the needle ranks BELOW top_k. If this ever stops
    #    being true the promotion assertion below would be vacuous, so it is an assertion too.
    plain = [p["source"] for p in search(query, top_k=20, rerank=False)["passages"]]
    assert "needle" in plain, "needle must be in the candidate pool at all"
    needle_rank = plain.index("needle") + 1
    assert needle_rank > top_k, (
        f"premise broken: fusion already ranks the needle at {needle_rank} <= top_k={top_k}, "
        "so this test would pass without the fix")

    # 2. A cross-encoder that considers ONLY the needle relevant.
    ce = _KeywordCE(["Okonkwo-Barrastraat"])
    monkeypatch.setattr(S, "_cross_encoder", lambda: ce)

    out = search(query, top_k=top_k, rerank=True)
    assert out["reranked"] is True
    got = [p["source"] for p in out["passages"]]
    assert got[0] == "needle", f"the reranker never saw the needle; got {got[0]!r}"
    assert len(got) == top_k, "the top_k cut must still be applied, just AFTER the rerank"

    # 3. And pin WHY it worked: the cross-encoder was handed the full fusion pool, not top_k.
    scored = len(ce.pairs_seen[-1])
    assert scored >= needle_rank, (
        f"cross-encoder scored {scored} passages but the needle sits at fusion rank "
        f"{needle_rank}; it cannot have been reachable")
    assert scored > top_k


def test_reranked_score_is_the_cross_encoder_score_and_stays_monotonic(embedded_profile,
                                                                      monkeypatch):
    """The second half of D8: the ORDER was the cross-encoder's while `score` was still the RRF
    score, so `score` was non-monotonic with position and any consumer that sorted by it (the
    desktop Search tab renders `p.score` per row) silently undid the rerank.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py `_rerank`, then reverted):
        out = []
        for i in order:
            p = dict(fused[i])
            p["rrf_score"] = p.get("score")
            p["score"] = round(scores[i], 5)
            out.append(p)
        return out, True
      ->
        return [fused[i] for i in order], True
    Observed failure:
        E       AssertionError: score must be the cross-encoder's, not the RRF score it replaced
        E       assert [0.03279, 0.03175, 0.03226] == [2.0, 1.0, 0.0]
        E         At index 0 diff: 0.03279 != 2.0
    (note the mutated values are not even descending — 0.03175 then 0.03226 — which is the
    non-monotonicity itself, visible in the failure output.)
    """
    S.ingest_document("alpha",
                      "Ledger cutover runbook. Freeze billing writes and take a snapshot "
                      "before the swap.", source="alpha")
    S.ingest_document("beta", "Ledger cutover rollback. Restore the ledger snapshot on failure.",
                      source="beta")
    S.ingest_document("gamma", "Ledger cutover comms plan. Notify billing stakeholders.",
                      source="gamma")

    # 2 hits / 1 hit / 0 hits -> the expected cross-encoder scores are exactly 2.0, 1.0, 0.0.
    # (Keywords chosen so the cross-encoder order is the REVERSE of fusion's: gamma, which fusion
    # ranks last, scores 2. Re-picked in Phase 3b when document embeddings began carrying their
    # title, which moved the fusion order this test's corpus depends on.)
    ce = _KeywordCE(["notify", "stakeholders", "freeze"])
    monkeypatch.setattr(S, "_cross_encoder", lambda: ce)

    out = search("ledger cutover", top_k=3, rerank=True)
    passages = out["passages"]
    assert len(passages) == 3
    scores = [p["score"] for p in passages]
    assert scores == [2.0, 1.0, 0.0], (
        "score must be the cross-encoder's, not the RRF score it replaced")
    # Monotonic with position by construction: re-sorting by score cannot reorder the response.
    assert [p["source"] for p in sorted(passages, key=lambda p: p["score"], reverse=True)] == \
           [p["source"] for p in passages]
    # Nothing is lost by the rewrite: the fusion score each passage carried is still there, and
    # it is a genuine RRF value: a sum of 1/(_RRF_K + rank + 1) terms over the two fusion arms,
    # so it can never exceed the two-arm maximum of 2/(_RRF_K + 1).
    rrf = [p["rrf_score"] for p in passages]
    ceiling = round(2.0 / (_RRF_K + 1), 5)          # the score is rounded to 5dp on the way out
    assert all(isinstance(v, float) and 0.0 < v <= ceiling for v in rrf), rrf
    # ...and it is NOT already sorted, which is exactly the non-monotonicity the old code shipped.
    assert rrf != sorted(rrf, reverse=True), (
        "this corpus no longer demonstrates the defect; pick documents whose fusion order "
        "differs from the cross-encoder's")


def test_rerank_unit_reorders_rewrites_score_and_preserves_rrf_score(monkeypatch):
    """`_rerank` in isolation, with exact values pinned — no corpus, no embedder.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py `_rerank`, then reverted)
    — the one line below was DELETED from the loop body:
        p["rrf_score"] = p.get("score")
    Observed failure:
        E       KeyError: 'rrf_score'
    """
    monkeypatch.setattr(S, "_cross_encoder", lambda: _KeywordCE(["hit"]))
    fused = [{"chunk_id": "a", "text": "no match here", "source": "a", "score": 0.3},
             {"chunk_id": "b", "text": "a hit", "source": "b", "score": 0.2},
             {"chunk_id": "c", "text": "no match either", "source": "c", "score": 0.1}]
    out, reranked = _rerank("q", fused)

    assert reranked is True
    assert [p["chunk_id"] for p in out] == ["b", "a", "c"]     # b promoted from position 1 to 0
    assert [p["score"] for p in out] == [1.0, 0.0, 0.0]        # the cross-encoder's own scores
    assert [p["rrf_score"] for p in out] == [0.2, 0.3, 0.1]    # the fusion scores, unchanged
    # The input list is not mutated — `search` re-reads `fused` for chunk ids after this call.
    assert [p["score"] for p in fused] == [0.3, 0.2, 0.1]
    assert all("rrf_score" not in p for p in fused)


def test_default_path_is_untouched_when_rerank_is_off(embedded_profile, monkeypatch):
    """STANDING RULE 4 — do not widen the fix. With rerank=False nothing about the response
    changes: `score` is still the RRF score, there is no `rrf_score`, no `reranked` key, and the
    cross-encoder is never constructed (the pool widening must not leak into the default path).

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py, then reverted):
        reranked = False
        if rerank:
            fused, reranked = _rerank(query, fused)
            fused = fused[:top_k]
      ->
        reranked = False
        if True:
            fused, reranked = _rerank(query, fused)
            fused = fused[:top_k]
    Observed failure (this test, plus a collateral failure in the promotion test above whose
    premise the mutation also invalidates):
        E       AssertionError: the cross-encoder must not be constructed when rerank=False

    HONEST NOTE on a mutation that does NOT break this test. Widening the fusion pool
    unconditionally —
        fused = _rrf_fuse(..., pool, ...)   with   fused = fused[:top_k]   moved outside the if
    — leaves all 8 tests in this file GREEN, because the response is byte-identical either way;
    only the wasted fusion work differs. So this test guards the OBSERVABLE default contract
    (no cross-encoder, no rrf_score, top_k results, RRF scores), not the internal pool width.
    Nothing here would catch that regression, and it is not worth a test that asserts on an
    intermediate list length.
    """
    def _boom():
        raise AssertionError("the cross-encoder must not be constructed when rerank=False")
    monkeypatch.setattr(S, "_cross_encoder", _boom)

    for doc_id, text in _decoy_docs(12):
        S.ingest_document(doc_id, text, source=doc_id)

    out = search("platform review", top_k=3, rerank=False)
    passages = out["passages"]
    assert len(passages) == 3
    assert "reranked" not in out
    assert all("rrf_score" not in p for p in passages)
    scores = [p["score"] for p in passages]
    assert scores == sorted(scores, reverse=True)
    # Every score is a real RRF value: a sum of 1/(_RRF_K + rank + 1) terms, so it can never
    # exceed the two-arm maximum of 2/(_RRF_K + 1).
    assert all(0.0 < s <= round(2.0 / (_RRF_K + 1), 5) for s in scores), scores


# ── F-7 · cross-profile search dropped top_k and returned unranked results ───────────────────

def _seed_profile(name, docs):
    from canongraph import profile as P
    P.create_profile(name, topology_src="canongraph/default_topology.yaml")
    P.set_active_profile(name)
    S._reset_backend()
    for doc_id, text in docs:
        S.ingest_document(doc_id, text, source=doc_id)
    S._reset_backend()


@pytest.fixture()
def three_profiles(monkeypatch, tmp_path):
    """Three embedded memories, each holding four documents that all match 'harbour', with
    `home` left active so every search below is genuinely cross-profile.

    Names are chosen so profile ITERATION order (the order `list_profiles` yields) is
    distinguishable from relevance order — that distinction is the whole of F-7.
    """
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    from canongraph import profile as P
    for prof in ("alpha", "bravo", "home"):
        _seed_profile(prof, [(f"{prof}-{i}",
                              f"Harbour logistics note {i} for the {prof} berth schedule.")
                             for i in range(4)])
    P.set_active_profile("home")
    S._reset_backend()
    yield
    S._reset_backend()


def test_cross_profile_top_k_is_a_global_cap_not_a_per_profile_one(three_profiles):
    """F-7: `top_k` was applied per profile, so `profile='all'` over 3 memories returned up to
    3 x top_k passages while the caller had asked for top_k. The cap `top_k` exists to enforce
    was the one place it did not hold.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py
    `_search_keyword_cross`, then reverted):
        considered = len(passages)
        passages = sorted(passages, key=lambda p: p.get("score") or 0.0, reverse=True)[:top_k]
      ->
        considered = len(passages)
    Observed failure:
        E       AssertionError: assert 12 == 5
        E        +  where 12 = len([{'text': 'Harbour logistics note 0 for the alpha berth
        E           schedule.', 'source': 'alpha-0', 'score': 0.01639, 'profile': ...}, ...])
    """
    out = S.search("harbour berth", profile="all", top_k=5)
    assert out["cross_profile"] is True
    assert set(out["profiles"]) == {"alpha", "bravo", "home"}
    # 3 profiles x 4 matching docs = 12 candidates; the caller asked for 5 and gets 5.
    assert len(out["passages"]) == 5
    assert out["candidates_considered"] == 12
    # The cut is reported, never silent.
    assert out["candidates_considered"] > len(out["passages"])


def test_cross_profile_results_are_ranked_not_in_profile_iteration_order(three_profiles):
    """F-7's second half: results came back in profile-iteration order with no `score` at all, so
    a caller could neither trust the order nor re-rank it. Asking three memories for their best 2
    must return the best-ranked passage from more than one memory — the old path returned the
    first profile's first two hits and nothing else.

    Asserting "some passage from bravo is present" would NOT guard this (bravo has 4 of the 12
    candidates); the assertion is on the exact profile MULTISET of the top 2.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py
    `_search_keyword_cross`, then reverted):
        passages = sorted(passages, key=lambda p: p.get("score") or 0.0, reverse=True)[:top_k]
      ->
        passages = passages[:top_k]
    Observed failure:
        E       AssertionError: top-2 came from ['alpha', 'alpha'] - that is profile iteration
        E       order, not relevance order
        E       assert 1 == 2
        E        +  where 1 = len({'alpha'})

    A SECOND mutation, dropping the per-profile `score` `_keyword_passages` now attaches (the
    other half of F-7: the old path emitted no score at all, so a caller could not re-rank),
    fails this test the same way plus `E KeyError: 'score'`.
    """
    out = S.search("harbour berth", profile="all", top_k=2)
    passages = out["passages"]
    assert len(passages) == 2
    profiles = sorted(p["profile"] for p in passages)
    assert len(set(profiles)) == 2, (
        f"top-2 came from {profiles} - that is profile iteration order, not relevance order")

    # Every passage carries a score a caller can re-rank on, and it is the exact reciprocal rank
    # of that passage within its OWN profile's keyword ranking.
    best = round(1.0 / (_RRF_K + 1), 5)
    assert [p["score"] for p in passages] == [best, best]
    assert [p["score"] for p in passages] == sorted((p["score"] for p in passages), reverse=True)

    # Deeper cut: the 4th-ranked hit of the first profile must NOT outrank the 1st of the last.
    deep = S.search("harbour berth", profile="all", top_k=6)["passages"]
    assert len(deep) == 6
    assert sorted(p["profile"] for p in deep) == ["alpha", "alpha", "bravo", "bravo",
                                                  "home", "home"], \
        "a global cut must take each memory's best before any memory's third-best"


def test_cross_profile_single_target_still_returns_top_k_in_rank_order(three_profiles):
    """STANDING RULE 4 — the single-profile case (the common one) is unchanged apart from now
    carrying `score`: it was already correct, and the global cut must not truncate it below the
    per-profile depth it used to return.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py
    `_search_keyword_cross`, then reverted):
        passages = sorted(passages, key=lambda p: p.get("score") or 0.0, reverse=True)[:top_k]
      ->
        passages = sorted(passages, key=lambda p: p.get("score") or 0.0, reverse=True)[:1]
    Observed failure:
        E       AssertionError: assert 1 == 4
        E        +  where 1 = len([{'text': 'Harbour logistics note 0 for the alpha berth
        E           schedule.', 'source': 'alpha-0', 'score': 0.01639, 'profile': 'alpha', ...}])
    """
    out = S.search("harbour berth", profile="alpha", top_k=5)
    assert out["profiles"] == ["alpha"]
    assert len(out["passages"]) == 4                    # all four alpha docs match; none dropped
    assert "candidates_considered" not in out           # nothing was cut, so nothing is reported
    assert {p["profile"] for p in out["passages"]} == {"alpha"}
    scores = [p["score"] for p in out["passages"]]
    assert scores == [round(1.0 / (_RRF_K + i + 1), 5) for i in range(4)]


# ── F-5 · `mentions` is document-level, and now says so ──────────────────────────────────────

_MENTION_DOC = (
    "Aspen weekly operations log, part one. " + ("Berth scheduling detail. " * 40) +
    "\n\nAspen weekly operations log, part two. The on-call pager this week is carried by "
    "Tom Okafor, who owns the escalation path."
)


def test_mentions_are_document_scoped_and_the_docstring_says_so(embedded_profile):
    """F-5. `mentions` reports the entities the passage's DOCUMENT is linked to, not the entities
    its own chunk names: the projection MERGEs on `doc_id`, so every chunk of a document inherits
    every one of that document's links.

    DECISION: fix the DOCSTRING, not the behaviour. Making `mentions` genuinely chunk-scoped
    means changing where the MENTIONS edge is written (canongraph/backends/kuzu_graph_store.py,
    owned elsewhere right now) AND acquiring a per-chunk mention signal that does not exist —
    document links are asserted by the ingester against the whole document, so chunk-scoping them
    would require alias/NER matching at projection time. That is a feature, not a docstring fix.
    It is also not free downstream: desktop/ui/search.js `buildMentions` renders nothing when the
    list is empty, so chunk-scoping today would silently strip the Mentions chip row - and its
    click-through to the graph - from most passages. So the capability is NARROWER THAN IT WAS
    ADVERTISED: `mentions` is a document-scoped topic hint, and it is not evidence that this
    particular passage supports a claim about the entity.

    This test pins both halves so the doc and the behaviour cannot drift apart again.

    DELIBERATE BREAK (verbatim mutation applied to canongraph/server.py `search`'s docstring,
    then reverted):
        Each passage carries `mentions` ({id, name, type}) - graph context, not just text. READ
        THE GRANULARITY BEFORE YOU RELY ON IT (finding F-5): `mentions` is DOCUMENT-level, not
        chunk-level.
      ->
        Each passage carries `mentions`: the graph entities that passage's chunk MENTIONS
        ({id, name, type}) - graph context, not just text.
    Observed failure:
        E       AssertionError: the search docstring must state the DOCUMENT-level granularity
        E       assert '`mentions` is DOCUMENT-level, not chunk-level' in 'Hybrid graph-aware
        E       search over ingested document passages. Fuses a VECTOR kNN ranking...'
    """
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Tom Okafor",
               "payload": {"properties": {"name": "Tom Okafor"}}}])
    S.ingest_document("aspen_ops", _MENTION_DOC, source="aspen_ops",
                      links=[{"entity_type": "person", "entity_key": "Tom Okafor"}])

    out = search("berth scheduling detail", top_k=5, detail=True)
    # The chunk that does NOT name Tom Okafor still reports him — that IS the behaviour.
    silent = [p for p in out["passages"]
              if p["source"] == "aspen_ops" and "Okafor" not in (p["text"] or "")]
    assert silent, "expected a chunk of the linked document that does not name the entity"
    assert [m["name"] for m in silent[0]["mentions"]] == ["Tom Okafor"]
    # ...and it says HOW it knows: a document-level link, with no span in this passage.
    assert [(m["source"], m["spans"]) for m in silent[0]["mentions"]] == [("link", [])]

    # Phase 1 added a chunk-level source (accepted evidence spans, tests/test_mentions.py) and
    # Phase 3a a second (linked: the chunk's own words, tests/test_linked_mentions.py); link
    # mentions stay document-level exactly as pinned above, and the docstring must say all three.
    doc = " ".join((search.__doc__ or "").split())
    assert "DOCUMENT-level links the document was ingested with" in doc, (
        "the search docstring must state that link mentions are DOCUMENT-level")
    assert "`evidence` — an accepted fact's span lies in this very passage" in doc
    assert "`linked` — this passage's own words name the entity" in doc
    assert "the graph entities that passage's chunk MENTIONS" not in doc, (
        "the old chunk-level claim is back in the docstring")


def test_the_default_reranks_when_a_cross_encoder_is_available(embedded_profile, monkeypatch):
    """Parity: the app always asked for rerank; agents over MCP got the fused order unless they
    knew to. `rerank=None` (the default) now means "rerank when available", and
    CG_RERANK_DEFAULT=off restores the old default.

    DELIBERATE-BREAK (applied, failed, restored): leaving `rerank` as None (falsy) in `search`
    — i.e. not resolving the default — returns an un-reranked response and fails the first assert."""
    for doc_id, text in _decoy_docs(6):
        S.ingest_document(doc_id, text, source=doc_id)
    ce = _KeywordCE(["platform"])
    monkeypatch.setattr(S, "_cross_encoder", lambda: ce)
    monkeypatch.setattr(S, "_rerank_available", lambda: True)
    assert search("platform review", top_k=3).get("reranked") is True
    monkeypatch.setenv("CG_RERANK_DEFAULT", "off")
    assert "reranked" not in search("platform review", top_k=3)
