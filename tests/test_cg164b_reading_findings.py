"""cg164b — a Reading "disagree" record followed into the conflicts index and the Briefing.
Invented names only ("Larch Holdings")."""
import pytest

from canongraph import reading as RD
from canongraph.briefing import build as B, judge as J
from tests.test_cg162_judge import S  # noqa: F401
from tests.test_cg164_judge import _workbook

PLAN = ("# Larch Holdings plan\n\nLarch Holdings expects revenue of 21,000 in FY2025. The plan "
        "assumes the Birch Mills contract renews. " + "Detail of the plan. " * 30 +
        "The long view: " + "growth continues steadily across every region " * 12 + ".")
MEMO = ("# Larch Holdings memo\n\nThe board was told the Birch Mills contract will not renew. "
        + "Background. " * 20 + "The long view: " +
        "growth stalls in every region " * 18 + ".")


@pytest.fixture()
def R(S, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    S.ingest_document("plan.md", PLAN, source="plan.md")
    S.ingest_document("memo.md", MEMO, source="memo.md")
    p = str(tmp_path / "Larch plan.xlsx")
    _workbook(p, 19400)
    S.ingest_file(p)
    S.wait_for_extraction(120)
    RD.change_settings(S, engine="claude")
    return S


def _ev(S, doc_id, quote):
    full = next(d["text"] for d in RD.documents(S) if d["doc_id"] == doc_id)
    span = RD._locate(full, quote)
    assert span, quote
    return {"doc": doc_id, "quote": full[span[0]:span[1]][:400], "start": span[0], "end": span[1]}


def test_every_read_disagreement_reaches_the_briefing_with_its_quotes_placed(R, monkeypatch):
    xl = next(d["doc_id"] for d in RD.documents(R) if d["doc_id"].endswith("xlsx"))
    full = next(d["text"] for d in RD.documents(R) if d["doc_id"] == xl)
    row = next(ln for ln in full.splitlines() if ln.startswith("Larch Holdings |"))
    long_a = "The long view: " + "growth continues steadily across every region " * 12
    long_b = "The long view: " + "growth stalls in every region " * 18
    # Reading read the text FOLLOWED by its tables' rows: the model quoted the row from the
    # second part, past the end of the stored text (it was dropped as "not located")
    at = full.rfind(row)
    assert at > len(R._store().get_document(xl)["text"])
    tab = {"doc": xl, "quote": row, "start": at, "end": at + len(row)}
    cons = [
        {"doc_a": "plan.md", "doc_b": "memo.md", "what": "Birch Mills contract renewal",
         "value_a": "renews", "value_b": "will not renew",
         "evidence": [_ev(R, "plan.md", "assumes the Birch Mills contract renews"),
                      _ev(R, "memo.md", "Birch Mills contract will not renew")]},
        {"doc_a": "plan.md", "doc_b": xl, "what": "Larch Holdings FY2025 revenue",
         "value_a": "21,000", "value_b": "19400",
         "evidence": [_ev(R, "plan.md", "revenue of 21,000 in FY2025"), tab]},
        {"doc_a": "plan.md", "doc_b": "memo.md", "what": "Outlook",       # quotes over 400 chars
         "value_a": "growth continues", "value_b": "growth stalls",
         "evidence": [_ev(R, "plan.md", long_a), _ev(R, "memo.md", long_b)]}]
    monkeypatch.setattr(RD, "current", lambda S: {"relations": [], "conflicts": cons})
    from canongraph.conflicts import service as CS
    from canongraph.conflicts.claims import Corpus
    from canongraph.conflicts import reliability as REL
    found = RD.findings(R, Corpus(R), REL.from_store(R._store()))
    assert len(found) == 3
    by_what = {f["entity"]: f for f in found}
    for f in found:
        a, b = f["sides"]
        assert a["char_start"] is not None or a.get("cell"), f["entity"]
        assert b["char_start"] is not None or b.get("cell"), f["entity"]
    xs = by_what["Larch Holdings FY2025 revenue"]["sides"][1]
    stored = R._store().get_document(xl)["text"]
    assert stored[xs["char_start"]:xs["char_end"]] == row            # placed in the stored text
    # a row quote that is only in Reading's table text is placed on its cell
    cell = RD._table_cell(R, xl, len(stored), full.rfind(row), row, "19400")
    assert cell["row"] == 1 and cell["src_col"] == "B" and cell["src_row"] == 6
    assert cell["sheet"] == "Plan"
    CS.index(R)
    v = B.collect(R)
    read = [ln for ln in v["candidates"] if ln.get("origin") == "reading"]
    assert len(read) == 3                                   # three questions, not one
    assert all(J.by_construction(ln) for ln in read)
    shown, _possible = J.apply(v["candidates"], {}, True)
    assert len([ln for ln in shown if ln.get("judged") == "reading"]) == 3
    # the question is the finding's own subject: the internal label "reading" never shows in it
    for ln in read:
        assert " reading:" not in ln["question"].lower() and not ln["question"].lower().startswith("reading"), ln["question"]

    # the Conflicts page answers one of them, by the id it now names the question with
    from canongraph.conflicts import issues as I
    its = [it for it in I.issues(R, "open", limit=100)["issues"] if it["aspect"] == "reading"]
    assert len(its) == 3
    out = CS.resolve_question(R, its[0]["entity_id"], "reading", "not_a_conflict", "user")
    assert out["conflicts"] == 1
    left = [it for it in I.issues(R, "open", limit=100)["issues"] if it["aspect"] == "reading"]
    assert len(left) == 2
