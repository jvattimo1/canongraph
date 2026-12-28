"""CG 2.4 — node admission (canongraph/admission.py): the lexical gate at extraction time and the
salience gate after a batch. Synthetic names only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `reject_reason` returning None always -> test_generic_and_label_names_are_not_nodes fails.
  * `low_salience` returning True always -> test_a_confident_proper_name_stays_a_node fails
    (a real multi-word name mentioned once is demoted).
  * removing the `person_promoted` guard in `plan` -> test_undo_brings_them_back_for_good fails
    (the next pass re-demotes what the person restored).
  * viewer.build_graph not consulting `hidden_keys` -> test_undo_brings_them_back_for_good fails
    (the demoted mention is still drawn).
"""
import pytest

from canongraph import admission as A


@pytest.mark.parametrize("etype,name", [
    ("person", "analyst"), ("organization", "team"), ("organization", "Customers"),
    ("organization", "Stalled Renewal deals"), ("organization", "Quarter Booked totals"),
    ("metric", "19%"), ("metric", "11% a year"), ("technology", "fleet telematics"),
    ("organization", "the company"), ("person", "CFO"), ("person", "R2 D2 Unit 7"),
    ("person", "Former Executive"), ("person", "Senior Vice President"),
])
def test_generic_and_label_names_are_not_nodes(etype, name):
    assert A.reject_reason(etype, name), (etype, name)


@pytest.mark.parametrize("etype,name", [
    ("organization", "Northwind Analytics"), ("organization", "3M"), ("organization", "7-Eleven"),
    ("organization", "Bank of America"), ("person", "Dana Reyes"), ("metric", "Gross margin"),
    ("metric", "ARR"), ("metric", "net loss"), ("topic", "data privacy"),
    ("technology", "Kubernetes"), ("place", "Oslo"),
])
def test_real_names_are_admitted(etype, name):
    assert A.reject_reason(etype, name) is None, (etype, name)


def test_the_switch_turns_it_off(monkeypatch):
    monkeypatch.setenv("CG_ADMISSION", "off")
    assert A.reject_reason("person", "analyst") is None


def test_filter_found_drops_relations_to_rejected_ends():
    found = {"entities": [{"text": "analyst", "entity_type": "person", "start": 0, "end": 7},
                          {"text": "Northwind Analytics", "entity_type": "organization",
                           "start": 20, "end": 39}],
             "relations": [{"rel_key": "works_at", "from_type": "person",
                            "to_type": "organization",
                            "head": {"text": "analyst", "start": 0, "end": 7},
                            "tail": {"text": "Northwind Analytics", "start": 20, "end": 39}}]}
    counts = {}
    out = A.filter_found(found, counts)
    assert [e["text"] for e in out["entities"]] == ["Northwind Analytics"]
    assert out["relations"] == []
    assert counts["a generic role or common noun"] == 1


def test_a_self_relation_is_dropped():
    found = {"entities": [], "relations": [{
        "rel_key": "competitor_of", "from_type": "organization", "to_type": "organization",
        "head": {"text": "Harborline", "start": 0, "end": 10},
        "tail": {"text": "Harborline’s", "start": 30, "end": 42}}]}
    assert A.filter_found(found, {})["relations"] == []


def test_a_confident_proper_name_stays_a_node():
    assert not A.low_salience("organization", "Lantern Street Partners", 0.99)
    assert not A.low_salience("person", "Rachel Kim", 0.98)
    assert A.low_salience("organization", "Harbor", 0.93)          # one word, not sure
    assert A.low_salience("organization", "Lantern Street Partners", 0.8)
    assert A.low_salience("metric", "Gross margin", 0.99)          # a common-noun kind
    assert not A.low_salience("organization", "Acme", None)         # not a scored finding


# ── integration: the salience pass, the activity entry, undo, the graph view ─────────────────

from tests.autonomy_fixtures import FakeModel, mem  # noqa: E402,F401


def _live(S):
    """{name (casefolded): demoted?}"""
    import json
    return {json.loads(r["properties"]).get("name", "").casefold(): bool(r["demoted"])
            for r in S._store().query("SELECT properties, demoted FROM entity")}


def test_undo_brings_them_back_for_good(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Harborline"])
    FakeModel.conf = 0.93
    S.ingest_document("a.md", "Harborline was mentioned once in passing.", source="a.md")
    assert _live(S).get("harborline") is False
    res = S._admission_pass()
    assert res["demoted"] == 1 and _live(S)["harborline"] is True
    # one activity entry, undoable
    from canongraph.autonomy import activity
    e = next(x for x in activity.feed(S)["entries"] if x["kind"] == "admission")
    assert "one-off mention" in e["title"] and e["undo"]["available"]
    # the graph view no longer draws it
    from canongraph.viewer import build_graph
    g = build_graph(S._store())
    assert "Harborline" not in {n["label"] for n in g["nodes"]}
    assert g["counts"]["hidden_mentions"] == 1
    # undo brings it back, and the next pass leaves the person's choice alone
    activity.undo(S, e["group_id"], "tester")
    assert _live(S)["harborline"] is False
    assert S._admission_pass()["demoted"] == 0
    assert _live(S)["harborline"] is False


def test_a_node_that_earns_a_place_comes_back(mem, monkeypatch):
    from tests import autonomy_fixtures as F
    S = mem
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Harborline"])
    FakeModel.conf = 0.93
    S.ingest_document("a.md", "Harborline was mentioned once in passing.", source="a.md")
    S._admission_pass()
    assert _live(S)["harborline"] is True
    # a second document names it again: a second mention, a second source
    S.ingest_document("b.md", "Harborline opened an office.", source="b.md")
    res = S._admission_pass()
    assert res["promoted"] == 1 and _live(S)["harborline"] is False


def test_hidden_mentions_stay_hidden_across_a_type_rename(mem, monkeypatch):
    """The release gate's rename check: a marker names the type it was written under; read raw,
    it matched nothing once the type was renamed, and every hidden node came back into the graph.

    DELIBERATE-BREAK (applied, failed, restored): `admission.translated` returning `events`
    unchanged fails this test (the renamed type's hidden node is drawn again)."""
    from tests import autonomy_fixtures as F
    from canongraph.viewer import build_graph
    S = mem
    monkeypatch.setattr(F, "ORGS", F.ORGS + ["Harborline"])
    FakeModel.conf = 0.93
    S.ingest_document("a.md", "Harborline was mentioned once in passing.", source="a.md")
    assert S._admission_pass()["demoted"] == 1
    before = {n["id"] for n in build_graph(S._store())["nodes"]}
    out = S._apply_schema_job_safe(S._resolved(), "rename_type",
                                   {"from": "organization", "to": "organization_gate"})
    assert not out.get("error"), out
    after = {n["id"] for n in build_graph(S._store())["nodes"]}
    assert after == before
    # ...and the salience pass sees nothing new to demote or promote
    assert S._admission_pass() == {"demoted": 0, "promoted": 0}
