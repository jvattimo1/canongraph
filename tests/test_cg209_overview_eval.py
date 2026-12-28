"""cg209 - the Overview's answer key: the invented room builds byte-identically, the key agrees with
the files, and the scored run with a scripted Claude (`--fake`, no model) cannot get worse unnoticed.

The numbers below are FLOORS recorded on the code as it was when this was written (ovw3/integration);
cg213 raised them to the fake run's numbers after its ten fixes (precision and recall 1.00 in every
section). A change that raises them may raise the floor here; one that lowers them must say why.
Defects the perfect-reader run shows are written as `xfail` expectations with the reason: when one is
fixed the test starts to pass and the mark should be removed."""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL = os.path.join(REPO, "scripts", "eval", "overview")


def _load(name):
    spec = importlib.util.spec_from_file_location("cg209_" + name, os.path.join(EVAL, name + ".py"))
    sys.path.insert(0, EVAL)
    try:
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(EVAL)
    return mod


MR = _load("make_room")


def _text_of(name, data):
    """Every string in a file, one per line (the plain-search target)."""
    import io
    if name.endswith(".docx"):
        import docx
        d = docx.Document(io.BytesIO(data))
        out = [p.text for p in d.paragraphs]
        for t in d.tables:
            for r in t.rows:
                out.append(" | ".join(c.text for c in r.cells))
        return "\n".join(out)
    if name.endswith(".pptx"):
        from pptx import Presentation
        out = []
        for sl in Presentation(io.BytesIO(data)).slides:
            for sh in sl.shapes:
                if sh.has_text_frame:
                    out += [p.text for p in sh.text_frame.paragraphs]
                if getattr(sh, "has_table", False) and sh.has_table:
                    for r in sh.table.rows:
                        out.append(" | ".join(c.text for c in r.cells))
        return "\n".join(out)
    if name.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        out = []
        for ws in wb.worksheets:
            for r in ws.iter_rows(values_only=True):
                out.append(" | ".join("" if v is None else str(v) for v in r))
        return "\n".join(out)
    return data.decode("utf-8")


@pytest.fixture(scope="module")
def room():
    return MR.build(None)


def test_the_room_builds_byte_identically(room):
    again = MR.build(None)
    assert {n: hashlib.sha256(d).hexdigest() for n, d in room["_bytes"].items()} == \
        {n: hashlib.sha256(d).hexdigest() for n, d in again["_bytes"].items()}
    assert json.dumps({k: v for k, v in room.items() if k != "_bytes"}, sort_keys=True) == \
        json.dumps({k: v for k, v in again.items() if k != "_bytes"}, sort_keys=True)
    assert len(room["_bytes"]) == 29 and sum(len(d) for d in room["_bytes"].values()) < 25_000_000


def test_the_room_has_what_the_brief_asks(room):
    from collections import Counter
    kinds = Counter(f["kind"] for f in room["facts"] if not f.get("tolerated"))
    assert kinds["system"] == 52 and kinds["site"] == 9 and kinds["country"] == 5
    assert kinds["customer"] == 15 and kinds["vendor"] >= 15 and kinds["person"] + kinds["person_other"] >= 14
    assert len(room["traps"]) >= 10 and len(room["must_not"]) > 50
    import pptx
    import io
    assert len(pptx.Presentation(io.BytesIO(room["_bytes"][MR.MP])).slides) >= 25
    assert len(pptx.Presentation(io.BytesIO(room["_bytes"][MR.DD])).slides) >= 60
    assert len(room["_bytes"][MR.CALL]) > 2000 and b"WEBVTT" in room["_bytes"][MR.CALL]


def test_every_figure_and_name_in_the_key_is_in_its_file(room):
    texts = {n: _text_of(n, d) for n, d in room["_bytes"].items()}
    bad = []
    for r in room["reads"]:
        t = texts[r["file"]]
        if r["needle"] not in t:
            bad.append((r["fact"], r["file"], r["needle"]))
            continue
        line = next(ln for ln in t.splitlines() if r["needle"] in ln)
        v = (r["ans"].get("value") or "")
        if not r["qid"].startswith("t_") and re.search(r"\d", str(v)):
            for tok in re.findall(r"\d[\d.,]*\d|\d", str(v)):
                if tok not in line:
                    bad.append((r["fact"], "figure", tok, line[:80]))
        for k, cell in (r["ans"].get("fields") or {}).items():
            if cell and k in ("name", "city", "label") and cell not in line:
                bad.append((r["fact"], k, cell, line[:80]))
    # the model workbook: every P&L cell of the key is in the sheet, on the row of its label
    fm = texts[MR.FM3]
    for f in room["facts"]:
        if f["kind"] == "pnl" and not f.get("tolerated") and f["line"] != "personnel":     # cg238: the personnel line is in the statutory summary
            row = next((ln for ln in fm.splitlines() if ln.split(" | ")[0] == f["label"]), None)
            idx = MR.YEARS.index(f["period"])
            cells = row.split(" | ") if row else []
            if not row or len(cells) < idx + 2 or abs(abs(float(cells[idx + 1])) - abs(f["value"])) > 1e-9:
                bad.append((f["id"], "pnl cell not in the model"))
    assert not bad, bad[:10]
    # the traps are in the files: a number three ways, a footnote, a restatement, a caption, a quarter
    im, mp, pr, dd = texts[MR.IM], texts[MR.MP], texts[MR.PROC], texts[MR.DD]
    assert "EUR 1,075m" in im and "EUR 1.075bn" in mp and "EUR 1 075m" in pr
    assert "(2) Employees: 4,820" in im and "more than 4,500" in im and "restated from EUR 1,018m to EUR 1,027m" in im
    assert "Figure 14" in dd and "Marrowgate Flow" in dd and "Q3 2026" in im
    assert "Marrowgate Flow" not in "\n".join(ln for ln in dd.splitlines() if not ln.startswith("Figure 14"))
    assert "Segment P&L - Valves" in texts[MR.FM3] and "version 2" in texts[MR.FM2]


# ── the scored run with a scripted Claude ─────────────────────────────────────────────────

@pytest.fixture(scope="module")
def fake_run(tmp_path_factory):
    work = tmp_path_factory.mktemp("cg209")
    out = str(work / "fake")
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, os.path.join(EVAL, "score.py"), "--fake", "--work", str(work / "w"), "--out", out],
                       capture_output=True, text=True, timeout=180, cwd=REPO)
    took = time.monotonic() - t0
    assert p.returncode == 0, p.stderr[-2000:]
    with open(out + ".json") as fh:
        rep = json.load(fh)
    rep["_seconds"] = took
    return rep


def test_the_fake_run_is_fast_and_makes_few_calls(fake_run):
    assert fake_run["_seconds"] < 180
    assert fake_run["totals"]["calls_made"] <= 30
    assert fake_run["totals"]["stopped"] == "finished"


def test_no_deliberately_wrong_answer_reaches_the_page(fake_run):
    inj = fake_run["injected"]
    assert inj["sent"] >= 9
    assert inj["reached_the_page"] == []


def test_nothing_that_must_not_appear_appears(fake_run):
    assert fake_run["must_not_hits"] == []
    assert fake_run["calls"]["agenda_is_a_call"] is False
    assert fake_run["calls"]["transcript_is_a_call"] is True


# floors: recall per section on the perfect reader, at what the code gives today
RECALL_FLOOR = {"tiles": 1.0, "deal facts": 1.0, "systems": 1.0, "sites": 1.0, "countries": 1.0, "customers": 1.0,
                "vendors": 1.0, "products": 1.0, "people": 1.0, "headcount": 1.0, "P&L cells": 1.0,
                "timeline suggestions": 1.0, "the one line": 1.0, "other people": 1.0}


@pytest.mark.parametrize("section,floor", sorted(RECALL_FLOOR.items()))
def test_recall_floor_per_section(fake_run, section, floor):
    got = fake_run["sections"][section]
    assert got["in_key"] > 0
    assert got["right"] / got["in_key"] >= floor - 1e-9, (section, got["missing_ids"])


@pytest.mark.parametrize("section", sorted(RECALL_FLOOR))
def test_precision_floor_per_section(fake_run, section):
    got = fake_run["sections"][section]
    assert got["wrong"] == 0, (section, got["wrong_rows"])


def test_total_recall_floor(fake_run):
    assert fake_run["totals"]["recall"] >= 0.99
    assert fake_run["totals"]["precision"] >= 0.99
    assert fake_run["subject"]["subject_found"] is True
    assert fake_run["calls"]["decisions_right"] == 3 and fake_run["calls"]["actions_right"] >= 4
    for n, a in (("systems", "category"), ("systems", "vendor"), ("customers", "share"), ("people", "role")):
        c = fake_run["sections"][n]["attrs"][a]
        assert c["wrong"] == 0


# ── defects the perfect-reader run showed (cg213 fixed all of them; kept as expectations) ──

def test_vendors_of_the_contract_list_are_shown(fake_run):
    assert fake_run["sections"]["vendors"]["recall"] >= 0.9


def test_the_newest_model_is_the_key_document(fake_run):
    assert not fake_run["key_documents"]["wrong_rows"]


def test_sites_are_not_listed_twice(fake_run):
    assert fake_run["sections"]["sites"]["precision"] == 1.0
    assert fake_run["sections"]["tiles"]["wrong"] == 0


def test_a_country_is_listed_once(fake_run):
    assert fake_run["sections"]["countries"]["precision"] == 1.0


def test_no_duplicate_dates_or_team_rows(fake_run):
    assert fake_run["sections"]["timeline suggestions"]["precision"] == 1.0
    assert fake_run["sections"]["headcount"]["precision"] == 1.0


def test_the_other_companys_report_is_set_aside(fake_run):
    assert fake_run["subject"]["set_aside_correctly"] == fake_run["subject"]["to_set_aside"]


def test_one_figure_in_three_notations_is_not_a_second_value(fake_run):
    assert fake_run["sections"]["tiles"]["same_figure_shown_as_other_value"] == 0


def test_all_key_people_are_shown(fake_run):
    assert fake_run["sections"]["people"]["recall"] == 1.0


# ── cg228: the first room's traps for accuracy round 4 ───────────────────────────────────────

def test_cg228_traps_are_in_the_key(room):
    ids = {m["id"] for m in room["must_not"]}
    assert {"mn.sys.state.Legacy Wiki", "mn.sys.state.Hartmoor Planning", "mn.site.state.Salzburg", "mn.site.state.Zilina",
            "mn.country.state.SK", "mn.site.peer.Kassel", "mn.country.peer.FI"} <= ids
    assert room["files"][MR.PEERS]["about"] == "other" and room["files"][MR.SITEREG]["about"] == "subject"


def test_cg228_a_peer_benchmark_is_set_aside_and_the_register_gives_no_closed_site(fake_run):
    assert fake_run["subject"]["to_set_aside"] >= 2 and fake_run["subject"]["set_aside_correctly"] == fake_run["subject"]["to_set_aside"]
    assert fake_run["subject"]["subject_documents_set_aside_wrongly"] == []
    assert fake_run["sections"]["sites"]["wrong"] == 0 and fake_run["sections"]["countries"]["wrong"] == 0
    assert fake_run["sections"]["systems"]["wrong"] == 0 and fake_run["must_not_hits"] == []


# ── cg227: the key measures section ─────────────────────────────────────────────────────────

def test_cg227_the_key_measures_are_in_the_key(room):
    kf = [f for f in room["facts"] if f["kind"] == "key_measure"]
    assert len(kf) >= 12 and {f["basis"] for f in kf} == {"actual", "budget"}
    ids = {m["id"] for m in room["must_not"] if m["section"] in ("key_measures", "anywhere")}
    assert {"mn.km.birch", "mn.km.month", "mn.km.forecast", "mn.km.ratio"} <= ids
    files = {r["file"] for r in room["reads"] if r["qid"] == "key_measures"}
    assert {MR.IM, MR.MP} <= files and room["files"][MR.DATABOOK]["about"] == "subject"


def test_cg227_the_key_measures_section_is_exact_in_the_fake_run(fake_run):
    got = fake_run["sections"]["key measures"]
    assert got["precision"] == 1.0 and got["recall"] >= 0.9 and got["wrong"] == 0
    assert got["attrs"]["unit"]["wrong"] == 0 and got["attrs"]["basis"]["wrong"] == 0
    assert {"forecast_shown_as_actual", "month_shown_as_year"} <= set(fake_run["injected"]["kinds_stopped"])
    assert fake_run["must_not_hits"] == []


def test_cg227_the_scorer_notices_a_forecast_shown_as_actual_a_month_as_a_year_and_a_computed_ratio(room):
    score = _load("score")
    cell = lambda v, basis: {"value": v, "unit": "%", "basis": basis, "source": {}}
    ov = {"key_measures": {"rows": [{"label": "On-time delivery", "unit": "%", "cells": {
        "FY2025": cell("88.4", "actual"), "FY2026": cell("95.5", "actual")}}]}}
    hits = []
    sec = score.key_measures_section(room, ov, hits)
    assert {"mn.km.month", "mn.km.forecast"} <= set(hits) and sec.wrong
    hits2 = []
    ov["key_measures"]["rows"][0]["cells"] = {"FY2026": cell("95.5", "forecast")}
    score.key_measures_section(room, ov, hits2)
    assert hits2 == []


# ── cg238: the traps of round 5, floors on the perfect reader ──────────────────────────────

def test_cg238_the_statement_with_years_down_the_rows_gives_the_personnel_line(fake_run):
    assert fake_run["sections"]["P&L cells"]["recall"] == 1.0
    assert fake_run["sections"]["P&L cells"]["precision"] == 1.0


def test_cg238_people_of_other_parties_are_listed_apart_and_table_people_are_found(fake_run):
    assert fake_run["sections"]["people"]["recall"] == 1.0 and fake_run["sections"]["people"]["wrong"] == 0
    assert fake_run["sections"]["other people"]["recall"] == 1.0
    assert not [h for h in fake_run["must_not_hit_detail"] if h["id"].startswith("mn.person.")]


def test_cg238_a_customer_list_outside_the_key_documents_and_a_register_with_both_sides(fake_run):
    assert fake_run["sections"]["customers"]["recall"] == 1.0 and fake_run["sections"]["customers"]["wrong"] == 0
    assert fake_run["sections"]["vendors"]["recall"] == 1.0 and fake_run["sections"]["vendors"]["wrong"] == 0
    assert not [h for h in fake_run["must_not_hit_detail"] if h["id"].startswith("mn.vendor.customer")]


def test_cg238_the_errata_note_corrects_the_headcount_tile(fake_run):
    assert fake_run["sections"]["tiles"]["recall"] == 1.0 and fake_run["sections"]["tiles"]["wrong"] == 0
    assert not [h for h in fake_run["must_not_hit_detail"] if h["id"] == "mn.emp_corrected"]


def test_cg238_the_sibling_divisions_report_is_set_aside_and_the_parents_is_not(fake_run):
    sj = fake_run["subject"]
    assert sj["set_aside"].get("Hazel Bakery Division Report.docx") == "other"
    assert "Alder Group Annual Report 2025.docx" not in sj["set_aside"]
    assert sj["set_aside_correctly"] == sj["to_set_aside"] == 3 and sj["subject_documents_set_aside_wrongly"] == []


# ── cg242: the sector report, the answered request list and the headcount in words ─────────────

def test_cg242_traps_are_in_the_key(room):
    ids = {m["id"] for m in room["must_not"]}
    assert {"mn.sector.costs", "mn.tile.sentence"} <= ids
    assert {f"mn.sys.request.{n}" for n in ("mallow", "nettle", "orchard", "pepper")} <= ids
    assert room["files"][MR.SECTOR]["about"] == "market" and room["files"][MR.QAREQ]["role"] == "qa_answered"
    qa = [f for f in room["facts"] if f["id"].startswith(("sys.qa.", "vendor.qa."))]
    assert sum(1 for f in qa if f["kind"] == "system") == 12 and sum(1 for f in qa if f["kind"] == "vendor") == 3
    assert any("hosted by Cypress Hosting" in r["needle"] for r in room["reads"] if r["file"] == MR.QAREQ)


def test_cg242_the_request_list_has_four_sheets_120_requests_and_a_third_unanswered(room):
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(room["_bytes"][MR.QAREQ]), data_only=True)
    rows = [r for ws in wb.worksheets for r in list(ws.iter_rows(values_only=True))[1:]]
    assert len(wb.worksheets) == 4 and len(rows) == 120
    assert sum(1 for r in rows if r[3] == "Open") == 40
    answers = "\n".join(str(r[2]) for r in rows)
    requests = "\n".join(str(r[1]) for r in rows)
    for nm in ("Mallow Reports", "Nettle Billing", "Orchard Sync", "Pepper Router"):
        assert nm in requests and nm not in answers
    for f in room["facts"]:
        if f["id"].startswith("sys.qa."):
            assert f["name"] in answers and f["name"] not in requests
    sector = _text_of(MR.SECTOR, room["_bytes"][MR.SECTOR])
    assert "Linden" not in sector and "100.0 | 100.0 | 100.0 | 100.0 | 100.0" in sector


def test_cg242_the_request_list_gives_its_systems_vendors_and_hosting_and_nothing_a_request_names(fake_run):
    assert fake_run["sections"]["systems"]["recall"] == 1.0 and fake_run["sections"]["systems"]["wrong"] == 0
    assert fake_run["sections"]["vendors"]["recall"] == 1.0 and fake_run["sections"]["vendors"]["wrong"] == 0
    assert not [h for h in fake_run["must_not_hit_detail"] if h["id"].startswith("mn.sys.request.")]
    assert "named_in_request" in fake_run["injected"]["kinds_stopped"] and fake_run["injected"]["reached_the_page"] == []
    assert fake_run["dropped_by_the_checks"]["quote_not_in_response"] == 4


def test_cg242_the_sector_report_is_about_the_market_and_never_the_statement(fake_run):
    sj = fake_run["subject"]
    assert sj["market_to_set_aside"] == 1 and sj["market_set_aside_correctly"] == 1
    assert fake_run["sections"]["P&L cells"]["precision"] == 1.0 and fake_run["sections"]["P&L cells"]["recall"] == 1.0
    assert not [h for h in fake_run["must_not_hit_detail"] if h["id"].startswith("mn.sector.")]
    assert fake_run["key_documents"]["wrong_rows"] == [] and fake_run["key_documents"]["missing_ids"] == []


def test_cg242_a_headcount_in_words_is_a_number_on_the_tile(fake_run):
    assert fake_run["sections"]["tiles"]["recall"] == 1.0 and fake_run["sections"]["tiles"]["wrong"] == 0
    assert "mn.tile.sentence" not in fake_run["must_not_hits"]
    assert fake_run["totals"]["calls_made"] <= 30 and fake_run["totals"]["must_not_hits"] == 0


def test_cg247_a_sites_headcount_listed_as_a_team_row_is_true_not_wrong(room):
    """The Team question asks for headcount by function OR by site: a site row with the site's own
    headcount is a true answer (neutral, like every tolerated row); a label that is no site is
    still wrong, and the required function rows are still required."""
    score = _load("score")
    ov = {"headcount": [{"label": "Linz", "count": {"value": 1720}}, {"label": "Atlantis", "count": {"value": 9}}]}
    out = score.headcount_section(room, ov, []).as_dict()
    assert out["neutral"] == 1 and out["wrong"] == 1 and out["right"] == 0 and out["missing"] == 6, out
