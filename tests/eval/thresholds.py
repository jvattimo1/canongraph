"""Eval thresholds — the CI gate for CanonGraph retrieval + resolution (Fable #13).

These are set at the CURRENT measured baseline (see the values printed by
`.venv/bin/python -m tests.eval.eval`), rounded DOWN a little for CI stability, so
the gate passes NOW. They are deliberately honest.

#12 (HYBRID GRAPH-AWARE RETRIEVAL) landed: `search` now fuses a vector kNN ranking with a
lexical keyword ranking (SQLite FTS5 / Postgres tsvector) via Reciprocal Rank Fusion. That
lifted `search recall@1` from 0.182 to 0.727 (exact-term recall@1 from 0.200 to 0.800) with
NO regression to recall@5 (still 1.000, saturated on this 13-doc corpus). The recall@1 floor
is ratcheted UP from 0.15 to 0.63. The remaining recall@1 misses are model2vec vector NOISE
(a few hub docs the static embedder ranks #1 for many queries) that rank-based fusion can't
fully overcome — an honest property of the lightweight default embedder, not the fusion.

`resolve` (#10, first slice) SURFACES ranked near-match candidates on a miss, so typo/
abbreviation/suffix variants resolve — the hit-rate jumped from 0.300 to 1.000. The
fragmentation scenario UNIFIES its fragments with the #10 write-path `merge` tooling: 3
logical companies fragment into 6 stored, then 3 merges fold them back to 3 — duplicate rate
0.500 -> 0.000, ceiling locked at 0.00.

Direction:
  ">="  -> value must be at least the threshold (recall@5, recall@1, resolve hit-rate).
  "<="  -> value must be at most the threshold (duplicate rate).

RAISE these as later work lands:
  * #10 (real resolution)   -> raise `resolve hit-rate`; LOWER `duplicate rate`.
  * a stronger embedder / cross-encoder rerank -> raise `search recall@1` further.

Each PR that improves a metric should re-measure and tighten the corresponding
threshold so the ratchet only ever moves in the improving direction.
"""

# Measured baseline (embedded backend, model2vec + FTS5 hybrid), then rounded down for stability.
#
#   metric            measured   threshold   note
#   search recall@5    1.000       0.80      saturated with a 13-doc corpus at top-5;
#                                            the discriminating signal is recall@1.
#   search recall@1    0.727       0.63      #12 hybrid (vector + FTS5, RRF fusion): 8/11 docs
#                                            rank #1 (exact-term 4/5), up from 2/11 (exact 1/5).
#                                            Floored to 0.63 for CI margin. Was 0.15.
#   resolve hit-rate   1.000       0.90      #10 near-match candidates: every case/ws/typo/
#                                            suffix variant now surfaces its canonical (was
#                                            0.300, exact-only). Floored to 0.90 for margin.
#   duplicate rate     0.000       0.00      6 fragmented -> 3 merges -> 3 stored (== 3 logical).
#                                            The #10 write-path `merge` tooling folds the
#                                            fragments away (was 0.500 before the tooling landed).
# Component library (components P5), measured on the same embedded backend:
#
#   metric                      measured   threshold   note
#   component card recall@5      1.000       0.80      8 pull-in queries ("the search functionality
#                                                      I built on the aspen project", "databricks
#                                                      genie connection pattern") each find their
#                                                      capability CARD in the top-5, INCLUDING the
#                                                      confusable pairs (next-best-action vs churn
#                                                      scoring; Genie vs Salesforce). Floored to
#                                                      0.80 like search recall@5 (small corpus).
#   capability resolve hit-rate  1.000       0.85      7 user-shaped capability lookups (case,
#                                                      punctuation, shorthand "Hybrid search",
#                                                      suffix "Genie connector") each surface the
#                                                      canonical capability via exact match or the
#                                                      near-match candidates. Floored to 0.85.
# Resolution normalization (W4-14 part A), measured on the same embedded backend:
#
#   metric                       measured   threshold   note
#   person resolve hit-rate       1.000       0.90      8 "Last, First" / case variants each
#                                                       resolve EXACTLY (not merely as a fuzzy
#                                                       candidate) once `person` opts into the
#                                                       personal-name fold. Was 0.125 (only the
#                                                       case variant hit) before the fold. The
#                                                       companion `false_folds` count — comma-
#                                                       bearing ORGANIZATION names wrongly folded
#                                                       — is 0 and is asserted separately at 0.
#   confident reuse precision     0.833       0.80      precision of the `is_new_suggested=False`
#                                                       ("reuse this entity") decision at
#                                                       _RESOLVE_CONFIDENT_MIN = 0.85, over 35
#                                                       probes (12 exact, so 23 consult the
#                                                       threshold): 5 correct / 1 wrong.
#
# WHY _RESOLVE_CONFIDENT_MIN STAYS 0.85 — measured, from this eval's own `by_threshold` sweep
# (precision / confident-correct / confident-wrong / missed-reuse):
#     0.70  0.611  11  7  1      0.82  0.714   5  2  7
#     0.75  0.769  10  3  2      0.85  0.833   5  1  8   <- current
#     0.80  0.727   8  3  4      0.88  0.833   5  1  8
#                                0.90  0.800   4  1  9
#                                0.95  1.000   2  0  11
# 0.85 is the LOWEST point of the precision plateau: 0.88 buys nothing (identical counts) and
# 0.90 costs a correct suggestion for LOWER precision. Dropping to 0.80/0.75 triples the wrong
# suggestions (1 -> 3), and a wrong confident reuse is the expensive error — it points a fact at
# the wrong real-world thing, where a missed one only leaves a duplicate `merge` still folds.
# 0.95 reaches precision 1.000 but leaves 11 of 13 true reuses un-confident. So: unchanged, with
# numbers. Re-run `python -m tests.eval.eval` to reproduce the sweep.
# Write-path auto-resolve (Task 1), measured over SEQUENTIAL ingests with CG_AUTO_RESOLVE=on
# (the fold ships OFF by default — this scenario measures the gated path and produces the
# number that decides whether the default can ever flip):
#
#   metric                        measured   threshold   note
#   write-path dedup rate          0.680       0.65      17/25 true variants landed on their
#                                                        canonical (12 exact identity hits incl.
#                                                        every "Last, First" person variant via
#                                                        the personal-name fold; 5 correct
#                                                        confident folds). The 8 misses are the
#                                                        suffix/abbreviation band below the 0.85
#                                                        bar — they create duplicates `merge`
#                                                        still folds, by design (borderline
#                                                        creates, never merges).
#   answer-bearing recall@1         0.857       0.78      does the TOP passage CONTAIN the
#                                                        answer, not just rank first (Task 1,
#                                                        Vault Foundations). At 4 probes every
#                                                        floor was either brittle (one flake fails
#                                                        CI) or useless (a 50% relative regression
#                                                        still passed) — expanded to 14 probes (8
#                                                        single-hop entity facts, 6 multi-hop
#                                                        relationship facts) over the SAME
#                                                        tokens-to-answer corpus. 12/14 top-1
#                                                        passages carry the answer keys today; the
#                                                        2 misses ("who is on call for Project
#                                                        Aspen", "which organization owns Project
#                                                        Bluefin") rank the right DOCUMENT (search
#                                                        recall@5 is 1.000 on this corpus) but the
#                                                        top CHUNK is not the one that states the
#                                                        fact. Floored to 0.78 — one probe below
#                                                        the measured 0.857 (1/14 ≈ 0.071),
#                                                        rounded down to 2 decimals — so a single
#                                                        flake fails CI but nothing more can regress
#                                                        silently. This is the gate every later
#                                                        retrieval change (chunk IDs, vector store,
#                                                        chunker) is measured against.
#   write-path wrong-fold rate     0.029       0.03      EXACTLY ONE wrong fold in 35 probes:
#                                                        the adversarial negative "Session
#                                                        import pipeline" folds onto "Session
#                                                        export pipeline" (ratio ~0.93). This is
#                                                        the SAME single wrong call the
#                                                        confident-reuse sweep above records at
#                                                        the 0.85 bar (5 right / 1 wrong,
#                                                        precision 0.833) — the write path
#                                                        reproduces the read path's known error
#                                                        exactly, no new failure mode. The
#                                                        ceiling admits exactly this one known
#                                                        probe (test_eval pins WHICH probe, so a
#                                                        different wrong fold fails even at the
#                                                        same count). FLIPPING CG_AUTO_RESOLVE
#                                                        TO DEFAULT-ON REQUIRES DRIVING THIS TO
#                                                        0.00 — via identity-aware scoring or a
#                                                        recalibrated bar — not by widening this
#                                                        ceiling.
THRESHOLDS = {
    # CG 2.1 B1 — table questions ("total ARR by segment", "which month had the highest churn", …)
    # answered by SQLite over extracted tables, each result row cited to its cells. Measured 1.000
    # (7/7). A HARD floor, not a ratchet with margin: the path is deterministic end to end (no
    # model, no embedder in the loop), so one wrong number is a bug, not noise.
    "table answer accuracy": {"threshold": 1.00, "direction": ">="},
    "search recall@5": {"threshold": 0.80, "direction": ">="},
    "search recall@1": {"threshold": 0.63, "direction": ">="},
    "resolve hit-rate": {"threshold": 0.90, "direction": ">="},
    "duplicate rate": {"threshold": 0.00, "direction": "<="},
    "component card recall@5": {"threshold": 0.80, "direction": ">="},
    "capability resolve hit-rate": {"threshold": 0.85, "direction": ">="},
    "person resolve hit-rate": {"threshold": 0.90, "direction": ">="},
    "confident reuse precision": {"threshold": 0.80, "direction": ">="},
    "write-path dedup rate": {"threshold": 0.65, "direction": ">="},
    "write-path wrong-fold rate": {"threshold": 0.03, "direction": "<="},
    # answer-bearing recall@1: does the TOP passage CONTAIN the answer, not just rank first.
    # Measured 0.857 over 14 probes (8 single-hop, 6 multi-hop) before the graph prior; now 1.000.
    #
    # RAISED 0.78 -> 0.92 when the graph prior landed (2026-08-20). The old floor sat BELOW the
    # pre-prior baseline of 0.857, so losing the prior entirely — the whole graph signal silently
    # going inert — would have passed this gate untouched. A ratchet that cannot detect the removal
    # of the feature it was raised for is not a ratchet.
    #
    # ⚠️ DELIBERATELY 0.92 AND NOT 1.000. The prior fixes exactly the two probes that were failing,
    # and on a 14-probe corpus that saturates the metric; pinning 1.000 would make the gate hostage
    # to a single probe and would dress a two-example fit up as a guarantee. 0.92 sits above the
    # pre-prior 0.857 (so a regression fails) and below the saturated 1.000 (so the gate survives
    # one probe changing). The honest fix for both is a bigger corpus — see the roadmap.
    "answer-bearing recall@1": {"threshold": 0.92, "direction": ">="},
    # paraphrase recall@1 (Phase 3b, tests/eval/paraphrase.py): questions worded unlike their
    # documents, against vocabulary-sharing distractors — the corpus that separates embedders where
    # the original search corpus saturates. HYBRID recall@1 on the default embedder (model2vec +
    # the "title > heading path" document framing): measured 0.750 (21/28); 0.607 without the
    # framing. Floored to 0.70 (one query of margin). Vector-only recall is in the detail.
    "paraphrase recall@1": {"threshold": 0.70, "direction": ">="},
}


# --- tokens-to-answer benchmark (W1-2) ---------------------------------------------------
# The ratchet for tests/eval/tokens_to_answer.py, run by tests/eval/test_tokens_to_answer.py.
# Same convention as above: set at the CURRENT measured value with margin, so the gate passes
# NOW and only ever moves in the improving direction. Every metric is measured on the PRIMARY
# arm (`cg-search+graph`) except the last, which is a RATIO against the naive `full-dump` arm.
#
# The two cost metrics are UPPER bounds ("<="): retrieval must not get more expensive. The
# correctness rate and the savings ratio are LOWER bounds (">="): correctness must not drop and
# the advantage over dumping files must not shrink. Note the pairing is what makes the gate
# meaningful — a change that cut tokens by returning less context would break the correctness
# floor, and a change that raised correctness by returning everything would break the cost
# ceiling. Neither can be traded for the other.
#
#   metric                        measured   threshold   note
#   tta correctness                 1.000       0.95     fraction of the 21 questions whose
#                                                        retrieved context CONTAINS the answer
#                                                        grounding. Floored so one question may
#                                                        flip without a false CI failure.
#   tta median tokens             124.000     150.0      median context tokens to a correct
#                                                        answer (over correct answers only).
#   tta tokens per correct        140.524     170.0      total tokens spent on ALL questions /
#                                                        number correct; a failure is charged
#                                                        its full budget, so this cannot be
#                                                        gamed by answering cheaply and wrongly.
#   tta savings vs full-dump       26.451      22.0      full-dump tok/correct ÷ CanonGraph
#                                                        tok/correct. >1.0 = CanonGraph cheaper.
#                                                        Corpus-size dependent (full-dump grows
#                                                        linearly, retrieval does not), so this
#                                                        floor is specific to THIS fixture.
#   tta correctness @512 tokens     1.000       0.90     fraction grounded within a 512-token
#                                                        context budget — the point on the
#                                                        budget curve where the naive arms start
#                                                        failing (keyword-grep is 0.90 there,
#                                                        full-dump 0.00).
TOKENS_TO_ANSWER_THRESHOLDS = {
    "tta correctness": {"threshold": 0.95, "direction": ">="},
    "tta median tokens": {"threshold": 150.0, "direction": "<="},
    "tta tokens per correct": {"threshold": 170.0, "direction": "<="},
    "tta savings vs full-dump": {"threshold": 22.0, "direction": ">="},
    "tta correctness @512 tokens": {"threshold": 0.90, "direction": ">="},
}
