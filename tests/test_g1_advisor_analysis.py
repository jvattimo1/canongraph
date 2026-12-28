"""G1: an "our analysis" (advisor) document. Its figures never overwrite management's; a
disagreement is a deliberate `different_view` comparison, shown side by side, not a genuine
contradiction a person must settle. Synthetic names only."""
from canongraph.conflicts import authority as AU
from canongraph.conflicts import classify as K
from canongraph.doctypes import classify as DC
from canongraph.doctypes import profiles as DP


class Info:
    def __init__(self, docs):
        self.docs = docs

    def get(self, d):
        return self.docs.get(d, {"doc_id": d})


def _doc(d, cls=None, **kw):
    return {"doc_id": d, "name": d, "cls": cls, **kw}


ST = AU.fold([], "data_room")


def _row(i, doc, value, seq=1):
    return {"obs_id": i, "doc_id": doc, "value": value, "seq": seq, "cell": None,
            "period_rel": None, "unit": None, "scale": None, "measure_raw": "IT run rate cost"}


def test_the_type_and_source_class_exist():
    assert "advisor_analysis" in DC.TYPE_KEYS and "advisor_analysis" in AU.CLASS_KEYS
    assert AU.source_class("anything.xlsx", None, "advisor_analysis") == "advisor_analysis"
    assert DP.route("advisor_analysis").get("graph") is True


def test_advisor_never_ranks_in_the_default_orders():
    for order in AU.DEFAULTS.values():
        assert "advisor_analysis" not in order


def test_advisor_vs_management_is_a_different_view_not_genuine():
    info = Info({"theirs": _doc("theirs", "management_accounts"),
                 "ours": _doc("ours", "advisor_analysis")})
    rows = [_row("a", "theirs", 100.0), _row("b", "ours", 140.0)]
    k = K.classify_slot(rows, info, ST, None)
    assert k["klass"] == "different_view" and k["auto"] is True
    assert k["klass_code"] == "advisor_view"
    # management's figure stands; ours is the view alongside it
    assert k["current_obs"] == "a" and k["versus_obs"] == "b"
    assert k["rows"]["b"]["klass"] == "different_view"


def test_advisor_row_never_leads_even_when_newer_or_higher_seq():
    info = Info({"theirs": _doc("theirs", "deck", as_of=(1, 1)),
                 "ours": _doc("ours", "advisor_analysis", as_of=(500, 500))})
    rows = [_row("a", "theirs", 100.0, seq=1), _row("b", "ours", 140.0, seq=9)]
    assert K.classify_slot(rows, info, ST, None)["current_obs"] == "a"


def test_two_advisor_documents_that_disagree_are_still_genuine():
    info = Info({"o1": _doc("o1", "advisor_analysis"), "o2": _doc("o2", "advisor_analysis")})
    k = K.classify_slot([_row("a", "o1", 1.0), _row("b", "o2", 2.0)], info, ST, None)
    assert k["klass"] == "genuine"


def test_equal_values_still_agree():
    info = Info({"theirs": _doc("theirs", "deck"), "ours": _doc("ours", "advisor_analysis")})
    k = K.classify_slot([_row("a", "theirs", 5.0), _row("b", "ours", 5.0)], info, ST, None)
    assert k["rows"]["b"]["klass"] == "agree"


def test_the_class_is_listed_and_labelled():
    assert "different_view" in K.CLASSES and K.LABELS["different_view"] == "Independent view vs management"
    assert "different_view" in K.AUTO


def test_a_name_cue_does_not_override_a_person_marking():
    assert AU.source_class("Business model v3 forecast.xlsx", None, "advisor_analysis") == \
        "advisor_analysis"
    assert AU.source_class("Business model v3 forecast.xlsx", None, None) == "financial_model"


def test_the_row_flags_show_both_sides_standing():
    from canongraph import querytool as Q
    info = Info({"theirs": _doc("theirs", "management_accounts"),
                 "ours": _doc("ours", "advisor_analysis")})
    rows = [_row("a", "theirs", 100.0), _row("b", "ours", 140.0)]
    k = K.classify_slot(rows, info, ST, None)
    slot = ("s", "m", "p", "actual")
    for oid in ("a", "b"):
        f = Q._slot_flags({slot: k}, slot, oid, None, True)
        assert f["conflict"] is False and f["conflict_class"] == "different_view"
        assert f["stands"] is True
