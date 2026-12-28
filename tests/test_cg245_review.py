"""cg245 - independent review of cg242 (the reading plan): each test fails without its fix. Invented names
only (Larch, Rowan, Sorrel, Alder, Fern, Cedar, Hazel, Birch, Juniper)."""
import pytest

from canongraph.overview import factsheet as F, plan as PL
from tests.test_cg167_overview import S, Fake, GOOD, _deal, _on  # noqa: F401
from tests.test_cg242_reading_plan import _wb


# ── check 5: a request list cut short by the call budget is continued, never all-or-nothing ──────────────

RL = "Book7.xlsx"          # a meaningless name, as on a real project


def _long_list(S, tmp_path):  # noqa: F811
    sheets = {}
    for sh, words in (("Hosting", "hosting"), ("Applications", "applications"), ("Security", "security")):
        rows = [["Ref", "Request", "Response", "Status"]]
        for i in range(6):
            rows.append([f"{sh[0]}{i + 1}", f"Please describe the {words} set-up, part {i + 1}, and who runs it.",
                         f"{sh} answer {i + 1}: the platform part {i + 1} runs on Rowan Stack {sh[0]}{i + 1} managed in-house.",
                         "Answered"])
        sheets[sh] = rows
    S.ingest_file(_wb(tmp_path, RL, sheets))


def _script():
    sc = dict(GOOD)
    sc[RL] = [{"id": "t_systems", "fields": {"category": "applications", "name": f"Rowan Stack {s}{i}"},
               "quote": f"the platform part {i} runs on Rowan Stack {s}{i} managed in-house."}
              for s in "HAS" for i in range(1, 7)]
    return sc


def test_a_request_list_cut_short_by_the_budget_keeps_its_finished_pieces_and_the_next_build_reads_only_the_rest(
        S, tmp_path, monkeypatch):  # noqa: F811
    _on(S)
    _long_list(S, tmp_path)
    monkeypatch.setattr(F, "PIECE_CHARS", 1200)                 # one sheet a piece: three pieces
    keys = [{"doc_id": RL, "role": "qa_answered"}]
    fake = Fake(_script())
    F.run(S, keys, "deal", spend=F.Spend(S, fake, "sonnet", 1))
    recs, missing = F.current(S, keys, "deal")
    rec = recs.get(RL)
    assert rec is not None, "the piece read under the budget was thrown away"
    assert missing == 1 and rec["qa"]["not_read"] == 12 and rec["qa"]["read"] == 6 and rec["qa"]["done"] == [1]
    assert len([a for a in rec["answers"] if a["id"] == "t_systems"]) == 6
    # the coverage line says how much is left
    plan = PL.Plan({RL: {"doc_id": RL, "name": RL, "kind": "qa_document", "about": "subject", "feeds": list(PL.SECTIONS),
                         "via_reader": [], "readers": [], "key": True, "coverage": None}})
    PL.fill_coverage(plan, {}, recs, [RL])
    assert "12 not read" in plan.records[RL]["coverage"]["phrase"]
    # the next build continues: pieces 2 and 3 only, then the list is complete
    fake2 = Fake(_script())
    F.run(S, keys, "deal", spend=F.Spend(S, fake2, "sonnet", 1))
    rec = F.current(S, keys, "deal")[0][RL]
    assert fake2.calls == 1 and "part 2 of 3" in fake2.prompts[0]
    assert rec["qa"]["done"] == [1, 2] and rec["qa"]["not_read"] == 6
    fake3 = Fake(_script())
    F.run(S, keys, "deal", spend=F.Spend(S, fake3, "sonnet", 10))
    recs, missing = F.current(S, keys, "deal")
    rec = recs[RL]
    assert missing == 0 and not rec.get("partial") and rec["qa"]["not_read"] == 0 and rec["qa"]["read"] == 18
    assert len({a["fields"]["name"] for a in rec["answers"] if a["id"] == "t_systems"}) == 18
    first = [p for p in fake3.prompts if "<listed-" not in p]          # the follow-ups aside (the fake lists every row)
    assert len(first) == 1 and "part 3 of 3" in first[0]
    # nothing is asked once it is complete
    fake4 = Fake(_script())
    F.run(S, keys, "deal", spend=F.Spend(S, fake4, "sonnet", 10))
    assert fake4.calls == 0


# ── check 2: market research fires only on strong evidence; the company's own papers are never set aside ──

from tests.test_cg242_reading_plan import _find, SECTOR  # noqa: E402

BOARD = ("Market outlook 2027\n\nBoard paper, March 2027. The Company expects demand from machine builders to grow "
         "by 4% a year. Our order book stands at 14 weeks. The Company plans a second line at its main plant.")
VDD_CHAPTER = ("3. Market study\n\nProject Rowan. The Target supplies fasteners to machine builders in the region. "
               "The market grew 3% a year since 2021 and the Target gained share.")
VDD_DE = ("Marktstudie\n\nDie Gesellschaft beliefert Maschinenbauer in der Region. Der Markt wuchs um 3% pro Jahr.")
TEASER = ("Sector overview and investment highlights\n\nProject Rowan: a leading supplier of fasteners. "
          "The Company has grown revenue each year since 2019.")
LEAGUE = ("Global Fastener Industry Report 2026\n\nPublished by Fernside Research. The industry grew 4% in 2025. "
          "League table of suppliers by revenue: Birch Fixings, Sorrel Bolts, Larch Fasteners, Juniper Screws. "
          "The Company profiles in chapter 4 cover the five largest suppliers.")


@pytest.mark.parametrize("name,head", [
    ("scan 004.pdf", BOARD), ("scan 011.pdf", VDD_CHAPTER), ("scan 012.pdf", VDD_DE), ("scan 013.pdf", TEASER)])
def test_the_company_s_own_paper_that_calls_it_the_company_or_by_its_code_name_is_not_market_research(name, head):
    assert _find([(name, head)]) == {}


def test_published_sector_research_that_names_the_company_once_in_a_league_table_stays_market_research():
    assert set(_find([("scan 020.pdf", LEAGUE), ("Fastener Industry Report 2026.pdf", SECTOR)])) == \
        {"scan 020.pdf", "Fastener Industry Report 2026.pdf"}


# ── checks 1 and 3: a common-size table never sets aside the company's own meaningless-named workbook ──

from canongraph.overview import market as MK, pnl as PNL  # noqa: E402
from tests.test_cg242_reading_plan import SUBJ  # noqa: E402

MARGINS = [["Line item", "2023", "2024", "2025"], ["Net sales", 100, 100, 100], ["Cost of goods sold", 61.2, 60.8, 61.5],
           ["Gross profit", 38.8, 39.2, 38.5], ["Personnel costs", 18.3, 18.1, 18.4], ["EBITDA", 12.0, 12.4, 11.8]]
SITES = [["Site", "City", "Country", "Type"], ["Main plant", "Graz", "Austria", "Production"],
         ["North depot", "Linz", "Austria", "Warehouse"], ["South office", "Maribor", "Slovenia", "Office"]]


def test_the_company_s_own_margin_workbook_that_never_names_it_is_not_set_aside(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Book3.xlsx", {"Sheet1": MARGINS, "Sheet2": SITES}))
    S.ingest_file(_wb(tmp_path, "Book4.xlsx", {"Sheet1": MARGINS}))
    S.ingest_file(_wb(tmp_path, "Fastener sector benchmark.xlsx", {"Sheet1": MARGINS}))
    store = F.store_of(S)
    reg = [{"doc_id": d["doc_id"], "name": d["source"], "head": d["text"][:4000]} for d in store.current_documents()]
    got = MK.find(store, reg, SUBJ)
    assert set(got) == {"Fastener sector benchmark.xlsx"}       # the sector word is the evidence; its absence is not


def test_a_small_company_with_flat_sales_in_thousands_keeps_its_statement(S, tmp_path):  # noqa: F811
    flat = [["Rowan Joinery - income statement"], ["EUR k"], [],
            ["Line item", "FY2023A", "FY2024A", "FY2025A"], ["Net sales", 100, 100, 100],
            ["Cost of goods sold", -61, -60, -62], ["Gross profit", 39, 40, 38], ["Personnel costs", -18, -18, -19],
            ["EBITDA", 12, 13, 11]]
    S.ingest_file(_wb(tmp_path, "Book5.xlsx", {"P&L": flat}))
    res = PNL.pnl(F.store_of(S), None, today_year=2026)
    assert res is not None and res["left_out"]["common_size_tables"] == 0


# ── check 5: a response that only points to a data-room index is not an answer ──────────────────────────

from canongraph.overview import qa as QA  # noqa: E402


@pytest.mark.parametrize("resp", ["see folder 4.2.1", "See 4.2.1", "Refer to VDR 3.1.4", "Please refer to document 2.3.1",
                                  "Refer to 4.2.1 and 4.2.2", "Provided in VDR", "Uploaded to the data room", "Uploaded",
                                  "See VDR", "VDR 4.2.1", "Siehe Ordner 4.2.1", "Voir dossier 4.2.1"])
def test_a_response_that_only_points_to_a_data_room_index_is_skipped(resp):
    assert QA.skip_reason(resp) == "see attached"


@pytest.mark.parametrize("resp", ["See 2.1: hosted at Cedar Cloud", "See folder 4.2.1 for the hosting contract with Cedar Cloud",
                                  "Version 4.2.1 of the Rowan ERP is live", "Uploaded nightly to Cedar Cloud backup"])
def test_a_response_with_content_beside_a_pointer_is_an_answer(resp):
    assert QA.skip_reason(resp) is None


def test_a_request_list_whose_every_response_is_a_folder_pointer_is_not_worth_a_key_document(S, tmp_path):  # noqa: F811
    rows = [["Ref", "Request", "Response", "Status"]] + [
        [f"4.{i}", f"Please provide the description of the hosting set-up, item {i}.", f"see folder 4.2.{i}", "Closed"]
        for i in range(1, 12)]
    S.ingest_file(_wb(tmp_path, "Book9.xlsx", {"IT": rows}))
    got = QA.scan(F.store_of(S))
    assert not QA.worth_reading(got.get("Book9.xlsx"))


def test_a_response_that_continues_on_the_next_row_is_part_of_its_pair(S, tmp_path):  # noqa: F811
    rows = [["Ref", "Request", "Response", "Status"]]
    for i in range(1, 7):
        rows.append([f"T{i}", f"Please describe the hosting set-up, part {i}, and who runs it.",
                     f"Part {i} is run in-house by the platform team.", "Answered"])
    rows.insert(5, [None, None, "The back-up copy is kept at Hazel Data in a second region.", None])
    S.ingest_file(_wb(tmp_path, "Book8.xlsx", {"Hosting": rows}))
    got = QA.pairs_of(F.store_of(S), "Book8.xlsx")
    first = got["pairs"][3]
    assert "Hazel Data" in first["response"] and "Part 4 is run in-house" in first["response"]
    fake = {"id": "t_systems", "fields": {"name": "Hazel Data"}, "quote": "The back-up copy is kept at Hazel Data in a second region."}
    assert QA.bind(fake, got["pairs"]) is first


# ── check 5: a response that says a system is NOT used (or was replaced) never makes it a system in use ──

NEG = [("We do not use Sorrel CRM; sales are tracked in Juniper Desk.", "Sorrel CRM", "Juniper Desk"),
       ("Sorrel CRM was replaced by Juniper Desk in 2023.", "Sorrel CRM", "Juniper Desk"),
       ("We moved away from Sorrel CRM last year and now run Juniper Desk.", "Sorrel CRM", "Juniper Desk"),
       ("Sorrel CRM is no longer used; Juniper Desk holds the customer records.", "Sorrel CRM", "Juniper Desk")]


@pytest.mark.parametrize("resp,gone,kept", NEG)
def test_a_system_the_response_says_is_not_used_is_never_a_system_in_use(S, tmp_path, resp, gone, kept):  # noqa: F811
    from tests.test_cg242_reading_plan import _qa_rows
    _on(S)
    rows = _qa_rows(8, extra=[["T95", "Applications", "Which customer relationship system do you use for sales?", resp, "Answered"]])
    S.ingest_file(_wb(tmp_path, RL, {"Applications": rows}))
    sc = dict(GOOD)
    sc[RL] = [{"id": "t_systems", "fields": {"category": "crm", "name": gone}, "quote": resp},
              {"id": "t_systems", "fields": {"category": "crm", "name": kept}, "quote": resp}]
    spend = F.Spend(S, Fake(sc), "sonnet", 5)
    rec = F.ask_document(S, spend, F.document(S, RL), "deal", role="qa_answered")
    names = {a["fields"]["name"] for a in rec["answers"] if a["id"] == "t_systems"}
    assert kept in names and gone not in names


@pytest.mark.parametrize("name,quote,gone", [
    ("Juniper Desk", "Sorrel CRM was replaced by Juniper Desk in 2023.", False),
    ("Sorrel CRM", "We replaced Sorrel CRM with Juniper Desk.", True),
    ("Juniper Desk", "We replaced Sorrel CRM with Juniper Desk.", False),
    ("Sorrel CRM", "Juniper Desk replaced Sorrel CRM in 2023.", True),
    ("Cedar Cloud", "We host the platform at Cedar Cloud, which has not had an outage.", False),
    ("Cedar Cloud", "Cedar Cloud is not only our host but also our backup site.", False),
    ("Juniper Desk", "Juniper Desk is used by all sales staff.", False)])
def test_only_the_words_around_the_name_decide_that_it_is_not_in_use(name, quote, gone):
    assert QA.not_in_use(name, quote) is gone


# ── check 4: one statement, one source: one unit and one basis per line of the quoted-passages statement ──

from canongraph.overview import page as PG  # noqa: E402


def _quoted():
    return {"revenue": {"value": "12,500,000", "unit": "USD", "period": "FY2024", "doc_id": "a.pdf", "document": "a.pdf",
                        "quote": "Revenue was USD 12,500,000 in 2024", "fid": "f1",
                        "also": [{"value": "13,100", "unit": "USD k", "period": "FY2025", "doc_id": "b.pdf", "document": "b.pdf",
                                  "quote": "Revenue USD k 13,100 (2025)"},
                                 {"value": "11.9", "unit": "EUR m", "period": "FY2023", "doc_id": "c.pdf", "document": "c.pdf",
                                  "quote": "Revenue EUR 11.9m (2023)"}]},
            "ebitda": {"value": "2.1", "unit": "USD m", "period": "FY2025", "doc_id": "b.pdf", "document": "b.pdf",
                       "quote": "Adjusted EBITDA USD 2.1m", "fid": "f2", "basis": "adjusted",
                       "also": [{"value": "1.9", "unit": "USD m", "period": "FY2024", "doc_id": "a.pdf", "basis": "reported",
                                 "quote": "EBITDA USD 1.9m"}]}}


def test_a_line_of_quoted_figures_has_one_unit_and_one_basis():
    fin = PG.financials([], None, _quoted())
    assert fin["passages"]["label"] == "From quoted passages"
    for m in fin["metrics"]:
        cells = [c for c in m["cells"].values() if c]
        assert len({c.get("unit") for c in cells}) == 1 and {c.get("unit") for c in cells} == {m["unit"]}, m
        assert len({c.get("basis") for c in cells}) == 1, m
    ns = next(m for m in fin["metrics"] if m["label"] == "Net sales")
    vals = {p: c["value"] for p, c in ns["cells"].items() if c}
    assert vals == {"FY2024": "12,500,000", "FY2025": "13,100,000"}        # thousands scaled to the line's unit; euros never beside dollars
    assert ns["cells"]["FY2025"]["scaled_from"] == "USD k"
    eb = {m["label"]: m for m in fin["metrics"] if m["label"].startswith("EBITDA")}
    assert set(eb) == {"EBITDA (adjusted)", "EBITDA (reported)"}


# ── check 7: what the page says was read is true: a register's rows count as facts of its document ──────

def test_a_site_register_and_a_management_table_are_counted_as_read_not_as_having_no_table(S, tmp_path):  # noqa: F811
    from canongraph.overview import build as BD
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, "Book3.xlsx", {"Sheet1": SITES + [["West plant", "Villach", "Austria", "Production"]]}))
    S.ingest_file(_wb(tmp_path, "Book6.xlsx", {"Management team": [["Name", "Position", "Since"], ["Greta Rowan", "Chief Executive Officer", 2019],
                                                         ["Albin Fern", "Chief Financial Officer", 2021],
                                                         ["Ilse Cedar", "Chief Operating Officer", 2020]]}))
    BD.collect(S, Fake())
    base = BD.collect(S, Fake())
    shown_sites = {s["source"]["doc_id"] for s in base["sec"]["locations"] if s.get("source")} if base["sec"].get("locations") else set()
    plan = base["plan"]
    people_docs = {a["source"]["doc_id"] for p in base["sec"]["people"] for a in p.get("appears") or [] if a.get("source")}
    assert "Book3.xlsx" in shown_sites and "Book6.xlsx" in people_docs           # the page shows their rows ...
    assert plan["Book3.xlsx"]["coverage"]["facts"].get("sites", 0) >= 4             # ... and says they were read
    assert plan["Book6.xlsx"]["coverage"]["facts"].get("people", 0) == 3
    assert plan["Book3.xlsx"]["coverage"]["skipped"] is None and plan["Book6.xlsx"]["coverage"]["skipped"] is None


# ── check 3: an index table (2019 = 100) is never the company's statement ────────────────────────────

def test_an_index_table_is_not_a_statement_of_money(S, tmp_path):  # noqa: F811
    idx = [["Index (2019 = 100)", "2019", "2020", "2021", "2022"], ["Net sales", 100, 104, 111, 118],
           ["Gross profit", 100, 102, 108, 113], ["EBITDA", 100, 98, 110, 121]]
    S.ingest_file(_wb(tmp_path, "Book1.xlsx", {"Sheet1": idx}))
    assert PNL.common_size_scan(F.store_of(S), ["Book1.xlsx"], today_year=2026)["Book1.xlsx"]["common"] == ["index"]
    assert PNL.pnl(F.store_of(S), None, today_year=2026) is None


# ── check 6: a German or French article is never a count ───────────────────────────────────────────────

from canongraph.overview import numwords as NW  # noqa: E402


@pytest.mark.parametrize("text,value", [
    ("Die Gesellschaft beschäftigt eine dreistellige Zahl von Mitarbeitern", NW.STATED_IN_WORDS),
    ("La société emploie une centaine de salariés", NW.STATED_IN_WORDS),
    ("eine Belegschaft von zweihundert Mitarbeitern", "200"),
    ("un effectif de quarante salariés", "40"),
    ("einhundert Mitarbeiter", "100"),
    ("vingt et un salariés", "21")])
def test_an_article_is_not_a_count_of_employees(text, value):
    assert NW.tile(text, "employees")["value"] == value
