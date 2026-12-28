"""Graph structure as a ranking signal — the missing third leg of retrieval.

WHAT WAS WRONG. `search`'s own summary line called itself "Hybrid graph-aware search". It was
hybrid. It was NOT graph-aware: nothing from the graph entered the ranking. The graph was touched
exactly once per search, AFTER fusion, to annotate the surviving passages with `chunk_mentions`.

The gate-1 retrieval review measured the cost of that. The only two answer-bearing misses on the
eval corpus are `who is on call for Project Aspen` and `which organization owns Project Bluefin` —
BOTH relationship questions. The graph holds both answers. The ranking never asked.

    configuration                              answer-bearing recall@1
    shipped, 2 text arms                       0.857  (12/14)
    + graph as a 3rd RRF arm                   0.929  (13/14)
    + graph as a graded PRIOR, w=0.05          0.929  (13/14)   <- SHIPPED
    + graph as a graded PRIOR, w=0.1           1.000  (14/14)   <- rejected, see _DEFAULT_W

═══ WHY A PRIOR AND NOT A THIRD RRF ARM — the architectural point ═══

A third arm fixes only ONE of the two misses, and `_RRF_K` is irrelevant to that (swept
K ∈ {1,5,10,20,60}; 0.929 at every value). The reason is structural: **RRF discards confidence.**
An arm contributes 1/(k+rank+1) whether it is certain or guessing. "This chunk mentions the queried
entity AND its typed neighbour" is a far stronger claim than "this chunk ranked 3rd", and RRF
flattens it to ~1.6% of a score.

So the fusion has two slots — an ORDINAL one (RRF arms) and a CARDINAL one (multiplicative priors)
— and the system had them backwards: its weakest signal (recency) sat in the cardinal slot where it
dominated, and its strongest available signal (graph structure) would naturally have gone in the
ordinal slot where it cannot matter. Recency in the cardinal slot is what caused C4, where the one
correct 400-day document fell out of the top 5 entirely.

This module is the cardinal slot used correctly, and the difference from recency is that the
weight is expressed RELATIVE TO THE RRF GRADIENT: across a pool of 20 the whole span from best to
worst RRF score is ~30% (1/61 -> 1/80). A prior bounded at 1+w with w=0.1 can therefore reorder
near-ties, which is the intent, and cannot overturn a decisive text match, which recency could.

═══ NO LLM, ANYWHERE ═══

Seeding is substring matching; the type cue is a set intersection; expansion is one hop over edges
already in the log. That is deliberate and it is the LazyGraphRAG North Star: the engine never
calls a model at index time, and all linguistic reasoning happens at query time in the caller's own
model. It also means this works identically whether the caller is Claude Code, the app, or the
bundled spotter — none of them are involved.

IT FAILS CLOSED. A query naming no known entity produces no seeds, every score is 0, and the whole
signal is inert — `apply_prior` returns the fused list untouched. That property is what makes it
safe to leave on by default, and it is tested.

⚠️ ═══ THE HONEST STATUS OF THE NUMBERS ═══

The gate-1 review is explicit and it is worth repeating rather than burying: **1.000 on 14 probes
is NOT evidence of generalization.** Fixing two probes saturates the metric. `w` is a constant
fitted to those examples, and the eval corpus's own docstring warns against exactly this kind of
tuning. What the numbers ARE evidence of: the mechanism is real, and the data needed was already
present and already being fetched.

That caveat is why this ships at w=0.05 rather than the prototype's 0.1 — and why the retrieval
gain is stated as **0.857 -> 0.929**, one relationship question the text arms could never answer,
rather than the headline 1.000. The last probe was available and was declined; see `_DEFAULT_W`
for the token cost it carried.

`w` is provisional, env-tunable (`CG_GRAPH_PRIOR_W`), and settable to 0 to disable. The 29-doc
eval corpus remains the real blocker on knowing what the right value is — see the roadmap.

UPDATE (Phase 3a): linked mentions (canongraph/linker.py) made mentions chunk-precise, and the
graph arm (canongraph/graph_arm.py) now does candidate generation from the graph. The prior was
re-measured beside the arm rather than assumed: on the eval corpus the prior still earns its place
(answer-bearing recall@1 14/14 with it, 12/14 without, arm on in both), so it stays at w=0.05.

⚠️ HISTORICAL LIMIT (gate-1 F-5, closed by linked mentions): `chunk_mentions` was effectively document-scoped, so both
chunks of one document receive the same graph score. The signal lifts whole documents rather than
discriminating between their chunks. Chunk-scoped mentions would make it genuinely
chunk-discriminating; until then, the prior is a document-level hint wearing a chunk-level API.
"""
from __future__ import annotations

import os
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set

# A chunk mentioning a TYPED NEIGHBOUR of the queried entity is much stronger evidence than one
# merely mentioning the entity itself — the neighbour is what the question is reaching for. 3:1 is
# the ratio the gate-1 prototype measured; it is not a tuned optimum, just a clear separation.
_NEIGHBOUR_WEIGHT = 3.0
_SEED_WEIGHT = 1.0

# Default prior strength. Bounded: the maximum boost any chunk can receive is (1 + w).
#
# ⚠️ 0.05, NOT the 0.1 THE GATE-1 PROTOTYPE RECOMMENDED — and the disagreement is the point.
# That prototype measured recall in isolation. Measured against BOTH corpora there is a real
# trade, because promoting a passage for its graph neighbours also promotes a LONGER passage:
#
#     w      recall@1   corr@512   median tok   tok/correct   savings vs full-dump
#     0        0.857      1.000        124         139.5           26.6x
#     0.05     0.929      1.000        134         156.3           23.8x     <- chosen
#     0.10     1.000      0.952        151         176.4           21.1x
#     0.20     1.000      0.952        151         194.5           19.1x
#
# 0.1 buys the fourteenth probe and charges +26% tokens on EVERY query for it, and it drops
# `correctness @512 tokens` below 1.0 — one question stops fitting a 512-token context budget.
# On a 14-probe corpus the step from 0.929 to 1.000 is ONE example, and the eval's own docstring
# warns against tuning to it; the token cost is systematic and paid forever. Token efficiency is
# not a side metric here, it is a product claim.
#
# So: take the gain the mechanism actually demonstrates (0.857 -> 0.929, a relationship question
# the text arms could never answer), decline to buy the saturated last probe, and revisit once the
# corpus is big enough for 1.000 to mean something. Every pre-existing eval threshold passes at
# 0.05; at 0.1 three of them regress.
_DEFAULT_W = 0.05

# Interrogative -> entity type. Deliberately TINY. This is not NLP and must not grow into it: three
# entries that carry real signal, and anything more ambitious belongs in the caller's model, not in
# the engine. `who is on call for Project Aspen` is the probe that motivates it — without the cue,
# expansion returns every neighbour of the project rather than the people.
_INTERROGATIVE_TYPES = {
    "who": "person",
    "whom": "person",
    "whose": "person",
}

_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> Set[str]:
    return set(_TOKEN.findall((text or "").lower()))


def seeds_for_query(query: str, entities: Sequence[Dict]) -> Set[str]:
    """Entity ids whose canonical name appears in the query. Substring, lowercased, LLM-free.

    Substring rather than token equality so "Project Bluefin" matches inside a longer question, and
    so multi-word names work without a tokenizer that knows about them.

    ⚠️ THIS IS THE WEAKEST LINK, and it is worth naming: a query that refers to an entity without
    spelling it ("who runs the freight company") produces no seed and the signal goes inert. That
    is a miss, not a wrong answer — the fail-closed property holds — but it caps how much this can
    ever do. Query-side NER would raise the ceiling; it is a follow-up, NOT a prerequisite, because
    the measured 0.857 -> 1.000 was achieved with exactly this substring match."""
    q = (query or "").lower()
    if not q:
        return set()
    out = set()
    for e in entities:
        name = ((e.get("properties") or {}).get("name") or "").strip().lower()
        # 3 chars: below that, substring matching against arbitrary prose produces noise rather
        # than seeds ("AI" would match "said", "chain").
        if len(name) >= 3 and name in q:
            out.add(e.get("entity_id"))
    return {s for s in out if s}


def type_cues(query: str, type_keys: Iterable[str],
              seed_names: Iterable[str] = ()) -> Set[str]:
    """Entity types the query is reaching for — from its own tokens, plus the interrogatives.

    `which organization owns Project Bluefin` cues `organization` directly; `who is on call for
    Project Aspen` cues `person` only via the interrogative table. Empty means "no cue", which
    widens expansion to all neighbours rather than narrowing it to none — an absent cue must not
    silently delete the signal.

    ⚠️ TOKENS BELONGING TO A MATCHED ENTITY NAME ARE NOT CUES. "Project Bluefin" is a NAME; the
    word "project" inside it says nothing about what the question is reaching FOR. Without this,
    every query naming that entity also cued type `project`, widening expansion to sibling projects
    and diluting the signal with exactly the neighbours the cue was meant to exclude. Caught by a
    test, not by reading the code — the naive version looks obviously correct."""
    toks = _tokens(query)
    for name in seed_names:
        toks -= _tokens(name)
    cues = {k for k in type_keys if k and k.lower() in toks}
    cues |= {t for word, t in _INTERROGATIVE_TYPES.items() if word in _tokens(query)}
    return cues


def expand_one_hop(seeds: Set[str], relationships: Sequence[Dict],
                   entity_types: Dict[str, str], cues: Set[str]) -> Set[str]:
    """Neighbours of the seeds, filtered to the cued types when there is a cue.

    Undirected on purpose: `owns` points organization -> project, while the question asks
    project -> organization. Requiring the caller's phrasing to match the edge's stored direction
    would make the signal depend on how whoever wrote the topology happened to name the
    relationship, which is precisely the per-topology fragility this whole phase exists to remove."""
    if not seeds:
        return set()
    out = set()
    for r in relationships:
        a, b = r.get("from_entity_id"), r.get("to_entity_id")
        if a in seeds and b:
            out.add(b)
        if b in seeds and a:
            out.add(a)
    out -= seeds
    if cues:
        out = {e for e in out if entity_types.get(e) in cues}
    return out


def graph_scores(query: str, mentions: Dict[str, List[Dict]], entities: Sequence[Dict],
                 relationships: Sequence[Dict], type_keys: Iterable[str]) -> Dict[str, float]:
    """{chunk_id: unnormalised graph score}. All zeros when the query names nothing known.

    `mentions` is the map `search` already builds — no extra graph read is required for this
    signal, which is why it costs effectively nothing to compute."""
    seeds = seeds_for_query(query, entities)
    if not seeds:
        return {}
    entity_types = {e.get("entity_id"): e.get("entity_type") for e in entities}
    seed_names = [(e.get("properties") or {}).get("name") or ""
                  for e in entities if e.get("entity_id") in seeds]
    cues = type_cues(query, type_keys, seed_names)
    neighbours = expand_one_hop(seeds, relationships, entity_types, cues)

    scores: Dict[str, float] = {}
    for chunk_id, ms in (mentions or {}).items():
        ids = {m.get("id") for m in (ms or [])}
        if not ids:
            continue
        s = (_NEIGHBOUR_WEIGHT * len(ids & neighbours)) + (_SEED_WEIGHT * len(ids & seeds))
        if s > 0:
            scores[chunk_id] = s
    return scores


def prior_weight() -> float:
    """`CG_GRAPH_PRIOR_W`, defaulting to 0.1. Set to 0 to disable the signal entirely.

    Provisional by construction — see the module docstring. A malformed value falls back to the
    default rather than disabling the prior, because a typo in an env var should not silently
    change retrieval quality."""
    raw = os.getenv("CG_GRAPH_PRIOR_W")
    if raw is None or not raw.strip():
        return _DEFAULT_W
    try:
        w = float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_W
    return w if w >= 0 else _DEFAULT_W


def apply_prior(fused: List[Dict], scores: Dict[str, float],
                weight: Optional[float] = None) -> List[Dict]:
    """Apply the graph prior to an already-fused list and re-sort. Returns a NEW list.

    `fused[cid] *= 1 + w * (g[cid] / max(g))` — normalised by the pool's own maximum so the boost
    is bounded at (1+w) no matter how many entities a chunk happens to mention. An unnormalised
    count would let a hub chunk that name-drops eight entities outrank the chunk that answers the
    question, which is the failure mode a "more mentions is better" score walks straight into.

    Each touched passage carries `graph_score` so a caller can see WHY it moved — the same
    reasoning that makes `rrf_score` survive reranking. Grounding is not only about documents.

    Returns `fused` unchanged when there is no signal, which is the common case and the fail-closed
    path."""
    if not scores or not fused:
        return fused
    w = prior_weight() if weight is None else weight
    if w <= 0:
        return fused
    peak = max(scores.values())
    if peak <= 0:
        return fused

    out = []
    for p in fused:
        cid = p.get("chunk_id")
        g = scores.get(cid, 0.0)
        if g > 0:
            q = dict(p)
            q["graph_score"] = round(g, 5)
            q["score"] = round(float(p.get("score") or 0.0) * (1.0 + w * (g / peak)), 8)
            out.append(q)
        else:
            out.append(p)
    out.sort(key=lambda r: r.get("score") or 0.0, reverse=True)
    return out
