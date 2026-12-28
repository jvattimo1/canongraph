"""Financial-statement layouts the PDF table detector has to keep, and the guesses it must refuse."""
from types import SimpleNamespace as NS

from canongraph.tabular.model import parse_cell
from canongraph.tabular.pdf_tables import detect, line_cells


def line(page, cells, text=None, offset=0):
    """cells = [(text, x0, x1), ...]; a line without cells passes a plain string as `text`."""
    if text is not None:
        return NS(text=text, cells=None, offset=offset, page=page, drop=False)
    s, spans = "", []
    for c, x0, x1 in cells:
        if s:
            s += " "
        spans.append((len(s), len(s) + len(c), float(x0), float(x1)))
        s += c
    return NS(text=s, cells=spans, offset=offset, page=page, drop=False)


def row(page, label, nums, xs=(300, 400, 500), lab_x=54):
    return line(page, [(label, lab_x, lab_x + 80)] + [(n, x - 30, x) for n, x in zip(nums, xs)])


def head(page, labels, xs=(300, 400, 500), first=None):
    cells = [(first, 54, 100)] if first else []
    return line(page, cells + [(h, x - 34, x) for h, x in zip(labels, xs)])


def test_a_blank_top_left_corner_keeps_the_table_and_names_the_label_column():
    ls = [head(1, ["FY2022", "FY2023", "FY2024"]),
          row(1, "Net revenue", ["40,293", "44,266", "48,034"]),
          row(1, "Gross profit", ["11,290", "12,580", "13,843"])]
    t = detect(ls, "x")
    assert len(t) == 1
    assert t[0]["header"][1:] == ["FY2022", "FY2023", "FY2024"] and t[0]["header"][0]
    assert t[0]["rows"][0] == ["Net revenue", "40,293", "44,266", "48,034"]


def test_bare_years_are_a_header_but_a_row_of_numbers_is_not():
    ok = [head(1, ["2022", "2023", "2024"]), row(1, "Sales", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"])]
    assert detect(ok, "x")[0]["header"][1:] == ["2022", "2023", "2024"]
    bad = [head(1, ["1,204", "2,023", "3,024"]), row(1, "Sales", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"])]
    assert detect(bad, "x") == []


def test_section_lines_and_wrapped_labels_do_not_end_a_table():
    ls = [head(1, ["FY23", "FY24", "FY25"]), line(1, None, "Results"),
          row(1, "Revenue", ["1", "2", "3"]), line(1, None, "(see basis of preparation)"),
          row(1, "Gross profit", ["4", "5", "6"])]
    t = detect(ls, "x")
    assert len(t) == 1 and [r[0] for r in t[0]["rows"]] == ["Revenue", "Gross profit"]


def test_a_sentence_ends_the_table_rather_than_being_skipped():
    ls = [head(1, ["FY23", "FY24", "FY25"]), row(1, "Revenue", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"]),
          line(1, None, "Growth of 12 percent came mostly from price, and we expect that to continue next year."),
          row(1, "Stray", ["7", "8", "9"])]
    assert [r[0] for r in detect(ls, "x")[0]["rows"]] == ["Revenue", "Costs"]


def test_a_dollar_sign_in_its_own_column_joins_its_number():
    def r(label, a, b):
        return line(1, [(label, 54, 120), ("$", 250, 255), (a, 270, 300), ("$", 350, 355), (b, 370, 400)])
    ls = [line(1, [("FY23", 266, 300), ("FY24", 366, 400)]), r("Revenue", "1,204", "1,300"), r("Costs", "800", "900")]
    t = detect(ls, "x")
    assert len(t) == 1 and t[0]["header"][1:] == ["FY23", "FY24"]
    assert parse_cell(t[0]["rows"][0][1])[:2] == (1204, "int")


def test_a_table_continued_on_the_next_page_stays_one_table():
    h = ["FY23", "FY24", "FY25"]
    ls = [head(1, h), row(1, "Revenue", ["1", "2", "3"]), head(2, h), row(2, "Costs", ["4", "5", "6"])]
    t = detect(ls, "x")
    assert len(t) == 1 and [r[0] for r in t[0]["rows"]] == ["Revenue", "Costs"]


def test_two_tables_side_by_side_are_two_tables():
    xs = (150, 200)
    rx = (500, 560)

    def r(a, av, b=None, bv=()):
        cells = [(a, 54, 100)] + [(v, x - 25, x) for v, x in zip(av, xs)]
        if b:
            cells += [(b, 330, 400)] + [(v, x - 25, x) for v, x in zip(bv, rx)]
        return line(1, cells)
    ls = [line(1, [("FY23", 125, 150), ("FY24", 175, 200), ("LTM", 475, 500), ("FY25B", 530, 560)]),
          r("Revenue", ["1", "2"], "Revenue", ["5", "6"]), r("Margin", ["3", "4"], "EBITDA", ["7", "8"]),
          r("Capex", ["9", "1"])]
    t = detect(ls, "x")
    assert len(t) == 2
    assert t[0]["header"][1:] == ["FY23", "FY24"] and [r_[0] for r_ in t[0]["rows"]] == ["Revenue", "Margin", "Capex"]
    assert t[1]["header"][1:] == ["LTM", "FY25B"] and [r_[0] for r_ in t[1]["rows"]] == ["Revenue", "EBITDA"]


def test_the_caption_above_and_a_page_note_below_both_reach_the_table():
    h = ["FY23", "FY24", "FY25"]
    a = [line(1, None, "Summary income statement ($ in thousands)"), head(1, h),
         row(1, "Revenue", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"])]
    assert "thousands" in detect(a, "x")[0]["caption"]
    b = [line(1, None, "Summary income statement"), head(1, h), row(1, "Revenue", ["1", "2", "3"]),
         row(1, "Costs", ["4", "5", "6"]), line(1, None, "Note: figures $ in millions unless otherwise stated.")]
    assert "millions" in detect(b, "x")[0]["caption"]


def test_a_footnote_mark_does_not_turn_a_number_into_text():
    assert parse_cell("6,136(1)")[:2] == (6136, "int")
    assert parse_cell("(300)*")[:2] == (-300, "int")
    assert parse_cell("(1)")[:2] == (-1, "int")
    assert parse_cell("Note (1)")[1] == "text"


def test_rows_out_of_line_with_the_columns_are_still_refused():
    ls = [head(1, ["FY23", "FY24", "FY25"]), row(1, "Revenue", ["1", "2", "3"], xs=(120, 150, 170)),
          row(1, "Costs", ["4", "5", "6"], xs=(120, 150, 170))]
    assert detect(ls, "x") == []


def test_a_wrapped_row_takes_the_label_on_its_own_baseline_not_the_section_title():
    lab = line(1, None, "Total revenues", offset=100)
    lab.top = 500.0
    tail = line(1, None, "(see basis of preparation)")
    tail.top = 490.0
    sect = line(1, None, "Sales")
    sect.top = 515.0
    nums = line(1, [("40,293", 270, 300), ("44,266", 370, 400), ("48,034", 470, 500)], offset=200)
    nums.top = 500.0
    t = detect([head(1, ["FY22", "FY23", "FY24"]), sect, lab, tail, nums,
                row(1, "Gross profit", ["1", "2", "3"])], "x")
    assert [r[0] for r in t[0]["rows"]] == ["Total revenues", "Gross profit"]
    assert t[0]["spans"][0][0] == [100, 114] and t[0]["spans"][0][1] == [200, 206]


def test_a_row_of_figures_with_no_label_on_its_baseline_is_not_given_one():
    lab = line(1, None, "Sales")
    lab.top = 515.0
    nums = line(1, [("1", 270, 300), ("2", 370, 400), ("3", 470, 500)])
    nums.top = 500.0
    assert detect([head(1, ["FY22", "FY23", "FY24"]), lab, nums, row(1, "Costs", ["4", "5", "6"])], "x") == []


class Page:
    """Word gaps of 6pt, tighter than the 7.65pt a column gap needs at this size."""

    def get_charbox(self, i):
        return (i * 5.0, 0.0, i * 5.0 + 4.0, 10.0)


def test_figures_and_fiscal_years_split_however_tight_the_gap():
    for piece, want in (("1,623 1,789 1,445", ["1,623", "1,789", "1,445"]),
                        ("FY2022 FY2023 FY2024", ["FY2022", "FY2023", "FY2024"])):
        got = line_cells(Page(), 0, piece, 8.5)
        assert [piece[a:b] for a, b, _x, _y in got] == want


def test_words_and_a_number_in_a_sentence_stay_one_cell():
    assert line_cells(Page(), 0, "grew by 12 percent", 8.5) is None


def test_the_next_tables_header_in_the_same_columns_starts_a_new_table():
    ls = [head(1, ["FY22", "FY23", "FY24"]), row(1, "Sales", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"]),
          line(1, None, "By segment"), head(1, ["FY23", "FY24", "FY25"], first="Metric"),
          row(1, "North", ["7", "8", "9"]), row(1, "South", ["1", "2", "3"])]
    t = detect(ls, "x")
    assert [x["header"][1:] for x in t] == [["FY22", "FY23", "FY24"], ["FY23", "FY24", "FY25"]]


def test_a_caption_is_not_padded_with_prose_or_another_tables_title():
    h = ["FY23", "FY24", "FY25"]
    ls = [line(1, None, "Other results ($ in millions)"), line(1, None, "the sentence before runs on without a stop"),
          line(1, None, "Headline results"), head(1, h), row(1, "Revenue", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"])]
    assert detect(ls, "x")[0]["caption"] == "Headline results"


def test_a_spanning_line_keeps_the_title_above_it():
    ls = [line(1, None, "Income statement ($ in thousands)"), line(1, None, "Fiscal year ended December 31,"),
          head(1, ["2022", "2023", "2024"]), row(1, "Revenue", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"])]
    assert detect(ls, "x")[0]["caption"].startswith("Income statement ($ in thousands)")


def test_a_schedule_repeated_at_the_top_of_each_page_is_not_a_running_header():
    from canongraph.extract import pdf as P

    def ln(page, text, cells=None):
        return P._Line(page=page, text=text, size=9, bold=False, top=760.0, bottom=750.0,
                       page_height=792.0, cells=cells)
    pages = [[ln(p, "FY2023 FY2024", [(0, 6, 100.0, 130.0), (7, 13, 200.0, 230.0)]),
              ln(p, "Northwind monthly pack")] for p in range(1, 5)]
    P._mark_running(pages)
    assert not pages[0][0].drop and pages[0][1].drop


def test_a_repeated_header_over_the_same_row_labels_is_the_next_schedule():
    h = ["FY23", "FY24", "FY25"]
    ls = [head(1, h), row(1, "Revenue", ["1", "2", "3"]), row(1, "Costs", ["4", "5", "6"]),
          head(2, h), row(2, "Revenue", ["7", "8", "9"]), row(2, "Costs", ["1", "2", "3"])]
    t = detect(ls, "x")
    assert len(t) == 2 and t[1]["rows"][0][1] == "7"
