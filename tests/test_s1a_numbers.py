"""s1a: wrong numbers shown as fact (H1 correction sign, H2 thousands dot, H3 request refs,
M1 delimiter, L3 encoding, L4 merged numbers). Invented names only."""
import pytest

from tests.test_cg167_overview import S  # noqa: F401

from canongraph.overview import pnl as PNL


def _pn(v, line="ebitda", label="EBITDA", group="profit"):
    cell = {"value": v, "raw": str(v), "document": "Larch model.xlsx", "doc_id": "dA", "table": "t", "sheet": "P&L",
            "page": None, "cell": "C9", "char_start": None, "char_end": None, "unit": "EUR m", "basis": "actual",
            "scope": None, "label": label, "period": "FY2024"}
    return {"periods": [{"id": "FY2024", "label": "FY2024", "year": 2024, "part": "FY", "basis": "actual", "unit": "EUR m"}],
            "lines": [{"id": line, "label": label, "group": group, "cells": {"FY2024": cell}, "yoy": {}}]}


def _ans(value, quote, metric="EBITDA"):
    return {"fields": {"metric": metric, "period": "FY2024", "value": value, "unit": "EUR m"},
            "quote": quote, "document": "Larch errata.pdf", "doc_id": "dB", "start": 0, "end": 10}


def _val(pn):
    c = pn["lines"][0]["cells"]["FY2024"]
    assert c.get("corrected_by")
    return c["value"]


@pytest.mark.parametrize("old,new,quote,want", [
    (3.0, "-1.2", "The FY2024 EBITDA of EUR 3.0m was incorrectly stated and should read EUR -1.2m.", -1.2),
    (3.0, "(1.2)", "The FY2024 EBITDA of EUR 3.0m was incorrectly stated and should read EUR (1.2)m.", -1.2),
    (-3.0, "-0.4", "The FY2024 EBITDA of EUR -3.0m was incorrectly stated and should read EUR -0.4m.", -0.4),
    (3.0, "1.2", "The FY2024 EBITDA of EUR 3.0m was incorrectly stated and should read EUR 1.2m.", 1.2),
])
def test_h1_correction_carries_its_own_sign(old, new, quote, want):
    assert _val(PNL.apply_corrections(_pn(old), [_ans(new, quote)])) == want


def test_h1_bare_magnitude_on_a_cost_line_shown_negative_keeps_the_cells_convention():
    pn = _pn(-3.0, line="cogs", label="Cost of goods sold", group="cost")
    assert "cogs" in PNL.COST_LINES
    q = "The FY2024 cost of goods sold of EUR 3.0m was incorrectly stated and should read EUR 2.5m."
    assert _val(PNL.apply_corrections(pn, [_ans("2.5", q, metric="Cost of goods sold")])) == -2.5
    pn = _pn(-3.0, line="cogs", label="Cost of goods sold", group="cost")
    q2 = "The FY2024 cost of goods sold of EUR 3.0m was incorrectly stated and should read EUR -2.5m."
    assert _val(PNL.apply_corrections(pn, [_ans("-2.5", q2, metric="Cost of goods sold")])) == -2.5


# ── H3: request references are read as written ────────────────────────────────────────────────

def test_h3_a_reference_column_keeps_its_text():
    from canongraph.tabular.model import infer_columns
    cols, typed = infer_columns(["Ref", "Request"], [["1.1", "Larch leases"], ["1.2", "Alder"], ["1.10", "Sorrel"],
                                                      ["1.20", "Birch"], ["01", "Rowan"]])
    assert cols[0]["type"] == "TEXT"
    assert [r[0] for r in typed] == ["1.1", "1.2", "1.10", "1.20", "01"]


def test_h3_a_price_column_with_trailing_zeros_stays_numeric():
    from canongraph.tabular.model import infer_columns
    cols, typed = infer_columns(["Price", "Item"], [["1.50", "a"], ["2.10", "b"]])
    assert cols[0]["type"] == "REAL" and typed[0][0] == 1.5


_CSV = ("Ref,Request,Response,Status\n"
        + "".join(f"1.{i},Provide the {w} report of the Alder site,,\n" for i, w in
                  enumerate(["network", "hosting", "recovery", "copy", "pentest", "licence", "staff", "incident", "monitoring",
                             "lease", "audit", "tax"], start=1)))


def test_h3_request_one_ten_links_to_its_own_document(S, tmp_path):  # noqa: F811
    from canongraph import requestlist as RL
    p = tmp_path / "Birch list.csv"
    p.write_text(_CSV, encoding="utf-8")
    S.ingest_file(str(p))
    S.ingest_document("1.10_alder lease.md", "# lease\n\nSome words about the lease.", source="1.10_alder lease.md")
    S.ingest_document("1.1_network.md", "# network\n\nSome words about the network.", source="1.1_network.md")
    v = RL.view(S)
    rows = {r["ref"]: r for r in v["rows"]}
    assert "1.10" in rows and "1.11" in rows
    assert [d["name"] for d in rows["1.10"]["docs"]] == ["1.10_alder lease.md"]
    assert [d["name"] for d in rows["1.1"]["docs"]] == ["1.1_network.md"]


def test_h3_changes_between_versions_compares_ref_one_ten():
    from canongraph import requestlist as RL
    def row(ref, resp):
        return {"ref": ref, "category": "", "request": f"Provide the report {ref}", "response": resp,
                "base": "answered" if resp else "outstanding", "note": ""}
    old = [row("1.1", ""), row("1.10", "")]
    new = [row("1.1", ""), row("1.10", "Sent with the Larch pack.")]
    assert RL.changes(new, old)["counts"]["newly_answered"] == 1


# ── H2: a column, not a cell, decides what a dot means ─────────────────────────────────────────

def _col(header, cells):
    from canongraph.tabular.model import infer_columns
    cols, typed = infer_columns(["Position", header], [[f"Row{i}", c] for i, c in enumerate(cells)])
    return cols[1]["type"], [r[1] for r in typed]


def test_h2_dot_three_values_alone_keep_the_old_reading_however_many():
    # as often a statement in millions to three decimals as one in thousands: never flipped without a cue
    assert _col("2024", ["12.400", "1.250", "9.300", "85"]) == ("REAL", [12.4, 1.25, 9.3, 85.0])


def test_h2_the_same_column_under_a_teur_heading_is_thousands():
    assert _col("2024 TEUR", ["12.400", "1.250", "9.300", "85"]) == ("INTEGER", [12400, 1250, 9300, 85])


def test_h2_german_column_mixed_with_comma_decimals_and_two_dot_groups():
    assert _col("2024", ["1.250,50", "210,00", "80"]) == ("REAL", [1250.5, 210.0, 80.0])
    assert _col("2024", ["1.250.300", "12.400"]) == ("INTEGER", [1250300, 12400])


def test_h2_a_teur_heading_is_a_cue_for_a_lone_dotted_value():
    assert _col("2024 TEUR", ["12.400", "85"]) == ("INTEGER", [12400, 85])


def test_h2_us_column_keeps_its_reading():
    assert _col("2024", ["12.5", "1.250", "3.25"]) == ("REAL", [12.5, 1.25, 3.25])
    assert _col("2024", ["1,250.50", "12.400"]) == ("REAL", [1250.5, 12.4])
    assert _col("2024", ["1,250", "12,400"]) == ("INTEGER", [1250, 12400])


def test_h2_ambiguous_column_keeps_todays_reading():
    assert _col("2024", ["12.400", "85"]) == ("REAL", [12.4, 85.0])        # one value: never guessed
    assert _col("2024", ["12.400", "1.250", "0.75"]) == ("REAL", [12.4, 1.25, 0.75])   # one and two digits: US
    assert _col("2024 TEUR", ["12.400", "3.5"]) == ("REAL", [12.4, 3.5])  # a cue does not beat a US value


def test_h2_parse_cell_alone_never_guesses():
    from canongraph.tabular.model import parse_cell
    assert parse_cell("12.400") == (12.4, "real", None)


# ── M1 / L3: delimiter and encoding of text files ──────────────────────────────────────────────

def test_m1_semicolon_csv_is_split_on_semicolons_and_read_with_decimal_commas():
    from canongraph.extract.text import extract_csv
    data = "Position;2023;2024\nUmsatz;1.250,50;1.410,00\nEBITDA;210,00;260,40\nPersonal;80;85\n".encode()
    d = extract_csv(data, "larch.csv")
    t = d.tables[0]
    assert t["header"] == ["Position", "2023", "2024"]
    assert t["rows"][0] == ["Umsatz", "1.250,50", "1.410,00"]
    assert "Position: Umsatz | 2023: 1.250,50" in d.text and ";" not in d.text
    from canongraph.tabular.model import infer_columns
    cols, typed = infer_columns(t["header"], t["rows"])
    assert [c["type"] for c in cols][1:] == ["REAL", "REAL"] and typed[0][1:] == [1250.5, 1410.0]


@pytest.mark.parametrize("sep", [",", "\t", "|"])
def test_m1_other_delimiters_and_commas_inside_text_stay_whole(sep):
    from canongraph.extract.text import extract_csv
    rows = [["Name", "Note", "Qty"], ["Larch", "red; green", "4"], ["Alder", "blue; grey", "5"], ["Sorrel", "x; y", "6"]]
    data = ("\n".join(sep.join(r) for r in rows) + "\n").encode()
    d = extract_csv(data, "alder.csv")
    assert d.tables[0]["header"] == ["Name", "Note", "Qty"]
    assert d.tables[0]["rows"][0] == ["Larch", "red; green", "4"]


def test_m1_a_comma_csv_with_one_column_and_quoted_commas_is_unchanged():
    from canongraph.extract.text import extract_csv
    d = extract_csv(b'Name,Note\nLarch,"a, b"\nAlder,"c, d"\nSorrel,e\n', "birch.csv")
    assert d.tables[0]["rows"][0] == ["Larch", "a, b"]


def test_l3_cp1252_text_keeps_its_characters():
    from canongraph.extract.text import extract_csv, extract_plain
    data = "Stadt,Umsatz\nMünchen,€ 5\nKöln,€ 7\nHamburg,€ 9\n".encode("cp1252")
    d = extract_csv(data, "larch.csv")
    assert "München" in d.text and "€ 5" in d.text and "�" not in d.text
    assert extract_plain("Café €".encode("cp1252"), "alder.txt").text == "Café €"


def test_l3_utf8_and_utf8_bom_are_unchanged_and_undefined_bytes_are_not_dropped():
    from canongraph.extract.text import extract_plain
    assert extract_plain("München".encode("utf-8"), "a.txt").text == "München"
    assert extract_plain(b"\xef\xbb\xbfM\xc3\xbcnchen", "a.txt").text == "München"
    out = extract_plain(b"a\x81b", "a.txt").text            # 0x81 is undefined in cp1252
    assert out.startswith("a") and out.endswith("b") and len(out) == 3


# ── round 2 (review findings) ──────────────────────────────────────────────────────────────────

def _cell_of(pn):
    return pn["lines"][0]["cells"]["FY2024"]


def test_r2_net_loss_corrected_with_a_bare_magnitude_stays_a_loss():
    pn = _pn(-3.0, line="net_income", label="Net income")
    q = "The FY2024 net loss of EUR 3.0m was incorrectly stated and should read a net loss of EUR 1.5m."
    out = _cell_of(PNL.apply_corrections(pn, [_ans("1.5", q, metric="Net income")]))
    assert out.get("corrected_by") and out["value"] == -1.5


def test_r3_a_loss_corrected_to_an_unsigned_profit_keeps_the_cells_sign_as_main_did():
    # known limit (as on main): a profit word in the quote does not flip a cell shown negative
    q = "The FY2024 EBITDA of EUR -3.0m was incorrectly stated and should read a profit of EUR 0.4m."
    assert _cell_of(PNL.apply_corrections(_pn(-3.0), [_ans("0.4", q)]))["value"] == -0.4


def test_r3_an_unsigned_correction_of_a_negative_cell_is_applied_not_dropped():
    q = "The FY2024 EBITDA of EUR -3.0m was incorrectly stated and should read EUR 0.4m."
    out = _cell_of(PNL.apply_corrections(_pn(-3.0), [_ans("0.4", q)]))
    assert out.get("corrected_by") and out["value"] == -0.4


def test_r3_sign_only_correction_is_applied():
    q2 = "The FY2024 EBITDA of EUR 3.0m was incorrectly stated and should read EUR -3.0m."
    out = _cell_of(PNL.apply_corrections(_pn(3.0), [_ans("-3.0", q2)]))
    assert out.get("corrected_by") and out["value"] == -3.0


def test_r3_minus_word_is_not_a_sign():
    q = "The FY2024 EBITDA of EUR 3.0m was incorrectly stated and should read minus EUR 1.2m."
    assert _cell_of(PNL.apply_corrections(_pn(3.0), [_ans("minus 1.2", q)]))["value"] == 1.2


def test_r3_ebit_loss_named_old_figure_keeps_cell_sign():
    pn = _pn(-2.0, line="ebit", label="EBIT")
    q = "The FY2024 EBIT of EUR 2.0m was incorrectly stated and should read EUR 2.5m."
    out = _cell_of(PNL.apply_corrections(pn, [_ans("2.5", q, metric="EBIT")]))
    assert out.get("corrected_by") and out["value"] == -2.5


@pytest.mark.parametrize("label,metric,q", [
    ("Net income", "Net income", "Correction: FY2024 profit after tax should read EUR 1.5m, not EUR 3.0m."),
    ("Net income", "Net income", "The FY2024 profit after tax of EUR 3.0m was incorrectly stated and should read EUR 1.5m."),
])
def test_r3_a_profit_word_in_the_label_changes_nothing(label, metric, q):
    pn = _pn(-3.0, line="net_income", label=label)
    assert _cell_of(PNL.apply_corrections(pn, [_ans("1.5", q, metric=metric)]))["value"] == -1.5


@pytest.mark.parametrize("quote", [
    "The FY2024 revenue of EUR 12.0m was incorrectly stated and should read as follows - EUR 12.4m.",
    "The FY2024 revenue of EUR 12.0m was incorrectly stated and should read as follows – EUR 12.4m.",
    "The FY2024 revenue of EUR 12.0m was incorrectly stated and should be corrected (now 12.4m).",
])
def test_r3_dashes_and_brackets_in_the_quote_are_not_signs(quote):
    pn = _pn(12.0, line="net_sales", label="Net sales", group="revenue")
    out = _cell_of(PNL.apply_corrections(pn, [_ans("12.4", quote, metric="Revenue")]))
    assert out["value"] == 12.4


def test_r3_revenue_corrected_by_a_signed_value_goes_negative():
    pn = _pn(3.0, line="net_sales", label="Net sales", group="revenue")
    q = "The FY2024 revenue of EUR 3.0m was incorrectly stated and should read EUR 1.2m."
    assert _cell_of(PNL.apply_corrections(pn, [_ans("-1.2", q, metric="Revenue")]))["value"] == -1.2


def test_r3_an_explicit_plus_makes_a_negative_cell_positive():
    q = "The FY2024 EBITDA of EUR -3.0m was incorrectly stated and should read EUR 0.4m."
    assert _cell_of(PNL.apply_corrections(_pn(-3.0), [_ans("+0.4", q)]))["value"] == 0.4


def test_r3_a_cost_line_keeps_the_cells_sign_whatever_the_value_says():
    pn = _pn(5.0, line="personnel", label="Personnel costs", group="opex")
    q = "The FY2024 personnel costs of EUR 5.0m were incorrectly stated and should read EUR (5.5)m."
    assert _cell_of(PNL.apply_corrections(pn, [_ans("(5.5)", q, metric="Personnel costs")]))["value"] == 5.5
    pn = _pn(-5.0, line="personnel", label="Personnel costs", group="opex")
    assert _cell_of(PNL.apply_corrections(pn, [_ans("5.5", q, metric="Personnel costs")]))["value"] == -5.5


@pytest.mark.parametrize("value,want", [
    ("-1.2", True), ("−1.2", True), ("–1.2", True), ("-€1.2", True), ("(1.2)", True), ("(€ 1.2)", True),
    ("+1.2", False),
    ("1.2", None), ("minus 1.2", None), ("(approx. 1.2)", None), ("FY-24", None), ("- 1.2", None), (None, None),
])
def test_r3_explicit_sign_of_the_value_only(value, want):
    assert PNL._explicit_sign(value) is want


@pytest.mark.parametrize("cells", [["0.125", "0.250", "0.375"], ["1.085", "1.092", "1.127"],
                                   ["$3.459", "$3.519", "$3.612"], ["12", "0.500", "2.750"]])
def test_r2_us_three_decimal_columns_keep_their_reading(cells):
    t, v = _col("Rate", cells)
    assert t == "REAL" and v == [float(c.lstrip("$")) for c in cells]


def test_r2_three_decimal_values_with_a_decimal_comma_beside_them_are_thousands():
    assert _col("2024", ["12.400", "15.250", "9.800,5"])[1][:2] == [12400, 15250]


def test_r2_a_lone_comma_value_is_no_evidence():
    t, v = _col("Pages", ["3", "1,2", "7"])
    assert t == "TEXT"


def test_r2_a_european_column_leaves_dates_and_versions_alone():
    from canongraph.tabular.model import parse_cell
    assert parse_cell("1.250,50", european=True)[0] == 1250.5
    for s in ("31.12.2024", "2.1.0", "Larch 1.250", "1.2.3,4"):
        assert parse_cell(s, european=True) == parse_cell(s)


@pytest.mark.parametrize("head", ["#", "Sl. No.", "Question #", "Nummer", "Req ID", "DRL Ref"])
def test_r2_reference_headers_the_request_list_reader_accepts(head):
    from canongraph.tabular.model import infer_columns
    cols, typed = infer_columns([head, "Request"], [["1.1", "a"], ["1.2", "b"], ["1.10", "c"]])
    assert [r[0] for r in typed] == ["1.1", "1.2", "1.10"]


def test_r2_percent_and_currency_columns_headed_no_stay_numeric():
    from canongraph.tabular.model import infer_columns
    cols, _ = infer_columns(["Question", "Yes", "No"], [["Q1", "55%", "45%"], ["Q2", "70%", "30%"]])
    assert cols[2]["type"] in ("INTEGER", "REAL")
    cols, _ = infer_columns(["Item", "Number"], [["a", "$100"], ["b", "$250.0"]])
    assert cols[1]["type"] in ("INTEGER", "REAL")
    cols, _ = infer_columns(["No", "Item"], [["1.50", "a"], ["2.10%", "b"]])
    assert cols[0]["type"] in ("INTEGER", "REAL")


def test_r2_reference_text_is_read_from_the_raw_cell():
    from canongraph import requestlist as RL
    assert RL._ref_text(1.1, {"raw": "1.10", "row": 4}, 4) == "1.10"
    assert RL._ref_text(1.1, {"raw": "1.10", "row": 5}, 4) == "1.1"
    assert RL._ref_text("1.10", None, 4) == "1.10"


def test_r2_mirror_of_a_semicolon_cp1252_csv():
    from canongraph.mirror import sheet_units_from_bytes
    data = "Stadt;Umsatz\nMünchen;1,5\nKöln;2,5\nBonn;3,5\n".encode("cp1252")
    txt = sheet_units_from_bytes(data, "larch.csv")[0].text
    assert "A2: München | B2: 1,5" in txt


@pytest.mark.parametrize("head,cells", [("No. of FTEs", ["12.50", "8.0", "3"]), ("Number of items", ["01", "02", "10"]),
                                        ("Nr. of staff", ["01", "2"]), ("# of seats", ["01", "2"]),
                                        ("Anzahl Mitarbeiter", ["01", "2"]), ("Item qty", ["1.10", "2"]),
                                        ("Headcount", ["01", "2"])])
def test_r3_count_headings_are_never_references(head, cells):
    assert _col(head, cells)[0] in ("INTEGER", "REAL")


def test_r3_item_no_is_still_a_reference():
    assert _col("Item No", ["1.1", "1.2", "1.10"])[1] == ["1.1", "1.2", "1.10"]


def test_r3_decoding_by_which_is_more_numerous():
    from canongraph.extract.text import decode_bytes
    big = b"Name,City\n" + b"Larch,Caf\xe9\n" + (b"Alder,Bonn\n" * 500)
    assert "Café" in decode_bytes(big)
    assert "München" in decode_bytes("München Köln Zürich ".encode("utf-8") + b"\x80 5")


def test_r3_an_ingested_semicolon_csv_becomes_stale():
    from canongraph import server as S
    from canongraph.extract.text import CSV_READER_REV, extract_csv
    doc = extract_csv("Stadt;Umsatz\nBonn;1,5\nKöln;2,5\n".encode("utf-8"), "larch.csv")
    assert doc.parser_version == CSV_READER_REV
    assert not S._pdf_layout_stale({"parser": doc.parser, "parser_version": doc.parser_version})
    assert S._pdf_layout_stale({"parser": "stdlib-csv", "parser_version": "1"})      # read before this change
    assert not S._pdf_layout_stale({"parser": "stdlib-json", "parser_version": "1"})


def test_r2_decoding_order():
    from canongraph.extract.text import decode_bytes
    assert decode_bytes("Name\tWert\nLarch\t5\n".encode("utf-16")).startswith("Name")
    assert decode_bytes("Name\tWert".encode("utf-16-be").join([b"\xfe\xff", b""])).startswith("Name")
    few = ("München Köln Zürich " * 80).encode("utf-8") + b"\x80 5"
    out = decode_bytes(few)
    assert out.count("München") == 80 and "�" in out
    many = "München Köln ".encode("cp1252") * 5
    assert decode_bytes(many) == "München Köln " * 5


def test_r2_delimiter_tie_prefers_semicolon_for_decimal_commas():
    from canongraph.extract.text import sniff_delimiter
    assert sniff_delimiter("Umsatz;1,5;2,5\nEBITDA;0,3;0,4\nPersonal;0,1;0,2\n") == ";"
    assert sniff_delimiter("a,b,c\n1,2,3\n4,5,6\n") == ","


def test_r2_l4_merged_cells_are_as_before():
    import inspect
    from canongraph.extract import workbook
    assert "s1a L4" not in inspect.getsource(workbook)


def test_r2_office_layout_rev_is_bumped_so_a_redropped_workbook_is_read_again():
    from canongraph.extract.office import OFFICE_LAYOUT_REV, parser_is_stale
    assert OFFICE_LAYOUT_REV == "cg103q"
    assert parser_is_stale("openpyxl", "3.1.5+cg103")
    assert not parser_is_stale("openpyxl", "3.1.5+cg103q")
