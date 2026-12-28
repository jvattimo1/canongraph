"""cg268: system pages (one per system a company runs), written with no model call from the project's system
registers, the systems Reading stored, the due-diligence reports, the person's notes and corrections and the
session log. Invented data only (plants and trees)."""
import asyncio
import json
import os
import threading
import time

import pytest

from canongraph import session_log as SL
from canongraph.overview import personal as PS
from canongraph.pages import build as PB, serve as PSV, store as PST, systems as SYS
from tests.test_cg186_overview_sites import _put
from tests.test_cg255_subject_pages import mem, run, _as  # noqa: F401

HEAD1 = ["Application", "Maker", "Version", "Hosting", "Owner", "Annual cost (EUR k)", "End of support", "Status"]
REG1 = [HEAD1,
        ["Alderline Ledger Suite", "Alderline", "9.2", "on-premises", "Finance", 420, "2028-06-30", "Live"],
        ["Alderline Ledger Suite Treasury Module", "Alderline", "9.2", "on-premises", "Treasury", 90, None, "Live"],
        ["Hazelmark Reports Suite", "Hazelmark", "4", "cloud", "Data", 60, "2026-12-31", "Retired in 2024"],
        ["Quillfield Planner v4", "Quillfield", "4", "cloud", "Operations", 30, None, "Live"],
        ["Quillfield Planner v5", "Quillfield", "5", "cloud", "Operations", 45, None, "Live"],
        ["Mapleton Intranet", "Mapleton", "1", "cloud", "HR", None, None, "Planned for 2027"]]
REG2 = [["System", "Vendor", "Hosting", "Annual cost (EUR k)"],
        ["Alderline Ledger Suite", "Alderline", "cloud", 400],
        ["Reports", "Hazelmark", "cloud", 58],
        ["Beechwood Archive", "Beechwood", "on-premises", 12]]
REPORT_NAME = "Cedar Technology Due Diligence Report.docx"
REPORT = """# Technology due diligence report

The Alderline Ledger Suite runs version 9.2, which reaches end of support in June 2028.

The Hazelmark Reports Suite was decommissioned in 2024 and replaced by the Quillfield Planner v5.

The landscape comprises Alderline Ledger Suite, Quillfield Planner v4 and Mapleton Intranet.

The Quillfield Planner v4 is hosted in the Graz data centre and has had two outages this year.

Beechwood Archive exchanges files with the Alderline Ledger Suite through a nightly interface.

Alderline Ledger Suite Treasury Module was customised by the treasury team.

The monthly reports are produced on the first working day.
"""
VENDOR_REG = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"],
              ["Alderline", "Ledger licences", 500, "2027-03-31"],
              ["Hazelmark Ltd", "Reporting", 70, "2027-01-31"]]

ALD = "system:alderline-ledger-suite"
TRE = "system:alderline-ledger-suite-treasury-module"
HAZ = "system:hazelmark-reports-suite"
Q4 = "system:quillfield-planner-v4"
Q5 = "system:quillfield-planner-v5"
MAP = "system:mapleton-intranet"
BEE = "system:beechwood-archive"


_REAL_BACKGROUND = PST.background


@pytest.fixture
def sysroom(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    _put(mem, tmp_path, "Cedar System Register.xlsx", {"Systems": REG1})
    _put(mem, tmp_path, "Cedar Application List.xlsx", {"Apps": REG2})
    _put(mem, tmp_path, "Cedar Vendor Register.xlsx", {"Vendors": VENDOR_REG})
    mem.ingest_document(REPORT_NAME, REPORT, source=REPORT_NAME)
    PST.rebuild(mem)
    return mem


def _page(S, pid):
    return PST.get(S, pid)


def _ids(S):
    return {r["id"]: r for r in PST.index(S)["pages"]}


def _col(n):
    return "ABCDEFGHIJ"[n]


def _oracle(files):
    """{(system row name, doc, 'Sheet!A1'): (label, value)}: every filled cell but the name, of every row of the
    invented registers, read from the rows above (not from the engine)."""
    out = {}
    for doc, sheet, rows in (("Cedar System Register.xlsx", "Systems", REG1), ("Cedar Application List.xlsx", "Apps", REG2)):
        head = rows[0]
        for r, row in enumerate(rows[1:], start=2):
            for c, v in enumerate(row):
                if c == 0 or v in (None, ""):
                    continue
                out[(row[0], doc, f"{sheet}!{_col(c)}{r}")] = (head[c], str(v))
    return out


def _page_of(S, name):
    """The system page that goes by `name`."""
    for r in PST.index(S)["pages"]:
        if r["kind"] == "system" and name in (r.get("names") or [r["title"]]):
            return _page(S, r["id"])
    return None


def test_one_page_per_system_under_a_long_and_a_short_name(sysroom):
    ids = _ids(sysroom)
    assert {i for i in ids if i.startswith("system:")} == {ALD, TRE, HAZ, Q4, Q5, MAP, BEE}
    p = _page(sysroom, HAZ)
    assert p["names"] == ["Hazelmark Reports Suite", "Reports"] and p["title"] == "Hazelmark Reports Suite"
    assert {f["source"]["doc_id"] for f in p["facts"]} == {"Cedar System Register.xlsx", "Cedar Application List.xlsx"}
    assert ids[HAZ]["names"] == ["Hazelmark Reports Suite", "Reports"]


def test_a_suite_and_its_module_and_two_versions_side_by_side_are_apart(sysroom):
    ald, tre = _page(sysroom, ALD), _page(sysroom, TRE)
    assert ald["names"] == ["Alderline Ledger Suite"] and tre["names"] == ["Alderline Ledger Suite Treasury Module"]
    assert "Treasury" not in json.dumps(ald["facts"]) and "420" not in json.dumps(tre["facts"])
    assert {f["value"] for f in tre["facts"] if f["role"] == "owner"} == {"Treasury"}
    assert {f["value"] for f in _page(sysroom, Q4)["facts"] if f["role"] == "version"} == {"4"}
    assert {f["value"] for f in _page(sysroom, Q5)["facts"] if f["role"] == "version"} == {"5"}
    cost = lambda pid: {f["value"] for f in _page(sysroom, pid)["facts"] if f["role"] == "annual_cost"}  # noqa: E731
    assert cost(Q4) == {"30"} and cost(Q5) == {"45"}


def test_every_fact_is_the_cell_it_cites_and_nothing_is_on_another_systems_page(sysroom):
    want = _oracle(None)
    found, missing = 0, []
    for (name, doc, cell), (label, val) in sorted(want.items()):
        page = next(p for p in (_page(sysroom, i) for i in _ids(sysroom) if i.startswith("system:")) if name in p["names"])
        ok = any(f["source"]["doc_id"] == doc and f["source"]["where"] == cell and f["value"] == val and f["label"] == label
                 and f["source"]["quote"] not in (None, "") and f["source"]["char_start"] is not None for f in page["facts"])
        found += ok
        if not ok:
            missing.append((name, cell, val))
    assert (found, len(want)) == (len(want), len(want)), missing
    for i in _ids(sysroom):
        if not i.startswith("system:"):
            continue
        p = _page(sysroom, i)
        for f in p["facts"]:
            doc, cell = f["source"]["doc_id"], f["source"]["where"]
            owner = next(k[0] for k in want if k[1] == doc and k[2].split("!")[1][1:] == cell.split("!")[1][1:])
            assert owner in p["names"], (p["title"], f)


def test_two_registers_that_differ_are_both_shown_never_merged(sysroom):
    p = _page(sysroom, ALD)
    host = [f for f in p["facts"] if f["role"] == "hosting"]
    assert {f["value"] for f in host} == {"on-premises", "cloud"} and all(f["differs"] for f in host)
    cost = [f for f in p["facts"] if f["role"] == "annual_cost"]
    assert {f["value"] for f in cost} == {"420", "400"} and {f["source"]["doc_id"] for f in cost} == {
        "Cedar System Register.xlsx", "Cedar Application List.xlsx"}
    assert {d["role"] for d in p["differences"]} >= {"hosting", "annual_cost"}
    assert not any(f.get("differs") for f in _page(sysroom, Q4)["facts"])
    assert p["facts"] and all(f["source"]["doc_id"] in ("Cedar System Register.xlsx", "Cedar Application List.xlsx") for f in p["facts"])


def test_the_state_comes_from_the_overviews_words_and_a_retired_system_keeps_its_page(sysroom):
    assert _page(sysroom, ALD)["state"]["value"] == "in use"
    haz = _page(sysroom, HAZ)["state"]
    assert haz["value"] == "retired" and haz["text"] == "Retired in 2024" and haz["source"]["where"] == "Systems!H4"
    mp = _page(sysroom, MAP)["state"]
    assert mp["value"] == "planned" and mp["source"]["quote"] == "Planned for 2027"
    assert ids_state(sysroom)[HAZ] == "retired" and HAZ in _ids(sysroom)


def ids_state(S):
    return {r["id"]: r["state"] for r in PST.index(S)["pages"] if r["kind"] == "system"}


def test_quotes_are_verbatim_sentences_of_the_closed_list_about_this_system(sysroom):
    text = sysroom._store().get_document(REPORT_NAME)["text"]
    for pid in (ALD, TRE, HAZ, Q4, BEE):
        for q in _page(sysroom, pid)["quotes"]:
            s = q["source"]
            assert text[s["char_start"]:s["char_end"]] == q["text"] == s["quote"] and s["doc_id"] == REPORT_NAME
            assert q["clause"] in SYS.KINDS
    kinds = {pid: {q["clause"]: q["text"] for q in _page(sysroom, pid)["quotes"]} for pid in (ALD, TRE, HAZ, Q4, Q5, MAP, BEE)}
    assert kinds[ALD] == {"version and end of support": "The Alderline Ledger Suite runs version 9.2, which reaches end of support in June 2028."}
    assert list(kinds[HAZ]) == ["migration or replacement"] and "decommissioned in 2024" in kinds[HAZ]["migration or replacement"]
    assert list(kinds[Q4]) == ["outage or incident"] and list(kinds[BEE]) == ["integration"]
    assert list(kinds[TRE]) == ["customisation"]
    # a sentence about another system that only names this one is not chosen; nor is a list of three systems
    assert kinds[Q5] == {} and kinds[MAP] == {}
    assert not any("comprises" in q["text"] for pid in kinds for q in _page(sysroom, pid)["quotes"])
    assert not any("monthly reports" in q["text"] for pid in kinds for q in _page(sysroom, pid)["quotes"])
    assert all(len(_page(sysroom, pid)["quotes"]) <= 10 for pid in kinds)


def test_only_due_diligence_reports_and_company_narratives_are_quoted(sysroom, tmp_path):
    sysroom.ingest_document("Cedar Supplier Letter.docx", "The Alderline Ledger Suite had a long outage in May.", source="Cedar Supplier Letter.docx")
    PST.rebuild(sysroom)
    p = _page(sysroom, ALD)
    assert not any(q["source"]["doc_id"] == "Cedar Supplier Letter.docx" for q in p["quotes"])
    assert any(d["doc_id"] == "Cedar Supplier Letter.docx" and d["role"] == "mentions" and d["places"] == 1 for d in p["documents"])


def test_a_common_word_that_is_a_short_name_is_not_a_mention(sysroom):
    docs = {d["doc_id"]: d for d in _page(sysroom, HAZ)["documents"]}
    assert docs[REPORT_NAME]["places"] == 1                       # "monthly reports" is not the system "Reports"
    assert docs["Cedar Application List.xlsx"]["role"] == "register" and docs["Cedar Application List.xlsx"]["places"] >= 1
    assert SYS.strength("System") is None and SYS.strength("Cloud Platform") is None
    assert SYS.strength("Reports") == "weak" and SYS.strength("reports") is None and SYS.strength("Alderline Ledger Suite") == "strong"
    m = SYS.Matcher([{"names": ["Alderline ERP"]}, {"names": ["ERP"]}])
    assert [(a, b, i) for a, b, i in m.find("The Alderline ERP and the ERP, not an erp.")] == [(4, 17, 0), (26, 29, 1)]


def test_the_vendor_link_goes_both_ways_and_copies_no_fact(sysroom):
    ald = _page(sysroom, ALD)
    assert ald["vendors"] == [{"id": "vendor:alderline", "title": "Alderline"}]
    assert _page(sysroom, HAZ)["vendors"] == [{"id": "vendor:hazelmark", "title": "Hazelmark Ltd"}]
    assert _page(sysroom, Q4)["vendors"] == []                    # no vendor page for Quillfield: no link
    v = _page(sysroom, "vendor:alderline")
    assert [s["id"] for s in v["systems"]] == [ALD, TRE] and set(v["systems"][0]) == {"id", "title"}
    assert not any(f["role"] in ("hosting", "version") for f in v["facts"])      # a link never copies facts across
    assert "500" not in json.dumps(ald) and "Ledger licences" not in json.dumps(ald)
    assert "systems" not in _page(sysroom, "vendor:beechwood") or [s["id"] for s in _page(sysroom, "vendor:beechwood")["systems"]] == [BEE]


# ── yours and asked ──────────────────────────────────────────────────────────────────────────

def test_your_correction_and_your_note_are_on_the_right_system_only(sysroom):
    PS._write(sysroom, {"action": "correction", "slot": "t_systems|alderline ledger suite|row", "value": "kept", "note": "we still run it\nsecond",
                        "original": {"value": "Alderline Ledger Suite", "source": {"document": "Cedar System Register.xlsx",
                                                                                  "doc_id": "Cedar System Register.xlsx", "where": "Systems!A2", "quote": "Alderline Ledger Suite"}},
                        "doc_ids": ["Cedar System Register.xlsx"]})
    run(sysroom, "remember", text="The Alderline Ledger Suite upgrade needs a budget line.\nSecond line stays in the note.", title=None)
    time.sleep(1.1)                                  # a note's id carries the second it was written
    run(sysroom, "remember", text="The Alderline Ledger Suite Treasury Module needs a review.", title=None)
    PST.rebuild(sysroom)
    y = _page(sysroom, ALD)["yours"]
    assert y["corrections"][0]["value"] == "kept" and y["corrections"][0]["note"] == "we still run it"
    assert [n["first_line"] for n in y["notes"]] == ["The Alderline Ledger Suite upgrade needs a budget line."] and "Second line" not in json.dumps(y)
    t = _page(sysroom, TRE)["yours"]
    assert "corrections" not in t and [n["first_line"] for n in t["notes"]] == ["The Alderline Ledger Suite Treasury Module needs a review."]
    assert _page(sysroom, Q4)["yours"] == {}


def test_asked_before_with_the_same_app_rule_and_the_capitalised_short_name(sysroom, monkeypatch):
    _as(monkeypatch, "claude-code")
    run(sysroom, "search", query="Which version of the Alderline Ledger Suite is running?")
    run(sysroom, "search", query="How are the monthly reports produced?")            # the word, not the system
    _as(monkeypatch, "codex")
    run(sysroom, "search", query="Is the Alderline Ledger Suite hosted in the cloud?")
    run(sysroom, "search", query="What do the Reports cost?")                        # the short name, as written
    mine = run(sysroom, "manage", action="page", args={"id": ALD})
    assert "hosted in the cloud" in mine and "Which version" not in mine
    _as(monkeypatch, "claude-code")
    theirs = run(sysroom, "manage", action="page", args={"id": ALD})
    assert "Which version" in theirs and "hosted in the cloud" not in theirs
    person = PSV.one(sysroom, ALD, person=True)
    assert [a["question"] for a in person["asked"]] == ["Is the Alderline Ledger Suite hosted in the cloud?", "Which version of the Alderline Ledger Suite is running?"]
    haz = PSV.one(sysroom, HAZ, person=True)
    assert [a["question"] for a in haz["asked"]] == ["What do the Reports cost?"]


def test_the_wall_by_list_and_by_id(sysroom):
    from canongraph import profile as P
    assert ALD in json.dumps(run(sysroom, "manage", action="pages", args={"kind": "system"}))
    S = sysroom
    P.create_profile("beta", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("beta")
    S._reset_backend()
    S._register_read_tools()
    assert json.loads(run(S, "manage", action="pages", args={"kind": "system"}))["pages"] == []
    by_id = run(S, "manage", action="page", args={"id": ALD})
    missing = run(S, "manage", action="page", args={"id": "system:no-such"})
    assert "Alderline" not in by_id and "Ledger" not in by_id
    assert by_id.replace(ALD, "X") == missing.replace("system:no-such", "X")
    assert PSV.search_line(S, "Is the Alderline Ledger Suite up?") is None


# ── served ───────────────────────────────────────────────────────────────────────────────────

def test_the_search_line_is_one_line_and_the_more_specific_name_wins(sysroom):
    first = lambda q: run(sysroom, "search", query=q).partition("\n")[0]  # noqa: E731
    assert first("When did the Alderline Ledger Suite last fail?") == f'A page exists for Alderline Ledger Suite: manage("page", {{"id": "{ALD}"}})'
    assert first("When did the Alderline Ledger Suite Treasury Module fail?").startswith("A page exists for Alderline Ledger Suite Treasury Module")
    assert first("What does Alderline charge for licences?").startswith("A page exists for Alderline: manage")      # the vendor alone
    assert first("What is Alderline Ledger Suite ending?").startswith("A page exists for Alderline Ledger Suite:")   # system beats vendor: longer
    assert not first("What do the monthly reports show?").startswith("A page exists")
    assert first("What do the Reports show?").startswith("A page exists for Hazelmark Reports Suite")
    rest = run(sysroom, "search", query="When did the Alderline Ledger Suite last fail?").partition("\n")[2]
    PST.forget(sysroom)
    assert run(sysroom, "search", query="When did the Alderline Ledger Suite last fail?") == rest


def test_the_list_is_bounded_most_asked_and_most_cited_first_and_a_kind_narrows_it(sysroom, monkeypatch):
    _as(monkeypatch, "claude-code")
    for _ in range(2):
        run(sysroom, "search", query="What is the Quillfield Planner v5 for?")
    full = PSV.listing(sysroom, person=True)
    assert full["counts"] == {"vendor": 3, "system": 7}
    lst = PSV.listing(sysroom, app="claude-code", own=SL.current_session(), limit=3)
    assert len(lst["pages"]) == 3 and lst["more"] == 7 and lst["pages"][0]["id"] == Q5 and lst["pages"][0]["questions"] == 1
    cited = [r["documents"] for r in lst["pages"][1:]]
    assert cited == sorted(cited, reverse=True)
    only = json.loads(run(sysroom, "manage", action="pages", args={"kind": "system"}))
    assert {p["kind"] for p in only["pages"]} == {"system"} and len(only["pages"]) == 7 and only["counts"]["system"] == 7
    hz = next(p for p in only["pages"] if p["id"] == HAZ)
    assert hz["state"] == "retired" and hz["names"] == ["Hazelmark Reports Suite", "Reports"]
    assert "kind is one of vendor, contract, system, person" in run(sysroom, "manage", action="pages", args={"kind": "planet"})
    assert PSV.listing(sysroom, person=True, kind="vendor")["counts"] == {"vendor": 3, "system": 7}


def test_the_slim_surface_stays_seven_tools_and_a_system_renders_compactly(sysroom):
    assert sorted(sysroom.mcp._tool_manager._tools) == ["manage", "map", "read", "remember", "run_script", "search", "what_changed"]
    out = run(sysroom, "manage", action="page", args={"id": HAZ})
    assert out.startswith(f"page {HAZ} - Hazelmark Reports Suite (also written: Reports)")
    assert "state: retired (as written: Retired in 2024) [Cedar System Register.xlsx · Systems!H4]" in out
    assert "vendor page: Hazelmark Ltd (page vendor:hazelmark)" in out and "quotes (verbatim):" in out and len(out) <= 10000
    v = run(sysroom, "manage", action="page", args={"id": "vendor:alderline"})
    assert f"systems (pages): Alderline Ledger Suite ({ALD})" in v


def test_the_start_of_a_chat_counts_pages_by_kind_in_one_line(sysroom):
    line = PST.start_line(sysroom._store())
    assert line.startswith("Pages: 3 vendor, 0 contract and 7 system pages") and "\n" not in line and len(line) < 220


# ── forgetting ───────────────────────────────────────────────────────────────────────────────

def test_forgetting_a_register_takes_its_facts_and_a_system_only_it_names_goes(sysroom):
    sysroom._redact_document("Cedar Application List.xlsx")
    ids = _ids(sysroom)
    p = _page(sysroom, ALD)
    assert {f["source"]["doc_id"] for f in p["facts"]} == {"Cedar System Register.xlsx"}
    assert BEE not in ids                                          # a report that names a system does not make it one
    sysroom._redact_document(REPORT_NAME)
    sysroom._redact_document("Cedar System Register.xlsx")
    ids = _ids(sysroom)
    assert not [i for i in ids if i.startswith("system:")]
    blob = "".join(json.dumps(_page(sysroom, i)) for i in ids)
    assert "Alderline Ledger" not in blob and "Cedar System Register" not in blob and "end of support" not in blob
    assert "no page" in run(sysroom, "manage", action="page", args={"id": ALD})


def test_a_system_forgotten_while_a_rebuild_is_in_flight_is_never_served(sysroom, tmp_path, monkeypatch):
    from tests.test_cg265_leftovers import _Gate, _wait_flights
    monkeypatch.setattr(PST, "_FLIGHTS", {})
    monkeypatch.setattr(PST, "MIN_GAP", 0.0)
    monkeypatch.setattr(PST, "background", _REAL_BACKGROUND)
    _put(sysroom, tmp_path, "Cedar Extra List.xlsx", {"Apps": [["Application", "Owner"], ["Beechwood Mailer", "IT"]]})
    gate = _Gate(monkeypatch)
    PSV.listing(sysroom, person=True)                              # starts the background build; it has read the register
    assert gate.reached.wait(30)
    sysroom._redact_document("Cedar Extra List.xlsx")
    store = sysroom._store()
    assert PST.index(sysroom, stale_ok=True) is None and PSV.search_line(sysroom, "Is the Beechwood Mailer up?") is None
    got = {}
    t = threading.Thread(target=lambda: got.update(PSV.listing(sysroom, person=True, kind="system")), daemon=True)
    t.start()
    time.sleep(0.3)
    assert t.is_alive()
    gate.go.set()
    t.join(120)
    assert not t.is_alive()
    assert "Beechwood Mailer" not in json.dumps(got) and BEE in json.dumps(got)
    d = PST._dir(store)
    assert "Mailer" not in "".join(open(os.path.join(d, f), encoding="utf-8").read() for f in os.listdir(d))
    _wait_flights()


# ── what Reading stored ──────────────────────────────────────────────────────────────────────

REPORT2_NAME = "Cedar Systems Overview.docx"
REPORT2 = """# Systems overview

Willowcreek Payroll is run as a cloud service by Willowcreek.

The Elmstead Wiki was switched off in 2023.
"""


def _reading(name, doc, quote, fields, **kw):
    return {"origin": "reading", "name": name, "doc_id": doc, "document": doc, "fields": {"name": name, **fields},
            "fid": "f_" + name[:4].lower(), "where": None, "quote": quote, "start": None, "end": None,
            "also_written": kw.get("also", []), "sources": kw.get("sources", []), "state_class": kw.get("state"),
            "state_text": kw.get("state_text", "")}


@pytest.fixture
def readroom(sysroom, tmp_path, monkeypatch):
    sysroom.ingest_document(REPORT2_NAME, REPORT2, source=REPORT2_NAME)
    _put(sysroom, tmp_path, "Cedar Extra List.xlsx", {"Apps": [["Application", "Owner"], ["Payroll", "HR"]]})
    rows = [_reading("Willowcreek Payroll", REPORT2_NAME, "Willowcreek Payroll is run as a cloud service by Willowcreek.",
                     {"vendor": "Willowcreek", "hosting": "cloud", "category": "hr"}, also=["Payroll"],
                     sources=[{"document": REPORT2_NAME, "doc_id": REPORT2_NAME, "where": None, "quote": "Willowcreek Payroll is run as a cloud service by Willowcreek."}]),
            _reading("Elmstead Wiki", REPORT2_NAME, "The Elmstead Wiki was switched off in 2023.", {"category": "other"},
                     state="retired", state_text="switched off in 2023")]
    monkeypatch.setattr(SYS, "reading_rows", lambda ov: [dict(r, fields=dict(r["fields"])) for r in rows])
    PST.rebuild(sysroom)
    return sysroom


def test_what_reading_stored_is_used_marked_and_never_called(readroom):
    p = _page(readroom, "system:willowcreek-payroll")
    by = {f["role"]: f for f in p["facts"] if f.get("by_model")}
    assert set(by) == {"vendor", "hosting", "category"} and p["read_by_model"] is True
    q = by["vendor"]["source"]
    text = readroom._store().get_document(REPORT2_NAME)["text"]
    assert q["quote"] == "Willowcreek Payroll is run as a cloud service by Willowcreek." and text[q["char_start"]:q["char_end"]] == q["quote"]
    assert p["names"] == ["Payroll", "Willowcreek Payroll"] and p["title"] == "Willowcreek Payroll"                      # Reading's short name and the register's "Payroll": one page
    assert any(f["source"]["where"] == "Apps!B2" and f["value"] == "HR" for f in p["facts"])
    assert {d["role"] for d in p["documents"]} == {"register", "report"}
    wiki = _page(readroom, "system:elmstead-wiki")
    assert wiki["state"]["value"] == "retired" and wiki["state"]["by_model"] is True and wiki["state"]["text"] == "switched off in 2023"
    assert wiki["quotes"] == [] or all(q["source"]["doc_id"] == REPORT2_NAME for q in wiki["quotes"])
    assert "[read by a model]" in run(readroom, "manage", action="page", args={"id": "system:willowcreek-payroll"})


def test_a_forgotten_reading_document_leaves_nothing_of_its_systems(readroom):
    readroom._redact_document(REPORT2_NAME)
    ids = _ids(readroom)
    assert "system:elmstead-wiki" not in ids
    p = _page(readroom, "system:willowcreek-payroll")
    assert not p or not any(f.get("by_model") for f in p["facts"])
    assert "Willowcreek Payroll is run" not in "".join(json.dumps(_page(readroom, i)) for i in ids)


def test_no_page_is_built_by_a_model_or_the_network(sysroom, monkeypatch):
    import socket

    def boom(*a, **k):
        raise AssertionError("network")
    monkeypatch.setattr(socket.socket, "connect", boom)
    PST.forget(sysroom)
    assert any(r["kind"] == "system" for r in PST.rebuild(sysroom)["pages"])


# ── the first invented room ──────────────────────────────────────────────────────────────────

def _perfect_reading(key):
    """The systems a PERFECT Reading would have stored for the room, merged by the Overview's own `merge_tables` (its
    long-and-short and state rules): the room's answer key of reads, for the key documents about the company (not
    the other company's report). No model: this stands in for the stored fact sheet."""
    from canongraph.overview import factsheet as F
    texts = {n: SYS_TEXT[n] for n in SYS_TEXT}
    recs, keys = {}, []
    for rd in key["reads"]:
        if rd["qid"] != "t_systems" or key["files"][rd["file"]]["about"] != "subject":
            continue
        t = texts.get(rd["file"], "")
        a = {"id": "t_systems", "fields": rd["ans"]["fields"], "quote": rd["needle"], "start": max(0, t.find(rd["needle"]))}
        if rd["file"] not in recs:
            recs[rd["file"]] = {"answers": []}
            keys.append({"doc_id": rd["file"], "name": rd["file"], "priority": len(keys)})
        recs[rd["file"]]["answers"].append(a)
    return F.merge_tables(keys, recs)


SYS_TEXT: dict = {}


@pytest.fixture
def linden(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    from canongraph.pages import overview_read as OVR
    from sampleroom import make_room as MR
    key = MR.build(str(tmp_path / "room"))
    for n in sorted(key["_bytes"]):
        mem.ingest_file(str(tmp_path / "room" / n))
    SYS_TEXT.clear()
    for n in key["_bytes"]:
        if n.endswith((".pptx", ".docx")):
            d = mem._store().get_document(n)
            SYS_TEXT[n] = (d or {}).get("text") or ""
    tables = _perfect_reading(key)
    monkeypatch.setattr(OVR, "read", lambda S: {"tables": tables, "people": [], "people_other": [], "advisers": []})
    PST.rebuild(mem)
    return mem, key, tables


def test_the_first_room_every_register_fact_is_on_its_systems_page(linden):
    S, key, _tables = linden
    sp = key["system_pages"]
    pages = {r["id"]: PST.get(S, r["id"]) for r in PST.index(S)["pages"] if r["kind"] == "system"}

    def page_of(name):
        got = [p for p in pages.values() if name in p["names"]]
        assert len(got) == 1, (name, [p["id"] for p in got])
        return got[0]
    found, missing = 0, []
    for c in sp["cells"]:
        p = page_of(c["system"])
        ok = any(f["source"]["doc_id"] == c["file"] and f["source"]["where"] == f"{c['sheet']}!{c['cell']}" and f["value"] == c["value"]
                 and f["label"] == c["label"] for f in p["facts"])
        found += ok
        if not ok:
            missing.append((c["system"], c["sheet"], c["cell"], c["value"]))
    assert (found, len(sp["cells"])) == (len(sp["cells"]), len(sp["cells"])), missing[:10]
    # no fact of one system on another system's page: every table fact's row names this page's system
    owner = {(c["file"], f"{c['sheet']}!{c['cell']}"): c["system"] for c in sp["cells"]}
    wrong = []
    for p in pages.values():
        for f in p["facts"]:
            if f.get("by_model"):
                assert f["source"]["quote"] and f["source"]["doc_id"] and p["names"]
                continue
            who = owner[(f["source"]["doc_id"], f["source"]["where"])]
            if who not in p["names"]:
                wrong.append((p["title"], who, f["source"]["where"]))
    assert wrong == []
    for a, b in sp["one"]:
        assert page_of(a) is page_of(b) or page_of(a)["id"] == page_of(b)["id"]
    for a, b in sp["apart"]:
        assert page_of(a)["id"] != page_of(b)["id"]
    for name, state in sp["state"].items():
        assert page_of(name)["state"]["value"] == state, name
    for name, roles in sp["differs"].items():
        assert {d["role"] for d in page_of(name)["differences"]} >= set(roles)
    # every system the room's perfect reader found has a page, and the other company's has none
    named = {r["fields"]["name"] for t in ("t_systems", "t_systems_closed") for r in _tables.get(t, [])}
    named |= {a for t in ("t_systems", "t_systems_closed") for r in _tables.get(t, []) for a in r.get("also_written", [])}
    assert named and all(any(n in p["names"] for p in pages.values()) for n in named), [n for n in named if not any(n in p["names"] for p in pages.values())]
    # the other company's systems have no page (a retired or planned one of this company's keeps its own, marked)
    must_not = {m["value"] for m in key["must_not"] if m.get("section") == "systems" and m.get("value") and not m["id"].startswith("mn.sys.state.")}
    hit = sorted(n for p in pages.values() for n in must_not if n in p["names"])
    assert must_not and hit == [], hit
    reading_pages = [p for p in pages.values() if p["read_by_model"]]
    for p in pages.values():                                   # a quote is the document's own words
        for q in p["quotes"]:
            t = SYS_TEXT[q["source"]["doc_id"]]
            assert t[q["source"]["char_start"]:q["source"]["char_end"]] == q["text"]
    # the room's counts, pinned
    assert (found, len(sp["cells"])) == (285, 285) and len(pages) == 77 and len(reading_pages) == 54
    assert sorted(p["title"] for p in pages.values() if p["state"]["value"] == "retired") == ["Birchwell Archive v2", "Legacy Wiki"]
    assert [p["title"] for p in pages.values() if p["state"]["value"] == "planned"] == ["Hartmoor Planning"]
    assert sum(len(p["quotes"]) for p in pages.values()) == 41
    print(f"ROOM {found} of {len(sp['cells'])} register facts on the right system's page, {len(pages)} system pages "
          f"({len(reading_pages)} with facts read by a model), {sum(1 for p in pages.values() if p['state']['value'] == 'retired')} retired, "
          f"{sum(1 for p in pages.values() if p['state']['value'] == 'planned')} planned, {sum(len(p['quotes']) for p in pages.values())} quotes")


# ── person pages ─────────────────────────────────────────────────────────────────────────────

ORGSHEET = [["Name", "Position", "Reports to"],
            ["Alder Sorrel", "Chief Executive Officer", None],
            ["Birch Thorn", "Head of Finance", "Alder Sorrel"],
            ["Cedar Moss", "Head of IT", "Alder Sorrel"]]
PERSON_NOTE_DOC = "Cedar Board Minutes.docx"


@pytest.fixture
def peopleroom(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    _put(mem, tmp_path, "Cedar Organisation Chart.xlsx", {"Organisation": ORGSHEET})
    mem.ingest_document(PERSON_NOTE_DOC, "Birch Thorn presented the budget. Cedar Moss asked about the Alderline Ledger Suite.\nBirch Thorn agreed.",
                        source=PERSON_NOTE_DOC)
    PST.rebuild(mem)
    return mem


def _persons(S):
    return {r["title"]: r for r in PST.index(S)["pages"] if r["kind"] == "person"}


def test_a_person_page_states_title_and_reports_to_each_cited_to_its_cell(peopleroom):
    rows = _persons(peopleroom)
    assert set(rows) == {"Alder Sorrel", "Birch Thorn", "Cedar Moss"}
    p = PST.get(peopleroom, rows["Birch Thorn"]["id"])
    by = {f["role"]: f for f in p["facts"]}
    assert by["title"]["value"] == "Head of Finance" and by["title"]["source"]["where"] == "Organisation!A3" and "Head of Finance" in by["title"]["source"]["quote"]
    assert by["reports_to"]["value"] == "Alder Sorrel" and by["reports_to"]["source"]["where"] == "Organisation!C3"
    assert "organisation" not in by                                  # no organisation is stated: none is made up
    ceo = PST.get(peopleroom, rows["Alder Sorrel"]["id"])
    assert {f["role"] for f in ceo["facts"]} == {"title"}            # nothing is said about who the CEO reports to
    docs = {d["doc_id"]: d for d in p["documents"]}
    assert docs[PERSON_NOTE_DOC]["places"] == 2 and docs[PERSON_NOTE_DOC]["role"] == "mentions"
    assert docs["Cedar Organisation Chart.xlsx"]["role"] == "names them"
    assert "Cedar Moss" not in json.dumps(p["facts"]) and p["calls"] == []


def _ppl(name, org, role, doc, quote, where="Organisation!A2", call=False):
    pl = {"call": "Sync", "doc_id": doc, "date": "6 May 2026"} if call else {"document": doc, "doc_id": doc, "where": where, "quote": quote}
    return {"name": name, "role": role, "org": org, "also_written": [], "also_roles": [], "places": [pl], "calls": 1 if call else 0}


def test_two_people_of_one_name_in_two_organisations_are_two_pages_and_text_names_neither(peopleroom, monkeypatch):
    from canongraph.pages import overview_read as OVR
    d = "Cedar Organisation Chart.xlsx"
    ppl = [_ppl("Dune Ash", "Linden", "Head of Sales", d, "Dune Ash | Head of Sales | Linden"),
           _ppl("Dune Ash", "Sorrel Partners", "Partner", d, "Dune Ash | Partner | Sorrel Partners", "Organisation!A3"),
           _ppl("Fir Lane", None, "Head of Legal", d, "Fir Lane | Head of Legal", "Organisation!A4"),
           _ppl("Gum Reed", "Linden", "Head of HR", PERSON_NOTE_DOC, "never says it", "", call=False)]
    monkeypatch.setattr(OVR, "read", lambda S: {"tables": {}, "people": ppl, "people_other": [], "advisers": ["Sorrel Partners"]})
    peopleroom.ingest_document("Cedar Letter.docx", "Dune Ash wrote to Fir Lane.", source="Cedar Letter.docx")
    PST.rebuild(peopleroom)
    pages = [PST.get(peopleroom, r["id"]) for r in PST.index(peopleroom)["pages"] if r["kind"] == "person"]
    assert sorted(p["id"] for p in pages) == ["person:dune-ash-linden", "person:dune-ash-sorrel-partners", "person:fir-lane", "person:gum-reed-linden"]
    ash = [p for p in pages if p["title"] == "Dune Ash"]
    assert {f["value"] for p in ash for f in p["facts"] if f["role"] == "title"} == {"Head of Sales", "Partner"}
    assert all(f["source"]["quote"].endswith(p["org"]) for p in ash for f in p["facts"] if f["role"] in ("title", "organisation"))
    assert not any(d["doc_id"] == "Cedar Letter.docx" for p in ash for d in p["documents"])      # the text cannot say which
    fir = next(p for p in pages if p["title"] == "Fir Lane")
    assert any(d["doc_id"] == "Cedar Letter.docx" and d["places"] == 1 for d in fir["documents"])
    gum = next(p for p in pages if p["title"] == "Gum Reed")
    assert gum["facts"] == []                                        # a title no quote says is not stated
    ri = {r["id"]: r for r in PST.index(peopleroom)["pages"]}
    assert ri["person:dune-ash-linden"]["match"]["keys"] == [] and ri["person:fir-lane"]["match"]["keys"] == ["fir lane"]


def test_a_person_named_only_in_a_call_has_no_page_and_other_organisations_have_none(peopleroom, monkeypatch):
    from canongraph.pages import overview_read as OVR
    d = "Cedar Organisation Chart.xlsx"
    ppl = [_ppl("Hop Vale", "Linden", "CTO", "call-1", "", call=True), _ppl("Ivy Cross", "Linden", "CFO", d, "Ivy Cross | CFO")]
    other = [_ppl("Jade Hill", "Sorrel Partners", "Partner", d, "Jade Hill | Partner | Sorrel Partners"),
             _ppl("Kale Rowe", "Parent Holding", "Chairman", d, "Kale Rowe | Chairman | Parent Holding")]
    monkeypatch.setattr(OVR, "read", lambda S: {"tables": {}, "people": ppl, "people_other": other, "advisers": ["Sorrel Partners"]})
    PST.rebuild(peopleroom)
    assert set(_persons(peopleroom)) == {"Ivy Cross", "Jade Hill"}


def test_the_call_a_person_attended_is_listed_by_date_and_id(linden_people):
    S, key = linden_people
    ps = {r["title"]: PST.get(S, r["id"]) for r in PST.index(S)["pages"] if r["kind"] == "person"}
    reiter = ps["Markus Reiter"]
    assert reiter["calls"] == [{"id": "Linden IT workstream sync 2026-05-06.vtt", "date": "6 May 2026", "title": "Linden IT workstream sync"}]
    assert "WEBVTT" not in json.dumps(reiter) and ps["Anneliese Hofer"]["calls"] == []


def test_person_pages_are_served_listed_found_and_forgotten(peopleroom, monkeypatch):
    lst = json.loads(run(peopleroom, "manage", action="pages", args={"kind": "person"}))
    assert {p["title"] for p in lst["pages"]} == {"Alder Sorrel", "Birch Thorn", "Cedar Moss"} and lst["counts"]["person"] == 3
    first = run(peopleroom, "search", query="What does Birch Thorn do?").partition("\n")[0]
    assert first == 'A page exists for Birch Thorn: manage("page", {"id": "person:birch-thorn"})'
    out = run(peopleroom, "manage", action="page", args={"id": "person:birch-thorn"})
    assert "Reports to: Alder Sorrel [Cedar Organisation Chart.xlsx · Organisation!C3]" in out and "Head of Finance" in out
    assert PST.start_line(peopleroom._store()).count("person") == 1
    peopleroom._redact_document("Cedar Organisation Chart.xlsx")
    assert not _persons(peopleroom)
    blob = "".join(json.dumps(PST.get(peopleroom, r["id"])) for r in PST.index(peopleroom)["pages"])
    assert "Head of Finance" not in blob and "Cedar Organisation" not in blob


@pytest.fixture
def linden_people(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    from sampleroom import make_room as MR
    key = MR.build(str(tmp_path / "room"))
    for n in sorted(key["_bytes"]):
        mem.ingest_file(str(tmp_path / "room" / n))
    PST.rebuild(mem)
    return mem, key


def test_the_first_room_every_listed_person_has_a_page_with_title_and_reports_to(linden_people):
    S, key = linden_people
    from sampleroom import make_room as MR
    ps = {r["title"]: PST.get(S, r["id"]) for r in PST.index(S)["pages"] if r["kind"] == "person"}
    org = {n: (role, "Anneliese Hofer" if n != "Anneliese Hofer" else None) for n, role, _a, _o in MR.PEOPLE[:10]}
    org.update({n: (role, "Petra Vogl") for n, role, _fn in MR.ORG_EXTRA})
    ok = 0
    for n, (role, boss) in org.items():
        if n not in ps:                                  # the Overview keeps 30 people; those it keeps all have pages
            continue
        by = {}
        for f in ps[n]["facts"]:
            by.setdefault(f["role"], set()).add(f["value"])
        assert role in by["title"] or any(role in t for t in by["title"]), (n, by)
        assert by.get("reports_to", {None}) == ({boss} if boss else {None}), (n, by)
        ok += 1
    others = {"Corin Veal", "Dina Moss", "Rolf Gantner", "Ilse Brandl"}
    assert not others & set(ps)                           # another party's people have no page
    assert len(ps) == 30 and ok == 27
    for p in ps.values():
        assert all(f["source"]["quote"] and f["source"]["where"] for f in p["facts"])
    print(f"ROOM {len(ps)} person pages, {ok} of the org chart's people checked for title and reports-to")
