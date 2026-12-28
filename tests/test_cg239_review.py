"""cg239: the independent review of cg238 (Overview accuracy round 5). Each test fails without its fix.
Invented names only (plant and tree names)."""
from __future__ import annotations

import pytest

from canongraph.overview import people as PE
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg238_accuracy5 import _people

_TREES = ["Ash", "Birch", "Cedar", "Alder", "Elm", "Fir", "Hazel", "Larch", "Maple", "Oak", "Pine", "Rowan",
          "Spruce", "Willow", "Yew", "Aspen", "Beech", "Holly", "Juniper", "Linden", "Poplar", "Sorrel",
          "Thistle", "Clover", "Fern", "Ivy", "Laurel", "Myrtle", "Sage", "Tansy", "Yarrow", "Basil"]


def _text_people(n, role="Plant Manager"):
    return {"key_people": {"kind": "people", "items": [
        {"name": f"Ida {_TREES[i]}grove", "role": role, "org": None, "document": "Memo.docx", "doc_id": "m",
         "where": f"p.{i + 1}", "quote": f"Ida {_TREES[i]}grove, {role}"} for i in range(n)]}}


def _table_rows(n, role="Chief Operating Officer"):
    return [{"name": f"Paul {_TREES[i]}wood", "role": role, "org": None, "document": "Org chart.xlsx", "doc_id": "t",
             "where": f"A{i + 2}", "quote": f"Paul {_TREES[i]}wood | {role}"} for i in range(n)]


# ── check 1: the cap never drops a person the documents' text named for a table-only person ──────

def test_sixty_people_the_texts_people_are_all_kept_before_table_only_people():
    facts = _text_people(25)                       # the documents' text names 25 managers (ordinary titles)
    rows = _table_rows(30) + [{**r, "name": r["name"].replace("Paul", "Rosa"), "where": "B" + r["where"][1:]}
                              for r in _table_rows(5, "Chief Executive Officer")]   # 35 senior table-only people
    out = PE.key_people(object(), facts, with_calls=False, rows=rows, company=["Birchfield Pumps GmbH"])
    names = [p["name"] for p in out]
    assert len(out) == PE.MAX_PEOPLE
    assert all(f"Ida {_TREES[i]}grove" in names for i in range(25))           # every text person kept
    assert sum(1 for n in names if n.startswith(("Paul", "Rosa"))) == 5          # the places left go to the tables
    # shown by seniority: the chief officers first, then the plant managers
    assert PE.seniority(out[0]["role"]) == 0 and out[-1]["role"] == "Plant Manager"


def test_more_text_people_than_the_cap_keeps_the_most_senior_text_people():
    facts = _text_people(32)
    facts["key_people"]["items"][31]["role"] = "Chief Financial Officer"
    out = PE.key_people(object(), facts, with_calls=False, rows=_table_rows(10), company=["Birchfield Pumps GmbH"])
    names = [p["name"] for p in out]
    assert len(out) == PE.MAX_PEOPLE and not any(n.startswith("Paul") for n in names)
    assert names[0] == f"Ida {_TREES[31]}grove"


def _p(name, role=None, org=None, doc="d", stamp=None):
    return {"name": name, "role": role, "org": org, "document": doc + ".docx", "doc_id": doc, "where": None,
            "quote": f"{name}, {role}"}


def _kp(items, rows=None):
    return PE.key_people(object(), {"key_people": {"kind": "people", "items": items}}, with_calls=False,
                         rows=rows, company=["Birchfield Pumps GmbH"])


def test_an_initial_and_surname_is_the_one_full_name_that_fits():
    out = _kp([_p("Juniper Ashgrove", "Chief Financial Officer"), _p("Rosa Linde", "Chief Executive Officer")],
              rows=[{**_p("J. Ashgrove", "CFO", doc="t"), "where": "A2"}])
    assert sorted(p["name"] for p in out) == ["Juniper Ashgrove", "Rosa Linde"]
    j = next(p for p in out if p["name"] == "Juniper Ashgrove")
    assert "J. Ashgrove" in j["also_written"] and len(j["places"]) == 2


def test_an_initial_two_full_names_fit_stays_apart_and_married_names_are_two_people():
    out = _kp([_p("Juniper Ashgrove", "Chief Financial Officer"), _p("Jasmine Ashgrove", "Head of Sales"),
               _p("J. Ashgrove", "Controller"), _p("Rowan Elm", "Plant Manager"), _p("Rowan Elm-Birke", "Head of HR")])
    assert sorted(p["name"] for p in out) == ["J. Ashgrove", "Jasmine Ashgrove", "Juniper Ashgrove", "Rowan Elm", "Rowan Elm-Birke"]


def test_an_initial_with_another_organisation_is_not_merged():
    out = PE.key_people(object(), {"key_people": {"kind": "people", "items": [
        _p("Juniper Ashgrove", "Chief Financial Officer", "Birchfield Pumps"), _p("J. Ashgrove", "Partner", "Sorrel Advisory")]}},
        with_calls=False)
    assert sorted(p["name"] for p in out) == ["J. Ashgrove", "Juniper Ashgrove"]


# ── check 2: whose people ─────────────────────────────────────────────────────────────────

def test_an_expert_seen_only_on_an_expert_call_is_listed_apart(monkeypatch):
    calls = [{"title": "Expert call - market for industrial pumps", "doc_id": "c1", "date": "2026-03-02",
              "participants": [{"name": "Hollis Thornbury", "role": None, "org": None}]},
             {"title": "Management meeting", "doc_id": "c2", "date": "2026-03-03",
              "participants": [{"name": "Rosa Linde", "role": "CEO", "org": None}]}]
    from canongraph.calls import service as CSV
    monkeypatch.setattr(CSV, "list_calls", lambda S, limit=200: {"calls": calls})
    others = []
    out = PE.key_people(object(), {}, with_calls=True, company=["Birchfield Pumps GmbH"], others=others)
    assert [p["name"] for p in out] == ["Rosa Linde"]
    assert [p["name"] for p in others] == ["Hollis Thornbury"]


def test_an_expert_or_a_former_employee_by_title_is_not_the_companys():
    for role in ("Expert", "Expert, former sales director of a competitor", "Former Chief Financial Officer"):
        assert PE.is_other_person({"name": "A B", "role": role, "org": None}, ["Birchfield Pumps GmbH"]) is True
    for role in ("Technical Expert Hydraulics", "Group Financial Controller", "Interim CFO"):
        assert PE.is_other_person({"name": "A B", "role": role, "org": None}, ["Birchfield Pumps GmbH"]) is False


def test_whose_person_the_company_side_cases():
    grp = ["Birchfield Group"]
    assert PE.is_other_person({"name": "A B", "role": "Group CFO", "org": None}, grp) is False
    assert PE.is_other_person({"name": "A B", "role": "Group CFO", "org": None}, ["Birchfield Pumps GmbH"]) is True
    assert PE.is_other_person({"name": "A B", "role": "Group Financial Controller", "org": None}, grp) is False
    co = ["Birchfield Pumps GmbH"]
    assert PE.is_other_person({"name": "A B", "role": "Chief Executive Officer and director of the parent company", "org": None}, co) is False
    assert PE.is_other_person({"name": "A B", "role": "Director of the parent company", "org": None}, co) is True
    assert PE.is_other_person({"name": "A B", "role": "Interim CFO", "org": "Sorrel Interim Partners"}, co) is False
    assert PE.is_other_person({"name": "A B", "role": "Partner", "org": "Sorrel Interim Partners"}, co) is True
    assert PE.is_other_person({"name": "A B", "role": "Chief Executive Officer of the Group, Cedar Holding", "org": None}, co) is True
    assert PE.is_other_person({"name": "A B", "role": "Managing Director; member of the parent board", "org": None}, co) is False


# ── a person keeps the newest document's title ─────────────────────────────────────────────

def test_a_file_name_date_dates_a_document_with_no_date_in_its_text():
    assert PE.doc_stamp("Org chart 2026-03.xlsx", "Organisation")[0] == (2026, 3, 1)
    assert PE.doc_stamp("Leadership_20251114.pdf", "")[0] == (2025, 11, 14)
    assert PE.doc_stamp("FY2025 accounts.pdf", "")[0] is None            # a year alone dates nothing


def test_a_newer_documents_title_stands_over_an_older_one_dated_by_file_name(monkeypatch):
    from canongraph.overview import factsheet as F
    texts = {"a": ("Memo 2025-06.docx", "Information memorandum"), "b": ("Org chart 2026-02.xlsx", "Organisation")}
    monkeypatch.setattr(F, "document", lambda S, did: {"name": texts[did][0], "text": texts[did][1]})
    items = [{**_p("Rosa Linde", "Head of Sales", doc="a"), "document": texts["a"][0]},
             {**_p("Rosa Linde", "Chief Commercial Officer", doc="b"), "document": texts["b"][0]}]
    items.reverse()          # the newer document read first: the older title must not win either way
    for its in (items, items[::-1]):
        out = PE.key_people(object(), {"key_people": {"kind": "people", "items": its}}, with_calls=False)
        assert out[0]["role"] == "Chief Commercial Officer" and out[0]["also_roles"] == ["Head of Sales"]
    assert PE.doc_stamp("Budget 2025 12m.xlsx", "")[0] is None            # a year and a number are no date


# ── check 1: tables table_people must not read ─────────────────────────────────────────────

N = [["Name", "Role"], ["Ida Esche", "Administrator"], ["Paul Kiefer", "Approver"], ["Rosa Linde", "Reviewer"]]
CASES = [
    ("Training register.xlsx", "Training", [["Name", "Position"], ["Ida Esche", "Managing Director"], ["Paul Kiefer", "Managing Director"]]),
    ("Customer contacts.xlsx", "Key contacts", [["Name", "Position", "Company"], ["Ida Esche", "Head of Purchasing", "Hazel Bakery"], ["Paul Kiefer", "Buyer", "Hazel Bakery"]]),
    ("Supplier list.xlsx", "Contacts", [["Name", "Position"], ["Ida Esche", "Sales Manager"], ["Paul Kiefer", "Account Manager"]]),
    ("Signing pages.xlsx", "Team", [["Name", "Title"], ["Ida Esche", "Managing Director"], ["Paul Kiefer", "Authorised signatory"]]),
    ("Kick-off call.xlsx", "People", [["Name", "Title"], ["Ida Esche", "Partner"], ["Paul Kiefer", "Director"]]),
    ("Training register.xlsx", "Team", [["Name", "Job title", "Course"], ["Ida Esche", "Machine Operator", "Forklift"], ["Paul Kiefer", "Engineer", "Safety"]]),
    ("IT on-call rota.xlsx", "IT team", [["Name", "Role", "Week"], ["Ida Esche", "Network Engineer", "1"], ["Paul Kiefer", "Systems Administrator", "2"]]),
    ("Project RACI.xlsx", "Project team", [["Name", "Role"], ["Ida Esche", "Responsible"], ["Paul Kiefer", "Accountable"]]),
    ("Access review.xlsx", "Organisation", [["Name", "Role", "System"], ["Ida Esche", "Administrator", "Ledger"], ["Paul Kiefer", "Approver", "Ledger"]]),
    ("Approval matrix.xlsx", "Management", [["Name", "Role", "Limit"], ["Ida Esche", "Chief Financial Officer", "1m"], ["Paul Kiefer", "Plant Manager", "100k"]]),
    ("Employee list.xlsx", "People", [["Name", "Job title"]] + [[f"Ida {c}{d}ley".title(), "Machine Operator"] for c in "bcdfgh" for d in "aeiou"][:50]),
    ("Interview plan.xlsx", "Management", [["Name", "Role", "Interview date"], ["Ida Esche", "Chief Executive Officer", "1 May"], ["Paul Kiefer", "Chief Financial Officer", "2 May"]]),
]


@pytest.mark.parametrize("doc,sheet,rows", CASES)
def test_a_list_of_people_that_is_not_the_management_is_not_read(S, tmp_path, doc, sheet, rows):  # noqa: F811
    got = _people(S, tmp_path, doc, rows, sheet=sheet)
    assert got == [], [(g["name"], g["role"]) for g in got]


def test_a_management_table_with_dates_places_and_mails_is_still_read(S, tmp_path):  # noqa: F811
    rows = [["Name", "Position", "Start date", "Location", "E-mail", "Reports to"],
            ["Ida Esche", "Chief Executive Officer", "2019", "Linz", "ie@x", ""],
            ["Paul Kiefer", "Plant Manager", "2020", "Graz", "pk@x", "Ida Esche"],
            ["Rosa Linde", "Quality Engineer", "2021", "Graz", "rl@x", "Paul Kiefer"]]
    got = _people(S, tmp_path, "Birchfield org.xlsx", rows, sheet="Management team")
    assert [g["name"] for g in got] == ["Ida Esche", "Paul Kiefer", "Rosa Linde"]


# ── check 4: one correction rule for every place a figure is served ─────────────────────────

from canongraph.overview import factsheet as F, kpi as KM  # noqa: E402

_IM = {"doc_id": "im", "name": "Information Memorandum.pdf", "priority": 1}
_QA = {"doc_id": "qa", "name": "Q&A log.xlsx", "priority": 6}


def _tile(old, new, keys=(_IM, _QA)):
    recs = {"im": {"answers": [{"id": "employees", "start": 10, **old}]}, "qa": {"answers": [{"id": "employees", "start": 5, **new}]}}
    f = F.merge("deal", list(keys), recs)["employees"]
    return f["value"], [c["value"] for c in f.get("corrected_by") or []], [a["value"] for a in f.get("also") or []]


_OLD = {"value": "4,820", "period": "FY2025", "quote": "Linden employs 4,820 people (FY2025)."}
_UNDATED = {"value": "4,820", "period": "", "quote": "Linden employs 4,820 people."}


@pytest.mark.parametrize("quote", [
    "The correct headcount for FY2025 is 4,892, not 4,820.",
    "The figure of 4,820 in the memorandum is incorrect; headcount was 4,892 in FY2025.",
    "Q: The memorandum gives 4,820; should it read 4,892? A: Yes, the correct figure is 4,892.",
])
def test_an_answers_log_correction_wins_for_the_headcount_tile(quote):
    assert _tile(_OLD, {"value": "4,892", "period": "FY2025", "quote": quote}) == ("4,892", ["4,820"], [])


def test_an_unnamed_correction_replaces_an_undated_figure_but_is_never_a_rival():
    new = {"value": "4,892", "period": "31 December 2025", "quote": "The memorandum understated headcount: 4,892 FTE at 31 December 2025."}
    assert _tile(_UNDATED, new) == ("4,892", ["4,820"], [])


def test_a_question_that_asserts_a_figure_never_wins():
    q = {"value": "1,900", "period": "FY2025", "quote": "Should this not read 1,900 for FY2025?"}
    assert _tile(_UNDATED, q) == ("4,820", [], [])
    assert _tile(_OLD, q) == ("4,820", [], [])


def test_a_basis_is_no_correction_and_a_stale_errata_corrects_nothing():
    basis = {"value": "4,892", "period": "FY2025", "quote": "Headcount corrected for seasonal staff was 4,892 in FY2025."}
    assert _tile(_OLD, basis)[1] == []
    stale = [{"doc_id": "im", "name": "Information Memorandum v3.pdf", "priority": 1},
             {"doc_id": "qa", "name": "Errata to memorandum v2.docx", "priority": 6}]
    e = {"value": "4,892", "period": "FY2025", "quote": "Headcount FY2025 should read 4,892 (not 4,820)."}
    assert _tile(_OLD, e, stale)[1] == []


def _km(cells_doc, ans, keys):
    base = {"_raw": {"rows": [{"_id": "sites-1", "key": KM.key_of("Number of sites"), "label": "Number of sites", "unit": None, "from": "table",
                               "cells": {"FY2025": {"id": "km:sites-1:FY2025", "slot": "km|sites-1|FY2025", "value": "41", "period": "FY2025",
                                                    "basis": "actual", "source": {"document": cells_doc, "doc_id": "d", "where": "B4", "quote": "Sites | 41"}}},
                               "also": []}], "tables": [], "left_out": {}}}
    out = KM.combine(base, {"qa": {"answers": [{"id": "key_measures", "name": "Number of sites", "start": 0, **ans}]}}, keys, today_year=2026)
    return out["rows"][0]["cells"]["FY2025"]


def test_a_key_measure_correction_dated_at_year_end_or_naming_no_old_figure_wins():
    keys = [{"doc_id": "d", "name": "Databook.xlsx", "priority": 3}, _QA]
    c = _km("Databook.xlsx", {"value": "43", "period": "31 December 2025",
                              "quote": "The number of sites should read 43 at 31 December 2025, not 41."}, keys)
    assert c["value"] == "43" and c["corrected_by"][0]["value"] == "41" and not c.get("also")
    c = _km("Databook.xlsx", {"value": "43", "period": "FY2025", "quote": "The correct number of sites for FY2025 is 43."}, keys)
    assert c["value"] == "43" and c["corrected_by"][0]["value"] == "41" and not c.get("also")
    c = _km("Databook.xlsx", {"value": "43", "period": "FY2025", "quote": "Should the number of sites not read 43 for FY2025?"}, keys)
    assert c["value"] == "41" and not c.get("also") and not c.get("corrected_by")


def test_a_year_before_the_cue_is_not_the_old_figure():
    assert F.correction_of({"quote": "FY2025 headcount should read 4,892.", "value": "4,892"}) == set()
    assert F.correction_of({"quote": "Headcount 2025 should read 4,892 (not 4,820).", "value": "4,892"}) == {4820.0}
    assert _tile(_OLD, {"value": "4,892", "period": "FY2025", "quote": "FY2025 headcount should read 4,892."}) == ("4,892", ["4,820"], [])


def test_a_pnl_cell_takes_an_explicit_correction_that_names_no_old_figure():
    from tests.test_cg238_accuracy5 import _pn, _fin
    from canongraph.overview import pnl as PL
    pn = PL.apply_corrections(_pn(1075), [_fin("1,082", "FY2025 net sales should read EUR 1,082m.")])
    c = pn["lines"][0]["cells"]["FY2025"]
    assert c["value"] == 1082 and c["corrected_by"][0]["value"] == 1075
    pn = PL.apply_corrections(_pn(1075), [_fin("1,075", "FY2025 net sales should read EUR 1,075m.")])   # a confirmation
    assert "corrected_by" not in pn["lines"][0]["cells"]["FY2025"]


# ── check 7: one system written as one word with inner capitals, as two words, with a hyphen ───────

from canongraph.overview import systems as SY  # noqa: E402


def _sys(name, doc, vendor=None, category=None):
    return {"fields": {"name": name, "vendor": vendor, "category": category}, "doc_id": doc, "document": doc,
            "where": "p.1", "quote": name}


def test_one_word_with_inner_capitals_and_two_words_are_one_system():
    rows = [_sys("PineLedger", "it.docx", category="erp"), _sys("Pine Ledger", "im.pdf", category="erp"),
            _sys("Pine-Ledger", "dd.pdf"), _sys("Alder Customer Hub", "im.pdf", category="crm")]
    got = SY.merge_short_names(rows, rows)
    assert sorted(r["fields"]["name"] for r in got) == ["Alder Customer Hub", "PineLedger"]
    host = next(r for r in got if r["fields"]["name"] == "PineLedger")
    assert sorted(host["also_written"]) == ["Pine Ledger", "Pine-Ledger"] and len(host["sources"]) == 3


def test_names_that_differ_by_a_real_word_or_maker_stay_two():
    rows = [_sys("PineLedger", "it.docx", category="erp"), _sys("Pine Ledger Payroll", "im.pdf", category="hr"),
            _sys("OakDesk", "it.docx", vendor="Oak Works"), _sys("Oak Desk", "im.pdf", vendor="Fern Labs"),
            _sys("ElmTrack", "a.docx", category="crm"), _sys("Elm Track", "b.docx", category="erp")]
    got = SY.merge_short_names(rows, rows)
    assert sorted(r["fields"]["name"] for r in got) == sorted(r["fields"]["name"] for r in rows)


# ── check 3: the statement the other way round ─────────────────────────────────────────────

from tests.test_cg238_accuracy5 import _merged, _run  # noqa: E402


def test_a_five_year_summary_with_employees_and_capex_is_not_a_statement(S, tmp_path):  # noqa: F811
    rows = [["Five-year summary"], ["Year", "Revenue", "EBITDA", "EBIT", "Employees", "Capex"],
            [2021, 800, 80, 50, 380, 20], [2022, 850, 85, 55, 390, 22], [2023, 900, 90, 60, 400, 25]]
    S.ingest_file(_merged(tmp_path, "Birchfield summary.xlsx", rows, sheet="Data"))
    res = _run(S)
    assert not res or not res.get("lines")


def test_a_budget_by_year_with_the_years_down_the_rows_is_a_budget(S, tmp_path):  # noqa: F811
    rows = [["Budget by year"], ["Year", "Net sales", "Cost of sales", "Gross profit", "EBITDA"],
            [2026, 1000, -500, 500, 100], [2027, 1100, -550, 550, 120]]
    S.ingest_file(_merged(tmp_path, "Birchfield budget.xlsx", rows, sheet="Data"))
    res = _run(S)
    cells = [c for ln in res["lines"] for c in ln["cells"].values()]
    assert cells and all(c["basis"] == "budget" for c in cells)


# ── check 5: a register row moves to Customers only on the register's or a customer list's evidence ──

def _register(S, tmp_path, extra=()):
    from canongraph.overview import factsheet as F2
    rows = [["Counterparty", "Type", "End date"], ["Hornbeam Ltd", "Framework agreement", "2028-12-31"],
            ["Rowan Soft", "Maintenance", "2027-05-31"]]
    S.ingest_file(_merged(tmp_path, "Contracts.xlsx", rows, sheet="Register"))
    for name, sheet, r in extra:
        S.ingest_file(_merged(tmp_path, name, r, sheet=sheet))
    return F2.store_of(S)


def test_a_model_customer_answer_alone_never_moves_a_register_row(S, tmp_path):  # noqa: F811
    from canongraph.overview import build as B
    store = _register(S, tmp_path)
    model = {"t_customers": [{"fields": {"name": "Hornbeam Ltd"}, "doc_id": "im", "document": "IM.pdf", "quote": "Hornbeam Ltd"}]}
    out = B.with_contracts(store, model)
    assert sorted(r["fields"]["name"] for r in out.get("t_vendors") or []) == ["Hornbeam Ltd", "Rowan Soft"]


def test_a_customer_list_table_still_moves_the_register_row(S, tmp_path):  # noqa: F811
    from canongraph.overview import build as B
    store = _register(S, tmp_path, [("Customers.xlsx", "Top customers", [["Customer", "Share of net sales (%)"], ["Hornbeam Ltd", 18], ["Quince Works", 9]])])
    out = B.with_contracts(store, {})
    assert [r["fields"]["name"] for r in out["t_vendors"]] == ["Rowan Soft"]
    assert "Hornbeam Ltd" in [r["fields"]["name"] for r in out["t_customers"]]


# ── check 6: whose document ───────────────────────────────────────────────────────────────

def test_the_subjects_own_division_named_by_a_word_of_its_name_is_not_another_division():
    from tests.test_cg238_accuracy5 import _ctx
    name = "Pumps Division Review.xlsx"
    assert name not in _ctx([(name, "Pumps division results for the quarter. " * 8)]).other_ids()
    name2 = "Fennel Division Annual Report.pdf"            # another word: still another division
    assert name2 in _ctx([(name2, "Fennel makes dough. " + "Fennel grew. " * 6)]).other_ids()


def test_a_vacant_title_row_and_a_team_row_are_no_people(S, tmp_path):  # noqa: F811
    ok = [["Ida Esche", "Chief Executive Officer"], ["Paul Kiefer", "Head of Operations"], ["Rosa Linde", "Head of Sales"],
          ["Tomas Eiche", "Head of Quality"], ["Ute Buche", "Head of HR"], ["Karl Erle", "Plant Manager"]]
    rows = [["Name", "Position"]] + ok[:3] + [["Vacant", "Chief Financial Officer"], ["Finance Team", "Head of Finance"]] + ok[3:]
    got = _people(S, tmp_path, "Birchfield org.xlsx", rows, sheet="Management team")
    assert [g["name"] for g in got] == [n for n, _r in ok]


def test_an_employee_list_of_four_hundred_rows_is_not_read(S, tmp_path):  # noqa: F811
    rows = [["Name", "Job title"]] + [[f"Ida {a}{b}grove".title(), "Head of Shift"] for a in "bcdfghjklmnprstvwxz" for b in "aeiouy"][:400]
    rows += [[f"Paul {a}{b}{c}wood".title(), "Team Lead"] for a in "bcd" for b in "aeiou" for c in "lmnrst"][:400 - len(rows) + 1]
    assert _people(S, tmp_path, "Birchfield staff.xlsx", rows, sheet="Team") == []
