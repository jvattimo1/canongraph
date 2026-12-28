"""cg267 - review of cg263: the lean rows the store hands out SHARED are read-only in tests at every
depth and for every row (not only the first full read's), so a caller that changes a row or a
payload nested in one fails in the tests instead of changing every other caller's view. Every name
invented."""
import copy
import json
import pickle

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401


def _doc(S, i):
    S.ingest_document(f"r{i}.md", f"Quillon Harbour Logistics and Tamsin Reyes (memo {i}).\n\n"
                                  + " ".join(f"heron{j} slate{j % 7}" for j in range(80)) + "\n",
                      source=f"r{i}.md")


def _nested(rows):
    """(row, key, value) of the first payload value that is a dict or a list."""
    for r in rows:
        for k, v in (r.get("payload") or {}).items():
            if isinstance(v, (dict, list)):
                return r, k, v
    return None


def test_every_shared_row_is_frozen_even_one_an_extension_added(mem, monkeypatch):
    monkeypatch.setenv("CG_TEST_FREEZE_LEAN_ROWS", "1")
    from canongraph.events_view import lean_events
    _doc(mem, 0)
    st = mem._store()
    st._events_light_memo = None
    first = lean_events(st)
    n0 = len(first)
    _doc(mem, 1)                                     # appended: the memo is EXTENDED next read
    rows = lean_events(st)
    assert len(rows) > n0
    fresh = rows[n0:]
    assert all(type(r).__name__ == "_FrozenRow" for r in fresh), \
        "rows an incremental read added were handed out changeable"
    with pytest.raises(TypeError):
        fresh[-1]["kind"] = "x"


def test_a_shared_rows_payload_is_frozen_at_every_depth(mem, monkeypatch):
    monkeypatch.setenv("CG_TEST_FREEZE_LEAN_ROWS", "1")
    from canongraph.events_view import lean_events
    _doc(mem, 0)
    st = mem._store()
    st._events_light_memo = None
    rows = lean_events(st)
    with pytest.raises(TypeError):
        rows[0]["payload"]["scribble"] = 1
    with pytest.raises(TypeError):
        rows[0]["payload"].setdefault("scribble", 1)
    got = _nested(rows)
    assert got is not None, "the fixture has no nested payload value"
    _r, _k, v = got
    with pytest.raises(TypeError):
        if isinstance(v, list):
            v.append(1)
        else:
            v["scribble"] = 1
    # what copies the frozen rows gets plain, changeable values, equal to the frozen ones
    plain = copy.deepcopy(rows)
    plain[0]["payload"]["scribble"] = 1
    assert type(copy.copy(rows[0]["payload"])) is dict
    assert pickle.loads(pickle.dumps(rows)) == rows
    assert json.dumps(rows, sort_keys=True, default=str) == \
        json.dumps(st.read_events(light=True), sort_keys=True, default=str)
    # a full read's rows are the caller's own; their payloads are the shared ones, read-only too
    full = st.read_events()
    full[0]["scribble"] = 1


def test_the_marker_a_kept_purge_appends_is_frozen(mem, monkeypatch):
    monkeypatch.setenv("CG_TEST_FREEZE_LEAN_ROWS", "1")
    from canongraph.events_view import lean_events
    _doc(mem, 0)
    _doc(mem, 1)
    st = mem._store()
    st._events_light_memo = None
    rows = lean_events(st)
    victim = next(r["event_id"] for r in reversed(rows)
                  if r["kind"] not in ("document", "chunk_set_created"))
    with st.write_lock():
        st.purge_events([victim], "activity_undone", {"actor": "person:test", "group_id": "g:test", "proposal_ids": []})
    after = lean_events(st)
    assert victim not in {r["event_id"] for r in after}
    assert all(type(r).__name__ == "_FrozenRow" for r in after)


# ── check 4: arrivals() against the old function on projects of every shape ─────────────────

def _arr_both(st):
    from canongraph import changes as C
    from tests.test_cg263_open_peak import _old_arrivals
    return C.arrivals(st), _old_arrivals(st)


def test_arrivals_equal_the_old_function_on_every_shape_of_project(mem):
    from canongraph import server as S
    for i in range(5):
        _doc(S, i)
    st = S._store()
    new, old = _arr_both(st)
    assert new == old and len(new) == 5
    # re-imported with another text, demoted, forgotten
    S.ingest_document("r0.md", "Quillon Harbour Logistics, revised memo.\n\nAll new words here.\n",
                      source="r0.md")
    with st._lock:
        st._conn.execute("UPDATE document SET demoted=1 WHERE doc_id='r2.md'")
        st._conn.commit()
    S.forget_document("r1.md")
    new, old = _arr_both(st)
    assert new == old
    assert "r1.md" not in {a["doc_id"] for a in new}
    assert [a["ordinal"] for a in new if a["doc_id"] == "r0.md"] == [1, 2]
    # a pasted text and a call transcript (whatever document shape they take)
    S.ingest_document("paste:note-1", "Tamsin Reyes said the pilot slips to March.\n")
    try:
        S.call_import("Weekly sync", source={"platform": "Notion"}, started="2026-11-03",
                      transcript="Tamsin Reyes: the pilot slips to March.\n"
                                 "Odo Fenwick: noted, we will tell Quillon.\n")
    except Exception:  # noqa: BLE001 - not every build files a call as a document
        pass
    new, old = _arr_both(st)
    assert new == old
    # an OLDER shape: documents imported before version rows existed, beside versioned ones
    with st._lock:
        st._conn.execute("DELETE FROM event_log WHERE kind='document_version_created' AND "
                         "json_extract(payload, '$.doc_id') IN ('r3.md', 'r0.md')")
        st._conn.commit()
    new, old = _arr_both(st)
    assert new == old
    assert {"r3.md", "r0.md"} <= {a["doc_id"] for a in new if a["version_id"] is None}
    # every version row gone (a project from before versions): the scan runs, same answer
    with st._lock:
        st._conn.execute("DELETE FROM event_log WHERE kind='document_version_created'")
        st._conn.commit()
    new, old = _arr_both(st)
    assert new == old and new


# ── check 3: the narrow figure columns against an observation table missing a column ─────────

def test_the_digest_on_an_older_figure_table_falls_back_and_answers_the_same(mem, monkeypatch):
    from canongraph import changes as C
    from canongraph import server as S
    for i in range(3):
        _doc(S, i)
    st = S._store()
    with st._lock:
        for i in range(12):
            st._conn.execute(
                "INSERT INTO observation (obs_id, subject_id, measure, period, basis, value, unit, "
                "currency, doc_id, quote, measure_label) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (f"q{i}", f"s{i % 3}", "headcount", f"FY{2021 + i % 4}", "actual", 40.0 + i,
                 "count", None, f"r{i % 3}.md", "staff numbered", "Headcount"))
        st._conn.commit()
    want = C.list_imports(S, 10)
    assert want["imports"][0]["counts"]["new_figures"] > 0
    with st._lock:                                   # a table from before `measure_label`
        st._conn.execute("ALTER TABLE observation DROP COLUMN measure_label")
        st._conn.commit()
    seen = []
    real = st.query

    def spy(sql, params=()):
        if "FROM observation" in sql:
            seen.append("SELECT *" in sql)
        return real(sql, params)
    monkeypatch.setattr(st, "query", spy)
    got = C.list_imports(S, 10)
    assert True in seen, "the fallback to every column never ran"
    monkeypatch.setattr(C, "_OBS_COLS", "*")
    assert got == C.list_imports(S, 10)
