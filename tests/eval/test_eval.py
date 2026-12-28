"""Pytest wrapper for the CanonGraph retrieval + resolution eval (Fable #13).

This is the CI gate. It runs the full eval once on the embedded backend and asserts
each metric against tests/eval/thresholds.py — LOWER bounds for recall / hit-rate,
an UPPER bound for duplicate rate. Thresholds sit at the CURRENT measured baseline
(rounded down for stability); they will be RAISED as #10 (real resolution) and #12
(hybrid retrieval) land. See thresholds.py for the direction of each ratchet.

The scorecard is printed (visible under `pytest -s` / on failure) so a regression
shows exactly which metric slipped and by how much.
"""

import pytest

from tests.eval import eval as harness
from tests.eval.thresholds import THRESHOLDS


@pytest.fixture(scope="module")
def results():
    """Run the whole eval once for the module (ingest + embed is the slow part)."""
    res = harness.run_all()
    print("\n" + harness.format_scorecard(res))
    return {r.name: r for r in res}


@pytest.mark.parametrize("metric", list(THRESHOLDS))
def test_metric_meets_baseline(results, metric):
    spec = THRESHOLDS[metric]
    assert metric in results, f"eval produced no result for {metric!r}"
    value = results[metric].value
    thr, direction = spec["threshold"], spec["direction"]
    if direction == ">=":
        assert value >= thr, (
            f"{metric} regressed: {value:.3f} < baseline {thr:.3f}. Retrieval/resolution "
            f"quality dropped below the recorded floor.")
    else:
        assert value <= thr, (
            f"{metric} regressed: {value:.3f} > baseline {thr:.3f}. Duplicate/fragmentation "
            f"rate rose above the recorded ceiling.")


def test_search_recall_details(results):
    """Sanity-check the search metric's shape so the scorecard's exact-term split
    (the #12 signal) can't silently go missing."""
    d = results["search recall@5"].detail
    assert d["total"] == 11 and d["exact_total"] == 5
    assert 0.0 <= d["recall@1"] <= 1.0


def test_personal_name_fold_never_folds_comma_bearing_org_names(results):
    """The false-positive gate for the opt-in personal-name fold (W4-14 part A). A MISSED fold
    is a duplicate; a WRONG one fabricates an identity ("Acme, Inc." becoming "Inc. Acme"), so
    this is a hard zero, not a ratchet: every comma-bearing ORGANIZATION name must keep its own
    entity and must not resolve under its reversed spelling."""
    d = results["person resolve hit-rate"].detail
    assert d["false_folds"] == 0, (
        f"{d['false_folds']} comma-bearing organization name(s) were folded — the personal-name "
        f"fold must stay opt-in per entity type and never reorder an org name")
    assert all(p["hit"] for p in d["per_pair"] if p["kind"] == "reorder"), (
        "every 'Last, First' variant must resolve EXACTLY, not merely as a fuzzy candidate")


def test_write_path_wrong_folds_are_only_the_known_probe(results):
    """The wrong-fold ceiling (0.03) admits EXACTLY the one known adversarial probe — "Session
    import pipeline" folding onto "Session export pipeline", the same single wrong call the
    confident-reuse sweep records at the 0.85 bar. Pinning WHICH probe (not just the count)
    means a DIFFERENT wrong fold fails this gate even if the total stays at one. Driving this
    set to empty is the flip criterion for CG_AUTO_RESOLVE defaulting to on."""
    d = results["write-path dedup rate"].detail
    wrong = [p["query"] for p in d["per_probe"] if p["outcome"] == "wrong_fold"]
    assert set(wrong) <= {"Session import pipeline"}, (
        f"NEW wrong confident fold(s) appeared on the write path: {sorted(set(wrong))} — a "
        f"wrong fold writes misattributed facts with only manual, lossy recovery; do not "
        f"widen the ceiling, fix the scoring")


def test_write_path_person_variants_land_exact(results):
    """Every "Last, First" person variant must land on its canonical via the EXACT identity
    path (the opt-in personal-name fold), never via a fuzzy confident fold — identity-level
    normalization beats similarity scoring wherever it applies."""
    d = results["write-path dedup rate"].detail
    person = [p for p in d["per_probe"] if p["entity_type"] == "person" and p["expected"]]
    assert person and all(p["outcome"] == "exact" for p in person)


def test_confident_reuse_threshold_is_at_its_precision_plateau(results):
    """Pins the measured justification for _RESOLVE_CONFIDENT_MIN = 0.85 (see thresholds.py):
    lowering it materially increases WRONG confident-reuse suggestions, and raising it buys no
    precision. If this fails, re-measure and move the threshold with the numbers — don't guess."""
    from canongraph.server import _RESOLVE_CONFIDENT_MIN
    sweep = {row["threshold"]: row for row in results["confident reuse precision"].detail["by_threshold"]}
    assert _RESOLVE_CONFIDENT_MIN == 0.85
    assert sweep[0.85]["precision"] >= sweep[0.80]["precision"]
    assert sweep[0.85]["precision"] >= sweep[0.90]["precision"]
    # ...and it is the LOWEST threshold on that plateau (0.88 adds nothing).
    assert sweep[0.88]["confident_correct"] <= sweep[0.85]["confident_correct"]


def test_answer_bearing_recall_is_gated(results):
    """Rank position is not correctness: a passage can rank #1 and not contain the answer.
    Citations rest on the passage TEXT, so gate on the text."""
    r = results["answer-bearing recall@1"]
    assert 0.0 <= r.value <= 1.0
    assert r.detail["scored"] > 0
    for probe in r.detail["per_probe"]:
        assert "answer_present" in probe


def test_resolve_variant_kinds(results):
    """Document resolve behaviour per variant kind AFTER #10 (near-match candidates):
    case/whitespace variants resolve EXACTly (normalize handles them); typo and suffix variants
    now resolve as ranked CANDIDATES on a miss. All four kinds hit; case/whitespace via the
    exact path, typo/suffix via the candidate path."""
    pairs = results["resolve hit-rate"].detail["per_pair"]
    by_kind = {}
    for p in pairs:
        by_kind.setdefault(p["kind"], []).append(p)
    assert all(p["via"] == "exact" for p in by_kind["case"]), "case variants match exactly"
    assert all(p["via"] == "exact" for p in by_kind["whitespace"]), "whitespace variants match exactly"
    # #10 near-match: typos/suffixes no longer fragment — they surface as candidates.
    assert all(p["hit"] for p in by_kind["typo"]), "typo variants now surface as candidates"
    assert all(p["hit"] for p in by_kind["suffix"]), "suffix variants now surface as candidates"
    assert all(p["via"] == "candidate" for p in by_kind["typo"]), "typos hit via candidates, not exact"
    assert all(p["via"] == "candidate" for p in by_kind["suffix"]), "suffixes hit via candidates"


def test_table_questions_are_answered_by_sqlite_with_cell_citations(results):
    """CG 2.1 B1: at least five table questions, each answered exactly and cited.

    DELIBERATE-BREAK (applied, failed, restored): making nlq's argmax ORDER BY always DESC turned
    "which month had the lowest churn" into 2026-03 and this test named the question."""
    d = results["table answer accuracy"].detail
    assert d["total"] >= 5
    bad = [p for p in d["per_question"] if not (p["correct"] and p["cited"])]
    assert not bad, bad
