"""cg196 — the disagreements miner is bounded, and a worker is recycled by what it really holds.

On 3 Dec 2026 a new project of large workbooks sent `conflicts.detect.compare_all` through every
pair of values of a few huge groups: the extract worker held 56 GB for hours, and because the Mac
had swapped most of it out its RESIDENT size read 1.2 GB, so the recycle limit never fired.
Invented claims only."""
import pytest

from canongraph import bgworker, sysmem
from canongraph.conflicts import detect as D


def _claim(i, entity="e1", aspect="status"):
    return {"entity_id": entity, "aspect": aspect, "doc_id": f"d{i:05d}", "char_start": 0,
            "source_kind": "text", "value_text": f"v{i}", "vtype": "text", "value": f"v{i}", "scope": {}}


def test_a_small_group_is_compared_in_full_and_nothing_is_left_out():
    ps = D.pairs([_claim(i) for i in range(6)])
    assert len(ps) == 15
    assert D.CAPPED == {"groups_skipped": 0, "groups_cut": 0, "claims_left_out": 0, "pairs_cut": 0}


def test_a_group_of_hundreds_of_claims_is_cut_to_the_first_eighty_and_counted():
    ps = D.pairs([_claim(i) for i in range(500)] + [_claim(i, entity="e2") for i in range(3)])
    assert len(ps) == 80 * 79 // 2 + 3
    assert D.CAPPED["groups_cut"] == 1 and D.CAPPED["claims_left_out"] == 420
    assert {a["doc_id"] for a, _b in ps if a["entity_id"] == "e1"} <= {f"d{i:05d}" for i in range(80)}
    # the next call starts its counts again
    D.pairs([_claim(i) for i in range(3)])
    assert D.CAPPED["groups_cut"] == 0 and D.CAPPED["claims_left_out"] == 0


def test_a_group_of_thousands_is_a_column_of_data_and_is_not_compared(monkeypatch):
    monkeypatch.setattr(D, "MAX_GROUP_RAW", 200)
    ps = D.pairs([_claim(i) for i in range(201)] + [_claim(i, entity="e2") for i in range(4)])
    assert len(ps) == 6 and all(a["entity_id"] == "e2" for a, _b in ps)
    assert D.CAPPED["groups_skipped"] == 1 and D.CAPPED["claims_left_out"] == 201


def test_one_build_hands_on_a_bounded_number_of_pairs(monkeypatch):
    monkeypatch.setattr(D, "MAX_PAIRS", 100)
    ps = D.pairs([_claim(i, entity=f"e{g}") for g in range(40) for i in range(5)])   # 40 groups x 10 pairs
    assert len(ps) == 100 and D.CAPPED["pairs_cut"] == 1


def test_the_bounds_are_far_above_any_real_disagreement():
    assert D.MAX_GROUP_CLAIMS >= 40 and D.MAX_GROUP_RAW >= 500 and D.MAX_PAIRS >= 100_000 and D.MAX_RIVALS >= 20


def test_a_claim_with_thousands_of_rivals_is_not_looked_through(monkeypatch):
    """`_disputed_updates` keeps at most MAX_RIVALS same-period rivals of one claim."""
    monkeypatch.setattr(D, "MAX_RIVALS", 3)
    monkeypatch.setattr(D, "_interval", lambda c: (1, 2))
    seen = []
    monkeypatch.setattr(D, "_same_value", lambda r, old: seen.append(r["doc_id"]) or False)
    new = _claim(0)
    judged = [(new, _claim(i), {"verdict": "conflict"}) for i in range(1, 40)]
    judged.append((_claim(99), new, {"verdict": "newer", "basis": "newer_source", "current": 1, "reason": "x"}))
    D._disputed_updates(judged)
    assert len(seen) == 3


def test_a_worker_is_recycled_by_what_it_holds_not_by_what_is_resident(monkeypatch):
    monkeypatch.setenv("CG_WORKER_RECYCLE_MB", "1000")
    monkeypatch.setenv("CG_WORKER_RECYCLE_EVERY", "1")
    monkeypatch.setattr(sysmem, "rss_mb", lambda pid=None: 300.0)          # swapped out: small
    monkeypatch.setattr(sysmem, "footprint_mb", lambda pid=None: 56_000.0)  # what it really holds
    assert bgworker._should_recycle("extract", 5)
    monkeypatch.setattr(sysmem, "footprint_mb", lambda pid=None: 900.0)
    assert not bgworker._should_recycle("extract", 5)
