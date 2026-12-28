"""cg161 — the Briefing engine: the rules (pure `present`), the marker, Later, client questions,
first seen, settled-then-back, arrived grouping, and one schema shared with the page's mocks.
Invented names only (project "Larch")."""
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from canongraph.briefing import build as B, marker as M

SCHEMA = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures",
                                     "briefing.schema.json")))


def _valid(body):
    import jsonschema
    jsonschema.validate(body, SCHEMA)


T0 = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)


def _t(h):
    return M.iso(T0 + timedelta(hours=h))


def _line(i, found_h, rank=None, back=False, conflict_ids=None):
    return {"id": f"cq:{i}", "question": f"Larch item {i}: 1 or 2?",
            "sides": [{"value": "1", "document": "Larch plan.pdf", "doc_id": "d1", "date": None,
                       "where": "p.2", "quote": "one", "char_start": 0, "char_end": 3},
                      {"value": "2", "document": "Larch model.xlsx", "doc_id": "d2",
                       "date": "2026-11-12", "where": "A1", "quote": "two", "char_start": None,
                       "char_end": None}],
            "entity_id": "organization:larch", "aspect": f"m{i}", "rank": rank or 1 - i / 100,
            "conflict_ids": conflict_ids or [f"c{i}"], "doc_ids": ["d1", "d2"], "back": back,
            "found": _t(found_h), "since": _t(found_h)}


def _view(lines, imports=(), state="ready"):
    return {"version": B.VERSION, "project": "larch", "as_of": _t(100), "state": state,
            "coverage": {"read": 10, "total": 10}, "working": None, "imports": list(imports),
            "lines": lines, "possible": 0, "documents": 10}


def _imp(i, h, count=3):
    return {"id": f"imp:{i}", "count": count, "at": _t(h), "last": _t(h), "from": "folder 8.3"}


def _marks(marker_h=None, later=None, batch=None, marker_at_h=None):
    return {"marker": _t(marker_h) if marker_h is not None else None,
            "marker_at": _t(marker_at_h if marker_at_h is not None else marker_h)
            if marker_h is not None else None,
            "token": "cu:x", "batch": batch or {"arrived": [], "disagrees": []},
            "later": later or {}, "client_questions": []}


NOW = T0 + timedelta(hours=101)


def _ids(xs):
    return [x["id"] for x in xs]


def _places(b):
    out = _ids(b["arrived"]) + _ids(b["disagrees"]) + _ids(b["still_open"])
    if b["earlier"]:
        out += _ids(b["earlier"]["arrived"]) + _ids(b["earlier"]["disagrees"])
    return out


# ── the rules (pure) ───────────────────────────────────────────────────────────────────────

def test_new_is_found_after_the_marker_and_never_pressed_means_everything_is_new():
    v = _view([_line(1, 10), _line(2, 50), _line(3, 60)])
    b = B.present(v, _marks(None), set(), NOW)
    assert _ids(b["disagrees"]) == ["cq:1", "cq:2", "cq:3"] and b["header"]["since"] is None
    b = B.present(v, _marks(55), set(), NOW)
    assert _ids(b["disagrees"]) == ["cq:3"]
    assert _ids(b["still_open"]) == ["cq:1", "cq:2"]
    assert all(x["new"] for x in b["disagrees"]) and not any(x["new"] for x in b["still_open"])
    _valid(b)


def test_disagrees_at_most_five_still_open_top_three_and_more_open_counts_the_rest():
    v = _view([_line(i, 80 if i < 7 else 10) for i in range(10)])   # 0..6 new, 7..9 old
    b = B.present(v, _marks(50), set(), NOW)
    assert _ids(b["disagrees"]) == [f"cq:{i}" for i in range(5)]
    assert _ids(b["still_open"]) == ["cq:7", "cq:8", "cq:9"]
    assert b["more_open"] == 2                                     # new 5 and 6, not shown
    assert len(_places(b)) == len(set(_places(b)))


def test_still_open_is_in_materiality_order():
    v = _view([_line(1, 1, rank=0.9), _line(2, 1, rank=0.8), _line(3, 1, rank=0.7),
               _line(4, 1, rank=0.6)])
    b = B.present(v, _marks(50), set(), NOW)
    assert _ids(b["still_open"]) == ["cq:1", "cq:2", "cq:3"] and b["more_open"] == 1


def test_one_line_one_place_and_earlier_is_the_last_batch_until_something_new():
    v = _view([_line(1, 10), _line(2, 20), _line(3, 30), _line(4, 40)], [_imp(1, 30)])
    marks = _marks(50, batch={"arrived": ["imp:1"], "disagrees": ["cq:3", "cq:4"]})
    b = B.present(v, marks, set(), NOW)
    assert _ids(b["earlier"]["disagrees"]) == ["cq:3", "cq:4"]
    assert _ids(b["earlier"]["arrived"]) == ["imp:1"]
    assert _ids(b["still_open"]) == ["cq:1", "cq:2"]                # not the earlier ones
    assert not b["disagrees"] and not b["arrived"]
    assert len(_places(b)) == len(set(_places(b)))
    _valid(b)
    # something new arrives: Earlier goes, its lines are Still open again
    v2 = _view(v["lines"] + [_line(5, 70)], v["imports"])
    b2 = B.present(v2, marks, set(), NOW)
    assert b2["earlier"] is None and _ids(b2["disagrees"]) == ["cq:5"]
    assert _ids(b2["still_open"]) == ["cq:1", "cq:2", "cq:3"]
    v3 = _view(v["lines"], v["imports"] + [_imp(2, 70)])
    b3 = B.present(v3, marks, set(), NOW)
    assert b3["earlier"] is None and _ids(b3["arrived"]) == ["imp:2"]


def test_later_hides_three_days_then_returns_once_marked():
    v = _view([_line(1, 10), _line(2, 10)])
    back = M.iso(NOW + timedelta(days=1))
    b = B.present(v, _marks(50, later={"cq:1": back}), set(), NOW)
    assert "cq:1" not in _places(b)
    b = B.present(v, _marks(50, later={"cq:1": back}), set(), NOW + timedelta(days=2))
    first = b["still_open"][0]
    assert first["id"] == "cq:1" and first["returned"] == "later"
    # a caught-up after it came back: an ordinary line again
    b = B.present(v, _marks(150, later={"cq:1": back}), set(), NOW + timedelta(days=3))
    assert all(x["returned"] is None for x in b["still_open"])


def test_a_settled_line_is_hidden_at_read_time():
    v = _view([_line(1, 10, conflict_ids=["c1a", "c1b"]), _line(2, 10)])
    assert "cq:1" in _places(B.present(v, _marks(50), {"c1a"}, NOW))     # half settled: shown
    assert "cq:1" not in _places(B.present(v, _marks(50), {"c1a", "c1b"}, NOW))


def test_a_line_back_after_settling_says_so():
    v = _view([_line(1, 80, back=True), _line(2, 10)])
    b = B.present(v, _marks(50), set(), NOW)
    assert b["disagrees"][0]["returned"] == "back" and b["disagrees"][0]["new"]


def test_arrived_lists_imports_after_the_marker_at_most_five():
    imps = [_imp(i, 10 + i) for i in range(8)]
    b = B.present(_view([], imps), _marks(13.5), set(), NOW)
    assert _ids(b["arrived"]) == ["imp:4", "imp:5", "imp:6", "imp:7"]
    # before the first caught-up the page shows ONE line with the total of every import, so it
    # gets them all (capped to five it said "989 documents" of 1,493 on a real project)
    b = B.present(_view([], imps), _marks(None), set(), NOW)
    assert len(b["arrived"]) == 8 and b["arrived"][-1]["id"] == "imp:7"
    assert sum(a["count"] for a in b["arrived"]) == sum(i["count"] for i in imps)


def test_preparing_and_empty_have_no_lines_and_say_rules_only():
    for st in ("preparing", "empty"):
        b = B.present(_view([_line(1, 1)], state=st), _marks(None), set(), NOW)
        assert b["header"]["state"] == st and not _places(b)
        assert b["header"]["rules_only"] is True and b["possible"] == 0
        _valid(b)


def test_the_question_is_one_plain_sentence():
    assert B.question("Larch Holdings ARR", ["$38.4M", "$41.0M"]) == \
        "Larch Holdings ARR: $38.4M or $41.0M?"
    assert B.question("transition period", ["12 months", "0–18 months", "24 months"]) == \
        "Transition period: 12 months, 0–18 months or 24 months?"
    assert B.question("Go-live", ["Q2", "Q3", "Q4", "Q1"]) == "Go-live: Q2, Q3 or 2 other values?"
    assert "\n" not in B.question("a\nb", ["1", "2"])


def test_arrived_grouping_ten_minutes_and_where_from():
    base = T0
    arr = [{"event_id": i + 1, "at": base + timedelta(minutes=m), "doc_id": f"d{i}"}
           for i, m in enumerate([0, 4, 13, 30, 39, 48])]
    live = {f"d{i}": f"Larch {i}.pdf" for i in range(6)}
    paths = {"d0": "/x/Data room 8.3/a.pdf", "d1": "/x/Data room 8.3/b.pdf",
             "d2": "/x/Data room 8.3/c.pdf", "d3": "/y/mail/d.pdf", "d4": "/z/e.pdf"}
    g = B.imports(arr, live, paths)
    assert [x["count"] for x in g] == [3, 3]                        # 13 - 4 < 10; 30 - 13 > 10
    assert g[0]["id"] == "imp:1" and g[0]["from"] == "folder Data room 8.3"
    assert g[1]["from"] == "several folders"
    one = B.imports(arr[:1], live, {})
    assert one[0]["from"] == "Larch 0.pdf"


def test_the_judge_seam_is_a_pass_through_today():
    lines = [_line(1, 1), _line(2, 1)]
    assert B.apply_verdicts(lines, {"cq:1": "not_a_disagreement"}) == (lines, 0)
    assert B.shortlist(None, _view(lines), n=1) == [lines[0]]


# ── the store: marker, Later, client questions, first seen, back ───────────────────────────

A = ("# Larch Holdings overview, March 2026\n\nLarch Holdings reported ARR of $38.4M. "
     "Larch Holdings has 214 employees.")
B_DOC = ("# Larch Holdings board pack, Q1 2026\n\nARR is $41.0M. The company employs 260 "
         "people.")
C = ("# Larch Holdings trading update, March 2026\n\nLarch Holdings ARR stands at $44.5M.")


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("larch", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("larch")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Larch Holdings",
                 "payload": {"properties": {"name": "Larch Holdings"}}}])
    yield Srv
    from canongraph.briefing import view
    view.join(Srv)
    Srv._reset_backend()


def _two(S):
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B_DOC, source="b.md")


def _index(S):
    from canongraph.conflicts import service as CS
    CS.index(S)


def test_marker_caught_up_and_undo(S):
    s = S._store()
    assert M.fold(s)["marker"] is None
    out = M.caught_up(S, "2026-11-20T09:00:00Z", {"arrived": ["imp:1"], "disagrees": ["cq:1"]})
    m = M.fold(s)
    assert m["marker"] == out["marker"] == "2026-11-20T09:00:00Z"
    assert m["batch"]["disagrees"] == ["cq:1"]
    second = M.caught_up(S, "2026-11-21T09:00:00Z", {})
    with pytest.raises(ValueError):
        M.undo(S, out["undo_token"])                    # only the newest can be undone
    assert M.undo(S, second["undo_token"])["marker"] == "2026-11-20T09:00:00Z"
    with pytest.raises(ValueError):
        M.undo(S, second["undo_token"])                 # once
    third = M.caught_up(S, "2026-11-22T09:00:00Z", {})
    late = M.now_utc() + timedelta(seconds=M.UNDO_S + 1)
    with pytest.raises(ValueError):
        M.undo(S, third["undo_token"], now=late)        # a short time only
    # a marker in the future is the time it was pressed
    fut = M.caught_up(S, "2099-01-01T00:00:00Z", {})
    assert M.parse(fut["marker"]) <= M.now_utc()


def test_marker_later_and_client_questions_are_events(S):
    from canongraph.briefing import view as V
    _two(S)
    _index(S)
    V.build_now(S)
    s = S._store()
    abc, dfe = [ln["id"] for ln in V.saved(S)["lines"][:2]]
    n0 = len(s.query("SELECT kind FROM event_log WHERE kind='briefing_action'"))
    out = M.later(S, abc)
    back = M.parse(out["back_at"])
    assert timedelta(days=2, hours=23) < back - M.now_utc() <= timedelta(days=3)
    assert M.fold(s)["later"] == {abc: out["back_at"]}
    assert M.client_question(S, abc)["count"] == 1
    assert M.client_question(S, abc)["count"] == 1        # recorded once
    assert M.client_question(S, dfe)["count"] == 2
    kinds = [r["kind"] for r in s.query("SELECT kind FROM event_log WHERE kind='briefing_action'")]
    assert len(kinds) - n0 == 3                                # later + two questions
    with pytest.raises(ValueError):
        M.later(S, "")


def test_a_briefing_action_keeps_the_conflicts_index(S):
    """One "I'm caught up" must not cost the next Conflicts read a whole index rebuild."""
    from canongraph.conflicts import service as CS
    _two(S)
    _index(S)
    from canongraph.briefing import view as V
    V.build_now(S)
    s = S._store()
    base = s._conflicts_index[1]
    M.later(S, V.saved(S)["lines"][0]["id"])
    assert s._conflicts_index[0] == CS._sig(s) and s._conflicts_index[1] is base


def test_collect_reads_only_an_index_that_exists(S, monkeypatch):
    from canongraph.conflicts import service as CS
    _two(S)

    def boom(*a, **k):
        raise AssertionError("the briefing built a conflicts index")
    real = CS._build_base
    monkeypatch.setattr(CS, "_build_base", boom)
    v = B.collect(S)
    assert v["state"] == "preparing" and not v["lines"] and v["imports"]
    monkeypatch.setattr(CS, "_build_base", real)
    _index(S)
    monkeypatch.setattr(CS, "_build_base", boom)
    S._store()._conflicts_index = None                  # only the saved file is left
    v = B.collect(S)
    assert v["state"] == "ready" and {x["question"] for x in v["lines"]} >= {
        "Larch Holdings ARR: $38.4M or $41.0M?"}


def test_first_seen_survives_an_index_rebuild_and_new_is_found_after_the_marker(S):
    from canongraph import derived
    _two(S)
    _index(S)
    v1 = B.collect(S)
    arr = next(x for x in v1["lines"] if x["aspect"] == "arr")
    # caught up on that view: nothing is new any more
    M.caught_up(S, v1["as_of"], {})
    b = B.present(v1, M.fold(S._store()), set())
    assert not b["disagrees"] and "cq:" in b["still_open"][0]["id"]
    # the index is thrown away and rebuilt: the line keeps when it was found
    s = S._store()
    s._conflicts_index = None
    os.remove(derived._path(s, "conflicts_index"))
    _index(S)
    v2 = B.collect(S)
    again = next(x for x in v2["lines"] if x["id"] == arr["id"])
    assert again["found"] == arr["found"] and again["since"] == arr["since"]
    assert not B.present(v2, M.fold(s), set())["disagrees"]


def test_a_new_disagreement_after_caught_up_is_new_and_the_old_ones_are_not(S, monkeypatch):
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B_DOC.replace(" The company employs 260 people.", ""),
                      source="b.md")
    _index(S)
    v1 = B.collect(S)
    assert [x["aspect"] for x in v1["lines"]] == ["arr"]
    M.caught_up(S, v1["as_of"], {})
    later_at = M.now_utc() + timedelta(minutes=5)
    monkeypatch.setattr(M, "now_utc", lambda: later_at)  # the next index is built later
    S.ingest_document("e.md", "# Larch Holdings staff note, March 2026\n\nLarch Holdings "
                      "has 260 employees.", source="e.md")
    _index(S)
    v2 = B.collect(S)
    b = B.present(v2, M.fold(S._store()), set(), later_at)
    assert [x["aspect"] for x in b["disagrees"]] == ["headcount"]
    assert [x["aspect"] for x in b["still_open"]] == ["arr"]


def test_settled_then_new_evidence_comes_back(S, monkeypatch):
    from canongraph.conflicts import issues
    _two(S)
    _index(S)
    v1 = B.collect(S)
    arr = next(x for x in v1["lines"] if x["aspect"] == "arr")
    out = issues.check(S, arr["entity_id"], "arr", "b", "tester", keep_value="$41.0M")
    assert arr["id"] not in _places(B.present(v1, M.fold(S._store()),
                                              B.settled_ids(S._store())))
    M.caught_up(S, v1["as_of"], {})
    v2 = B.collect(S)
    assert arr["id"] not in _ids(v2["lines"])           # settled: not in the next view
    later_at = M.now_utc() + timedelta(minutes=5)
    monkeypatch.setattr(M, "now_utc", lambda: later_at)
    S.ingest_document("c.md", C, source="c.md")
    _index(S)
    v3 = B.collect(S)
    b = B.present(v3, M.fold(S._store()), B.settled_ids(S._store()), later_at)
    back = next(x for x in b["disagrees"] if x["id"] == arr["id"])
    assert back["returned"] == "back" and back["new"]
    assert out["batch_id"]


def test_build_output_matches_the_shared_schema(S):
    _two(S)
    _valid(B.build(S))                                  # no index yet: preparing
    _index(S)
    b = B.build(S)
    assert b["header"]["state"] == "ready" and b["disagrees"]
    _valid(b)
    v = B.collect(S)
    M.caught_up(S, v["as_of"], B.batch_of(B.present(v, M.fold(S._store()), set())))
    b = B.build(S)
    assert b["earlier"] and b["earlier"]["disagrees"]
    _valid(b)


def test_empty_project(S):
    b = B.build(S)
    assert b["header"]["state"] == "empty"
    _valid(b)
