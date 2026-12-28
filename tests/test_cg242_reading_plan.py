"""cg242 - the Overview reads each document by what it IS: a reading plan per document, a reader for
question-and-answer workbooks, a published market report is never the company's statement, one
statement has one source, a number tile shows a number. Invented names only (Larch, Sorrel, Alder,
Fern, Cedar, Hazel, Birch)."""
import json

import pytest

from canongraph.overview import build as BD, factsheet as F, keydocs as K, plan as PL, subject as SJ
from tests.test_cg167_overview import S, Fake, GOOD, _deal, _on  # noqa: F401


def _wb(tmp_path, name, sheets):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sn, rows in sheets.items():
        ws = wb.create_sheet(sn)
        for r in rows:
            ws.append(list(r))
    p = tmp_path / name
    wb.save(p)
    return str(p)


def _d(did, head="", call=False, chars=5000):
    return {"doc_id": did, "name": did, "chars": chars, "head": head, "call": call}


# ── item 1: one reading plan per document ──────────────────────────────────────────────────

def test_the_plan_names_what_each_document_is():
    docs = [_d("Larch Information Memorandum.pdf"), _d("Larch Management Presentation.pptx"),
            _d("Larch Technology Due Diligence Report.pdf"), _d("Larch Financial Model v4.xlsx"),
            _d("Larch Services Agreement.docx"), _d("kickoff call.vtt", call=True),
            _d("random notes.md", "some thoughts")]
    p = PL.build(None, None, docs=docs, types={})
    kinds = {d: r["kind"] for d, r in p.records.items()}
    assert kinds["Larch Information Memorandum.pdf"] == "company_narrative"
    assert kinds["Larch Management Presentation.pptx"] == "company_narrative"
    assert kinds["Larch Technology Due Diligence Report.pdf"] == "dd_report"
    assert kinds["Larch Financial Model v4.xlsx"] == "statement_workbook"
    assert kinds["kickoff call.vtt"] == "call"
    assert kinds["random notes.md"] == "other"
    assert set(kinds.values()) <= set(PL.KINDS)


def test_an_unknown_document_feeds_a_section_only_through_a_reader():
    p = PL.build(None, None, docs=[_d("random notes.md")], types={})
    r = p.records["random notes.md"]
    assert r["kind"] == "other" and r["feeds"] == [] and set(r["via_reader"]) == set(PL.SECTIONS)
    assert p.excluded("sites") == set()             # not excluded: a reader may still find the subject's own table
    assert p.feeds("random notes.md", "sites")


def test_documents_that_feed_nothing_are_market_research_comparisons_and_other_companies():
    class Ctx:
        about = {"Peer study.xlsx": {"about": "other", "compares": True, "company": "several companies"},
                 "Birch report.pptx": {"about": "other", "company": "Birch"},
                 "Sector report.pdf": {"about": "other", "market": True, "company": "the market"},
                 "Larch IM.pdf": {"about": "subject"}}
        group = {"Group annual.pdf"}
    docs = [_d(n) for n in ("Peer study.xlsx", "Birch report.pptx", "Sector report.pdf", "Larch IM.pdf", "Group annual.pdf")]
    p = PL.build(None, Ctx(), docs=docs, types={})
    assert [p.records[d]["kind"] for d in ("Peer study.xlsx", "Birch report.pptx", "Sector report.pdf")] == \
        ["comparison", "other_company", "market_research"]
    assert p.records["Sector report.pdf"]["about"] == "market"
    for sec in PL.SECTIONS:
        assert p.excluded(sec) == {"Peer study.xlsx", "Birch report.pptx", "Sector report.pdf", "Group annual.pdf"}
    assert p.records["Larch IM.pdf"]["feeds"] == list(PL.SECTIONS)
    assert p.records["Peer study.xlsx"]["readers"] == []


def test_an_older_version_is_named_and_not_read_as_a_table_source():
    p = PL.build(None, None, docs=[_d("Larch model v1.xlsx"), _d("Larch model v2.xlsx")], types={}, older=["Larch model v1.xlsx"])
    assert p.records["Larch model v1.xlsx"]["kind"] == "older_version" and p.older_ids() == ["Larch model v1.xlsx"]
    assert p.records["Larch model v2.xlsx"]["kind"] == "statement_workbook"


def test_the_base_holds_the_plan_and_its_exclusions_equal_the_subject_context_s(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_document("Birch Logistics Technology Report.md", "# Birch Logistics Technology Report\n\n"
                      + "Birch Logistics runs its depots on Fern WMS. Birch Logistics employs 900 people. " * 12,
                      source="Birch Logistics Technology Report.md")
    base = BD.collect(S, Fake())
    plan = base["plan"]
    assert set(plan) >= {"Larch information memorandum.md", "Larch management presentation.md", "Larch canteen menu.md"}
    assert plan["Birch Logistics Technology Report.md"]["kind"] == "other_company"
    assert plan["Larch information memorandum.md"]["kind"] in ("company_narrative",)
    assert plan["Larch information memorandum.md"]["key"] is True
    assert "narrative questions" in plan["Larch information memorandum.md"]["readers"]
    sel = BD.select(S, F.store_of(S))
    for sec in PL.SECTIONS:
        assert sel["plan"].excluded(sec) == sel["ctx"].table_excluded()


# ── item 2: market research is not the company ──────────────────────────────────────────────
#
# The ordinary documents the rule must NOT fire on (written first, tested as hard as the cases it catches):
#   the company's own memorandum / presentation / annual report with a market chapter; a commercial due
#   diligence report ABOUT the company; the company's own internal market analysis (it names the company);
#   "marketing plan", "market risk policy", "industry standards checklist" (no report word after the market
#   word); a supply agreement of the sector; a document the person said is about the company; a project
#   whose subject is not known; the company's own common-size margin table beside its money table; a
#   five-year summary where revenue happens to be 100 in one year.

from canongraph.overview import market as MK, pnl as PNL

SUBJ = {"name": "Larch Fasteners GmbH", "by": "documents", "names": ["Larch Fasteners GmbH", "Larch Fasteners"]}


class _Store:
    def __init__(self, texts):
        self.texts = texts

    def query(self, sql, params=()):
        return [{"text": self.texts.get(params[0], "")}]


def _reg(items):
    return [{"doc_id": n, "name": n, "head": h} for n, h in items]


SECTOR = ("Global Fastener Industry Report 2026\n\nPublished by Fernside Research. The industry grew 4% in 2025. "
          "Cost structure by region is shown below. Distribution channels, raw steel prices and energy cost drive margins.")


def _find(items, texts=None, subj=SUBJ, skip=()):
    store = _Store(texts or {n: h for n, h in items})
    return MK.find(store, _reg(items), subj, skip=skip)


@pytest.mark.parametrize("name,head", [
    ("Fastener Industry Report 2026.pdf", SECTOR),
    ("Branchenstudie Verbindungselemente.pdf", "Branchenstudie\n\nDer Markt fuer Verbindungselemente wuchs 2025 um 4 Prozent."),
    ("Etude de marche des fixations.pdf", "Etude de marche\n\nLe marche des fixations a progresse de 4 pour cent."),
    ("Sector outlook Q3.pdf", "Sector outlook\n\nWe expect fastener demand to soften. Our rating of the sector is neutral."),
    ("Market study on industrial fasteners.docx", "Market study\n\nPublished in 2026 by an analyst house. Global demand 2025."),
])
def test_a_published_market_report_that_does_not_name_the_company_is_market_research(name, head):
    got = _find([(name, head)])
    assert got.get(name, {}).get("how") == "title", got


@pytest.mark.parametrize("name,head", [
    ("Larch Information Memorandum.pdf", "Larch Fasteners GmbH\n\nInformation memorandum. 6. Market overview: the market outlook is positive."),
    ("Larch Management Presentation.pptx", "Management presentation\n\nMarket study results: share 12%."),
    ("Larch Commercial Due Diligence Report.pdf", "Commercial due diligence report on Larch Fasteners\n\nMarket section: the market report says growth."),
    ("Larch Annual Report 2025.docx", "Larch Fasteners GmbH annual report\n\nMarket outlook: demand in our industry report stays flat."),
    ("Internal market analysis 2025.docx", "Market analysis\n\n" + "Larch Fasteners sees its share at 12%. " * 4),
    ("Marketing plan 2026.docx", "Marketing plan\n\nCampaigns for the year."),
    ("Market risk policy.pdf", "Market risk policy\n\nTreasury limits and hedging rules."),
    ("Industry standards checklist.docx", "Industry standards checklist\n\nISO items."),
    ("Industry supply agreement.docx", "Industry report supply agreement\n\nThe parties agree."),
    ("Kickoff notes.md", "Kickoff notes\n\nWe talked about the market a little."),
])
def test_the_company_s_own_documents_and_ordinary_words_are_not_market_research(name, head):
    texts = {name: head}
    assert _find([(name, head)], texts) == {}


def test_without_a_known_subject_nothing_is_classed():
    assert _find([("Fastener Industry Report 2026.pdf", SECTOR)], subj=None) == {}


def test_a_document_the_person_decided_about_is_never_classed():
    n = "Fastener Industry Report 2026.pdf"
    assert _find([(n, SECTOR)], skip=[n]) == {}


def test_a_report_that_discusses_the_company_at_length_is_about_the_company_too():
    n = "Fastener Industry Report 2026.pdf"
    texts = {n: SECTOR + " Larch Fasteners was the fastest grower. Larch Fasteners opened a plant. Larch Fasteners hired."}
    assert _find([(n, SECTOR)], texts) == {}
    texts = {n: SECTOR + " Larch Fasteners is listed once."}
    assert n in _find([(n, SECTOR)], texts)


COMMON = [["Cost structure of fastener makers, % of revenue"], [],
          ["Line item", "2021", "2022", "2023", "2024", "2025"],
          ["Net sales", 100, 100, 100, 100, 100],
          ["Cost of goods sold", 61.2, 60.8, 61.5, 60.1, 59.9],
          ["Gross profit", 38.8, 39.2, 38.5, 39.9, 40.1],
          ["Personnel costs", 18.3, 18.1, 18.4, 18.0, 17.9],
          ["EBITDA", 12.0, 12.4, 11.8, 13.2, 13.5]]
MONEY = [["Larch Fasteners - Income statement"], ["EUR k"], [],
         ["Line item", "FY2023A", "FY2024A", "FY2025A"],
         ["Net sales", 41000, 43000, 46000], ["Cost of goods sold", -24000, -25000, -26500],
         ["Gross profit", 17000, 18000, 19500], ["Personnel costs", -7000, -7300, -7600],
         ["EBITDA", 5000, 5600, 6300]]


def _scan(S, names):   # noqa: F811
    return PNL.common_size_scan(F.store_of(S), names, today_year=2026)


def test_a_table_whose_revenue_is_100_in_every_year_is_common_size_and_a_money_table_is_not(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Sector cost structure.xlsx", {"Costs": COMMON}))
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": MONEY}))
    got = _scan(S, ["Sector cost structure.xlsx", "Larch model.xlsx"])
    assert got["Sector cost structure.xlsx"]["common"] == ["revenue_is_100"] and got["Sector cost structure.xlsx"]["money"] == 0
    assert got["Larch model.xlsx"]["common"] == [] and got["Larch model.xlsx"]["money"] == 1


def test_common_size_by_its_words_and_by_costs_that_sum_to_100(S, tmp_path):  # noqa: F811
    words = [["Cost structure, % of net sales"], [], ["Line item", "2023", "2024", "2025"],
             ["Cost of goods sold", 61.2, 60.8, 61.5], ["Gross profit", 38.8, 39.2, 38.5],
             ["Personnel costs", 18.3, 18.1, 18.4], ["EBITDA", 12.0, 12.4, 11.8]]
    S.ingest_file(_wb(tmp_path, "Sector shares.xlsx", {"Shares": words}))
    sums = [["Line item", "2023", "2024", "2025"], ["Cost of goods sold", 60.0, 61.0, 60.5],
            ["Personnel costs", 25.0, 24.0, 24.5], ["Depreciation", 5.0, 5.0, 5.0], ["Other costs", 10.0, 10.0, 10.0]]
    S.ingest_file(_wb(tmp_path, "Sector mix.xlsx", {"Mix": sums}))
    got = _scan(S, ["Sector shares.xlsx", "Sector mix.xlsx"])
    assert got["Sector shares.xlsx"]["common"] == ["says_share"]
    assert got["Sector mix.xlsx"]["common"] == ["costs_sum_100"]


def test_a_five_year_summary_where_revenue_is_100_in_one_year_is_money(S, tmp_path):  # noqa: F811
    rows = [["Line item", "2021", "2022", "2023", "2024", "2025"],
            ["Net sales", 80, 90, 100, 110, 125], ["Cost of goods sold", -50, -55, -60, -66, -75],
            ["Gross profit", 30, 35, 40, 44, 50], ["EBITDA", 8, 10, 12, 14, 18]]
    S.ingest_file(_wb(tmp_path, "Larch summary.xlsx", {"Summary": rows}))
    assert _scan(S, ["Larch summary.xlsx"])["Larch summary.xlsx"] == {"common": [], "money": 1}


def test_the_company_s_own_margin_table_beside_its_money_table_stays_out_and_the_money_table_is_the_anchor(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch board pack.xlsx", {"P&L": MONEY, "Margins": COMMON}))
    res = PNL.pnl(F.store_of(S), None, today_year=2026)
    assert res["spine"]["sheet"] == "P&L" and res["left_out"]["common_size_tables"] == 1
    net = next(l for l in res["lines"] if l["id"] == "net_sales")
    assert [c["value"] for c in net["cells"].values()] == [41000, 43000, 46000]


def test_a_workbook_of_only_common_size_tables_gives_no_pnl(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Sector cost structure.xlsx", {"Costs": COMMON}))
    assert PNL.pnl(F.store_of(S), None, today_year=2026) is None


def test_a_sector_workbook_with_a_common_size_table_is_market_research_but_the_company_s_own_is_not(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Sector cost structure.xlsx", {"Costs": COMMON}))
    S.ingest_file(_wb(tmp_path, "Larch margin analysis.xlsx", {"Costs": [["Larch Fasteners margins"]] + COMMON[1:]}))
    S.ingest_file(_wb(tmp_path, "Larch board pack.xlsx", {"P&L": MONEY, "Margins": COMMON}))
    store = F.store_of(S)
    reg = MK_reg = [{"doc_id": d["doc_id"], "name": d["source"], "head": d["text"][:4000]} for d in store.current_documents()]
    got = MK.find(store, reg, SUBJ)
    assert set(got) == {"Sector cost structure.xlsx"} and got["Sector cost structure.xlsx"]["how"] == "common_size"


def test_the_sector_report_is_set_aside_listed_and_never_the_statement(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, "Fastener sector cost structure.xlsx", {"Costs": COMMON}))
    S.ingest_document("Fastener industry report.md", SECTOR, source="Fastener industry report.md")
    BD.collect(S, Fake())                                  # the memorandum names the company (the subject is learned)
    base = BD.collect(S, Fake())
    plan = base["plan"]
    assert plan["Fastener sector cost structure.xlsx"]["kind"] == "market_research"
    assert plan["Fastener industry report.md"]["kind"] == "market_research"
    assert plan["Fastener industry report.md"]["about"] == "market" and plan["Fastener industry report.md"]["feeds"] == []
    assert base["pnl"] is None
    sets = [g for g in base["other_companies"] if g.get("market")]
    assert len(sets) == 1 and {d["name"] for d in sets[0]["documents"]} == {"Fastener sector cost structure.xlsx", "Fastener industry report.md"}
    assert base["sec"]["key_documents"] and not {k["doc_id"] for k in base["sec"]["key_documents"]} & {"Fastener industry report.md"}


def test_use_it_anyway_brings_the_document_back(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_document("Fastener industry report.md", SECTOR, source="Fastener industry report.md")
    BD.collect(S, Fake())
    from canongraph.overview import personal as PS
    assert BD.collect(S, Fake())["plan"]["Fastener industry report.md"]["kind"] == "market_research"
    assert PS.set_doc_about(S, "Fastener industry report.md", "subject")
    again = BD.collect(S, Fake())["plan"]["Fastener industry report.md"]
    assert again["kind"] != "market_research" and again["about"] == "subject"


# ── item 3: one statement, one source ───────────────────────────────────────────────────────

from canongraph.overview import page as PG


def _cell(v, doc="Larch model.xlsx", unit="EUR k"):
    return {"value": v, "raw": str(v), "document": doc, "doc_id": doc, "table": "t", "sheet": "P&L", "page": None,
            "cell": "B5", "char_start": None, "char_end": None, "unit": unit, "basis": "actual", "scope": None,
            "label": "Net sales", "period": "FY2025"}


def _pnl(doc="Larch model.xlsx", lines=("net_sales", "gross_profit")):
    ids = ["FY2024", "FY2025"]
    vals = {"net_sales": (43000, 46000), "gross_profit": (18000, 19500), "ebitda": (5600, 6300)}
    return {"periods": [{"id": i, "label": i, "year": int(i[2:]), "part": "FY", "basis": "actual", "unit": "EUR k"} for i in ids],
            "lines": [{"id": ln, "label": PNL.LINE_INFO[ln][0], "group": PNL.LINE_INFO[ln][1],
                       "cells": {i: _cell(v, doc) for i, v in zip(ids, vals[ln])}, "yoy": {}, "yoy_computed": True} for ln in lines],
            "tables": [], "statements": [], "spine": {"doc_id": doc, "document": doc, "sheet": "P&L", "table": "t", "how": "anchor"},
            "left_out": {"unmapped_rows": 0, "partial_periods": 0}}


def _row(doc, metric, period, value, unit, did=None):
    return {"fid": f"{doc}-{metric}-{period}", "document": doc, "doc_id": did or doc, "where": "p.2",
            "quote": f"{metric} {value}", "start": 0, "end": 5,
            "fields": {"metric": metric, "period": period, "value": value, "unit": unit, "basis": "actual"}}


def _metrics(fin):
    return {m["label"]: m for m in fin["metrics"]}


def test_a_line_quoted_in_another_document_is_not_appended_to_the_statement():
    rows = [_row("Larch summary.pdf", "EBITDA (or operating income)", "FY2024", "5,600,000", "USD"),
            _row("Larch summary.pdf", "EBITDA (or operating income)", "FY2025", "6,300,000", "USD")]
    fin = PG.financials(rows, _pnl())
    assert set(_metrics(fin)) == {"Net sales", "Gross profit"} and all(m["from"] == "table" for m in fin["metrics"])


def test_a_line_quoted_in_the_statements_own_document_is_appended():
    rows = [_row("Larch model.xlsx", "EBITDA", "FY2025", "6.3", "EUR m")]
    fin = PG.financials(rows, _pnl())
    m = _metrics(fin)["EBITDA"]
    assert m["from"] == "passage" and m["cells"]["FY2025"]["value"] == "6.3"


def test_a_quoted_figure_that_ties_to_the_statement_stands_after_scaling_and_one_that_does_not_tie_never_does():
    anchor = {"value_num": 46000, "unit": "EUR k"}
    ok = lambda v, u, a=anchor, cur="EUR": PG.passage_ok({"value": v, "unit": u, "source": {"doc_id": "other"}}, "Larch model.xlsx", a, cur)  # noqa: E731
    assert ok("46.0", "EUR m") and ok("46,000,000", "EUR") and ok("46,050", "EUR k")
    assert not ok("45.0", "EUR m") and not ok("46.0", "USD m") and not ok("46.0", "EUR m", None)


def test_without_a_statement_table_the_block_is_only_the_quoted_figures_and_says_so():
    rows = [_row("Larch information memorandum.md", "Net sales", "FY2025", "41.2", "EUR m", "im"),
            _row("Larch information memorandum.md", "Net sales", "FY2024", "38.0", "EUR m", "im")]
    fin = PG.financials(rows, None)
    assert fin["passages"]["label"] == "From quoted passages" and "No statement table" in fin["passages"]["note"]
    assert set(_metrics(fin)) == {"Net sales"} and all(c["source"]["doc_id"] == "im" for c in fin["metrics"][0]["cells"].values() if c)


def test_the_project_with_a_sector_report_and_a_quoting_memorandum_shows_the_quoted_figures_only(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, "Fastener sector cost structure.xlsx", {"Costs": COMMON}))
    BD.collect(S, Fake())
    base = BD.collect(S, Fake())
    fin = base["sec"]["financials"]
    assert base["pnl"] is None and fin["passages"]["label"] == "From quoted passages"
    cells = {m["label"]: {p: c["value"] for p, c in m["cells"].items() if c} for m in fin["metrics"]}
    assert cells["Net sales"] == {"FY2024": "38.0", "FY2025": "41.2"}       # the company's own, not the sector's 100s
    assert "100" not in json.dumps(cells)
    srcs = {c["source"]["doc_id"] for m in fin["metrics"] for c in m["cells"].values() if c}
    assert srcs == {"Larch information memorandum.md"}


def test_a_project_with_a_statement_table_and_a_quoting_document_keeps_one_source(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": [r for r in MONEY if not r or r[0] != "EBITDA"]}))
    script = dict(GOOD)
    script["Larch information memorandum.md"] = list(GOOD["Larch information memorandum.md"]) + [
        {"id": "t_financials", "fields": {"metric": "EBITDA", "period": "FY2025", "value": "6.1", "unit": "EUR m", "basis": "actual"},
         "quote": "EBITDA reached EUR 6.1m in FY2025"}]
    BD.collect(S, Fake(script))
    base = BD.collect(S, Fake(script))
    assert [r["fields"]["metric"] for r in base["tables"]["t_financials"]] == ["EBITDA"]     # the passage was read ...
    assert base["pnl"]["spine"]["doc_id"] == "Larch model.xlsx"
    labels = [m["label"] for m in base["sec"]["financials"]["metrics"]]
    assert "Net sales" in labels and "EBITDA" not in labels                                  # ... and is not appended


# ── item 4: a reader for question-and-answer documents ─────────────────────────────────────
#
# The ordinary tables the rule must NOT fire on (written first): a contract register (counterparty + term), a
# risk register, an issues or actions log (action + owner + status, a comment column), a test-case list, a FAQ of a
# vendor's product brochure, a customer survey (counts as the response), an invoice, a glossary, meeting minutes, a
# customer feedback list, a support-ticket list (response TIME), a requests tracker (requested by, date, no
# response column).

from canongraph.overview import qa as QA


def _T(*labels, sheet="Sheet1", title="", row_count=10):
    return {"sql_name": "t", "sheet": sheet, "title": title, "row_count": row_count,
            "columns": [{"label": l, "name": l.lower().replace(" ", "_").replace(".", ""), "type": "TEXT"} for l in labels]}


@pytest.mark.parametrize("labels,kw", [
    (("Ref", "Category", "Request", "Response", "Status"), {}),
    (("No.", "Information Requested", "Management Response", "Date"), {}),
    (("Question", "Answer", "Date asked"), {"sheet": "Questions log"}),
    (("Nr.", "Anfrage", "Antwort"), {}),
    (("N°", "Demande", "Réponse", "Statut"), {}),
    (("#", "Request", "Comments from management"), {}),
    (("Item", "Description", "Response"), {"title": "Technology DD request list"}),
    (("Section", "Question", "Response"), {"sheet": "Questionnaire"}),
    (("Request / Question", "Company response", "Owner"), {"sheet": "Data requests"}),
])
def test_a_request_list_with_responses_is_recognised(labels, kw):
    spec = QA.classify(_T(*labels, **kw), "Larch tech request list.xlsx")
    assert spec and spec["request"] and spec["response"] and spec["request"] != spec["response"], labels


@pytest.mark.parametrize("labels,kw", [
    (("Counterparty", "Contract", "Term", "Expiry date", "Owner"), {}),
    (("Risk", "Likelihood", "Impact", "Mitigation", "Owner", "Comments"), {}),
    (("Issue", "Action", "Owner", "Status", "Comments"), {}),
    (("Item", "Action", "Owner", "Due", "Status", "Comment"), {}),
    (("Test case", "Steps", "Expected result", "Actual result", "Status", "Comments"), {}),
    (("Question", "Answer"), {"sheet": "Product FAQ"}),
    (("Question", "Answer"), {}),                                        # two text columns and nothing else: a FAQ, a glossary
    (("Ref", "Question", "Answer"), {"sheet": "FAQ"}),
    (("Question", "Response", "Agree", "Disagree"), {"title": "Customer survey results"}),
    (("Item", "Description", "Qty", "Unit price", "Comments"), {}),
    (("Term", "Definition"), {}),
    (("Topic", "Discussion", "Decision", "Action", "Owner"), {}),
    (("Customer", "Comment", "Rating", "Date"), {}),
    (("Ticket", "Request", "Response time (h)", "Status"), {}),
    (("Request", "Requested by", "Date", "Status"), {}),
    (("Request", "Response date", "Status"), {}),
])
def test_other_lists_are_not_question_and_answer_tables(labels, kw):
    assert QA.classify(_T(*labels, **kw), "Larch workbook.xlsx") is None, labels


@pytest.mark.parametrize("resp,why", [
    ("", "blank"), ("   ", "blank"), (None, "blank"), ("N/A", "not applicable"), ("Not applicable.", "not applicable"),
    ("See attached", "see attached"), ("see attached architecture diagram", "see attached"), ("To follow", "pending"),
    ("Pending", "pending"), ("Provided separately", "pending"), ("TBD", "not applicable"), ("Awaiting response", "pending"),
])
def test_a_response_that_only_points_elsewhere_is_skipped_with_a_reason(resp, why):
    assert QA.skip_reason(resp) == why


@pytest.mark.parametrize("resp", [
    "None", "Yes", "Pending migration of the ERP to the cloud is planned for 2027.", "Open source stack: Linux, Postgres and Go.",
    "Follows ISO 27001 and is audited every year.", "See section 4 for the hosting details: Cedar Cloud, north zone.",
    "We host at Cedar Cloud.", "Outstanding support from the vendor, 24/7."])
def test_an_answer_that_merely_starts_like_a_pointer_is_an_answer(resp):
    assert QA.skip_reason(resp) is None


def _qa_rows(n_answered=8, extra=()):
    rows = [["Ref", "Category", "Request", "Response", "Status"]]
    answers = ["We host the platform at Cedar Cloud, north zone, on virtual servers.",
               "The back end is written in Python and Go with a Postgres database.",
               "Releases ship every two weeks from a Gitea pipeline.",
               "Single sign-on runs through Alder Identity.",
               "The data is copied each night and kept for 35 days at a second site.",
               "The invoicing module is built in-house.",
               "Monitoring uses Birch Watch with an on-call rota of four developers.",
               "Source code is held in a private repository on Fern Forge."]
    for i in range(n_answered):
        rows.append([f"T{i + 1}", "Hosting" if i < 4 else "Applications", f"Please describe item {i + 1}: how is this part of the platform run and by whom?",
                     answers[i % len(answers)], "Answered"])
    rows += [["T90", "Hosting", "List the production servers and their regions.", "See attached", "Open"],
             ["T91", "Hosting", "State your recovery time objective in hours.", "", "Open"],
             ["T92", "Applications", "Which third party licences apply to the platform?", "N/A", "Closed"],
             ["T93", "Applications", "Provide the architecture overview for the platform.", "To follow", "Open"]]
    return rows + list(extra)


def test_a_workbook_gives_one_pair_per_answered_row_and_counts_the_skipped(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch tech request list.xlsx", {"Infrastructure": _qa_rows(8)}))
    st = F.store_of(S)
    info = QA.scan(st)["Larch tech request list.xlsx"]
    assert (info["answered"], info["total"]) == (8, 12) and info["skipped"] == {"see attached": 1, "blank": 1, "not applicable": 1, "pending": 1}
    assert info["domains"] == ["technology"] and QA.worth_reading(info)
    got = QA.pairs_of(st, "Larch tech request list.xlsx")
    assert len(got["pairs"]) == 8 and got["total"] == 12
    p = got["pairs"][0]
    assert p["ref"] == "T1" and p["cell"] == "Infrastructure!D2" and p["response"].startswith("We host the platform")
    assert p["char_start"] is not None


def test_a_numeric_response_column_and_a_table_without_enough_answers_are_not_read(S, tmp_path):  # noqa: F811
    survey = [["Ref", "Category", "Question", "Response"]] + [[f"S{i}", "Service", f"How satisfied are you with delivery item {i}?", 3 + i % 2] for i in range(10)]
    S.ingest_file(_wb(tmp_path, "Pulse results.xlsx", {"Pulse": survey}))
    few = _qa_rows(2)[:3] + [["T9", "Hosting", "Describe the hosting set-up in full detail please.", "", "Open"]] * 3
    S.ingest_file(_wb(tmp_path, "Larch small request list.xlsx", {"Hosting": few}))
    info = QA.scan(F.store_of(S))
    assert "Pulse results.xlsx" not in info
    assert "Larch small request list.xlsx" in info and not QA.worth_reading(info["Larch small request list.xlsx"])


def test_a_contract_register_a_risk_register_and_an_issues_log_in_workbooks_are_not_read(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch registers.xlsx", {
        "Contracts": [["Counterparty", "Contract", "Term", "Expiry date", "Owner"]] + [[f"Cedar {i}", f"Supply {i}", "3 years", "2027-01-01", "Finance"] for i in range(8)],
        "Risks": [["Risk", "Likelihood", "Impact", "Mitigation", "Owner", "Comments"]] + [[f"Server outage {i}", "medium", "high", "Second site for failover", "IT", "We watch the monitoring daily."] for i in range(8)],
        "Issues": [["Issue", "Action", "Owner", "Status", "Comments"]] + [[f"Late delivery number {i}", "Escalate to the supplier", "Ops", "Open", "Supplier promised a fix next week."] for i in range(8)]}))
    assert QA.scan(F.store_of(S)) == {}


def test_the_topic_of_a_sheet_is_decided_from_its_name_and_the_requests_words():
    assert QA.topic_of("Infrastructure", ["Which hosting provider do you use?"]) == "infrastructure"
    assert QA.topic_of("Sheet1", ["Describe the hosting provider and the servers and the data centre region"]) == "infrastructure"
    assert QA.topic_of("Team", ["How many developers and contractors work offshore?"]) == "organisation"
    assert QA.topic_of("Sheet1", ["Describe the annual licence cost and budget"]) == "costs"
    assert QA.topic_of("Sheet1", ["Hello"]) == "general"
    avail = ["company_name", "systems", "t_systems", "t_vendors", "t_team", "key_people", "revenue"]
    assert QA.questions_for(["infrastructure"], avail) == ["systems", "t_systems", "t_vendors"]
    assert QA.questions_for(["general", "costs"], avail) == avail


def test_pieces_batch_the_pairs_by_topic_inside_the_piece_size_and_a_long_list_costs_a_few_calls():
    def mk(g, tp, n):
        return [{"group": g, "topic": tp, "ref": f"{g[:2]}{i}", "request": f"Request number {i} about {g}", "response": f"Response number {i} about {g} " * 3,
                 "table": "t", "row": i, "column": "response", "sheet": g, "cell": None, "page": None, "char_start": None, "char_end": None}
                for i in range(n)]
    pairs = mk("Infrastructure", "infrastructure", 60) + mk("Applications", "applications", 60) + mk("Security", "security", 40) + mk("People", "organisation", 40)
    pcs = QA.make_pieces(pairs, 120_000)
    assert len(pairs) == 200 and len(pcs) == 1 and set(pcs[0]["topics"]) == {"infrastructure", "applications", "security", "organisation"}
    small = QA.make_pieces(pairs, 9_000)
    assert 3 <= len(small) <= 8 and sum(len(p["pairs"]) for p in small) == 200
    assert all(len(p["text"]) <= 9_000 for p in small)
    one = [p for p in small if "infrastructure" in p["topics"]]
    assert one, "a topic that fits is not split"


def test_an_answer_binds_only_to_the_response_that_holds_its_quote_never_to_a_request():
    pairs = [{"request": "Do you use Fern Forge for source code?", "response": "Source code is held in a private repository."},
             {"request": "Describe monitoring.", "response": "Monitoring uses Birch Watch."}]
    ans = lambda q, v: {"id": "t_systems", "value": v, "quote": q}  # noqa: E731
    assert QA.bind(ans("Monitoring uses Birch Watch.", "Birch Watch"), pairs) is pairs[1]
    assert QA.bind(ans("RESPONSE: Monitoring uses Birch Watch.", "Birch Watch"), pairs) is pairs[1]
    assert QA.bind(ans("Do you use Fern Forge for source code?", "Fern Forge"), pairs) is None
    assert QA.bind(ans("Fern Forge for source code? Source code is held", "Fern Forge"), pairs) is None


QA_NAME = "Larch technology request list.xlsx"
TRAP_REQ = "Do you still run Marrowgate Flow for scheduling, or has it been retired and replaced?"


def _qa_workbook(S, tmp_path):  # noqa: F811
    rows = _qa_rows(8, extra=[["T94", "Applications", TRAP_REQ, "Scheduling is done in a shared spreadsheet owned by operations.", "Answered"]])
    S.ingest_file(_wb(tmp_path, QA_NAME, {"Infrastructure": rows}))


def _qa_script(extra=()):
    script = dict(GOOD)
    script[QA_NAME] = [
        {"id": "t_systems", "fields": {"category": "infrastructure", "name": "Cedar Cloud", "vendor": "Cedar Cloud", "hosting": "cloud"},
         "quote": "We host the platform at Cedar Cloud, north zone, on virtual servers."},
        {"id": "t_systems", "fields": {"category": "security", "name": "Alder Identity", "vendor": "Alder"},
         "quote": "Single sign-on runs through Alder Identity."},
        {"id": "t_systems", "fields": {"category": "infrastructure", "name": "Marrowgate Flow"}, "quote": TRAP_REQ},      # named only in a request
        {"id": "t_systems", "fields": {"category": "infrastructure", "name": "Marrowgate Flow"},
         "quote": "Scheduling is done in a shared spreadsheet owned by operations."},                                    # name not in the response
        {"id": "t_vendors", "fields": {"name": "Fern Forge", "purpose": "source code"}, "quote": "Source code is held in a private repository on Fern Forge."},
        *extra]
    return script


def test_an_answered_request_list_is_a_key_document_of_its_own_role_beside_the_model(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, "Larch Financial Model v4.xlsx", {"P&L": MONEY}))
    _qa_workbook(S, tmp_path)
    keys = {k["name"]: k for k in BD.collect(S, Fake(_qa_script()))["sec"]["key_documents"]}
    assert keys[QA_NAME]["role"] == "qa_answered" and keys[QA_NAME]["priority"] == K.ROLES["dd_report"]["priority"]
    assert keys["Larch Financial Model v4.xlsx"]["role"] == "financial_model"


def test_an_unanswered_request_list_keeps_its_request_list_role(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    rows = [["Ref", "Category", "Request", "Response", "Status"]] + [[f"T{i}", "Hosting", f"Please describe the hosting item number {i} in detail.", "", "Open"] for i in range(10)]
    S.ingest_file(_wb(tmp_path, "Larch request list.xlsx", {"Hosting": rows}))
    keys = {k["name"]: k for k in BD.collect(S, Fake())["sec"]["key_documents"]}
    assert "Larch request list.xlsx" not in keys or keys["Larch request list.xlsx"]["role"] == "request_list"


def test_the_questions_are_asked_over_the_pairs_and_only_a_response_is_evidence(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    _qa_workbook(S, tmp_path)
    fake = Fake(_qa_script())
    base = BD.collect(S, fake)
    prompts = [p for p in fake.prompts if f'Document: "{QA_NAME}' in p]
    assert len(prompts) == 1                                           # a whole workbook, one call
    p = prompts[0]
    assert "REQUEST: Please describe item 1" in p and "RESPONSE: We host the platform at Cedar Cloud" in p
    assert "only a RESPONSE states" in p and "Copy every quote from a RESPONSE line" in p
    assert '"id": "t_systems"' in p and '"id": "revenue"' not in p      # only the topic's questions
    assert "See attached" not in p and "To follow" not in p              # the unanswered rows are not sent
    rows = {r["fields"]["name"]: r for r in base["tables"]["t_systems"] if r["doc_id"] == QA_NAME}
    assert set(rows) == {"Cedar Cloud", "Alder Identity"}                # the trap named in a request, and a name not in the response, are dropped
    assert rows["Cedar Cloud"]["where"] == "Infrastructure!D2" and rows["Cedar Cloud"]["quote"].startswith("We host the platform")
    assert {r["fields"]["name"] for r in base["tables"]["t_vendors"] if r["doc_id"] == QA_NAME} == {"Fern Forge"}
    rec = next(x for x in _facts_payloads(S) if x["doc_id"] == QA_NAME)
    assert rec["dropped"]["quote_not_in_response"] == 1 and rec["dropped"]["name_not_in_quote"] == 1
    assert rec["qa"]["pairs"] == 9 and rec["qa"]["requests"] == 13 and rec["qa"]["not_read"] == 0 and rec["qa"]["skipped"]["blank"] == 1
    assert "Marrowgate Flow" not in json.dumps(base["sec"]["technology"])


def _facts_payloads(S):  # noqa: F811
    return F.payloads(F.store_of(S), "answers")


def test_a_quote_that_crosses_from_the_request_into_the_response_is_dropped(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    _qa_workbook(S, tmp_path)
    script = _qa_script()
    script[QA_NAME] = [{"id": "t_systems", "fields": {"name": "Cedar Cloud"},
                        "quote": "Please describe item 1: how is this part of the platform run and by whom? RESPONSE: We host the platform at Cedar Cloud"}]
    base = BD.collect(S, Fake(script))
    assert not [r for r in base["tables"].get("t_systems", []) if r["doc_id"] == QA_NAME]


def test_when_the_budget_cuts_a_request_list_short_the_coverage_says_how_many_pairs_were_not_read(S, tmp_path):  # noqa: F811
    _on(S)
    _qa_workbook(S, tmp_path)
    doc = F.document(S, QA_NAME)
    spend = F.Spend(S, Fake(_qa_script()), "sonnet", 0)
    rec = F.ask_document(S, spend, doc, "deal", role="qa_answered")
    assert rec["complete"] is False and rec["qa"]["pairs"] == 9 and rec["qa"]["not_read"] == 9 and rec["answers"] == []
    assert spend.qa[QA_NAME]["not_read"] == 9
    spend = F.Spend(S, Fake(_qa_script()), "sonnet", 5)
    rec = F.ask_document(S, spend, doc, "deal", role="qa_answered")
    assert rec["complete"] and rec["qa"]["read"] == 9 and rec["qa"]["pieces"] == 1


def test_a_document_that_is_not_a_request_list_is_asked_as_before(S, tmp_path):  # noqa: F811
    _on(S)
    _qa_workbook(S, tmp_path)
    doc = F.document(S, QA_NAME)
    spend = F.Spend(S, Fake(_qa_script()), "sonnet", 5)
    F.ask_document(S, spend, doc, "deal", role="financial_model")
    assert "REQUEST:" not in "".join(spend.caller.prompts) and "only a RESPONSE" not in "".join(spend.caller.prompts)


def test_the_prompt_version_was_bumped_once():
    assert F.PROMPT_VERSION == 7 and F.PREVIOUS_PROMPTS[0] == 6


# ── item 5: a number tile shows a number ────────────────────────────────────────────────────

from canongraph.overview import numwords as NW


@pytest.mark.parametrize("text,n", [
    ("nine", 9), ("twenty-one", 21), ("ninety-nine", 99), ("one hundred and twenty", 120), ("two hundred", 200),
    ("twelve hundred", 1200), ("three thousand", 3000), ("two thousand five hundred", 2500), ("a hundred", 100),
    ("neun", 9), ("einundzwanzig", 21), ("neunundneunzig", 99), ("hundert", 100), ("zweihundert", 200),
    ("dreihundertfuenfzig", 350), ("zweitausend", 2000), ("dreitausendzweihundert", 3200),
    ("neuf", 9), ("vingt et un", 21), ("soixante-dix", 70), ("quatre-vingt-dix-sept", 97), ("quatre-vingts", 80),
    ("cent", 100), ("deux cents", 200), ("mille", 1000), ("trois mille cinq cents", 3500), ("soixante et onze", 71),
])
def test_number_words_are_read_as_the_count_they_state(text, n):
    got = NW.counts(text)
    assert [c["n"] for c in got] == [n]


def test_two_numbers_next_to_each_other_are_two_counts_not_their_sum():
    assert [c["n"] for c in NW.counts("nine seven")] == [9, 7]


OWNER_SENTENCE = "nine Dutch-based employees and seven full-time offshore contracted programmers"


@pytest.mark.parametrize("text,value", [
    (OWNER_SENTENCE, "9"), ("about forty people", "40"), ("sixteen employees plus nine contractors", "16"),
    ("seven contractors and sixteen employees", "16"), ("neun Mitarbeiter und sieben externe Programmierer", "9"),
    ("neuf salariés et sept prestataires externes", "9"), ("one hundred and twenty staff", "120"),
    ("nine in the Netherlands and seven offshore contractors", "9"),
])
def test_the_employees_tile_shows_the_count_of_employees_and_never_adds_contractors(text, value):
    got = NW.tile(text, "employees")
    assert got["value"] == value and got["words"] is False and got["note"] == text


@pytest.mark.parametrize("text", [
    "a small team", "seven offshore contracted programmers", "nine employees and seven part-time employees",
    "eine kleine Mannschaft", "twelve months of hiring", "one of our plants",
])
def test_when_no_count_of_employees_can_be_read_the_tile_says_stated_in_words(text):
    got = NW.tile(text, "employees")
    assert got == {"value": "Stated in words", "note": text, "words": True}


def test_an_answer_with_digits_is_left_alone():
    assert NW.tile("412 employees", "employees") is None and NW.tile("EUR 41.2m", "revenue") is None


def test_a_tile_in_headline_type_is_a_number_or_stated_in_words_never_a_sentence():
    f = {"fid": "f1", "kind": "number", "value": OWNER_SENTENCE, "document": "d", "doc_id": "d", "where": None, "quote": OWNER_SENTENCE, "period": "2025",
         "values": [{"value": "412", "document": "e", "doc_id": "e", "quote": "412 employees", "period": "2025"}]}
    t = PG.tiles({"employees": f}, {}, True)
    emp = next(x for x in t if x["key"] == "employees")["fact"]
    assert emp["value"] == "9" and emp["note"] == OWNER_SENTENCE and "words" not in emp and emp["also"][0]["value"] == "412"
    f2 = {**f, "value": "a small team", "quote": "a small team", "values": []}
    emp2 = next(x for x in PG.tiles({"employees": f2}, {}, True) if x["key"] == "employees")["fact"]
    assert emp2["value"] == "Stated in words" and emp2["words"] is True and emp2["note"] == "a small team"
    f3 = {**f, "value": "EUR 41.2m", "values": []}
    emp3 = next(x for x in PG.tiles({"revenue": f3}, {}, True) if x["key"] == "revenue")["fact"]
    assert emp3["value"] == "41.2" and "note" not in emp3


def test_the_headcount_tile_of_a_project_whose_document_states_it_in_words(S):  # noqa: F811
    _on(S)
    S.ingest_document("Larch information memorandum.md", "# Larch Fasteners information memorandum\n\n"
                      "Larch Fasteners GmbH makes industrial fasteners. As of 2026 the team is " + OWNER_SENTENCE + ".\n", source="Larch information memorandum.md")
    script = {"Larch information memorandum.md": [
        {"id": "company_name", "value": "Larch Fasteners GmbH", "quote": "Larch Fasteners GmbH makes industrial fasteners"},
        {"id": "employees", "value": OWNER_SENTENCE, "quote": "As of 2026 the team is " + OWNER_SENTENCE, "period": "2026"}]}
    base = BD.collect(S, Fake(script))
    tile = next(t for t in base["sec"]["tiles"] if t["key"] == "employees")["fact"]
    assert tile["value"] == "9" and tile["note"] == OWNER_SENTENCE


# ── item 6: what was read ───────────────────────────────────────────────────────────────────

def test_the_plan_records_what_each_reader_read_and_why_a_document_fed_nothing(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, "Fastener sector cost structure.xlsx", {"Costs": COMMON}))
    _qa_workbook(S, tmp_path)
    BD.collect(S, Fake(_qa_script()))
    plan = BD.collect(S, Fake(_qa_script()))["plan"]
    qa = plan[QA_NAME]["coverage"]
    assert qa["read"]["question-and-answer rows"]["answered"] == 9 and qa["read"]["question-and-answer rows"]["not_read"] == 0
    assert qa["facts"].get("systems") == 2 and "answered rows" in qa["phrase"] and qa["skipped"] is None
    assert plan["Fastener sector cost structure.xlsx"]["coverage"]["skipped"] == "market research"
    assert plan["Larch canteen menu.md"]["coverage"]["skipped"] == "no table of that kind"
    assert plan["Larch information memorandum.md"]["coverage"]["facts"]
    assert all((r["coverage"] or {}).get("skipped") in (None, *PL.SKIP_REASONS) for r in plan.values())


def test_the_view_serves_the_read_line_and_each_key_document_its_coverage(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    _qa_workbook(S, tmp_path)
    BD.collect(S, Fake(_qa_script()))
    ov = BD.build(S, Fake(_qa_script()))
    rp = ov["read_for_page"]
    assert rp["label"] == "What was read for this page" and rp["documents"] >= 4 and rp["fed"] >= 2
    row = next(r for r in rp["rows"] if r["name"] == QA_NAME)
    assert row["kind"] == "qa_document" and "answered rows" in row["read"] and row["facts"]["systems"] == 2 and row["reason"] is None
    menu = next(r for r in rp["rows"] if r["name"] == "Larch canteen menu.md")
    assert menu["n_facts"] == 0 and menu["reason"] == "no table of that kind"
    kd = {d["name"]: d for d in ov["key_documents"]}
    assert "answered rows" in kd[QA_NAME]["coverage"]
