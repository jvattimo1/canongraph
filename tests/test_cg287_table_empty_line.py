"""cg287 - a PDF's summary table with one empty line between two of its rows is one table: the rows after the
empty line (the extension year, the forecast) are read too. Invented data only."""
from canongraph.overview import summary_table as ST

HEAD = "Year Revenue Gross Profit EBITDA (or Operating\nIncome)\n"
TABLE = ("FOUR-YEAR FINANCIAL SUMMARY & 2027 FORECAST\n" + HEAD + "\n"
         "2024 $ 412,300 $188,900 (-$61,500)\n"
         "2025 $ 538,700 $247,100 (-$118,200)\n"
         "\n"
         "2026* $601,400* $265,800* TBD\n"
         "2027 Forecast $2,150,000 $1,290,000 $ 410,000\n"
         "*Extension\n")


def test_rows_after_one_empty_line_belong_to_the_same_table():
    rd = ST.read_text("d", "d", TABLE)
    assert rd is not None and not rd.ambiguous
    assert sorted({y for (_l, y) in rd.cells}) == [2024, 2025, 2026, 2027]
    assert rd.cells[("net_sales", 2027)]["value"] == 2_150_000 and 2027 in rd.forecast
    assert rd.cells[("ebitda", 2026)].get("not_stated") and rd.cells[("ebitda", 2024)]["value"] == -61_500
    assert len(rd.tables) == 1


def test_text_or_two_empty_lines_end_the_table():
    for gap in ("\n\n", "Larch Fieldworks, a comparable:\n", "\nLarch Fieldworks, a comparable:\n"):
        text = ("SUMMARY\n" + HEAD + "2024 $ 412,300 $188,900 (-$61,500)\n2025 $ 538,700 $247,100 (-$118,200)\n"
                + gap + "2031 $9,000,000 $8,000,000 $7,000,000\n")
        rd = ST.read_text("d", "d", text)
        assert rd is not None and ("net_sales", 2031) not in rd.cells, repr(gap)
