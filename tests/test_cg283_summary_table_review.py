"""cg283 - independent review of cg282's summary reader: cases where it stated a figure the document does not state.
Invented data only (plant and tree names)."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canongraph.overview import summary_table as ST  # noqa: E402

HEAD = "Year Revenue Gross Profit EBITDA (or Operating\nIncome)\n"


def _v(rd, lid, y):
    return rd.cells[(lid, y)]["value"]


def test_a_title_in_thousands_scales_the_amounts():
    for title in ("FINANCIAL SUMMARY ($ in thousands)", "FINANCIAL SUMMARY ($000)", "Summary (USD '000)"):
        rd = ST.read_text("d", "d", f"{title}\n{HEAD}2024 $412 $189 ($62)\n2025 $539 $247 ($118)\n")
        assert rd is not None, title
        assert _v(rd, "net_sales", 2024) == 412_000 and _v(rd, "ebitda", 2025) == -118_000, title


def test_a_title_in_millions_scales_the_amounts():
    rd = ST.read_text("d", "d", "Summary ($m)\nYear Revenue Gross Profit\n2024 $4.1 $1.9\n2025 $5.0 $2.0\n")
    assert _v(rd, "net_sales", 2024) == 4_100_000 and _v(rd, "gross_profit", 2025) == 2_000_000


def test_an_amount_with_its_own_suffix_is_not_scaled_twice():
    rd = ST.read_text("d", "d", "Summary ($ in thousands)\nYear Revenue Gross Profit\n2024 $412k $189\n2025 $539k $247\n")
    assert _v(rd, "net_sales", 2024) == 412_000 and _v(rd, "gross_profit", 2024) == 189_000


def test_a_decimal_comma_is_never_read_as_a_thousands_comma():
    rd = ST.read_text("d", "d", "Summary\nYear Revenue Gross Profit\n2024 €1,5m €0,7m\n2025 €1,8m €0,9m\n")
    assert rd is None or _v(rd, "net_sales", 2024) == 1_500_000


def test_another_companys_table_in_the_same_document_never_replaces_the_companys():
    txt = ("Our summary\n" + HEAD + "2024 $412,300 $188,900 (-$61,500)\n2025 $538,700 $247,100 (-$118,200)\n\n"
           "Summary of the acquirer, Spruce Holdings\n" + HEAD + "2024 $9,412,300 $4,188,900 $961,500\n"
           "2025 $9,538,700 $4,247,100 $970,000\n")
    rd = ST.read_text("d", "d", txt)
    assert rd is None or _v(rd, "net_sales", 2024) == 412_300            # never the acquirer's 9.4m


def test_a_sentence_with_two_years_never_gives_one_years_figure_to_the_other():
    txt = "2024: Revenue $412,300; gross profit $188,900; for 2025, revenue $538,700; gross profit $230,000.\n"
    rd = ST.read_text("d", "d", txt)
    assert rd is None or _v(rd, "gross_profit", 2024) == 188_900


def test_a_range_is_never_read_as_two_amounts():
    txt = ("S\nYear Revenue Gross Profit EBITDA\n2024 $412,300 $188,900 $10,000\n2025 $538,700 $247,100 $20,000\n"
           "2027 Forecast $4m-$5m $2m\n")
    rd = ST.read_text("d", "d", txt)
    assert rd is not None and ("gross_profit", 2027) not in rd.cells and ("net_sales", 2027) not in rd.cells


def test_the_cited_range_is_the_amount_itself_without_spaces():
    txt = "S\nYear Revenue Gross Profit\n2024 $ 412,300 $188,900\n2025* $538,700* $247,100*\n*Extension\n"
    rd = ST.read_text("d", "d", txt)
    for c in rd.cells.values():
        got = txt[c["char_start"]:c["char_end"]]
        assert got == got.strip() and got == c["raw"], got


class _Store:
    """A store of N documents where only the last (by id) holds the summary; the key document is that one."""
    def __init__(self, n):
        self.n = n
        self.text_queries = 0

    def _docs(self):
        out = [{"doc_id": f"a{i:04d}.pdf", "source": f"a{i:04d}.pdf",
                "text": "Revenue and gross profit are discussed here, without a table."} for i in range(self.n)]
        out.append({"doc_id": "z-memorandum.pdf", "source": "z-memorandum.pdf",
                    "text": "Summary\n" + HEAD + "2024 $412,300 $188,900 (-$61,500)\n2025 $538,700 $247,100 (-$118,200)\n"})
        return out

    def query(self, sql, params=()):
        rows = self._docs()
        if "doc_id = ?" in sql or "doc_id IN" in sql:
            want = set(params)
            rows = [r for r in rows if r["doc_id"] in want]
        if "text" in sql.split("FROM")[0]:
            self.text_queries += len(rows)
        else:
            rows = [{k: v for k, v in r.items() if k != "text"} for r in rows]
        return rows


def test_the_key_document_is_read_even_when_many_others_come_before_it_by_name():
    s = _Store(ST.MAX_DOCS + 20)
    pn = ST.read(s, [{"doc_id": "z-memorandum.pdf", "name": "z-memorandum.pdf"}])
    assert pn is not None and pn["spine"]["doc_id"] == "z-memorandum.pdf"
    assert s.text_queries <= ST.MAX_DOCS                       # never the text of every document at once


def test_a_sentence_under_a_line_in_thousands_scales_the_amounts():
    txt = "Financial summary (USD '000)\n2024: Revenue $412; gross profit $189; EBITDA -$62.\n2025: Revenue $539; gross profit $247; EBITDA -$118.\n"
    rd = ST.read_text("d", "d", txt)
    assert _v(rd, "net_sales", 2024) == 412_000 and _v(rd, "ebitda", 2025) == -118_000


def test_the_same_table_stated_twice_in_one_document_is_still_read():
    tb = HEAD + "2024 $412,300 $188,900 (-$61,500)\n2025 $538,700 $247,100 (-$118,200)\n"
    rd = ST.read_text("d", "d", "Summary\n" + tb + "\nAppendix: summary again\n" + tb)
    assert rd is not None and _v(rd, "net_sales", 2024) == 412_300


def test_two_sentences_for_one_year_with_other_figures_give_nothing():
    txt = ("2024: Revenue $412,300; gross profit $188,900; EBITDA -$61,500.\n"
           "2025: Revenue $538,700; gross profit $247,100; EBITDA -$118,200.\n"
           "The acquirer, Spruce Holdings:\n2024: Revenue $9,412,300; gross profit $4,188,900; EBITDA $961,500.\n")
    rd = ST.read_text("d", "d", txt)
    assert rd is None or _v(rd, "net_sales", 2024) == 412_300


class _TextStore:
    def __init__(self, texts):
        self.t = texts

    def query(self, sql, params=()):
        return [{"text": self.t.get(params[0], "")}]


def test_the_companys_own_memorandum_or_presentation_by_its_opening_is_never_set_aside_as_market_research():
    from canongraph.overview import market as MK
    docs = {"im": ("Rowan memorandum.pdf", "Information Memorandum\nRowan Ltd\nContents: 1 Summary 2 Market Research 3 Financials"),
            "mp": ("Willow Market Analysis.pdf", "Management Presentation\nWillow Ltd\nMarket analysis and financials"),
            "rep": ("Fern Growing in the US Industry Report.pdf", "Fern Growing in the US\nIndustry Report\nKey statistics")}
    reg = [{"doc_id": k, "name": v[0], "head": v[1]} for k, v in docs.items()]
    st = _TextStore({k: v[1] for k, v in docs.items()})
    got = MK.find_any(st, reg, None)                       # Reading named no company
    assert "im" not in got and "mp" not in got
    assert "rep" in got                                    # a published report about the market still is


def test_a_workbook_of_the_companys_own_margins_in_percent_is_not_set_aside_as_market_research(monkeypatch):
    from canongraph.overview import market as MK, pnl as PNL
    docs = {"m": ("Margins.xlsx", "Margins by year\nGross margin % EBITDA margin % growth in our market")}
    reg = [{"doc_id": k, "name": v[0], "head": v[1]} for k, v in docs.items()]
    st = _TextStore({k: v[1] for k, v in docs.items()})
    monkeypatch.setattr(PNL, "common_size_scan", lambda store, ids, today_year=None: {"m": {"common": ["percent_unit"], "money": 0}})
    assert "m" not in MK.find(st, reg, {"names": ["Willow"]})
    monkeypatch.setattr(PNL, "common_size_scan", lambda store, ids, today_year=None: {"m": {"common": ["revenue_is_100"], "money": 0}})
    assert "m" in MK.find(st, reg, {"names": ["Willow"]})                 # a revenue-is-100 table with market words still is
