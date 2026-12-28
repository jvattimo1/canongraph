"""Graph 2.0 K1 fix round (review): NOTHING MATERIAL IS HIDDEN AUTOMATICALLY.

1. `mapping_suspect` needs positive evidence of different line items / units; a magnitude
   ratio or a sign flip alone never auto-resolves a material gap (it is a hint on a genuine one).
2. A person's decision on a record slot covers the values decided; a later materially different
   value from a new document re-opens the slot.
3. Word cues (restated / revised ...) never beat higher authority; "Target" (the acquisition
   target) is not a budget cue.

Synthetic data only. Each test was written failing first."""
import pytest

from canongraph.conflicts import classify as K

from tests.test_k1_conflict_classes import (CONFLICT, DR, Info, _doc, _claim, _row, FY24, Q1FY24,
                                             S, _obs, _acme)  # noqa: F401

MA = _doc("ma", "management_accounts", covers=FY24)
MA2 = _doc("m2", "management_accounts", covers=FY24)
FM = _doc("fm", "financial_model")


def _r(oid, doc, value, **kw):
    return {**_row(oid, doc, value), **kw}


# ── 1. mapping_suspect needs evidence ───────────────────────────────────────────────────────

def test_a_sign_flip_between_two_management_accounts_is_genuine_with_a_hint():
    """DELIBERATE-BREAK: the evidence gate removed (ratio / sign alone) -> interest -0.367 vs
    0.299 read 'Likely mis-mapped' (auto) and was hidden; failed."""
    info = Info({"ma": MA, "m2": MA2})
    k = K.classify_slot([_r("o1", "ma", -0.367, measure_raw="Interest"),
                         _r("o2", "m2", 0.299, measure_raw="Interest")], info, DR, Q1FY24)
    assert k["klass"] == "genuine" and not k["auto"]
    assert "opposite signs" in k["klass_reason"] and "possibly different line items" in \
        k["klass_reason"]


def test_a_tenfold_gap_without_evidence_is_genuine_with_a_hint():
    info = Info({"ma": MA, "fm": FM})
    k = K.classify_slot([_r("o1", "ma", 459.5, measure_raw="Revenue"),
                         _r("o2", "fm", 5257.0, measure_raw="Revenue")], info, DR, Q1FY24)
    assert k["klass"] == "genuine" and k["klass_code"] == "material"
    assert "~11×" in k["klass_reason"] and "possibly different line items" in k["klass_reason"]


@pytest.mark.parametrize("a,b,word", [
    ({"measure_raw": "Net interest"}, {"measure_raw": "Interest income"}, "row labels"),
    ({"measure_raw": "Revenue", "unit": "GBP", "scale": "thousand"},
     {"measure_raw": "Revenue", "unit": "GBP", "scale": "million"}, "units"),
    ({"measure_raw": "Revenue", "cell": "P&L!G8"},
     {"measure_raw": "Revenue", "cell": "Balance Sheet!G8"}, "statements"),
])
def test_positive_evidence_of_different_line_items_still_auto_resolves(a, b, word):
    info = Info({"ma": MA, "fm": FM})
    k = K.classify_slot([_r("o1", "ma", 100.0, **a), _r("o2", "fm", 500.0, **b)], info, DR,
                        Q1FY24)
    assert k["klass"] == "mapping_suspect" and k["auto"], k
    assert word in k["klass_reason"]


def test_the_same_labels_units_and_statement_give_no_evidence():
    assert K.line_evidence({"measure_raw": "Revenue", "unit": "GBP", "scale": "thousand",
                            "cell": "P&L!G8"},
                           {"measure_raw": "  revenue ", "unit": "GBP", "scale": "thousand",
                            "cell": "Income statement!K2"}) is None
    assert K.line_evidence({}, {}) is None


# ── 2. a decision covers the values decided ─────────────────────────────────────────────────

def _slot(idx, period):
    return next(c for c in idx["conflicts"] if c["detector"] == "record"
                and c["slot"]["period"] == period)


def _genuine_slot(S):
    from canongraph.conflicts import service
    for name in ("Acme management accounts FY25.md", "Acme note.md", "Acme later.md"):
        S.ingest_document(name, f"# Acme Corp {name}", source=name)
    sid = _acme(S)
    _obs(S, sid, 7.0, "Acme management accounts FY25.md", period="FY24")
    _obs(S, sid, 9.0, "Acme note.md", period="FY24")
    c = _slot(service.index(S), "FY24")
    assert c["klass"] == "genuine"
    service.resolve(S, c["id"], "pick", "joe", pick=0)
    assert _slot(service.index(S), "FY24")["status"] == "resolved"
    return sid, c["id"]


def test_a_new_materially_different_value_reopens_a_decided_slot(S):
    """DELIBERATE-BREAK: `_overlay` ignores the decided snapshot -> the slot stayed resolved
    with a third value nobody saw; failed."""
    from canongraph.conflicts import service
    sid, cid = _genuine_slot(S)
    _obs(S, sid, 20.0, "Acme later.md", period="FY24")
    c = _slot(service.index(S), "FY24")
    assert c["status"] == "open" and c["klass"] == "genuine" and not c["auto"]
    assert "joe" in c["klass_reason"] and "Acme later.md" in c["klass_reason"]
    assert service.listing(S)["total"] >= 1
    # the person decides again, the new set of values: resolved
    service.resolve(S, cid, "pick", "joe", pick=0)
    assert _slot(service.index(S), "FY24")["status"] == "resolved"


def test_the_same_or_an_immaterial_new_value_keeps_the_slot_resolved(S):
    from canongraph.conflicts import service
    sid, cid = _genuine_slot(S)
    _obs(S, sid, 7.1, "Acme later.md", period="FY24")        # 1.4 % from 7.0: immaterial
    c = _slot(service.index(S), "FY24")
    assert c["status"] == "resolved"


def test_the_query_tool_flags_a_reopened_slot(S):
    from canongraph import querytool as Q
    sid, cid = _genuine_slot(S)
    _obs(S, sid, 20.0, "Acme later.md", period="FY24")
    out = Q.run(S._store(), {"source": "observations", "where": [
        {"field": "period", "op": "=", "value": "FY24"}]})
    assert out["rows"] and all(r["conflict"] is True for r in out["rows"])


# ── 3. word cues ────────────────────────────────────────────────────────────────────────────

AUD = _doc("aud", "audited_accounts")
DECK = _doc("deck", "deck")


def test_a_restated_cue_in_a_lower_authority_source_does_not_win():
    """DELIBERATE-BREAK: the authority gate on the cue removed -> the deck's 'updated estimate'
    beat the audited accounts (restated, auto); failed."""
    info = Info({"aud": AUD, "deck": DECK})
    gap = {"verdict": "conflict", "reason": "x", "gap": 0.25}
    a = _claim("aud", "$4.0M", 4.0e6, quote="Revenue was $4.0M")
    b = _claim("deck", "$5.0M", 5.0e6, quote="Revenue, updated estimate, is $5.0M")
    k = K.classify_pair(a, b, gap, info, DR)
    assert k["klass"] == "genuine" and not k["auto"] and k.get("klass_code") == "material"
    # reversed sides: the same
    assert K.classify_pair(b, a, gap, info, DR)["klass"] == "genuine"


def test_a_restated_cue_in_a_higher_or_equal_authority_source_wins():
    info = Info({"aud": AUD, "deck": DECK, "m1": MA, "m2": MA2})
    gap = {"verdict": "conflict", "reason": "x", "gap": 0.25}
    a = _claim("deck", "$5.0M", 5.0e6, quote="Revenue was $5.0M")
    b = _claim("aud", "$4.0M", 4.0e6, quote="Revenue, as restated, was $4.0M")
    k = K.classify_pair(a, b, gap, info, DR)
    assert (k["klass"], k["current"]) == ("restated", 1)
    a = _claim("m1", "$5.0M", 5.0e6, quote="Revenue was $5.0M")
    b = _claim("m2", "$4.0M", 4.0e6, quote="Revenue, as revised, was $4.0M")
    assert K.classify_pair(a, b, gap, info, DR)["klass"] == "restated"


def test_the_target_in_diligence_text_is_not_a_budget():
    """DELIBERATE-BREAK: bare 'target' back in the budget cue -> 'the Target's EBITDA' vs
    'audited EBITDA' read as budget vs actual (auto); failed."""
    assert "budget" not in K.basis_cues("The Target's EBITDA was $12M")
    assert "budget" not in K.basis_cues("the target company reported revenue of $4M")
    assert "budget" in K.basis_cues("target vs actual EBITDA")
    assert "budget" in K.basis_cues("EBITDA targeted at $12M")
    assert "budget" in K.basis_cues("budgeted EBITDA $12M")
    info = Info({"aud": AUD, "deck": DECK})
    gap = {"verdict": "conflict", "reason": "x", "gap": 0.25}
    k = K.classify_pair(_claim("aud", "$9M", 9e6, quote="Audited EBITDA was $9M"),
                        _claim("deck", "$12M", 12e6, quote="The Target's EBITDA was $12M"),
                        gap, info, DR)
    assert k["klass"] != "different_basis" or k.get("klass_code") != "basis"
    assert k["klass"] == "genuine"


def test_search_never_marks_a_higher_authority_passage_superseded_by_a_cue_word(S):
    """DELIBERATE-BREAK: the authority gate on the cue removed -> the management accounts'
    passage was labelled superseded by the deck's 'updated estimate'; failed."""
    from canongraph.conflicts import service
    S.ingest_document("Acme management accounts Mar 2026.md",
                      "# Acme Corp management accounts, March 2026\n\nAcme Corp reported ARR of "
                      "$40.0M.", source="Acme management accounts Mar 2026.md")
    S.ingest_document("Acme investor deck Mar 2026.md",
                      "# Acme Corp investor deck, March 2026\n\nAcme Corp updated figure: ARR "
                      "is $55.0M.", source="Acme investor deck Mar 2026.md")
    c = next(c for c in service.index(S)["conflicts"] if c["aspect"] == "arr"
             and c["verdict"] == "conflict")
    assert c["klass"] == "genuine" and c["status"] == "open"
    assert service.superseded_by_chunk(S) == {}
