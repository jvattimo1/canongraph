"""cg168 item 1 — a Reading finding whose spreadsheet side DESCRIBES a table row reaches the page.
(a) the quote is placed on the one row holding its distinctive tokens, never a guess between two
equal rows; (b) what still cannot be placed may use ONE judge call even with the judge's calls off.
Invented names only ("Larch")."""
import pytest

from canongraph import reading as RD
from canongraph.briefing import build as B, judge as J
from tests.test_cg162_judge import Fake, S, _answer, _docs, _on  # noqa: F401

PLAN = ("# Larch Holdings support plan\n\nLarch Holdings sells Premium support on a 24 month term "
        "for a fee of 1,500 per month. " + "Detail of the plan. " * 20)


def _services(path):
    import openpyxl
    w = openpyxl.Workbook()
    ws = w.active
    ws.title = "Services"
    ws.append(["Larch service catalogue"])
    ws.append([])
    ws.append(["Service", "Code", "Term months", "Monthly fee"])
    ws.append(["Premium support", "PS-24", 24, 1200])
    ws.append(["Basic support", "BS-12", 12, 400])
    ws.append(["Standard care north", "SC-10", 10, 700])
    ws.append(["Standard care south", "SC-10", 10, 700])      # near-identical to the row above
    ws.append(["Onsite visit", "OV-7", 7, 90])
    w.save(path)


@pytest.fixture()
def R(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    S.ingest_document("plan.md", PLAN, source="plan.md")
    p = str(tmp_path / "Larch services.xlsx")
    _services(p)
    S.ingest_file(p)
    S.wait_for_extraction(120)
    _on(S)
    return S


def _xl(S):
    return next(d["doc_id"] for d in RD.documents(S) if d["doc_id"].endswith("xlsx"))


def _cell(S, quote, value):
    xl = _xl(S)
    n = len(S._store().get_document(xl)["text"])
    return RD._table_cell(S, xl, n, 0, quote, value)


def test_a_described_row_is_placed_on_its_cell(R):
    cell = _cell(R, "Premium support on a 24 month term, code PS-24", "1200")
    assert cell and cell["src_col"] == "D" and cell["src_row"] == 4 and cell["sheet"] == "Services"
    assert cell["column"] and cell["row"] >= 1
    # the value picks the column of the same row
    cell = _cell(R, "Premium support on a 24 month term, code PS-24", "24")
    assert cell and cell["src_col"] == "C" and cell["src_row"] == 4
    cell = _cell(R, "the onsite visit, OV-7, 7 days", "90")
    assert cell and cell["src_col"] == "D" and cell["src_row"] == 8


def test_two_equal_rows_are_never_guessed_between(R):
    assert _cell(R, "Standard care SC-10, 10 months", "700") is None


def test_the_row_with_more_of_the_tokens_wins_a_near_tie(R):
    cell = _cell(R, "Standard care south SC-10, 10 months", "700")
    assert cell and cell["src_row"] == 7                       # 'south' breaks the tie


def test_a_quote_matching_nothing_and_a_thin_quote_place_nothing(R):
    assert _cell(R, "the annual roaming surcharge for Larch Mobile", "1200") is None
    assert _cell(R, "payment", "1200") is None                  # one token: below the threshold
    assert _cell(R, "Premium support", "") is None              # a described row needs the value
    assert _cell(R, "Premium support code ZZ-99", "1200") is None   # under 60% of the weight


def test_rule_constants_are_stated():
    assert RD.ROW_MATCH_MIN == 0.6 and RD.ROW_MATCH_TOKENS == 2
    t = RD._row_tokens("Premium support, code PS-24 on a 24 month term, 1,500 a month")
    assert t["ps-24"] == 2 and t["24"] == 2 and t["1500"] == 2
    assert t["premium"] == 1 and "a" not in t and "on" not in t


def _read(R, quote, value_b="1200"):
    xl = _xl(R)
    full = next(d["text"] for d in RD.documents(R) if d["doc_id"] == xl)
    span = RD._locate(next(d["text"] for d in RD.documents(R) if d["doc_id"] == "plan.md"),
                      "Premium support on a 24 month term for a fee of 1,500")
    plan = next(d["text"] for d in RD.documents(R) if d["doc_id"] == "plan.md")
    return {"doc_a": "plan.md", "doc_b": xl, "what": "Premium support monthly fee",
            "value_a": "1,500", "value_b": value_b,
            "evidence": [{"doc": "plan.md", "quote": plan[span[0]:span[1]], "start": span[0],
                          "end": span[1]},
                         {"doc": xl, "quote": quote, "start": len(full) + 5, "end": len(full) + 5 + len(quote)}]}


def _find(R, monkeypatch, cons):
    monkeypatch.setattr(RD, "current", lambda S: {"relations": [], "conflicts": cons})
    from canongraph.conflicts import service as CS
    from canongraph.conflicts.claims import Corpus
    from canongraph.conflicts import reliability as REL
    CS.index(R)
    return RD.findings(R, Corpus(R), REL.from_store(R._store()))


def test_a_described_row_finding_is_shown_without_a_call(R, monkeypatch):
    monkeypatch.delenv("CG_JUDGE_DAILY_CALLS", raising=False)
    found = _find(R, monkeypatch, [_read(R, "Premium support on a 24 month term, code PS-24")])
    assert len(found) == 1
    side = found[0]["sides"][1]
    assert side["cell"]["src_col"] == "D" and side["cell"]["src_row"] == 4
    v = B.collect(R)
    read = [ln for ln in v["candidates"] if ln.get("origin") == "reading"]
    assert len(read) == 1 and J.by_construction(read[0])
    calls = []
    rep = J.run(R, v, caller=lambda *a: calls.append(a), background_ok=True)
    assert calls == [] and rep.get("calls") == 0
    shown, _ = J.apply(v["candidates"], {}, True)
    assert [ln["judged"] for ln in shown] == ["reading"]


def test_an_unplaced_finding_uses_one_call_with_the_judges_calls_off(R, monkeypatch):
    monkeypatch.delenv("CG_JUDGE_DAILY_CALLS", raising=False)
    monkeypatch.delenv("CG_JUDGE_READING_CALLS", raising=False)
    _find(R, monkeypatch, [_read(R, "the annual roaming surcharge for Larch Mobile")])
    v = B.collect(R)
    read = [ln for ln in v["candidates"] if ln.get("origin") == "reading"]
    assert len(read) == 1 and not J.by_construction(read[0])
    others = [ln for ln in v["candidates"] if ln.get("origin") != "reading"]
    fake = Fake(lambda hint, p: _answer(p, "real", material=True, qa=p["A"][:12], qb=p["B"][:12]))
    rep = J.run(R, v, caller=fake, background_ok=True)
    assert rep["calls"] == 1 and rep["judged"] == 1 and fake.calls == 1
    assert len(others) == 0 or all(ln["id"] not in str(fake.prompts) for ln in others)
    again = J.run(R, v, caller=fake, background_ok=True)
    assert fake.calls == 1 and again.get("calls") == 0           # one call per finding
    assert J.reading_calls_today(R) == 1


def test_number_matching_candidates_stay_uncalled_when_off(R, monkeypatch):
    monkeypatch.delenv("CG_JUDGE_DAILY_CALLS", raising=False)
    _docs(R)                                                       # a.md / b.md: ARR 38.4 vs 41.0
    v = B.collect(R)
    assert [ln for ln in v["candidates"] if ln["aspect"] == "arr"]
    fake = Fake(lambda hint, p: _answer(p, "real"))
    rep = J.run(R, v, caller=fake, background_ok=True)
    assert fake.calls == 0 and rep.get("calls") == 0


def test_the_reading_cap_and_the_switch_apply(R, monkeypatch):
    monkeypatch.delenv("CG_JUDGE_DAILY_CALLS", raising=False)
    monkeypatch.setenv("CG_JUDGE_READING_CALLS", "1")
    cons = [_read(R, "the annual roaming surcharge for Larch Mobile"),
            {**_read(R, "a quarterly lounge access charge"), "what": "Lounge fee"}]
    _find(R, monkeypatch, cons)
    v = B.collect(R)
    fake = Fake(lambda hint, p: _answer(p, "cant_tell", material=False, reason=None,
                                        qa=p["A"][:12], qb=p["B"][:12]))
    J.run(R, v, caller=fake, background_ok=True)
    assert fake.calls == 1                                         # the cap, not the findings
    from canongraph import reading
    reading.change_settings(R, engine="off")                       # Reading's own switch
    monkeypatch.setenv("CG_JUDGE_READING_CALLS", "5")
    rep = J.run(R, v, caller=fake, background_ok=True)
    assert fake.calls == 1 and rep["calls"] == 0


_REGIONS = ("Table Hosting, sheet Prices: 3 rows\nService | Region | Term | Fee\n"
            "Hosting | UK | 12 | 4800\nHosting | US | 12 months | 4500\nSupport | UK | 12 | 900")


def test_a_row_lacking_what_the_quote_names_is_never_chosen():
    """cg168b: the same service for two regions. A quote about the UK row must not land on the
    US row because the US row happens to share more of its other tokens (a short capitalised code
    was ignored, and a near tie went to the row with more tokens)."""
    assert RD._row_by_tokens(_REGIONS, "UK hosting, 12 months: 4,500") is None
    two = ("Table Hosting: 2 rows\nService | Region | Term | Fee\n"
           "Hosting | UK | 12 | 4500\nHosting | US | 12 months | 4500")
    assert RD._row_by_tokens(two, "Hosting in the UK, 12 months, 4,500") is None
    at = RD._row_by_tokens(two, "Hosting in the UK, 12, 4,500")
    assert at is not None and two[at:].startswith("Hosting | UK")


# ── cg184: a caller that already has the table text hands it over; it is not built again ───────

def test_a_caller_that_has_the_table_text_does_not_build_it_again(R, monkeypatch):
    from canongraph.overview import factsheet as F
    xl = _xl(R)
    n = len(R._store().get_document(xl)["text"])
    tt = RD._tables_text(R._store(), xl)
    want = RD._table_cell(R, xl, n, 0, "Premium support on a 24 month term, code PS-24", "1200")
    assert want and want["src_col"] == "D" and want["src_row"] == 4
    built = []
    real = RD._tables_text
    monkeypatch.setattr(RD, "_tables_text", lambda s, d: built.append(d) or real(s, d))
    got = RD._table_cell(R, xl, n, 0, "Premium support on a 24 month term, code PS-24", "1200",
                         tables_text=tt)
    assert got == want and built == []
    # the Overview: one build of the text for the document, none for each answer it places
    doc = F.document(R, xl)
    assert built == [xl] and doc["full"][len(doc["text"]) + 2:] == tt
    start = len(doc["text"]) + 2 + tt.index("Premium support")      # inside the table text
    for value in ("1200", "24"):
        where = F.place(R, doc, {"start": start, "value": value,
                                 "quote": "Premium support | PS-24 | 24 | 1200"})
        assert where, value
    assert built == [xl], "placing an answer built the table text again"
