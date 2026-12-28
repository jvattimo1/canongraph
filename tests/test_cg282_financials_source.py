"""cg282 - the Overview's Financials come from the company's own statement, never from a purchased industry report's
cost-structure table, and the company's own small summary table (in a PDF's running text or in a document's
sentences) is read. Invented room only (`tests/cg282_room.py`: Tamarack Fieldworks, plant and tree names).

The room is imported ONCE (module fixture): a scripted Claude answers from the key, no model, no network."""
import copy
import re
import hashlib
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL = os.path.join(REPO, "scripts", "eval", "overview")

from tests import cg282_room as R  # noqa: E402


def _load_score():
    import importlib.util
    spec = importlib.util.spec_from_file_location("cg282_score", os.path.join(EVAL, "score.py"))
    sys.path.insert(0, EVAL)
    try:
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(EVAL)
    return mod


def _room_run(tmp_path_factory, name, reads=True):
    """The room imported and built once (`reads` False: Reading answered nothing, so no company name is known)."""
    saved = dict(os.environ)
    work = str(tmp_path_factory.mktemp(name))
    sc = _load_score()
    sys.path.insert(0, EVAL)
    try:
        import fake_claude
        key = R.build(work + "/room")
        if not reads:
            key = dict(key, reads=[])
        fake = fake_claude.FakeClaude(key, inject=False)
        S, base, ov, _secs = sc.run_project(work + "/room/files", work + "/home", fake, 40, key)
        yield {"S": S, "base": base, "ov": ov, "key": key, "sc": sc, "work": work}
    finally:
        sys.path.remove(EVAL)
        os.environ.clear()
        os.environ.update(saved)


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    yield from _room_run(tmp_path_factory, "cg282")


@pytest.fixture(scope="module")
def run_unknown(tmp_path_factory):
    """The same room when Reading did not say who the company is."""
    yield from _room_run(tmp_path_factory, "cg282u", reads=False)


def _digest(d):
    return {n: hashlib.sha256(open(os.path.join(d, n), "rb").read()).hexdigest() for n in sorted(os.listdir(d))}


def _cells(ov, line=None):
    out = {}
    for m in (ov.get("financials") or {}).get("metrics") or []:
        if line is None or m.get("line") == line:
            out[m["label"]] = {p: (c or {}).get("value") for p, c in m["cells"].items()}
    return out


# ── item 1: the room, and what the page showed before ────────────────────────────────────────

def test_the_room_is_deterministic_and_invented(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    R.build(str(a))
    R.build(str(b))
    assert _digest(a / "files") == _digest(b / "files")
    assert len(os.listdir(a / "files")) == 6
    assert R.CO == "Tamarack Fieldworks Inc."


def test_the_room_has_the_shapes_of_the_defect(run):
    st = run["S"]
    from canongraph.overview import factsheet as F
    store = F.store_of(st)
    text = {r["doc_id"]: r["text"] for r in store.query("SELECT doc_id, text FROM document")}
    im = text[R.IM]
    assert "THREE-YEAR FINANCIAL SUMMARY & 2027 FORECAST" in im
    assert "EBITDA (or Operating\nIncome)" in im          # the header split over two lines
    assert "2024 $ 412,300 $188,900 (-$61,500)" in im
    assert "2026* $601,400* $265,800* TBD" in im
    assert "2027 Forecast $ 2,150,000 $1,290,000 $ 410,000" in im and "*Extension" in im
    assert "2026 (extension year): Revenue $601,400; gross profit $265,800; EBITDA/operating income to be determined." in text[R.SUMMARY]
    assert "Net sales 100.0 100.0 100.0 100.0 100.0" in text[R.REPORT] or "Net sales: 100.0" in text[R.REPORT]


def test_the_page_before_the_stale_base_was_the_industry_share_table(run, monkeypatch):
    """What the owner saw: a page built before cg242 (no plan, no common-size check) served as it was. Reproduced by
    switching those two guards off for one build."""
    from canongraph.overview import build as BD, pnl as PNL, plan as PL
    monkeypatch.setattr(PNL, "common_size", lambda tb: None)
    monkeypatch.setattr(PL.Plan, "excluded", lambda self, section=None: set())
    base = BD.collect(run["S"], None, max_calls=0)
    base.pop("plan", None)                         # a base saved before the plan existed
    ov = BD.present(run["S"], base)
    fin = ov["financials"]
    docs = {c["source"]["doc_id"] for m in fin["metrics"] for c in m["cells"].values() if c}
    assert docs == {R.REPORT}
    cells = _cells(ov)
    assert cells["Net sales"] == {f"FY{y}": "100" for y in range(2022, 2027)}
    assert "Net income" in cells and "EBITDA" not in cells
    rp = ov["read_for_page"]
    assert (rp["documents"], rp["set_aside"]) == (0, 0)          # "What was read for this page": nothing


# ── what the current code does on a fresh build (the guards work when they run) ──────────────

def test_a_fresh_build_never_shows_the_share_table(run):
    ov = run["ov"]
    shown = {c["source"]["doc_id"] for m in ((ov.get("financials") or {}).get("metrics") or []) for c in m["cells"].values() if c}
    assert R.REPORT not in shown


# ── item 2: a share table and a document about the market never feed Financials, by rule ─────────

def test_a_saved_base_of_an_older_build_is_rebuilt_not_served(run, monkeypatch):
    """The stale base: saved before the reading plan and the share-table check, still `v` 4, served as it was."""
    from canongraph import derived
    from canongraph.overview import build as BD, view as V
    from canongraph.overview import factsheet as F
    assert BD.BASE_VERSION >= 5
    store = F.store_of(run["S"])
    store.__dict__.pop("_overview_base", None)
    monkeypatch.setattr(derived, "load", lambda s, name, default=None: {"v": 4, "state": "ready", "sec": {}})
    assert V.saved(run["S"]) is None


def test_a_table_of_percentages_is_never_a_statement():
    from types import SimpleNamespace as NS
    from canongraph.overview import pnl as PNL
    def tb(cells, **t):
        return NS(cells=cells, t=t, label_col=None)
    pct = {(ln, y, "FY", "actual"): {"value": v, "unit": "%"}
           for ln, vals in (("net_sales", (98.0, 99.0, 97.5)), ("cogs", (50.0, 51.0, 49.0)), ("gross_profit", (48.0, 48.0, 48.5)))
           for y, v in zip((2023, 2024, 2025), vals)}
    assert PNL.common_size(tb(pct)) == "percent_unit"
    money = {k: dict(c, unit="USD") for k, c in pct.items()}
    assert PNL.common_size(tb(money)) is None


def test_a_report_about_the_market_never_feeds_even_when_reading_named_no_company(run_unknown, monkeypatch):
    """No company name is known, and the share-table check is blind to this table (switched off): the document's own
    title says it is a published report about the market, so none of its tables is a candidate."""
    from canongraph.overview import build as BD, pnl as PNL
    monkeypatch.setattr(PNL, "common_size", lambda tb: None)
    S = run_unknown["S"]
    base = BD.collect(S, None, max_calls=0)
    assert base["plan"][R.REPORT]["kind"] == "market_research"
    ov = BD.present(S, base)
    shown = {c["source"]["doc_id"] for m in ((ov.get("financials") or {}).get("metrics") or []) for c in m["cells"].values() if c}
    assert R.REPORT not in shown


def test_the_tab_says_in_one_sentence_that_nothing_qualified():
    from canongraph.overview import build as BD
    plan = {R.REPORT: {"name": R.REPORT, "kind": "market_research"}, R.IM: {"name": R.IM, "kind": "company_narrative"}}
    note = BD.financials_note(None, plan)
    assert note.startswith("No statement of the company's own figures was found") and R.REPORT in note
    assert note.endswith(".") and "\n" not in note
    assert BD.financials_note({"metrics": [{"id": "m"}]}, plan) is None


# ── item 3: the company's own small summary table is read, every cell cited ──────────────────

IM_TEXT = ("Intro line.\n\nFinancial summary\n\nTHREE-YEAR FINANCIAL SUMMARY & 2027 FORECAST\n"
           "Year Revenue Gross Profit EBITDA (or Operating\nIncome)\n"
           "2024 $ 412,300 $188,900 (-$61,500)\n2025 $ 538,700 $247,100 (-$118,200)\n"
           "2026* $601,400* $265,800* TBD\n2027 Forecast $ 2,150,000 $1,290,000 $ 410,000\n*Extension\n\nMore text.\n")


def test_the_summary_table_in_running_text_is_read_cell_by_cell():
    from canongraph.overview import summary_table as ST
    rd = ST.read_text("im.pdf", "im.pdf", IM_TEXT)
    c = rd.cells
    assert c[("net_sales", 2024)]["value"] == 412300 and c[("net_sales", 2024)]["unit"] == "USD"
    assert c[("gross_profit", 2025)]["value"] == 247100
    assert c[("ebitda", 2024)]["value"] == -61500 and c[("ebitda", 2025)]["value"] == -118200      # brackets and a minus sign
    assert c[("ebitda", 2027)]["value"] == 410000
    assert c[("ebitda", 2026)]["value"] is None and c[("ebitda", 2026)]["not_stated"]               # TBD is not a zero
    assert c[("net_sales", 2026)]["starred"] and c[("net_sales", 2026)]["note"] == "Extension"
    assert c[("net_sales", 2027)]["basis"] == "forecast" and c[("net_sales", 2024)]["basis"] == "actual"
    assert rd.labels["ebitda"] == "EBITDA (or Operating Income)"                                    # as written, one measure
    for cell in c.values():                                                                        # every cell cited to its place
        assert re.sub(r"[\s()*]", "", IM_TEXT[cell["char_start"]:cell["char_end"]]) == re.sub(r"[\s()*]", "", cell["raw"])
        assert cell["quote"] in IM_TEXT and cell["cell"]


def test_sentences_are_read_the_same_way():
    from canongraph.overview import summary_table as ST
    txt = ("Summary\n2024: Revenue $412,300; gross profit $188,900; EBITDA/operating income -$61,500.\n"
           "2026 (extension year): Revenue $601,400; gross profit $265,800; EBITDA/operating income to be determined.\n"
           "2027 (forecast): Revenue $2,150,000; gross profit $1,290,000; EBITDA/operating income $410,000.\n")
    rd = ST.read_text("s.docx", "s.docx", txt)
    assert rd.cells[("ebitda", 2024)]["value"] == -61500
    assert rd.cells[("ebitda", 2026)]["not_stated"] and rd.cells[("ebitda", 2026)]["value"] is None
    assert rd.cells[("net_sales", 2027)]["basis"] == "forecast"
    assert txt[rd.cells[("net_sales", 2024)]["char_start"]:rd.cells[("net_sales", 2024)]["char_end"]] == "$412,300"


def test_a_share_table_in_text_is_not_read_as_a_statement():
    from canongraph.overview import summary_table as ST
    shares = ("Year Revenue Gross Profit EBITDA\n2022 $100 $46 $9\n2023 $100 $46 $9\n2024 $100 $47 $9\n")
    assert ST.read_text("x", "x", shares) is None
    plain = "Year Revenue Gross Profit EBITDA\n2022 412 188 61\n2023 538 247 118\n"
    assert ST.read_text("x", "x", plain) is None            # no currency symbol: no unit from a symbol, not read here


def test_the_page_shows_the_companys_own_figures_cited(run):
    ov = run["ov"]
    fin = ov["financials"]
    cells = _cells(ov)
    assert cells["Revenue"] == {"FY2024": "412300", "FY2025": "538700", "FY2026": "601400", "FY2027": "2150000"}
    assert cells["Gross Profit"]["FY2027"] == "1290000"
    assert cells["EBITDA (or Operating Income)"] == {"FY2024": "-61500", "FY2025": "-118200", "FY2026": "not stated", "FY2027": "410000"}
    docs = {c["source"]["doc_id"] for m in fin["metrics"] for c in m["cells"].values() if c}
    assert docs == {R.IM}                                    # the key document wins; the summary document agrees silently
    by = {m["label"]: m for m in fin["metrics"]}
    assert not any(c.get("also") for m in fin["metrics"] for c in m["cells"].values() if c)
    c26 = by["EBITDA (or Operating Income)"]["cells"]["FY2026"]
    assert c26.get("not_stated") and c26["source"]["quote"].startswith("2026*")
    assert by["Revenue"]["cells"]["FY2027"]["basis"] == "forecast"
    col = {c["id"]: c for c in fin["columns"]}
    assert col["FY2027"]["basis"] == "forecast" and col["FY2024"]["basis"] == "actual"
    assert ov["financials_note"] is None


def test_two_documents_that_differ_keep_the_key_document_and_say_the_other_differs():
    from canongraph.overview import summary_table as ST
    class Store:
        def query(self, sql, params=()):
            return [{"doc_id": "a.pdf", "source": "a.pdf", "text": IM_TEXT},
                    {"doc_id": "b.docx", "source": "b.docx", "text":
                     "2024: Revenue $400,000; gross profit $188,900; EBITDA/operating income -$61,500.\n"
                     "2025: Revenue $538,700; gross profit $247,100; EBITDA/operating income -$118,200.\n"}]
    pn = ST.read(Store(), [{"doc_id": "a.pdf", "name": "a.pdf"}])
    rev = next(l for l in pn["lines"] if l["id"] == "net_sales")
    assert rev["cells"]["FY2024"]["value"] == 412300 and rev["cells"]["FY2024"]["doc_id"] == "a.pdf"
    assert [a["value"] for a in rev["cells"]["FY2024"]["also"]] == [400000] and rev["cells"]["FY2024"]["also"][0]["doc_id"] == "b.docx"
    assert "also" not in rev["cells"]["FY2025"]                       # same figure in both: silent


# ── item 4: "What was read for this page" says what fed Financials and what was set aside, and why ──

def test_what_was_read_says_what_fed_financials_and_what_was_set_aside_and_why(run):
    rp = run["ov"]["read_for_page"]
    fin = rp["financials"]
    assert [(x["name"], x["role"]) for x in fin["fed"]] == [(R.IM, "the statement"), (R.SUMMARY, "states the same figures")]
    assert fin["set_aside"] == [{"doc_id": R.REPORT, "name": R.REPORT, "why": "about the market"}]
    rows = {r["name"]: r for r in rp["rows"]}
    assert rows[R.REPORT]["reason"] == "market research" and rows[R.REPORT]["why"] == "about the market" and rows[R.REPORT]["n_facts"] == 0
    assert rows[R.IM]["facts"].get("statement", 0) >= 10                     # the statement's cells, counted to the document that gave them
    assert R.SUMMARY not in {n for n, r in rows.items() if r["facts"].get("statement")}
    assert rp["documents"] == 6


def test_the_page_before_this_change_listed_nothing(run, monkeypatch):
    """The reproduction (a base with no plan) read 0 documents and 0 set aside; the shape of an empty plan stays honest."""
    from canongraph.overview import build as BD
    rp = BD.read_for_page({}, None, None)
    assert rp["documents"] == 0 and rp["financials"] == {"fed": [], "set_aside": [], "share_tables_left_out": 0}


# ── item 5: the new room's Financials answers are pinned in its own key and scored ───────────

def test_the_keys_financials_answers_are_pinned():
    k = R.build(None)
    pn = {f["id"]: f for f in k["facts"] if f["kind"] == "pnl"}
    assert len(pn) == 12
    assert {i: f["value"] for i, f in pn.items() if f["line"] == "net_sales"} == {
        "pnl.net_sales.2024": 412300.0, "pnl.net_sales.2025": 538700.0, "pnl.net_sales.2026": 601400.0, "pnl.net_sales.2027": 2150000.0}
    assert {i: f["value"] for i, f in pn.items() if f["line"] == "gross_profit"} == {
        "pnl.gross_profit.2024": 188900.0, "pnl.gross_profit.2025": 247100.0, "pnl.gross_profit.2026": 265800.0, "pnl.gross_profit.2027": 1290000.0}
    assert {i: f["value"] for i, f in pn.items() if f["line"] == "ebitda"} == {
        "pnl.ebitda.2024": -61500.0, "pnl.ebitda.2025": -118200.0, "pnl.ebitda.2026": None, "pnl.ebitda.2027": 410000.0}
    assert pn["pnl.ebitda.2026"]["not_stated"] is True
    assert len([m for m in k["must_not"] if m["section"] == "pnl"]) == 20          # every industry share the page must not show


def test_the_scored_run_has_every_financial_cell_right_and_none_of_the_industry_shares(run):
    key = run["key"]
    ov, base = run["ov"], run["base"]
    sc = run["sc"]
    hits: list = []
    sec = sc.pnl_section(key, ov, hits)
    assert (len(sec.right), len(sec.wrong), len(sec.missing)) == (12, 0, 0), (sec.wrong, sec.missing)
    assert hits == []


def test_a_shown_number_where_the_document_says_not_stated_is_scored_wrong(run):
    sc, key = run["sc"], run["key"]
    ov = copy.deepcopy(run["ov"])
    m = next(m for m in ov["financials"]["metrics"] if m["line"] == "ebitda")
    m["cells"]["FY2026"] = dict(m["cells"]["FY2026"], value="0", not_stated=False)
    sec = sc.pnl_section(key, ov, [])
    assert len(sec.wrong) == 1 and "not stated" in sec.wrong[0]["why"] and len(sec.missing) == 0 and len(sec.right) == 11
    ov2 = copy.deepcopy(run["ov"])
    m2 = next(m for m in ov2["financials"]["metrics"] if m["line"] == "ebitda")
    m2["cells"]["FY2026"] = None
    assert sc.pnl_section(key, ov2, []).missing == ["pnl.ebitda.2026"]


def test_the_room_dir_run_scores_the_new_room_end_to_end(tmp_path):
    import subprocess
    room = tmp_path / "room"
    R.build(str(room))
    out = str(tmp_path / "out")
    p = subprocess.run([sys.executable, os.path.join(EVAL, "score.py"), "--room-dir", str(room), "--fake", "--work", str(tmp_path / "w"), "--out", out],
                       capture_output=True, text=True, timeout=600, cwd=REPO)
    assert p.returncode == 0, p.stderr[-2000:]
    rep = json.load(open(out + ".json"))
    s = rep["sections"]["P&L cells"]
    assert (s["right"], s["wrong"], s["missing"]) == (12, 0, 0)
    assert rep["must_not_hits"] == []
