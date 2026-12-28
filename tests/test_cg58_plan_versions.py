"""cg58 — a plan workbook's v2 against its v1, and a call figure against a document of ANOTHER period.

Found by the Round 3 dry run: a data room's "Management Business Plan v2" (some figures cut) was
registered as a newer version of v1, yet `what_changed` reported no changed figure, because the
default `universal` schema takes no table expansion so the plan's lines never became observations —
and, when they did, a line labelled "Revenue ($k)" was not recognised as a measure at all. The call
card also set the call's FY26 budget revenue against a report's FY25 actual revenue.

All data below is fictional.
"""
import os
import time

import pytest

from canongraph import changes as CH
from canongraph.calls import digest as D
from canongraph.tabular import expand as X


@pytest.mark.parametrize("label,core,unit,scale", [
    ("Revenue ($k)", "Revenue", None, 1000),
    ("EBITDA ($000s)", "EBITDA", None, 1000),
    ("Gross margin (%)", "Gross margin", "%", 1),
    ("Headcount (year-end)", "Headcount", None, 1),
    ("Net sales (in thousands)", "Net sales", None, 1000),
    ("Revenue", "Revenue", None, 1),
    ("Revenue (Kestrel Freight)", "Revenue (Kestrel Freight)", None, 1),    # a name is not a unit
])
def test_a_unit_or_basis_note_is_not_part_of_the_measure(label, core, unit, scale):
    assert X.split_label_note(label) == (core, unit, scale)


@pytest.mark.parametrize("a,b,ok", [
    ("We took FY26 revenue down to $28m.", "Reported FY25 revenue of $24m agrees to the accounts.", False),
    ("FY26 budget revenue is $28m.", "FY26 actual revenue was $24m.", False),
    ("FY25 revenue was $26m.", "Reported FY25 revenue of $24m agrees to the accounts.", True),
    ("Revenue was $26m.", "Revenue was $24m.", True),
    ("FY25 revenue was $26m.", "Revenue was $24m.", True),             # one side names no period
    ("Revenue was $20m in FY24 and $26m in FY25.", "FY25 revenue was $24m.", False),
])
def test_figures_of_other_periods_or_scenarios_are_not_compared(a, b, ok):
    assert D.same_scope(a, b) is ok


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_TABLE_EXPAND"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_SPOTTER", "on")
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("plan", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("plan")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Meridian Haulage",
                 "payload": {"properties": {"name": "Meridian Haulage"}}}])
    yield Srv, tmp_path
    Srv._reset_backend()


def _plan(path, version, rev26, ebitda26, hc26):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([f"Meridian Haulage - Management Business Plan"])
    ws.append([f"Version {version}"])
    ws.append([])
    ws.append(["Metric", "FY24A", "FY25A", "FY26B", "FY27P"])
    ws.append(["Revenue ($k)", 19367, 24571, rev26, 34826])
    ws.append(["Gross margin (%)", 67.1, 68.1, 74.1, 77.1])
    ws.append(["EBITDA ($k)", 3102, 5087, ebitda26, 9100])
    ws.append(["Headcount (year-end)", 190, 205, hc26, 240])
    wb.save(path)


@pytest.mark.parametrize("confirmed", [True, False])
def test_plan_v2_is_a_version_of_v1_and_its_changed_figures_are_listed(S, confirmed):
    Srv, tmp = S
    from canongraph import subject_links as SL
    p1, p2 = str(tmp / "02 Management Business Plan v1.xlsx"), str(tmp / "02 Management Business Plan v2.xlsx")
    _plan(p1, 1, 29694, 7258, 224)
    _plan(p2, 2, 28659, 6534, 212)
    for n in ("Board note", "Process letter", "Management bios"):      # a folder about one company
        Srv.ingest_document(f"{n}.md", f"Meridian Haulage - {n}\n\nMeridian Haulage is the company "
                            f"this {n.lower()} concerns. Meridian Haulage runs freight lanes.",
                            source=f"{n}.md")
    Srv.ingest_file(p1)
    if confirmed:
        SL.confirm(Srv, "Meridian Haulage", ["Meridian"], actor="joe")
    Srv.wait_for_extraction(120)
    if confirmed:
        Srv._subject_pass_safe()       # the end-of-batch pass: v1's figures wait for the subject
    s = Srv._store()
    h1 = CH._head(s)
    time.sleep(2.1)                    # log timestamps are whole seconds
    Srv.ingest_file(p2)
    Srv.wait_for_extraction(120)
    Srv._subject_pass_safe()
    out = CH.what_changed(Srv, since=h1)
    kinds = {}
    for l in out["lines"]:
        kinds.setdefault(l["kind"], []).append(l)
    assert "newer version of 02 Management Business Plan v1" in kinds["updated_document"][0]["text"]
    changed = {(l["measure"], l["period"]): (l["old"], l["new"]) for l in kinds.get("changed", [])}
    assert changed[("revenue", "FY26")] == (29694.0, 28659.0), out["counts"]
    assert changed[("ebitda", "FY26")] == (7258.0, 6534.0)
    assert changed[("headcount", "FY26")] == (224.0, 212.0)
    assert ("revenue", "FY25") not in changed                      # unchanged figures are not changes
    assert out["counts"]["changed"] == 3
    text = next(l["text"] for l in kinds["changed"] if l["measure"] == "revenue")
    assert "revenue" in text.lower() and "FY26B" not in text, text   # named by its measure, not a column


def test_a_call_figure_is_only_set_against_a_document_figure_of_the_same_period(S):
    Srv, _tmp = S
    Srv.ingest_document("QoE report.md", "Meridian Haulage - Quality of Earnings, September 2026\n\n"
                        "Reported FY25 revenue of $24,571k and reported EBITDA of $5,087k agree to the "
                        "audited accounts.\n\nFY26 revenue is $28,100k in the management case.",
                        source="QoE report.md")
    call = {"measure": "revenue", "label": "revenue", "unit": "money", "value": 28659000.0,
            "text": "$28,659k", "speaker": "A. Speaker", "ts": "00:15", "locator": "00:15 · A. Speaker",
            "quote": "We took FY26 revenue down to $28,659k to reflect a lost customer."}
    diffs, agree = D.conflicts_with_documents(Srv, "call.vtt", [call])
    # FY25 actual ($24.6M) is not a difference from the call's FY26 figure; FY26 vs FY26 is compared
    assert [d["document"]["text"] for d in diffs] in ([], ["$28,100k"]), diffs
    assert all("FY25" not in d["document"]["quote"] for d in diffs)


def _anchor_table(roles, row_type="contract"):
    cols = [{"kind": "entity", "role": r, "type": "organization", "label": r.title(), "name": r}
            for r in roles]
    return {"sql_name": "xt_c_t", "title": "Contracts", "row_type": row_type, "columns": cols,
            "rows": [{"row": 1, "span": [0, 40], "cells": [
                {"role": r, "type": "organization", "value": f"{r.title()} Corp", "span": [5, 20],
                 "column": r, "label": r.title()} for r in roles]}]}


def test_a_supplier_register_in_the_subjects_document_makes_its_vendors_suppliers_of_it():
    from canongraph import subject as SJ
    rels = {"supplier_of": ("organization", "organization"),
            "customer_of": ("organization", "organization")}
    got = SJ.table_findings([_anchor_table(["vendor"])], "Meridian Haulage", rels)
    assert [(r["rel_key"], r["from_key"], r["to_key"]) for r in got] == [
        ("supplier_of", "Vendor Corp", "Meridian Haulage")]
    # a table that also names customers or competitors says something else about its vendors
    assert SJ.table_findings([_anchor_table(["vendor", "customer"])], "Meridian Haulage", rels) \
        == [r for r in SJ.table_findings([_anchor_table(["vendor", "customer"])], "Meridian Haulage",
                                         rels) if r["rel_key"] != "supplier_of"]
    # and nothing is invented for a memory whose schema has no such relationship
    assert SJ.table_findings([_anchor_table(["vendor"])], "Meridian Haulage",
                             {"customer_of": ("organization", "organization")}) == []
