"""A pick is a verdict on one figure, not on the document (field test, 21 Dec).

Three picks against one long report marked every passage of it "[less reliable source]" and
demoted it in search. Picks are still counted and reported; only a person saying the SOURCE is
outdated lowers a document's weight.
"""
from canongraph.conflicts.reliability import Reliability


def _pick(keep, drop):
    return {"resolution": "pick", "pick": 0, "sides": [{"doc_id": keep}, {"doc_id": drop}]}


def test_picks_against_a_document_do_not_lower_its_weight():
    rel = Reliability([_pick("model", "report")] * 3)
    r = rel.of("report")
    assert r["contradicted"] == 3 and r["confirmed"] == 0        # still counted and shown
    assert r["weight"] == 1.0 and rel.weight("report") == 1.0    # but not marked down
    assert rel.of("model")["confirmed"] == 3 and rel.weight("model") == 1.0


def test_a_source_called_outdated_is_still_lowered():
    rel = Reliability([{"resolution": "source_outdated", "outdated": 1,
                        "sides": [{"doc_id": "new"}, {"doc_ids": ["old"]}]}])
    r = rel.of("old")
    assert r["contradicted"] == 1 and r["weight"] < 1.0
    assert rel.weight("new") == 1.0


def test_picks_for_a_document_offset_an_outdated_mark():
    ev = [{"resolution": "source_outdated", "outdated": 0, "sides": [{"doc_id": "a"}, {"doc_id": "b"}]},
          _pick("a", "b"), _pick("a", "b")]
    rel = Reliability(ev)
    assert rel.weight("a") == 1.0          # (1 + 2) / (2 + 2 + 1) = 0.6 -> not below neutral
    assert rel.weight("b") == 1.0


def test_other_resolutions_count_for_nothing():
    rel = Reliability([{"resolution": k, "sides": [{"doc_id": "a"}, {"doc_id": "b"}]}
                       for k in ("history", "both_valid", "not_a_conflict")])
    assert rel.of("a") == {"reliability": 0.5, "confirmed": 0, "contradicted": 0, "weight": 1.0}
