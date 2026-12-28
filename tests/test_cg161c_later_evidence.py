"""cg161c — a line on Later whose evidence changes comes back at once, marked "back": new
evidence outranks Later. Invented names only (project "Larch")."""
from datetime import timedelta

from tests.test_cg161_briefing import _line, _view, _marks, _places, NOW, _t, S, _two, _index  # noqa: F401
from canongraph.briefing import build as B, marker as M, view as V

C = ("# Larch Holdings trading update, March 2026\n\nLarch Holdings reported ARR of $44.5M.")


def test_later_with_the_same_evidence_stays_hidden_and_changed_evidence_returns_back():
    ln = _line(1, 10)
    back = M.iso(NOW + timedelta(days=1))
    marks = _marks(50, later={"cq:1": back})
    marks["later_meta"] = {"cq:1": {"at": _t(60), "evidence": B.evidence(ln)}}
    assert "cq:1" not in _places(B.present(_view([ln, _line(2, 10)]), marks, set(), NOW))
    moved = {**ln, "sides": ln["sides"] + [{**ln["sides"][0], "value": "3", "doc_id": "d3"}],
             "conflict_ids": ["c1", "c1x"]}
    b = B.present(_view([moved, _line(2, 10)]), marks, set(), NOW)
    got = [x for x in b["disagrees"] + b["still_open"] if x["id"] == "cq:1"]
    assert got and got[0]["returned"] == "back"


def test_later_then_settled_then_back_returns_at_once():
    """A line that comes back after settling ("back") later than it was put on Later."""
    back = M.iso(NOW + timedelta(days=1))
    marks = _marks(50, later={"cq:1": back})
    marks["later_meta"] = {"cq:1": {"at": _t(60)}}
    b = B.present(_view([_line(1, 80, back=True)]), marks, set(), NOW)
    assert b["disagrees"] and b["disagrees"][0]["returned"] == "back"
    b = B.present(_view([_line(1, 40, back=True)]), marks, set(), NOW)   # back before Later
    assert "cq:1" not in _places(b)


def test_a_third_document_returns_a_line_from_later(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    arr = next(ln for ln in V.saved(S)["lines"] if ln["aspect"] == "arr")
    M.later(S, arr["id"])
    assert arr["id"] not in _places(V.read(S))
    S.ingest_document("c.md", C, source="c.md")
    _index(S)
    V.build_now(S)
    b = V.read(S)
    got = [x for x in b["disagrees"] + b["still_open"] if x["id"] == arr["id"]]
    assert got and got[0]["returned"] == "back", b
    V.join(S)
