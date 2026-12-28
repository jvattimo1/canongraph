"""cg318 part A — "Wrong" on a row of the Overview, and what the project learns from it. No model.
Invented names only (plants and trees; Sorrel / Brandt / Orchid come from the shared Overview fixtures)."""
import copy
import os

import pytest

from canongraph.overview import factsheet as F, personal as PS, view as V, wrong as WR
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg170_overview_page import Smart  # noqa: F401
from tests.test_cg170_overview_tables import ROWS, _deal_tables  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, fake  # noqa: F401  (the fixtures)

NO_HASH = lambda d: "h-" + d      # noqa: E731


def _r(i, name, doc, document=None):
    return {"id": i, "name": name, "source": {"doc_id": doc, "document": document or doc + ".docx"}}


def _sec():
    return {
        "products": [{"id": "products", "label": "Products", "items": [
            _r("pr1", "Fern Platform", "d1"), _r("pr2", "Moss Portal", "d1"), _r("pr3", "Moss Portal Inc", "call1", "demo call transcript.txt")]}],
        "customers": [_r("c1", "Orchid Water", "d1"), _r("c2", "Alder Mutual Inc", "d2"), _r("c3", "Oak Bank", "call1", "demo call transcript.txt")],
        "customer_segments": [_r("t1", "Insurance carriers", "d1")],
        "technology": [_r("s1", "Quillon", "d1"), _r("s2", "Alder Mutual", "d2")],
        "technology_closed": [], "vendors": [_r("v1", "Alder Mutual", "d1"), _r("v2", "Birch Services", "d2")],
        "locations": [], "people": [{"id": "p0", "name": "Ash Sorrel", "role": "", "organisation": "", "appears": []}],
        "headcount": [{"id": "h1", "label": "Engineering", "count": {"id": "h1c", "slot": "x", "value": "5", "source": {"doc_id": "d1", "document": "d1.docx"}}}],
        "key_measures": {"rows": [{"id": "km:aa", "label": "Net sales", "cells": {"FY25": {"source": {"doc_id": "d1", "document": "d1.docx"}}}}]},
    }


CALLS = {"call1"}
ROWDOCS = {"p0": {"docs": {"call1": "demo call transcript.txt"}, "call": True}}


def _rule(table, reason, name, row_id, **kw):
    p = WR.payload(table, reason, name, row_id, **kw)
    return p


def _apply(rules, sec=None, extra=None):
    sec = sec if sec is not None else _sec()
    removed, earlier = WR.apply(sec, rules, ROWDOCS, CALLS, NO_HASH, extra)
    return sec, removed, earlier


def _names(sec, key):
    rows = sec[key] if key != "products" else sec["products"][0]["items"]
    return [r.get("name") or r.get("label") for r in rows]


# ── the fixed choices ────────────────────────────────────────────────────────────────────────

def test_the_fixed_reasons_and_their_wording_per_table():
    assert WR.REASONS == ("other_company", "misheard", "out_of_date", "not_kind", "duplicate", "other")
    assert WR.reason_words("products")["not_kind"] == "Not a product"
    assert WR.reason_words("customers")["not_kind"] == "Not a customer"
    assert WR.reason_words("systems")["other_company"] == "Not about this company"
    with pytest.raises(ValueError):
        WR.payload("products", "because", "Fern Platform", "pr1")
    with pytest.raises(ValueError):
        WR.payload("nothing", "other", "Fern Platform", "pr1", note="x")
    with pytest.raises(ValueError):
        WR.payload("products", "other", "Fern Platform", "pr1")             # "Something else" needs a note
    assert WR.payload("products", "other", "Fern Platform", "pr1", note="  not ours  ")["note"] == "not ours"


# ── what each reason does ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reason", ["not_kind", "duplicate", "other"])
def test_not_a_kind_duplicate_and_other_remove_that_name_in_that_table_only(reason):
    r = _rule("customers", reason, "Alder Mutual Inc", "c2", note="n", docs={"d2": "d2.docx"})
    sec, removed, earlier = _apply([r])
    assert _names(sec, "customers") == ["Orchid Water", "Oak Bank"]
    assert _names(sec, "vendors") == ["Alder Mutual", "Birch Services"]          # same company in another table: stays
    assert _names(sec, "technology") == ["Quillon", "Alder Mutual"]
    assert [x["via"] for x in removed] == ["row"] and earlier == {}


def test_the_same_name_is_not_offered_again_from_any_document_legal_form_folded():
    sec = _sec()
    sec["customers"].append(_r("c9", "ORCHID WATER Inc.", "d3"))
    r = _rule("customers", "not_kind", "Orchid Water", "c1", docs={"d1": "d1.docx"})
    sec, removed, _e = _apply([r], sec)
    assert _names(sec, "customers") == ["Alder Mutual Inc", "Oak Bank"]
    assert sorted(x["via"] for x in removed) == ["row", "same"]


def test_not_about_this_company_sets_aside_the_name_in_every_table_and_names_the_company():
    r = _rule("customers", "other_company", "Alder Mutual Inc", "c2", docs={"d2": "d2.docx"})
    sec, removed, _e = _apply([r])
    assert _names(sec, "customers") == ["Orchid Water", "Oak Bank"]
    assert _names(sec, "technology") == ["Quillon"] and _names(sec, "vendors") == ["Birch Services"]
    assert {(x["table"], x["via"]) for x in removed} == {("customers", "row"), ("systems", "about"), ("vendors", "about")}
    assert _names(sec, "headcount") == ["Engineering"] and sec["people"]       # a person / a measure is not a company
    assert WR.other_names_of([r]) == ["Alder Mutual Inc"]
    listed = WR.listing([r], removed, {})[0]
    assert listed["reason_label"] == "Not about this company"
    assert sorted(a["how"] for a in listed["also"]) == ["about Alder Mutual Inc", "about Alder Mutual Inc"]


def test_misheard_on_a_call_row_removes_the_calls_same_name_and_keeps_a_written_rows():
    r = _rule("products", "misheard", "Moss Portal Inc", "pr3", from_call=True, docs={"call1": "demo call transcript.txt"})
    sec, removed, _e = _apply([r])
    assert _names(sec, "products") == ["Fern Platform", "Moss Portal"]            # the written "Moss Portal" stands
    sec = _sec()
    sec["products"][0]["items"].append(_r("pr4", "Moss Portal", "call1", "demo call transcript.txt"))
    sec["products"][0]["items"].append(_r("pr5", "Moss Portal", "call2", "second call transcript.txt"))
    r = _rule("products", "misheard", "Moss Portal", "pr4", from_call=True, docs={"call1": "x"})
    sec, removed, _e = _apply([r], sec)
    left = {i["id"] for i in sec["products"][0]["items"]}
    assert "pr2" in left                                                           # written: a document's spelling stands
    assert "pr4" not in left and "pr5" not in left                                 # both call rows go
    assert sorted(x["via"] for x in removed) == ["row", "same", "same"]


def test_misheard_on_a_written_row_removes_the_name_from_any_document():
    r = _rule("products", "misheard", "Moss Portal", "pr2", from_call=False, docs={"d1": "d1.docx"})
    sec, removed, _e = _apply([r])
    assert _names(sec, "products") == ["Fern Platform"]


def test_out_of_date_marks_the_same_document_version_and_removes_only_the_row():
    r = _rule("customers", "out_of_date", "Orchid Water", "c1", docs={"d1": "d1.docx"}, doc_hash="h-d1")
    sec, removed, earlier = _apply([r])
    assert "Orchid Water" not in _names(sec, "customers")
    assert _names(sec, "customers") == ["Alder Mutual Inc", "Oak Bank"]            # the other customers stay (they are not d1's)
    sec = _sec()
    sec["customers"].append(_r("c7", "Beech Foods", "d1"))
    sec, removed, earlier = _apply([r], sec)
    assert earlier == {"c7": r["rid"]} and "Beech Foods" in _names(sec, "customers")
    assert [x["via"] for x in removed] == ["row"]
    # a new version of the document (another hash): nothing is marked, the name stays out
    again = _sec()
    again["customers"].append(_r("c7", "Beech Foods", "d1"))
    removed2, earlier2 = WR.apply(again, [r], ROWDOCS, CALLS, lambda d: "h-new", None)
    assert earlier2 == {} and [x["via"] for x in removed2] == ["row"]


def test_the_marks_are_only_in_that_table():
    r = _rule("customers", "out_of_date", "Orchid Water", "c1", docs={"d1": "d1.docx"}, doc_hash="h-d1")
    sec, _removed, earlier = _apply([r])
    assert earlier == {}                                   # products from d1 are another table
    assert _names(sec, "products")[:2] == ["Fern Platform", "Moss Portal"]


def test_a_person_from_a_call_and_a_timeline_row_and_a_key_measure_can_be_removed():
    ex = {"timeline": [{"sid": "sd1", "label": "Signing", "date": "2027-01-01", "source": {"doc_id": "d1", "document": "d1.docx"}}]}
    rules = [_rule("people", "not_kind", "Ash Sorrel", "p0", docs={"call1": "x"}),
             _rule("timeline", "out_of_date", "Signing", "sd1", docs={"d1": "x"}, doc_hash="h-d1"),
             _rule("measures", "not_kind", "Net sales", "km:aa", docs={"d1": "x"})]
    sec, removed, _e = _apply(rules, extra=ex)
    assert sec["people"] == [] and ex["timeline"] == [] and sec["key_measures"]["rows"] == []
    assert {x["table"] for x in removed} == {"people", "timeline", "measures"}


# ── the preview and the listing ──────────────────────────────────────────────────────────────

def test_the_preview_lists_what_else_a_reason_would_do_and_writes_nothing():
    sec = _sec()
    new = _rule("customers", "other_company", "Alder Mutual Inc", "c2", docs={"d2": "d2.docx"})
    pv = WR.preview(sec, [], new, ROWDOCS, CALLS, NO_HASH, None)
    assert sorted((x["table"], x["name"], x["how"]) for x in pv["removes"]) == [
        ("systems", "Alder Mutual", "about Alder Mutual Inc"), ("vendors", "Alder Mutual", "about Alder Mutual Inc")]
    assert sec == _sec()                                                       # the page itself is untouched
    new = _rule("customers", "out_of_date", "Orchid Water", "c1", docs={"d1": "d1.docx"}, doc_hash="h-d1")
    sec2 = _sec()
    sec2["customers"].append(_r("c7", "Beech Foods", "d1"))
    pv = WR.preview(sec2, [], new, ROWDOCS, CALLS, NO_HASH, None)
    assert pv["removes"] == [] and pv["earlier"] == ["Beech Foods"]
    # a rule already in force is not "also"
    pv = WR.preview(_sec(), [_rule("customers", "other_company", "Alder Mutual Inc", "c2", docs={"d2": "x"})],
                    _rule("vendors", "not_kind", "Birch Services", "v2", docs={"d2": "x"}), ROWDOCS, CALLS, NO_HASH, None)
    assert pv["removes"] == []


# ── on a built page: events, rebuilds, undo, redaction, REST, proposals ──────────────────────────

def _customer(ov, name):
    return next((c for c in ov["customers"] if c["name"] == name), None)


def test_wrong_on_a_built_page_survives_rebuilds_lists_the_row_and_undo_brings_everything_back(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    brandt = _customer(ov, "Brandt Motors")
    assert brandt and ov["removed_rows"] == []
    body = {"table": "customers", "row_id": brandt["id"], "reason": "not_kind"}
    pv = c.post("/v1/overview/wrong", json={**body, "preview": True}).json()
    assert pv == {"preview": {"removes": [], "earlier": []}}
    assert _customer(c.get("/v1/overview").json(), "Brandt Motors")              # a preview wrote nothing
    assert not F.payloads(S._store(), "row_wrong")
    done = c.post("/v1/overview/wrong", json=body).json()
    ov = c.get("/v1/overview").json()
    assert _customer(ov, "Brandt Motors") is None and _customer(ov, "Orchid Water")
    assert [(r["name"], r["reason_label"], r["kind"]) for r in ov["removed_rows"]] == [("Brandt Motors", "Not a customer", "customer")]
    ev = F.payloads(S._store(), "row_wrong")[0]
    assert ev["doc_ids"] and ev["rid"] == done["rid"]
    # a rebuild (the page's own, from the documents) never brings it back
    assert V.schedule(S, now=True)
    V.join(S)
    ov = c.get("/v1/overview").json()
    assert _customer(ov, "Brandt Motors") is None and len(ov["removed_rows"]) == 1
    # the same name is not offered again from another document either (the rule is by name)
    assert c.post("/v1/overview/wrong/undo", json={"rid": done["rid"]}).json() == {"rid": done["rid"]}
    ov = c.get("/v1/overview").json()
    assert _customer(ov, "Brandt Motors") and ov["removed_rows"] == []
    assert c.post("/v1/overview/wrong/undo", json={"rid": done["rid"]}).status_code == 404


def test_not_about_this_company_on_a_built_page_names_the_company_and_takes_its_other_rows(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    vendor = next(v for v in ov["vendors"] if v["name"] == "Alder Steel")
    r = c.post("/v1/overview/wrong", json={"table": "vendors", "row_id": vendor["id"], "reason": "other_company"})
    assert r.status_code == 200
    V.join(S)
    assert WR.other_names(S._store()) == ["Alder Steel"]
    ov = c.get("/v1/overview").json()
    assert all(v["name"] != "Alder Steel" for v in ov["vendors"])
    assert ov["removed_rows"][0]["reason_label"] == "Not about this company"


def test_a_redaction_of_the_rows_document_removes_the_rule(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    brandt = _customer(ov, "Brandt Motors")
    c.post("/v1/overview/wrong", json={"table": "customers", "row_id": brandt["id"], "reason": "duplicate"})
    s = S._store()
    assert WR.rules(s)
    for d in list(s.query("SELECT doc_id FROM document")):
        S._redact_document(d["doc_id"])
    assert WR.rules(s) == [] and not F.payloads(s, ("row_wrong", "row_wrong_undo"))


def test_a_row_that_is_not_on_the_page_and_bad_choices_are_refused(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    assert c.post("/v1/overview/wrong", json={"table": "customers", "row_id": "f_nope", "reason": "other"}).status_code == 409
    assert c.post("/v1/overview/wrong", json={"table": "customers", "row_id": "x", "reason": "bad"}).status_code == 400
    assert c.post("/v1/overview/wrong", json={"table": "nope", "row_id": "x", "reason": "other"}).status_code == 400
    ov = c.get("/v1/overview").json()
    o = _customer(ov, "Orchid Water")
    assert c.post("/v1/overview/wrong", json={"table": "customers", "row_id": o["id"], "reason": "other"}).status_code == 400


def test_an_ai_app_can_propose_it_and_only_the_person_applies_it(S, fake):  # noqa: F811
    from canongraph.overview import agent as AG
    _built(S, fake)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    brandt = _customer(ov, "Brandt Motors")
    op = {"type": "remove_row", "table": "customers", "row_id": brandt["id"], "reason": "misheard"}
    pid, added = AG.propose(S, "an AI app", "the transcript spelled it wrong", op)
    assert added and not F.payloads(S._store(), "row_wrong")                  # recorded, never applied
    ov = c.get("/v1/overview").json()
    assert _customer(ov, "Brandt Motors")
    card = ov["proposals"][0]
    assert card["applies"] and card["op"]["name"] == "Brandt Motors" and "Brandt Motors" in card["steps"][0]["text"]
    for bad in ({**op, "reason": "wishful"}, {**op, "table": "x"}, {**op, "row_id": "f_nope"}, {**op, "reason": "other"}):
        with pytest.raises(ValueError):
            AG.propose(S, "an AI app", "x", bad)
    ok = c.post(f"/v1/overview/proposals/{pid}/approve", json={})
    assert ok.status_code == 200, ok.text
    ov = c.get("/v1/overview").json()
    assert _customer(ov, "Brandt Motors") is None and ov["removed_rows"][0]["reason_label"] == "Misheard or misspelled"
    assert "remove_row" in AG.OP_TYPES
    from canongraph.overview import request as RQ
    assert "remove_row" not in RQ.DRAFT_OPS


def test_the_app_text_an_ai_app_reads_lists_the_rows_it_can_propose_to_remove(S, fake):  # noqa: F811
    from canongraph.overview import agent as AG
    _built(S, fake)
    txt = AG.facts_text(S)
    assert "remove_row" in txt and "customers |" in txt and "Brandt Motors" in txt
