"""cg318 part B — a row that rests on one source says so (information, not an error). No model.
Invented names only."""
import pytest

from canongraph.overview import build as BD, factsheet as F, keydocs as K, personal as PS, text as TX, view as V, wrong as WR
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg170_overview_page import Smart  # noqa: F401
from tests.test_cg170_overview_tables import ROWS, _deal_tables, _row  # noqa: F401
from tests.test_cg174_overview_routes import _client  # noqa: F401

CALL = "Sorrel customer call transcript.md"
CALL_TEXT = "# Customer call\n\nOur product is the Fern Platform. We also sell to Brandt Motors, the biggest account.\n"
EXTRA = "Sorrel supplier list.md"


def _r(i, name, doc, document=None):
    return {"id": i, "name": name, "source": {"doc_id": doc, "document": document or doc}}


def _docs(table):
    def f(name):
        return set(table.get(name, ()))
    return f


# ── the conditions, on invented sections ──────────────────────────────────────────────────────

def _sec():
    return {"customers": [_r("c1", "Cedar Retail", "call1", "customer call transcript.md"),
                          _r("c2", "Brandt Motors", "call1", "customer call transcript.md"),
                          _r("c3", "Larch Foods", "im", "memo.pdf"),
                          _r("c4", "Willow Dairy", "misc", "some list.xlsx"),
                          _r("c5", "Elm Grocers", "misc", "some list.xlsx")],
            "vendors": [{"id": "v1", "name": "Birch Services", "source": {"doc_id": "im", "document": "memo.pdf"},
                         "sources": [{"doc_id": "misc", "document": "some list.xlsx"}]}],
            "people": [{"id": "p0", "name": "Ash Sorrel", "appears": []}, {"id": "p1", "name": "Fir Holt", "appears": []}]}


CALLS = {"call1"}
ROWDOCS = {"p0": {"docs": {"call1": "call 1.txt"}, "call": True}, "p1": {"docs": {"call1": "call 1.txt"}, "call": True}}
NAMED = {"Brandt Motors": {"call1", "im"}, "Ash Sorrel": {"call1", "im"}, "Willow Dairy": {"misc", "other"}}


def test_a_single_call_or_a_single_non_key_document_with_a_name_found_nowhere_else_is_not_confirmed():
    got = WR.one_source(_sec(), ROWDOCS, CALLS, ["im"], _docs(NAMED))
    assert got == {"c1": {"document": "customer call transcript.md", "doc_id": "call1"},      # one call, no other document names it
                   "c5": {"document": "some list.xlsx", "doc_id": "misc"},                  # one non-key document, no other names it
                   "p1": {"document": "call 1.txt", "doc_id": "call1"}}


def test_each_condition_that_confirms_a_row():
    got = WR.one_source(_sec(), ROWDOCS, CALLS, ["im"], _docs(NAMED))
    assert "c2" not in got            # a call row whose name a written document also has
    assert "c3" not in got            # a key document's row
    assert "c4" not in got            # named in a second document
    assert "v1" not in got            # two source documents
    assert "p0" not in got            # a person a written document also names
    # a key document is the project's own word even when nothing else names the name; a call never is
    assert "c5" not in WR.one_source(_sec(), ROWDOCS, CALLS, ["im", "misc"], _docs(NAMED))
    assert "c1" in WR.one_source(_sec(), ROWDOCS, CALLS, ["im", "call1"], _docs(NAMED))


def test_a_second_source_found_at_a_later_build_clears_the_mark():
    first = WR.one_source(_sec(), ROWDOCS, CALLS, ["im"], _docs(NAMED))
    later = WR.one_source(_sec(), ROWDOCS, CALLS, ["im"], _docs({**NAMED, "Elm Grocers": {"misc", "new doc"}}))
    assert "c5" in first and "c5" not in later


def test_the_document_check_is_the_text_of_the_project(S):  # noqa: F811
    S.ingest_document("a.md", "Cedar Retail buys from us.", source="a.md")
    S.ingest_document("b.md", "Nothing about it. Birch Services only.", source="b.md")
    S.ingest_document("c.md", "Cedar Retail again. Birch Services.", source="c.md")
    f = K.name_docs_finder(S._store())
    assert f("cedar retail") == {"a.md", "c.md"} and f("Birch Services") == {"b.md", "c.md"} and f("Cedar") == {"a.md", "c.md"}
    assert f("Cedar Re") == set() and f("") == set()


# ── on a built page ───────────────────────────────────────────────────────────────────────────

def _build(S, monkeypatch, extra_rows=True):  # noqa: F811
    _on(S)
    _deal_tables(S)
    S.ingest_document(CALL, CALL_TEXT, source=CALL)
    script = {"Sorrel information memorandum.md": ROWS, "Sorrel management presentation.md": [],
              CALL: [_row("t_products", "Our product is the Fern Platform", name="Fern Platform")] if extra_rows else []}
    PS.pin(S, CALL, True)                      # the call is read like a key document
    monkeypatch.setattr(F, "CALLER", Smart(script=script))
    assert V.schedule(S, now=True)
    V.join(S)
    return V.saved(S)


def test_a_build_marks_rows_and_the_page_and_the_text_say_so(S, monkeypatch):  # noqa: F811
    base = _build(S, monkeypatch)
    assert base["v"] == BD.BASE_VERSION >= 10
    c = _client(S)
    ov = c.get("/v1/overview").json()
    fern = next(i for g in ov["products"] for i in g["items"] if i["name"] == "Fern Platform")
    assert fern["heard_only"] and ov["row_marks"][fern["id"]] == {"one_source": {"document": CALL, "doc_id": CALL}}
    assert ov["one_source_count"] == 1
    marked = [m["one_source"]["document"] for m in ov["row_marks"].values() if m.get("one_source")]
    assert ov["one_source_count"] == len(marked)
    # key-document rows (Brandt Motors, Orchid Water) are never marked
    keyed = {r["id"] for r in ov["customers"] if r["name"] in ("Brandt Motors", "Orchid Water")}
    assert keyed and not keyed & set(ov["row_marks"])
    txt = TX.session_text(ov)
    for m in marked:
        assert f"from one source: {m}" in txt


def test_the_text_marks_a_row_in_words():
    ov = {"header": {"project": "x"}, "as_of": "2027-01-01", "customers": [{"id": "c1", "name": "Cedar Retail"}, {"id": "c2", "name": "Brandt Motors"}],
          "row_marks": {"c1": {"one_source": {"document": "call 4.txt"}, "earlier": "from an earlier version"}}}
    line = next(ln for ln in TX.lines(ov) if ln.startswith("- Key customers"))
    assert line == "- Key customers: Cedar Retail [from one source: call 4.txt] [from an earlier version], Brandt Motors"


def test_a_marked_row_leaves_the_count_when_it_is_removed(S, monkeypatch):  # noqa: F811
    _build(S, monkeypatch)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    n = ov["one_source_count"]
    rid = next((i for i, m in ov["row_marks"].items() if m.get("one_source")), None)
    if rid is None:
        pytest.skip("this fixture produced no marked row")
    table = "products"
    assert c.post("/v1/overview/wrong", json={"table": table, "row_id": rid, "reason": "duplicate"}).status_code == 200
    assert c.get("/v1/overview").json()["one_source_count"] == n - 1
