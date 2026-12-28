"""Eval harness for CanonGraph retrieval + resolution (Fable #13).

Measures the CURRENT baseline of `search` (semantic retrieval) and `resolve`
(entity resolution) on the embedded backend (SQLite + Kùzu + model2vec) so that
later work — hybrid retrieval (#12) and real resolution (#10) — can be quantified
against a fixed reference instead of guessed at.

Metrics
  * search recall@5  : fraction of queries whose known-relevant doc appears in the
                       top-5 `search` passages (LOWER bound; #12 should raise it).
  * resolve hit-rate : fraction of variant pairs that `resolve` maps to the existing
                       canonical entity (LOWER bound; #10 should raise it).
  * duplicate rate   : (stored - logical) / stored for the fragmentation scenario
                       (UPPER bound; #10 should lower it).
  * person resolve   : fraction of "Last, First" personal-name variants that resolve EXACTLY
                       (W4-14 part A's opt-in fold), plus a `false_folds` count that must be 0 —
                       comma-bearing ORGANIZATION names must never be reordered.
  * confident reuse  : precision of the `is_new_suggested=False` decision at
    precision          _RESOLVE_CONFIDENT_MIN, with a threshold sweep so that constant is
                       chosen from measurement rather than guessed.

Run standalone to print the scorecard:
    .venv/bin/python -m tests.eval.eval
The pytest wrapper in test_eval.py asserts each metric against tests/eval/thresholds.py.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from typing import Dict, List

from tests.eval import corpus, paraphrase, recall_correctness

TOP_K = 5


@dataclass
class MetricResult:
    name: str
    value: float
    detail: Dict


@contextlib.contextmanager
def _embedded_session(topology: str = "topologies/buyout-pe.yaml"):
    """Isolated embedded backend for one metric run.

    Sets CANONGRAPH_HOME + CG_DATA_DIR to fresh temp dirs so nothing touches the
    user's real profile, pins the embedded backend (SQLite + Kùzu, model2vec, no
    external services), and resets the server's cached singletons before AND after
    so no backend leaks in or out via test ordering. Deterministic and offline.
    `topology` picks the schema (the capability-resolve metric needs the default
    topology's `capability` entity type; the original metrics keep buyout-pe).
    """
    home = tempfile.mkdtemp(prefix="cg-eval-home-")
    data = tempfile.mkdtemp(prefix="cg-eval-data-")
    import canongraph.server as S

    saved = {k: os.environ.get(k) for k in
             ("CANONGRAPH_HOME", "CG_BACKEND", "CG_DATA_DIR", "CG_TOPOLOGY")}
    os.environ["CANONGRAPH_HOME"] = home
    os.environ["CG_BACKEND"] = "embedded"
    os.environ["CG_DATA_DIR"] = data
    os.environ["CG_TOPOLOGY"] = topology
    S._reset_backend()
    try:
        yield S
    finally:
        with contextlib.suppress(Exception):
            log, graph = S._backend()
            log.close()
            graph.close()
        S._reset_backend()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(data, ignore_errors=True)


# --- individual metrics ------------------------------------------------------

def eval_search_recall() -> MetricResult:
    """Ingest the document corpus, run each query, and score recall@5 by whether a
    top-5 passage's `source` (set to the doc_id at ingest) matches the known doc."""
    with _embedded_session() as S:
        for doc_id, text in corpus.DOCUMENTS:
            S.ingest_document(doc_id, text, source=doc_id)

        hits = hits_at_1 = 0
        exact_hits = exact_total = exact_hits_at_1 = 0
        per_query = []
        for q in corpus.SEARCH_QUERIES:
            res = S.search(q["query"], top_k=TOP_K)
            sources = [p.get("source") for p in res["passages"]]
            hit = q["relevant"] in sources
            hit_at_1 = bool(sources) and sources[0] == q["relevant"]
            rank = sources.index(q["relevant"]) + 1 if hit else None
            hits += int(hit)
            hits_at_1 += int(hit_at_1)
            if q["exact"]:
                exact_total += 1
                exact_hits += int(hit)
                exact_hits_at_1 += int(hit_at_1)
            per_query.append({"query": q["query"], "relevant": q["relevant"],
                              "exact": q["exact"], "hit": hit, "rank": rank,
                              "top_sources": sources})

    total = len(corpus.SEARCH_QUERIES)
    return MetricResult(
        name="search recall@5",
        value=hits / total,
        detail={"hits": hits, "total": total,
                "recall@1": hits_at_1 / total, "hits_at_1": hits_at_1,
                "exact_recall@5": (exact_hits / exact_total) if exact_total else None,
                "exact_recall@1": (exact_hits_at_1 / exact_total) if exact_total else None,
                "exact_hits": exact_hits, "exact_hits_at_1": exact_hits_at_1,
                "exact_total": exact_total, "per_query": per_query})


def eval_answer_bearing_recall() -> MetricResult:
    """Gate on whether the top passage CONTAINS the answer, not merely where it ranked.

    `eval_search_recall` only checks that the expected DOCUMENT appears in the top-k; it says
    nothing about whether the single top-ranked PASSAGE carries the fact a citation would need.
    Seeds the same tokens-to-answer (W1-2) corpus/graph `tokens_to_answer.build_workspace` uses
    (via the shared `corpus.tta_*` helpers, not a new seeder) under the default topology, since
    the multi-hop probes need `person`/`project`/`organization` entity types buyout-pe lacks."""
    with _embedded_session(topology="canongraph/default_topology.yaml") as S:
        S.ingest(corpus.tta_graph_events())
        for doc_id, text, links in corpus.tta_documents():
            S.ingest_document(doc_id, text, source=doc_id, links=links)
        detail = recall_correctness.score(lambda q, top_k=1: S.search(q, top_k=top_k))
    return MetricResult(name="answer-bearing recall@1", value=detail["value"], detail=detail)


def eval_relationship_recall() -> MetricResult:
    """Relationship recall (Phase 3a): answer-bearing recall over questions answerable ONLY by
    following a graph edge (corpus.REL_PROBES — see its comment for why the text arms cannot win
    them alone). Reported at @1 (the value) and @5, per probe, so the graph arm's effect on exactly
    the question shape it exists for is visible on its own rather than averaged into the 14
    answer-bearing probes. No threshold yet: this metric is new, and a floor is set from a
    measured baseline, never guessed."""
    with _embedded_session(topology="canongraph/default_topology.yaml") as S:
        S.ingest(corpus.tta_graph_events())
        for doc_id, text, links in corpus.tta_documents():
            S.ingest_document(doc_id, text, source=doc_id, links=links)
        for doc_id, text in corpus.REL_DOCUMENTS:
            S.ingest_document(doc_id, text, source=doc_id)
        per_probe, hits1, hits5 = [], 0, 0
        for probe in corpus.REL_PROBES:
            passages = S.search(probe["q"], top_k=5).get("passages") or []
            texts = [(p.get("text") or "").lower() for p in passages]
            ok = [all(k.lower() in t for k in probe["keys"]) for t in texts]
            at1 = bool(ok) and ok[0]
            at5 = any(ok)
            hits1 += int(at1)
            hits5 += int(at5)
            per_probe.append({"query": probe["q"], "at1": at1, "at5": at5,
                              "rank": ok.index(True) + 1 if at5 else None,
                              "top_sources": [p.get("source") for p in passages]})
    total = len(corpus.REL_PROBES)
    return MetricResult(name="relationship recall@1", value=hits1 / total,
                        detail={"hits_at_1": hits1, "hits_at_5": hits5, "total": total,
                                "recall@5": hits5 / total, "per_probe": per_probe})


def eval_resolve_hit_rate() -> MetricResult:
    """Ingest the canonical companies, then look up each variant via `resolve`.
    A HIT = resolve surfaces the canonical entity — either as an EXACT match (is_new False,
    id matches) OR among the ranked near-match `candidates` a miss now returns (#10). The
    `via` field records which path matched so the scorecard can show exact vs candidate."""
    with _embedded_session() as S:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": name,
                   "payload": {"properties": {"name": name}}}
                  for name in corpus.CANONICAL_COMPANIES])

        canonical_id = {}
        for name in corpus.CANONICAL_COMPANIES:
            canonical_id[name] = S.resolve(name, "company")["entity_id"]

        hits = 0
        per_pair = []
        for pair in corpus.VARIANT_PAIRS:
            r = S.resolve(pair["variant"], "company")
            want = canonical_id[pair["canonical"]]
            exact_hit = (r.get("is_new") is False) and (r.get("entity_id") == want)
            cand_ids = [c.get("id") for c in r.get("candidates") or []]
            cand_hit = want in cand_ids
            hit = exact_hit or cand_hit
            hits += int(hit)
            per_pair.append({"variant": pair["variant"], "canonical": pair["canonical"],
                             "kind": pair["kind"], "hit": hit,
                             "via": "exact" if exact_hit else ("candidate" if cand_hit else None),
                             "resolved_id": r.get("entity_id")})

    total = len(corpus.VARIANT_PAIRS)
    return MetricResult(
        name="resolve hit-rate",
        value=hits / total,
        detail={"hits": hits, "total": total, "per_pair": per_pair})


def eval_duplicate_rate() -> MetricResult:
    """Ingest variant company mentions (which fragment logical entities under naive exact-match
    resolution), then UNIFY each logical group's fragments with the write-path `merge` tooling
    (#10) and re-measure. duplicate_rate = (stored - logical)/stored; the merges should drive it
    toward 0. `stored_before`/`stored_entities` are the fragmented and post-merge counts."""
    def _company_count(S):
        return sum(1 for e in S._store().current_entities()
                   if e.get("entity_type") == "company")

    with _embedded_session() as S:
        events = []
        for group in corpus.DUPLICATE_MENTIONS:
            for mention in group:
                events.append({"kind": "entity", "entity_type": "company",
                               "entity_key": mention,
                               "payload": {"properties": {"name": mention}}})
        S.ingest(events)
        stored_before = _company_count(S)

        # Fold each logical group's fragments into its first mention (the canonical), using the
        # SAME merge tool an agent would call. Skip mentions that already resolve to the canonical
        # (case/whitespace variants collapse under normalization — no self-merge).
        merges = 0
        for group in corpus.DUPLICATE_MENTIONS:
            canonical = group[0]
            canon_id = S.resolve(canonical, "company")["entity_id"]
            for mention in group[1:]:
                mid = S.resolve(mention, "company")["entity_id"]
                if mid and mid != canon_id:
                    S.merge("company", canonical, mention)   # winner=canonical, loser=mention
                    merges += 1
        stored = _company_count(S)

    logical = corpus.LOGICAL_ENTITIES
    mentions = sum(len(g) for g in corpus.DUPLICATE_MENTIONS)
    duplicate_rate = (stored - logical) / stored if stored else 0.0
    return MetricResult(
        name="duplicate rate",
        value=duplicate_rate,
        detail={"logical_entities": logical, "distinct_mentions": mentions,
                "stored_before": stored_before, "merges_applied": merges,
                "stored_entities": stored,
                "fragmentation_ratio": (stored / logical) if logical else None,
                "extra_duplicates": stored - logical})


def eval_component_card_recall() -> MetricResult:
    """Component-library retrieval (components P5): ingest the capability CARDS and score the
    pull-in-shaped queries ("the search functionality I built on the aspen project") by whether
    the known card is in the top-5. Cards are the searchable surface of the component library —
    this measures the feature's core promise, including discrimination between deliberately
    confusable capabilities (next-best-action vs churn scoring)."""
    with _embedded_session() as S:
        for doc_id, text in corpus.COMPONENT_CARDS:
            S.ingest_document(doc_id, text, source=doc_id)

        hits = hits_at_1 = 0
        per_query = []
        for q in corpus.COMPONENT_QUERIES:
            res = S.search(q["query"], top_k=TOP_K)
            sources = [p.get("source") for p in res["passages"]]
            hit = q["relevant"] in sources
            hit_at_1 = bool(sources) and sources[0] == q["relevant"]
            hits += int(hit)
            hits_at_1 += int(hit_at_1)
            per_query.append({"query": q["query"], "relevant": q["relevant"],
                              "exact": q["exact"], "hit": hit,
                              "rank": sources.index(q["relevant"]) + 1 if hit else None,
                              "top_sources": sources})

    total = len(corpus.COMPONENT_QUERIES)
    return MetricResult(
        name="component card recall@5",
        value=hits / total,
        detail={"hits": hits, "total": total,
                "recall@1": hits_at_1 / total, "hits_at_1": hits_at_1,
                "per_query": per_query})


def eval_capability_resolve() -> MetricResult:
    """Capability name resolution (components P5): ingest the canonical capabilities under the
    DEFAULT topology, then resolve each user-shaped variant ("Hybrid search", "Genie
    connection"). A HIT = exact match OR the canonical appears among the near-match candidates
    — same contract as the company resolve metric. This is the dedup/pull-in entry point: the
    componentize and reuse skills judge candidates, but the candidates must first surface."""
    with _embedded_session(topology="canongraph/default_topology.yaml") as S:
        S.ingest([{"kind": "entity", "entity_type": "capability", "entity_key": name,
                   "payload": {"properties": {"name": name}}}
                  for name in corpus.CANONICAL_CAPABILITIES])
        canonical_id = {name: S.resolve(name, "capability")["entity_id"]
                        for name in corpus.CANONICAL_CAPABILITIES}

        hits = 0
        per_pair = []
        for pair in corpus.CAPABILITY_VARIANTS:
            r = S.resolve(pair["variant"], "capability")
            want = canonical_id[pair["canonical"]]
            exact_hit = (r.get("is_new") is False) and (r.get("entity_id") == want)
            cand_hit = want in [c.get("id") for c in r.get("candidates") or []]
            hit = exact_hit or cand_hit
            hits += int(hit)
            per_pair.append({"variant": pair["variant"], "canonical": pair["canonical"],
                             "kind": pair["kind"], "hit": hit,
                             "via": "exact" if exact_hit else ("candidate" if cand_hit else None)})

    total = len(corpus.CAPABILITY_VARIANTS)
    return MetricResult(
        name="capability resolve hit-rate",
        value=hits / total,
        detail={"hits": hits, "total": total, "per_pair": per_pair})


def eval_person_resolve() -> MetricResult:
    """Personal-name resolution (W4-14 part A): ingest canonical people under the DEFAULT
    topology (which opts `person` into the personal-name fold), then resolve each "Last, First"
    variant. A HIT here is deliberately the STRICT kind — an EXACT match (is_new False), not
    merely "the canonical showed up among the fuzzy candidates" — because the point of the fold
    is that these stop depending on a similarity threshold at all.

    The same run measures the false-positive class in `false_folds`: comma-bearing ORGANIZATION
    names (a type that does NOT opt in) must each stay their own entity, and their reversed
    spelling must resolve to nothing. Any non-zero `false_folds` is a fabricated identity and
    must fail the gate."""
    with _embedded_session(topology="canongraph/default_topology.yaml") as S:
        S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": name,
                   "payload": {"properties": {"name": name}}}
                  for name in corpus.CANONICAL_PEOPLE]
                 + [{"kind": "entity", "entity_type": "organization", "entity_key": name,
                     "payload": {"properties": {"name": name}}}
                    for name in corpus.COMMA_ORGANIZATIONS])
        canonical_id = {name: S.resolve(name, "person")["entity_id"]
                        for name in corpus.CANONICAL_PEOPLE}

        hits = 0
        per_pair = []
        for pair in corpus.PERSON_VARIANTS:
            r = S.resolve(pair["variant"], "person")
            want = canonical_id[pair["canonical"]]
            hit = (r.get("is_new") is False) and (r.get("entity_id") == want)
            hits += int(hit)
            per_pair.append({"variant": pair["variant"], "canonical": pair["canonical"],
                             "kind": pair["kind"], "hit": hit})

        # False-positive check: every comma-bearing organization keeps its OWN identity, and the
        # reordered spelling is a different (non-existent) entity.
        orgs = [e for e in S._store().current_entities() if e["entity_type"] == "organization"]
        false_folds = len(corpus.COMMA_ORGANIZATIONS) - len(orgs)
        for name in corpus.COMMA_ORGANIZATIONS:
            last, first = name.split(",", 1)
            if S.resolve(f"{first.strip()} {last.strip()}", "organization")["is_new"] is False:
                false_folds += 1

    total = len(corpus.PERSON_VARIANTS)
    return MetricResult(
        name="person resolve hit-rate",
        value=hits / total,
        detail={"hits": hits, "total": total, "false_folds": false_folds,
                "stored_organizations": len(orgs), "per_pair": per_pair})


def eval_confident_reuse_precision() -> MetricResult:
    """Precision of the `is_new_suggested=False` ("confidently reuse this entity") decision — the
    _RESOLVE_CONFIDENT_MIN gate. Measured, not guessed: POSITIVES are the company/capability/
    person variant pairs (a confident suggestion is CORRECT only if its top candidate is the right
    canonical); NEGATIVES are genuinely-new-but-similar names, where ANY confident suggestion is
    wrong. precision = correct_confident / all_confident.

    Asymmetric by design: a wrong confident reuse attaches a fact to the wrong real-world thing,
    while a missed one leaves a duplicate that `merge` still folds — so this metric gates the
    threshold's FLOOR. `by_threshold` re-scores the same recorded candidate lists at several
    thresholds so the choice is auditable from one run."""
    pools = {"organization": corpus.CANONICAL_COMPANIES,
             "capability": corpus.CANONICAL_CAPABILITIES,
             "person": corpus.CANONICAL_PEOPLE}
    # (query, entity_type, expected canonical name or None for "genuinely new")
    probes = ([(p["variant"], "organization", p["canonical"]) for p in corpus.VARIANT_PAIRS]
              + [(p["variant"], "capability", p["canonical"]) for p in corpus.CAPABILITY_VARIANTS]
              + [(p["variant"], "person", p["canonical"]) for p in corpus.PERSON_VARIANTS]
              + [(n["query"], n["pool"], None) for n in corpus.CONFIDENT_REUSE_NEGATIVES])

    records = []
    with _embedded_session(topology="canongraph/default_topology.yaml") as S:
        S.ingest([{"kind": "entity", "entity_type": etype, "entity_key": name,
                   "payload": {"properties": {"name": name}}}
                  for etype, names in pools.items() for name in names])
        canonical_id = {(etype, name): S.resolve(name, etype)["entity_id"]
                        for etype, names in pools.items() for name in names}
        for query, etype, want_name in probes:
            r = S.resolve(query, etype)
            cands = r.get("candidates") or []
            records.append({
                "query": query, "entity_type": etype, "expected": want_name,
                "exact": r.get("is_new") is False,
                "top_id": cands[0]["id"] if cands else None,
                "top_name": cands[0]["name"] if cands else None,
                "top_score": cands[0]["score"] if cands else 0.0,
                "want_id": canonical_id.get((etype, want_name)) if want_name else None})

    def _score(threshold: float) -> Dict:
        right = wrong = missed = 0
        for rec in records:
            if rec["exact"]:
                continue          # an exact match never consults the threshold
            confident = rec["top_id"] is not None and rec["top_score"] >= threshold
            if confident and rec["want_id"] and rec["top_id"] == rec["want_id"]:
                right += 1
            elif confident:
                wrong += 1        # wrong entity, or confidently reusing for a genuinely-new name
            elif rec["want_id"]:
                missed += 1
        return {"threshold": threshold, "confident_correct": right, "confident_wrong": wrong,
                "missed_reuse": missed,
                "precision": right / (right + wrong) if (right + wrong) else 1.0}

    from canongraph.server import _RESOLVE_CONFIDENT_MIN
    at_current = _score(_RESOLVE_CONFIDENT_MIN)
    return MetricResult(
        name="confident reuse precision",
        value=at_current["precision"],
        detail={**at_current, "exact_matches": sum(1 for r in records if r["exact"]),
                "probes": len(records),
                "by_threshold": [_score(t) for t in
                                 (0.70, 0.75, 0.80, 0.82, 0.85, 0.88, 0.90, 0.95)]})


def eval_ingest_auto_resolve() -> MetricResult:
    """Write-path auto-resolve (Task 1), measured the way capture actually happens: SEQUENTIAL
    ingests. Seed every canonical entity first (`force_new`, so seeding can't self-fold the
    deliberately-confusable pool), then ingest each variant — and each CONFIDENT_REUSE_NEGATIVE
    — in its OWN later batch with CG_AUTO_RESOLVE=on, and classify where each write landed by
    reading the log (`_prov.resolved_from` = a fold happened; the stored identity says where).

    Two numbers come out of one run:
      * write-path dedup rate  — fraction of true variants that landed on their canonical
        entity (exact identity hit OR correct confident fold) instead of minting a duplicate.
        This is the number that decides whether CG_AUTO_RESOLVE can default to `on`.
      * write-path wrong-fold rate — folds onto the WRONG entity, over ALL probes (variants +
        negatives). A wrong fold writes misattributed facts with only manual, lossy recovery,
        so the ceiling is a hard 0.00, not a ratchet.

    The existing resolve/duplicate metrics cannot see this path (they seed one batch into an
    empty store and call the read-only `resolve`), so this scenario ships WITH the feature."""
    pools = {"organization": corpus.CANONICAL_COMPANIES,
             "capability": corpus.CANONICAL_CAPABILITIES,
             "person": corpus.CANONICAL_PEOPLE}
    positives = ([(p["variant"], "organization", p["canonical"]) for p in corpus.VARIANT_PAIRS]
                 + [(p["variant"], "capability", p["canonical"])
                    for p in corpus.CAPABILITY_VARIANTS]
                 + [(p["variant"], "person", p["canonical"]) for p in corpus.PERSON_VARIANTS])
    negatives = [(n["query"], n["pool"]) for n in corpus.CONFIDENT_REUSE_NEGATIVES]

    saved_gate = os.environ.get("CG_AUTO_RESOLVE")
    os.environ["CG_AUTO_RESOLVE"] = "on"
    try:
        with _embedded_session(topology="canongraph/default_topology.yaml") as S:
            S.ingest([{"kind": "entity", "entity_type": etype, "entity_key": name,
                       "payload": {"properties": {"name": name}}}
                      for etype, names in pools.items() for name in names],
                     on_conflict="force_new")
            canonical_id = {(etype, name): S.resolve(name, etype)["entity_id"]
                            for etype, names in pools.items() for name in names}

            def _probe(query: str, etype: str):
                """Ingest one variant in its own batch; return (folded, landed_entity_id)."""
                S.ingest([{"kind": "entity", "entity_type": etype, "entity_key": query,
                           "payload": {"properties": {"name": query}}}])
                ev = S._store().read_events()[-1]
                folded = ((ev["payload"].get("_prov") or {}).get("resolved_from")) is not None
                landed_name = ev["payload"]["properties"]["name"]
                return folded, S.resolve(landed_name, etype)["entity_id"]

            per_probe = []
            deduped = wrong = 0
            for query, etype, want in positives:
                folded, landed = _probe(query, etype)
                want_id = canonical_id[(etype, want)]
                if landed == want_id:
                    deduped += 1
                    outcome = "folded" if folded else "exact"
                elif folded:
                    wrong += 1
                    outcome = "wrong_fold"
                else:
                    outcome = "duplicate"
                per_probe.append({"query": query, "entity_type": etype, "expected": want,
                                  "outcome": outcome})
            for query, etype in negatives:
                folded, _landed = _probe(query, etype)
                if folded:
                    wrong += 1
                per_probe.append({"query": query, "entity_type": etype, "expected": None,
                                  "outcome": "wrong_fold" if folded else "created"})
    finally:
        if saved_gate is None:
            os.environ.pop("CG_AUTO_RESOLVE", None)
        else:
            os.environ["CG_AUTO_RESOLVE"] = saved_gate

    total = len(positives) + len(negatives)
    return MetricResult(
        name="write-path dedup rate",
        value=deduped / len(positives),
        detail={"deduped": deduped, "positives": len(positives),
                "wrong_folds": wrong, "probes": total,
                "wrong_fold_rate": wrong / total,
                "by_outcome": {o: sum(1 for p in per_probe if p["outcome"] == o)
                               for o in ("exact", "folded", "duplicate", "wrong_fold",
                                         "created")},
                "per_probe": per_probe})


def eval_paraphrase_recall() -> MetricResult:
    """Paraphrased questions against vocabulary-sharing distractors (tests/eval/paraphrase.py) —
    the corpus that separates embedders, where the original search corpus saturates. Reports
    HYBRID recall@1 as the value and vector-only recall in the detail, so the embedder's own
    quality is visible even where fusion rescues it."""
    from canongraph.embed import embed_query
    with _embedded_session() as S:
        src = {}
        for doc_id, title, text in paraphrase.DOCUMENTS:
            S.ingest_document(doc_id, text, source=title)
            src[title] = doc_id
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="cg-eval-md-"))
        saved_roots = os.environ.get("CG_INGEST_ROOTS")
        os.environ["CG_INGEST_ROOTS"] = tmp
        try:
            for doc_id, fname, body in paraphrase.MARKDOWN_FILES:
                path = os.path.join(tmp, fname)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(body)
                res = S.ingest_file(path, doc_id=doc_id)
                src[res.get("source") or fname] = doc_id
                src[fname] = doc_id
                src[doc_id] = doc_id
        finally:
            if saved_roots is None:
                os.environ.pop("CG_INGEST_ROOTS", None)
            else:
                os.environ["CG_INGEST_ROOTS"] = saved_roots
            shutil.rmtree(tmp, ignore_errors=True)

        def vector_fn(q, k):
            return S._graph().vector_search(embed_query(S._embedder(), [q])[0], k)

        detail = paraphrase.score(lambda q, top_k=5: S.search(q, top_k=top_k), vector_fn, src,
                                  k=TOP_K)
    return MetricResult(name="paraphrase recall@1", value=detail["hybrid@1"], detail=detail)


def eval_table_answers() -> MetricResult:
    """CG 2.1 B1: numeric/aggregate questions over tables that stay tables. Each question must come
    back from `search` as a `table_result` whose first row equals the expected values (SQLite
    computed them) AND cites the expected source cell. Deterministic — no model anywhere."""
    import tempfile as _tf
    folder = _tf.mkdtemp(prefix="cg-eval-tables-")
    saved = os.environ.get("CG_INGEST_ROOTS")
    os.environ["CG_INGEST_ROOTS"] = folder
    try:
        name, text = corpus.TABLE_CSV
        with open(os.path.join(folder, name), "w") as fh:
            fh.write(text)
        from openpyxl import Workbook
        wb = Workbook()
        wb.remove(wb.active)
        for sheet, header, rows in corpus.TABLE_XLSX[1]:
            ws = wb.create_sheet(sheet)
            ws.append(header)
            for r in rows:
                ws.append(list(r))
        wb.save(os.path.join(folder, corpus.TABLE_XLSX[0]))
        per_q = []
        with _embedded_session(topology="topologies/universal.yaml") as S:
            S.ingest_file(os.path.join(folder, corpus.TABLE_CSV[0]))
            S.ingest_file(os.path.join(folder, corpus.TABLE_XLSX[0]))
            for item in corpus.TABLE_QUESTIONS:
                tr = S.search(item["q"]).get("table_result")
                got = tr["rows"][0]["values"] if tr and tr.get("rows") else None
                ok = got is not None and len(got) == len(item["expect"]) and all(
                    (abs(float(g) - float(e)) < 1e-6 if isinstance(e, (int, float)) else g == e)
                    for g, e in zip(got, item["expect"]))
                cited = bool(tr) and any(c.get("raw") == item["cites"]
                                         for c in tr["rows"][0]["citations"])
                per_q.append({"q": item["q"], "expected": item["expect"], "got": got,
                              "correct": ok, "cited": cited,
                              "sql": tr and tr.get("sql"), "answer": tr and tr.get("answer")})
    finally:
        if saved is None:
            os.environ.pop("CG_INGEST_ROOTS", None)
        else:
            os.environ["CG_INGEST_ROOTS"] = saved
        shutil.rmtree(folder, ignore_errors=True)
    n = len(per_q)
    good = sum(1 for p in per_q if p["correct"] and p["cited"])
    return MetricResult(name="table answer accuracy", value=good / n,
                        detail={"correct": good, "total": n, "per_question": per_q})


def run_all() -> List[MetricResult]:
    """Run every metric. Search is executed once; recall@5 (primary gate) and
    recall@1 (has headroom for #12 to raise) are derived from the same run so the
    corpus is ingested and queried only once."""
    search = eval_search_recall()
    recall_at_1 = MetricResult(
        name="search recall@1",
        value=search.detail["recall@1"],
        detail={"hits_at_1": search.detail["hits_at_1"], "total": search.detail["total"],
                "exact_recall@1": search.detail["exact_recall@1"]})
    auto = eval_ingest_auto_resolve()
    wrong_fold = MetricResult(
        name="write-path wrong-fold rate",
        value=auto.detail["wrong_fold_rate"],
        detail={"wrong_folds": auto.detail["wrong_folds"], "probes": auto.detail["probes"]})
    return [search, recall_at_1, eval_resolve_hit_rate(), eval_duplicate_rate(),
            eval_component_card_recall(), eval_capability_resolve(),
            eval_person_resolve(), eval_confident_reuse_precision(),
            auto, wrong_fold, eval_answer_bearing_recall(), eval_paraphrase_recall(), eval_relationship_recall(),
            eval_table_answers()]


# --- scorecard ---------------------------------------------------------------

def format_scorecard(results: List[MetricResult], thresholds=None) -> str:
    """Human-readable scorecard: metric, value, threshold, direction, pass/fail."""
    from tests.eval import thresholds as T
    th = thresholds or T.THRESHOLDS
    lines = []
    lines.append("=" * 72)
    lines.append("CanonGraph retrieval + resolution eval — baseline scorecard")
    lines.append("=" * 72)
    lines.append(f"{'metric':<20}{'value':>8}{'threshold':>12}{'dir':>6}{'result':>10}")
    lines.append("-" * 72)
    all_pass = True
    for r in results:
        spec = th.get(r.name, {})
        thr = spec.get("threshold")
        direction = spec.get("direction", ">=")
        if thr is None:
            status = "n/a"
        else:
            ok = r.value >= thr if direction == ">=" else r.value <= thr
            all_pass = all_pass and ok
            status = "PASS" if ok else "FAIL"
        thr_s = "-" if thr is None else f"{thr:.3f}"
        lines.append(f"{r.name:<20}{r.value:>8.3f}{thr_s:>12}{direction:>6}{status:>10}")
    lines.append("-" * 72)

    # A little extra colour that informs #10 / #12.
    for r in results:
        if r.name == "search recall@5":
            ex = r.detail.get("exact_recall@5")
            ex1 = r.detail.get("exact_recall@1")
            if ex is not None:
                lines.append(f"  search: {r.detail['hits']}/{r.detail['total']} in top-5; "
                             f"recall@1 = {r.detail['recall@1']:.3f}; exact-term "
                             f"recall@5={ex:.3f} recall@1={ex1:.3f} "
                             f"<- #12 hybrid (vector + FTS5/tsvector, RRF fusion) landed")
        if r.name == "paraphrase recall@1":
            d = r.detail
            lines.append(f"  paraphrase ({d['total']} q): hybrid @1={d['hybrid@1']:.3f} "
                         f"@{TOP_K}={d[f'hybrid@{TOP_K}']:.3f}; vector-only "
                         f"@1={d['vector@1']:.3f} @{TOP_K}={d[f'vector@{TOP_K}']:.3f}")
        if r.name == "answer-bearing recall@1":
            miss = [p["query"] for p in r.detail["per_probe"] if not p["answer_present"]]
            lines.append(f"  answer-bearing: {r.detail['hits']}/{r.detail['scored']} top-1 "
                         f"passages carry the answer; misses = {miss or 'none'}")
        if r.name == "relationship recall@1":
            lines.append(f"  relationship: @1 {r.detail['hits_at_1']}/{r.detail['total']}, "
                         f"@5 {r.detail['hits_at_5']}/{r.detail['total']} (edge-only questions)")
            for p in r.detail["per_probe"]:
                lines.append(f"    rank={p['rank']!s:>4}  {p['query']}")
        if r.name == "resolve hit-rate":
            misses = [p for p in r.detail["per_pair"] if not p["hit"]]
            kinds = sorted({p["kind"] for p in misses})
            lines.append(f"  resolve: {r.detail['hits']}/{r.detail['total']} hit; "
                         f"missing variant kinds = {kinds or 'none'} "
                         f"<- gap #10 (real resolution) should close")
        if r.name == "person resolve hit-rate":
            lines.append(f"  person: {r.detail['hits']}/{r.detail['total']} resolve EXACTLY "
                         f"(the opt-in 'Last, First' fold); "
                         f"false folds on comma-bearing org names = {r.detail['false_folds']} "
                         f"({r.detail['stored_organizations']} orgs kept distinct)")
        if r.name == "confident reuse precision":
            lines.append(f"  confident: {r.detail['confident_correct']} correct / "
                         f"{r.detail['confident_wrong']} wrong reuse suggestions at "
                         f"threshold {r.detail['threshold']:.2f} "
                         f"({r.detail['missed_reuse']} true reuses left un-confident, "
                         f"{r.detail['exact_matches']}/{r.detail['probes']} needed no threshold)")
            lines.append("            threshold sweep (precision / correct / wrong / missed):")
            for row in r.detail["by_threshold"]:
                lines.append(f"              {row['threshold']:.2f}  "
                             f"{row['precision']:.3f}  {row['confident_correct']:>3}  "
                             f"{row['confident_wrong']:>3}  {row['missed_reuse']:>3}")
        if r.name == "duplicate rate":
            lines.append(f"  duplicate: {r.detail['logical_entities']} logical entities "
                         f"fragmented into {r.detail['stored_before']} stored, then "
                         f"{r.detail['merges_applied']} merges unified them to "
                         f"{r.detail['stored_entities']} "
                         f"(ratio {r.detail['fragmentation_ratio']:.2f}) "
                         f"<- #10 merge tooling closes this")
    lines.append("=" * 72)
    lines.append("Thresholds are the current measured baseline (rounded down for CI "
                 "stability). They are LOWER bounds for recall/hit-rate and an UPPER "
                 "bound for duplicate rate. Raise them as #10 / #12 land.")
    lines.append("OVERALL: " + ("PASS" if all_pass else "FAIL"))
    return "\n".join(lines)


def main():
    results = run_all()
    print(format_scorecard(results))


if __name__ == "__main__":
    main()
