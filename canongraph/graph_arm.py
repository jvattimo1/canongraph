"""The graph arm: a third ranked list for `search`, built by walking the graph from the query.

    query ──link──▶ seed entities ──1–2 hops over relationships──▶ reached entities
          ──mention table──▶ the chunks that name them ──score──▶ ranked chunk list ──RRF──▶

WHY A THIRD RRF LIST NOW, WHEN graph_prior.py ARGUED AGAINST ONE. The prior's argument was made
when mentions came only from document links: every chunk of a linked document carried the same
entities, so an arm could only rank DOCUMENTS, and one RRF slot (≈1/61) could not lift a document
over a decisive text match. Linked mentions (canongraph/linker.py) make mentions chunk-precise, so
the arm can now surface the one chunk that names the NEIGHBOUR — a passage the text arms have no
reason to rank, because it never names the entity the question asked about. That is exactly the
relationship-question shape (tests/eval/corpus.py REL_PROBES), and it is a candidate-GENERATION
job, which is what an RRF list is for; a multiplicative prior can only reorder what the text arms
already found. The prior is kept or dropped on measurement (see server.search and the eval).

SCORING — every factor is structural, none is fitted:

  entity weight w(e) =  HOP_WEIGHT[hop]            seed 0.5, one hop 1.0, two hops 0.35
                      × CUE_BOOST if e's type is cued by the query ("which organization…",
                                                    "who…" -> person; graph_prior.type_cues)
                      × 1/log2(2 + degree(e))      for hops ≥ 1: a hub reached through one edge
                                                    among fifty says less than a leaf does
                      × 1/len(candidates)          for a seed whose name was ambiguous

  chunk score = Σ_e w(e) × SOURCE_WEIGHT[mention source]  /  sqrt(#entities the chunk mentions)

Seeds weigh LESS than one hop on purpose: a chunk that names the queried entity is already found by
the text arms (the query contains its name); the arm's unique contribution is the neighbour's own
chunk. But not much less — in a chain question ("the org that owns the project Dana works on") the
seed's chunk IS the first link. Measured, not fitted to one probe (relationship@1 / answer-bearing@1
/ tokens-to-answer median tokens and tok-per-correct on the primary arm):

    seed weight   rel@1   ab@1    tta median   tta tok/correct
    0.25          1/7    14/14      151           176.4        <- breaks two tta ceilings
    0.5           1/7    14/14      134           156.3        <- chosen: tta exactly at baseline
    1.0           0/7    14/14      134           156.3        <- the seed drowns the neighbour
(Requiring a type cue before the arm runs at all was also measured: no better than 0.5 alone.)
The sqrt normalisation keeps a hub chunk that name-drops every entity in the neighbourhood from
outranking the chunk actually about the neighbour — the same failure `graph_prior.apply_prior`
normalises against. Mention sources: an accepted evidence span (1.0) and a linked name in the
chunk's own words (0.9) are chunk-precise; a caller's document link (0.5) is document-level.

BOUNDED. Fan-out is capped per expanded node (lowest-degree neighbours first — the specific ones —
then by id, so it is deterministic), the second hop is only taken from the first hop's cued
entities when the query has a type cue (otherwise from all of them, capped), and the chunk list is
cut to the fusion pool. FAILS CLOSED: a query naming no known entity yields an empty list, and an
empty RRF list contributes nothing — the fused order is exactly the two-arm order.
"""
from __future__ import annotations

import math
import os
from typing import Dict, List, Optional, Sequence, Set, Tuple

from . import graph_prior, linker

HOP_WEIGHT = {0: 0.5, 1: 1.0, 2: 0.35}
CUE_BOOST = 2.0
# "coref" (2.1, canongraph/coref.py): the chunk REFERS to the entity ("the company") without
# naming it — chunk-precise but inferred by a rule, so below a name and above a document link.
SOURCE_WEIGHT = {"evidence": 1.0, "linked": 0.9, "coref": 0.6, "link": 0.5}
MAX_FANOUT = 25          # neighbours kept per expanded entity
# 2.1 round 2: an entity only the engine TENTATIVELY wrote (canongraph/autonomy/trust.py) is used,
# but counts for half — a structural discount, not a fitted one: it is in the graph on one
# unconfirmed source, so a chunk reached through it is a weaker lead than one reached through a
# confirmed fact. Everything else weighs 1.
TRUST_WEIGHT = {"tentative": 0.5}
MAX_REACHED = 200        # entities scored in total
DEFAULT_HOPS = 2


def enabled() -> bool:
    """`CG_GRAPH_ARM` (default on). `off`/`0`/`false` disables the arm — for measurement, and as
    the escape hatch if it ever misbehaves on someone's corpus."""
    return (os.getenv("CG_GRAPH_ARM") or "on").strip().lower() not in ("off", "0", "false", "no")


def _hops() -> int:
    try:
        h = int(os.getenv("CG_GRAPH_ARM_HOPS") or DEFAULT_HOPS)
    except ValueError:
        h = DEFAULT_HOPS
    return 1 if h < 1 else min(h, 2)


def seeds_for(query: str, d: linker.Dictionary) -> Tuple[Dict[str, float], List[linker.Match]]:
    """`({entity_id: seed weight}, matches)` — the entities the query names, each ambiguous
    name's weight split across its candidates."""
    matches = linker.link_query(query, d)
    seeds: Dict[str, float] = {}
    for m in matches:
        share = 1.0 / len(m.entity_ids)
        for eid in m.entity_ids:
            seeds[eid] = max(seeds.get(eid, 0.0), share)
    return seeds, matches


def _neighbours(store, frontier: Sequence[str]) -> Tuple[Dict[str, Set[str]], Dict[str, int]]:
    """({entity: its neighbours}, {entity: degree}) for `frontier` and its neighbours, from the
    materialized relationship table. Undirected — `owns` points org->project while the question
    asks project->org (graph_prior.expand_one_hop explains why direction must not matter)."""
    adj: Dict[str, Set[str]] = {}
    for r in store.relationships_with_endpoints(set(frontier)) if frontier else []:
        a, b = r.get("from_entity_id"), r.get("to_entity_id")
        if a and b and a != b:
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
    return adj, {e: len(n) for e, n in adj.items()}


def _degrees(store, ids) -> Dict[str, int]:
    ids = list(ids)
    out: Dict[str, int] = {e: 0 for e in ids}
    for i in range(0, len(ids), 400):
        batch = ids[i:i + 400]
        marks = ",".join(["%s"] * len(batch))
        for r in store.query(
                f"SELECT from_entity_id AS a, to_entity_id AS b FROM relationship "
                f"WHERE from_entity_id IN ({marks}) OR to_entity_id IN ({marks})",
                tuple(batch) + tuple(batch)):
            for k in (r["a"], r["b"]):
                if k in out:
                    out[k] += 1
    return out


def reach(store, seeds: Dict[str, float], types: Dict[str, str], cues: Set[str],
          hops: int, trust_of=None) -> Dict[str, Tuple[int, float]]:
    """`{entity_id: (hop, weight)}` for the seeds and everything within `hops`. `trust_of`
    (entity id -> trust state or None) discounts tentative entities by TRUST_WEIGHT."""
    def tw(e):
        return TRUST_WEIGHT.get(trust_of(e), 1.0) if trust_of else 1.0
    reached: Dict[str, Tuple[int, float]] = {e: (0, HOP_WEIGHT[0] * w * tw(e))
                                             for e, w in seeds.items()}
    frontier = sorted(seeds)
    for hop in range(1, hops + 1):
        if not frontier or len(reached) >= MAX_REACHED:
            break
        adj, _ = _neighbours(store, frontier)
        cand: Set[str] = set()
        for e in frontier:
            cand |= adj.get(e, set())
        cand -= set(reached)
        if not cand:
            break
        deg = _degrees(store, cand)
        nxt: List[str] = []
        for e in frontier:
            ns = sorted((n for n in adj.get(e, ()) if n in cand), key=lambda n: (deg.get(n, 0), n))
            for n in ns[:MAX_FANOUT]:
                if n in reached or len(reached) >= MAX_REACHED:
                    continue
                w = HOP_WEIGHT[hop] / math.log2(2 + deg.get(n, 0)) * tw(n)
                if cues and types.get(n) in cues:
                    w *= CUE_BOOST
                reached[n] = (hop, w)
                nxt.append(n)
        # The second hop walks on from the entities the question is reaching FOR when it says what
        # that is; otherwise from everything the first hop reached.
        cued = [e for e in nxt if types.get(e) in cues] if cues else []
        frontier = sorted(cued or nxt)
    return reached


def _mentions_of(store, entity_ids) -> List[Dict]:
    ids = list(entity_ids)
    out: List[Dict] = []
    for i in range(0, len(ids), 400):
        batch = ids[i:i + 400]
        marks = ",".join(["%s"] * len(batch))
        out += store.query(
            f"SELECT chunk_id, entity_id, doc_id, source FROM mention "
            f"WHERE entity_id IN ({marks}) ORDER BY chunk_id, entity_id, source", tuple(batch))
    return out


def _chunk_entity_counts(store, chunk_ids) -> Dict[str, int]:
    ids = list(chunk_ids)
    out: Dict[str, int] = {}
    for i in range(0, len(ids), 400):
        batch = ids[i:i + 400]
        marks = ",".join(["%s"] * len(batch))
        for r in store.query(
                f"SELECT chunk_id, COUNT(DISTINCT entity_id) AS n FROM mention "
                f"WHERE chunk_id IN ({marks}) GROUP BY chunk_id", tuple(batch)):
            out[r["chunk_id"]] = int(r["n"] or 0)
    return out


def rank(store, query: str, d: linker.Dictionary, type_keys, limit: int,
         hops: Optional[int] = None, trust_of=None) -> Tuple[List[Dict], Dict]:
    """The arm's ranked list: `[{chunk_id, doc_id, graph_arm_score, via: [entity ids]}]`, best
    first, cut to `limit`; plus a small `info` dict for the response (`seeds`, `reached`)."""
    seeds, matches = seeds_for(query, d)
    info: Dict = {"seeds": sorted(seeds), "reached": 0}
    if not seeds:
        return [], info
    types = dict(d.types)
    cues = graph_prior.type_cues(query, type_keys, [m.surface for m in matches])
    reached = reach(store, seeds, types, cues, _hops() if hops is None else hops, trust_of)
    info["reached"] = len(reached)
    rows = _mentions_of(store, reached)
    if not rows:
        return [], info
    counts = _chunk_entity_counts(store, {r["chunk_id"] for r in rows})
    score: Dict[str, float] = {}
    best_src: Dict[Tuple[str, str], float] = {}
    doc_of: Dict[str, str] = {}
    for r in rows:
        key = (r["chunk_id"], r["entity_id"])
        best_src[key] = max(best_src.get(key, 0.0), SOURCE_WEIGHT.get(r["source"], 0.5))
        doc_of[r["chunk_id"]] = r["doc_id"]
    via: Dict[str, List[Tuple[float, str]]] = {}
    for (cid, eid), sw in best_src.items():
        w = reached[eid][1] * sw
        score[cid] = score.get(cid, 0.0) + w
        via.setdefault(cid, []).append((w, eid))
    for cid in score:
        score[cid] /= math.sqrt(max(1, counts.get(cid, 1)))
    order = sorted(score, key=lambda c: (-score[c], c))[:limit]
    return ([{"chunk_id": c, "doc_id": doc_of.get(c), "graph_arm_score": round(score[c], 5),
              "via": [e for _w, e in sorted(via[c], key=lambda t: (-t[0], t[1]))]}
             for c in order], info)
