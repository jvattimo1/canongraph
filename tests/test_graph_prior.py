"""Graph structure as a ranking signal.

`search` called itself "Hybrid graph-aware search" while nothing from the graph reached the
ranking. The two answer-bearing misses on the eval corpus were BOTH relationship questions the
graph could already answer — `who is on call for Project Aspen` and `which organization owns
Project Bluefin`.

MEASURED, reproducing the gate-1 prototype: answer-bearing recall@1 0.857 -> 1.000.

⚠️ That 1.000 is NOT evidence of generalisation. 14 probes; fixing two saturates the metric, and
`w` is a constant fitted to those two examples. It is evidence the MECHANISM is real and the data
was already present. `test_the_provisional_weight_is_documented_as_provisional` exists so that
caveat cannot quietly become a claim.

These tests pin the properties that make the signal SAFE to leave on by default — it fails closed,
it is bounded, and it cannot invert itself — rather than the score it happens to produce.
"""
import pytest

from canongraph import graph_prior


def _ent(eid, name, etype="person"):
    return {"entity_id": eid, "entity_type": etype, "properties": {"name": name}}


def _rel(a, b, key="works_on"):
    return {"rel_key": key, "from_entity_id": a, "to_entity_id": b}


ENTITIES = [
    _ent("e:dana", "Dana Reyes", "person"),
    _ent("e:bluefin", "Project Bluefin", "project"),
    _ent("e:ridgeline", "Ridgeline Analytics", "organization"),
    _ent("e:marcus", "Marcus Villalobos", "person"),
]
RELS = [
    _rel("e:dana", "e:bluefin", "works_on"),
    _rel("e:ridgeline", "e:bluefin", "owns"),
    _rel("e:marcus", "e:bluefin", "works_on"),
]
TYPE_KEYS = ["person", "project", "organization"]


# ── the property that makes it safe to ship on by default ─────────────────────────────────────

def test_a_query_naming_nothing_known_leaves_ranking_completely_untouched():
    """FAILS CLOSED. This is the property the whole design rests on: the prior can only ever fire
    when the query literally names an entity the memory holds. A query about something unknown
    produces no seeds, no scores, and `apply_prior` returns the SAME list object.

    Identity, not equality — an accidental rebuild-and-resort of an unscored list would be a silent
    reordering of results for every query that does not mention a known entity, i.e. most of them.

    DELIBERATE-BREAK (applied, failed, restored): removing the `if not scores` early return in
    `apply_prior` and letting it re-sort unconditionally fails the identity assertion.
    """
    fused = [{"chunk_id": "c1", "score": 0.02}, {"chunk_id": "c2", "score": 0.01}]
    scores = graph_prior.graph_scores("what is the airspeed of a swallow", {}, ENTITIES, RELS,
                                      TYPE_KEYS)
    assert scores == {}
    assert graph_prior.apply_prior(fused, scores) is fused


def test_the_boost_is_bounded_so_a_name_dropping_chunk_cannot_win():
    """A chunk that mentions eight entities must not outrank the chunk that answers the question
    simply for mentioning more things. Normalising by the pool's own maximum bounds every boost at
    (1+w), so the prior can break near-ties and cannot overturn a decisive text match.

    This is the exact failure the C4 recency bug produced from the other direction: an unbounded
    cardinal multiplier applied to ordinal RRF scores pushed the one correct document out of the
    top 5 entirely.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `/ peak` normalisation lets the
    hub chunk's raw count multiply the score and it overtakes the answer — this fails.
    """
    mentions = {
        "answer": [{"id": "e:ridgeline"}, {"id": "e:bluefin"}],
        "hub": [{"id": "e:dana"}, {"id": "e:marcus"}, {"id": "e:bluefin"},
                {"id": "e:ridgeline"}, {"id": "e:dana"}],
    }
    scores = graph_prior.graph_scores("which organization owns Project Bluefin", mentions,
                                      ENTITIES, RELS, TYPE_KEYS)
    # The hub genuinely scores higher on raw graph overlap...
    assert scores["hub"] >= scores["answer"]
    # ...but a decisive text lead must survive it.
    fused = [{"chunk_id": "answer", "score": 0.020}, {"chunk_id": "hub", "score": 0.019}]
    out = graph_prior.apply_prior(fused, scores, weight=0.1)
    assert out[0]["chunk_id"] == "answer", "a bounded prior overturned a decisive text match"
    for p in out:
        base = 0.020 if p["chunk_id"] == "answer" else 0.019
        assert p["score"] <= base * 1.1 + 1e-9, "boost exceeded the (1+w) bound"


def test_a_type_cue_narrows_expansion_to_what_the_question_asks_for():
    """`which ORGANIZATION owns Project Bluefin` must reach Ridgeline, not every neighbour of the
    project. Without the cue, expansion returns Dana and Marcus too and the signal is diluted by
    the people who merely work on it.

    DELIBERATE-BREAK (applied, failed, restored): ignoring `cues` in `expand_one_hop` admits the
    two people and fails the exclusion assertions.
    """
    seeds = graph_prior.seeds_for_query("which organization owns Project Bluefin", ENTITIES)
    assert seeds == {"e:bluefin"}
    # "Project Bluefin" is a NAME — the word "project" inside it must not cue type `project`,
    # or expansion widens to sibling projects and dilutes the very signal the cue exists to sharpen.
    cues = graph_prior.type_cues("which organization owns Project Bluefin", TYPE_KEYS,
                                 seed_names=["Project Bluefin"])
    assert cues == {"organization"}
    types = {e["entity_id"]: e["entity_type"] for e in ENTITIES}
    hop = graph_prior.expand_one_hop(seeds, RELS, types, cues)
    assert hop == {"e:ridgeline"}


def test_who_cues_person_without_the_word_person_appearing():
    """`who is on call for Project Aspen` names no type at all. The interrogative table is what
    makes it work, and it is deliberately three entries — this is not NLP and must not grow into
    it.

    DELIBERATE-BREAK (applied, failed, restored): emptying `_INTERROGATIVE_TYPES` fails this.
    """
    assert graph_prior.type_cues("who is on call for Project Bluefin", TYPE_KEYS,
                                 seed_names=["Project Bluefin"]) == {"person"}


def test_expansion_is_undirected_because_edge_direction_is_a_topology_accident():
    """`owns` is stored organization -> project while the question asks project -> organization.
    Requiring the caller's phrasing to match the stored direction would make retrieval quality
    depend on how whoever authored the topology happened to name the relationship — the
    per-topology fragility this phase exists to remove.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `b in seeds` branch in
    `expand_one_hop` (following edges forward only) fails this — Ridgeline becomes unreachable.
    """
    types = {e["entity_id"]: e["entity_type"] for e in ENTITIES}
    hop = graph_prior.expand_one_hop({"e:bluefin"}, RELS, types, {"organization"})
    assert "e:ridgeline" in hop, "an inbound edge was invisible to expansion"


def test_a_short_entity_name_does_not_seed_on_incidental_substrings():
    """Substring matching against arbitrary prose is noisy for very short names: a two-letter
    entity would seed on "said" or "chain". The 3-character floor is what stops the signal firing
    on words that merely contain a name."""
    ents = ENTITIES + [_ent("e:ai", "AI", "topic")]
    assert "e:ai" not in graph_prior.seeds_for_query("what did they say about the chain", ents)


def test_zero_weight_disables_the_signal_entirely(monkeypatch):
    """An operator must be able to turn this off without a rebuild — it is a ranking change, and
    ranking changes deserve an off switch."""
    monkeypatch.setenv("CG_GRAPH_PRIOR_W", "0")
    assert graph_prior.prior_weight() == 0.0
    fused = [{"chunk_id": "c1", "score": 0.02}]
    assert graph_prior.apply_prior(fused, {"c1": 5.0}) is fused


def test_a_malformed_weight_falls_back_rather_than_silently_disabling(monkeypatch):
    """A typo in an env var must not quietly change retrieval quality. Falling back to the default
    is loud-by-behaviour (results stay good); falling back to 0 would be silent degradation.

    DELIBERATE-BREAK (applied, failed, restored): returning 0.0 from the except branch fails this.
    """
    monkeypatch.setenv("CG_GRAPH_PRIOR_W", "not-a-number")
    assert graph_prior.prior_weight() == graph_prior._DEFAULT_W
    monkeypatch.setenv("CG_GRAPH_PRIOR_W", "-3")
    assert graph_prior.prior_weight() == graph_prior._DEFAULT_W


def test_a_boosted_passage_says_why_it_moved():
    """Grounding is not only about documents. A passage whose rank changed because of graph
    structure carries `graph_score`, for the same reason a reranked passage keeps `rrf_score`: a
    result the user cannot account for is a result they cannot trust."""
    mentions = {"c1": [{"id": "e:ridgeline"}], "c2": []}
    scores = graph_prior.graph_scores("which organization owns Project Bluefin", mentions,
                                      ENTITIES, RELS, TYPE_KEYS)
    out = graph_prior.apply_prior([{"chunk_id": "c1", "score": 0.01},
                                   {"chunk_id": "c2", "score": 0.02}], scores, weight=0.1)
    boosted = [p for p in out if p["chunk_id"] == "c1"][0]
    untouched = [p for p in out if p["chunk_id"] == "c2"][0]
    assert "graph_score" in boosted
    assert "graph_score" not in untouched, "an unscored passage claims a graph score"


def test_the_provisional_weight_is_documented_as_provisional():
    """⚠️ A DOCUMENTATION GUARD, on purpose.

    `w = 0.1` was fitted to two probes on a 14-probe corpus, and 1.000 there means the metric
    saturated — not that the signal generalises. This session has already produced two conclusions
    drawn from measurements that could not have shown otherwise (the reranking tautology, and a
    "27x faster" number from an 8-passage batch). The caveat is the most load-bearing sentence in
    the module, so it gets a test rather than trusting that nobody deletes it.
    """
    doc = (graph_prior.__doc__ or "").lower()
    assert "not evidence of generalization" in doc
    assert "fitted to" in doc and "examples" in doc
    # The shipped gain must be stated as the honest 0.857 -> 0.929, not the saturated headline.
    assert "0.929" in doc, "the docstring no longer states the gain that actually ships"
    # 0.05, not the prototype's 0.1: the extra 0.05 buys the fourteenth probe on a saturated
    # 14-probe metric and charges +26% tokens on every query, dropping correctness@512 below 1.0.
    assert graph_prior._DEFAULT_W == 0.05
