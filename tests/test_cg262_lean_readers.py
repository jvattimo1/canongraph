"""cg262 - review of cg241 (the lean copy of the log leaves out `observation` events).

Every reader of the lean copy must give the same answers as when the lean copy kept the figures
(the store's `LIGHT_OMIT` set to `()` is exactly the old lean read), including after an append of
new figures and after a forget; the memo's bookkeeping must never serve a mixed, stale or doubled
list when another connection writes between the signature and the query. Synthetic data only."""
from __future__ import annotations

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401


def _obs(i, doc="d0", run=None):
    p = {"subject_id": f"subj-{i % 7}", "measure": "revenue", "period": f"FY{2000 + i % 9}",
         "basis": "actual", "value": float(i), "extractor": "table_figures",
         "source": {"doc_id": doc, "cell": f"Sheet1!A{i}", "quote": "revenue was"}}
    if run:
        p["_prov"] = {"run": run}
    return {"kind": "observation", "payload": p}


def _direct(st):
    return st._decode_events(st.query("SELECT * FROM event_log ORDER BY event_id"))


class _Other:
    """Another connection to the same file: what another process's commits look like here."""

    def __init__(self, st):
        import sqlite3
        self.c = sqlite3.connect(st.db_path, isolation_level=None)

    def append(self, *evs):
        import json
        for e in evs:
            self.c.execute("INSERT INTO event_log (kind, entity_type, entity_key, payload) "
                           "VALUES (?, ?, ?, ?)", (e["kind"], e.get("entity_type"),
                                                   e.get("entity_key"), json.dumps(e["payload"])))

    def close(self):
        self.c.close()


def _project(S, n=40):
    """Two documents, findings a person decided (a review group), figures between and after."""
    st = S._store()
    S.ingest_document("d0", "A note by Maya Okonkwo at Harbor Labs.\n\nAlpha beta.\n", source="d0.md")
    st.append_events([_obs(i) for i in range(n)], canonicalize=False)
    items = [{"change": {"kind": "entity", "entity_type": "person", "entity_key": f"Zed Quill {i}",
                         "properties": {"name": f"Zed Quill {i}"}},
              "evidence": [], "confidence": 0.2} for i in range(4)]
    res = S._propose_batch("document_extraction", items)
    pids = [r["proposal_id"] for r in res["results"] if r.get("proposal_id")]
    for pid in pids[:2]:
        S.accept_proposal(pid, actor="person")
    st.append_events([_obs(100 + i, doc="d1") for i in range(5)], canonicalize=False)
    S.ingest_document("d1", "Another note about Maya Okonkwo.\n", source="d1.md")
    st.append_events([_obs(200 + i, doc="d1") for i in range(5)], canonicalize=False)
    return st, pids


def _answers(S, st, omit):
    """What each lean-copy reader answers, with the lean copy leaving out `omit`."""
    from canongraph import server as srv
    from canongraph import viewer
    from canongraph.autonomy import activity, logfold
    st.LIGHT_OMIT = omit
    for k in ("_events_light_memo", "_autonomy_fold", "_activity_groups"):
        setattr(st, k, None)
    try:
        lean = st.read_events(light=True)
        f = logfold.fold(lean)
        feed = activity.feed(S, limit=0)
        return {
            "fold": (sorted(f.proposals), {k: v["event_id"] for k, v in f.resolutions.items()},
                     {k: v["event_id"] for k, v in f.fact_for.items()},
                     [e["event_id"] for e in f.direct_facts], sorted(f.vetoed), f.undo_events),
            "groups": activity.groups(lean, f),
            "feed": [{k: v for k, v in e.items()} for e in feed["entries"]],
            "doc_conf": srv._doc_confidence_map(st),
            "as_of": viewer.graph_as_of(st, "2999-01-01T00:00:00+00:00")["alive_ids"],
            "changes": viewer.changes_since(st, 0)["events"],
            "full": st.read_events(),
        }
    finally:
        del st.LIGHT_OMIT
        for k in ("_events_light_memo", "_autonomy_fold", "_activity_groups"):
            setattr(st, k, None)


def _same(S, st):
    old, new = _answers(S, st, ()), _answers(S, st, ("observation",))
    for k in old:
        assert old[k] == new[k], k
    assert new["full"] == _direct(st)
    return new


def test_every_lean_reader_answers_as_when_the_lean_copy_kept_the_figures(mem):
    S = mem
    st, _pids = _project(S)
    a = _same(S, st)
    assert sum(1 for e in a["full"] if e["kind"] == "observation") == 50
    # an append of figures only, then a forget of the document they cite
    st.append_events([_obs(300 + i, doc="d1") for i in range(3)], canonicalize=False)
    _same(S, st)
    S.forget_document("d1")
    a = _same(S, st)
    assert not any(e["kind"] == "observation" and e["payload"]["source"]["doc_id"] == "d1"
                   for e in a["full"])


def test_an_activity_undo_works_when_the_log_ends_in_figures(mem):
    """D1: `_undo_once` compared `head_event_id()` with the head of a fold over the LEAN copy; with
    the figures left out, a log whose newest event is a figure never matched, and every undo said
    "the log moved while undoing - try again"."""
    from canongraph.autonomy import activity
    S = mem
    st, pids = _project(S)
    assert st.read_events_of(("observation",))[-1]["event_id"] == st.head_event_id()
    g = next(x for x in activity.groups(st.read_events(light=True)) if x["kind"] == "review")
    out = activity.undo(S, g["group_id"], actor="person")
    assert out["undone"] >= 2 and set(out["proposal_ids"]) == set(pids[:2])


def test_a_full_read_never_mixes_figures_appended_after_its_lean_read(mem):
    """D2: a full read took the lean rows, then read the figures up to a head read AFTER them; a
    finding and a figure another process appended in between gave the figure without the finding:
    rows that were never the log."""
    S = mem
    st, _ = _project(S)
    other = _Other(st)
    real = st._read_events_light
    hit = []

    def lean_then_append():
        rows = real()
        if not hit:
            hit.append(1)
            other.append({"kind": "entity", "entity_type": "person", "entity_key": "Ivo Lark",
                          "payload": {"properties": {"name": "Ivo Lark"}}}, _obs(900))
        return rows

    st._read_events_light = lean_then_append
    try:
        got = st.read_events()
    finally:
        del st._read_events_light
        other.close()
    ids = [e["event_id"] for e in got]
    now = _direct(st)
    before = [e["event_id"] for e in now][:-2]
    after = [e["event_id"] for e in now]
    assert ids in (before, after), ids[-3:]


def test_the_lean_copy_never_doubles_a_row_appended_between_signature_and_query(mem):
    """D3 (older than cg241, on the lines it changed): the memo was stored under the signature
    read BEFORE its query; a row another process appended in between went into the rows, and the
    next extension added it again."""
    S = mem
    st, _ = _project(S)
    st.read_events(light=True)
    st.append_events([{"kind": "entity", "entity_type": "person", "entity_key": "Ana Reed",
                       "payload": {"properties": {"name": "Ana Reed"}}}], canonicalize=False)
    other = _Other(st)
    real = st.query
    hit = []

    def query(sql, params=()):
        if not hit and "CASE WHEN kind IN" in sql:
            hit.append(1)
            other.append({"kind": "entity", "entity_type": "person", "entity_key": "Bo Fenn",
                          "payload": {"properties": {"name": "Bo Fenn"}}})
        return real(sql, params)

    st.query = query
    try:
        st.read_events(light=True)
    finally:
        del st.query
        other.close()
    lean = st.read_events(light=True)
    ids = [e["event_id"] for e in lean]
    assert len(ids) == len(set(ids)), "a row twice"
    assert ids == [e["event_id"] for e in _direct(st) if e["kind"] != "observation"]


@pytest.mark.parametrize("seq", ["omitted_alone", "interleaved", "purge_omitted", "no_omitted"])
def test_the_memo_extension_is_exact_with_a_kind_left_out(mem, seq):
    S = mem
    st, _ = _project(S)
    st.read_events(light=True)
    ent = lambda n: {"kind": "entity", "entity_type": "person", "entity_key": n,  # noqa: E731
                     "payload": {"properties": {"name": n}}}
    if seq == "omitted_alone":
        st.append_events([_obs(500 + i) for i in range(4)], canonicalize=False)
    elif seq == "interleaved":
        st.append_events([_obs(600), ent("Cy Moss"), _obs(601), _obs(602), ent("Di Vance"), _obs(603)],
                         canonicalize=False)
    elif seq == "purge_omitted":
        victims = [e["event_id"] for e in st.read_events_of(("observation",))][:3]
        st.purge_events(victims, "activity_undone", {"group_id": "t", "proposal_ids": [], "actor": "t",
                                                    "at": "2026-01-01T00:00:00+00:00",
                                                    "event_count": 3})
    elif seq == "no_omitted":
        st.append_events([ent("Ed Pike")], canonicalize=False)
    lean = st.read_events(light=True)
    assert [e["event_id"] for e in lean] == \
        [e["event_id"] for e in _direct(st) if e["kind"] != "observation"]
    assert st.read_events() == _direct(st)


def test_a_run_undo_still_takes_its_figures_and_the_count_matches_the_old_one(mem):
    """`_events_of_run` without the flag (undo) still lists the run's figures and tables; the
    decision count with the flag equals the old one, also for a run whose head_before is 0."""
    from canongraph import graph2 as G2
    from canongraph.backends.log_base import run_tag
    from canongraph.tabular import backfill as BF
    S = mem
    st, _ = _project(S)
    st.append_events([_obs(700, run="r0"), {"kind": "table_records", "payload": {
        "doc_id": "d0", "tables": [], "_prov": {"run": "r0"}}}], canonicalize=False)
    items = [{"change": {"kind": "entity", "entity_type": "person", "entity_key": f"Lu Park {i}",
                         "properties": {"name": f"Lu Park {i}"}},
              "evidence": [], "confidence": 0.2} for i in range(3)]
    with run_tag("r0"):
        res = S._propose_batch("document_extraction", items)
    pids = [r["proposal_id"] for r in res["results"] if r.get("proposal_id")]
    st.append_events([_obs(701, run="r0")], canonicalize=False)
    S.accept_proposal(pids[0], actor="person")
    S.reject_proposal(pids[1], actor="person")
    st.append_events([_obs(702)], canonicalize=False)
    full = BF._events_of_run(st, "r0", after=0)
    kinds = {r["kind"] for r in st.query("SELECT kind FROM event_log WHERE event_id IN (%s)"
                                         % ",".join(str(i) for i in full))}
    assert {"observation", "table_records", "proposal_created"} <= kinds
    lean_ids = BF._events_of_run(st, "r0", after=0, only_proposals=True)
    assert G2._run_decisions(st, "r0", full) == G2._run_decisions(st, "r0", lean_ids) >= 1


def test_nothing_of_a_forgotten_document_comes_back_from_any_read(mem):
    """Check 5: after `forget_document`, none of its figures in the lean copy, the full read (which
    adds the figures back from SQL), the newest events, or the kept memo; the memo is dropped or
    re-read at once (never served from before the forget)."""
    S = mem
    st, _ = _project(S)
    st.read_events(light=True)
    st.read_events()
    S.forget_document("d1")
    memo = st._events_light_memo
    assert memo is None or memo[0] == st.log_signature()[:3]
    if memo is not None:
        assert not any((r["payload"] or {}).get("doc_id") == "d1" for r in memo[2])

    def cites_d1(e):
        if e.get("kind") == "consistency_reported":    # counts only; kept by the forget (not cg241)
            return False
        p = e.get("payload") or {}
        src = p.get("source")
        return p.get("doc_id") == "d1" or (isinstance(src, dict) and src.get("doc_id") == "d1")

    left = sorted({e["kind"] for e in st.read_events(light=True) if cites_d1(e)})
    assert not left, left
    assert not any(cites_d1(e) for e in st.read_events())
    assert not any(cites_d1(e) for e in st.recent_events(1000))
    assert sum(1 for e in st.read_events() if e["kind"] == "observation") == 40


@pytest.mark.parametrize("case", ["rewrite_omitted_elsewhere", "kind_heavy_and_omitted"])
def test_a_rewrite_of_a_left_out_event_and_a_kind_in_both_sets(mem, case):
    S = mem
    st, _ = _project(S)
    st.read_events(light=True)
    st.read_events()
    if case == "rewrite_omitted_elsewhere":
        other = _Other(st)
        eid = st.read_events_of(("observation",))[3]["event_id"]
        other.c.execute("UPDATE event_log SET payload = json_set(payload, '$.value', 1e9) "
                        "WHERE event_id = ?", (eid,))
        other.close()
        got = {e["event_id"]: e for e in st.read_events()}
        assert got[eid]["payload"]["value"] == 1e9
    else:
        st.append_events([{"kind": "table_records", "payload": {"doc_id": "d0", "tables": []}}],
                         canonicalize=False)
        st.LIGHT_OMIT = ("observation", "table_records")
        st._events_light_memo = None
        try:
            assert not any(e["kind"] in st.LIGHT_OMIT for e in st.read_events(light=True))
            assert st.read_events() == _direct(st)
        finally:
            del st.LIGHT_OMIT
            st._events_light_memo = None
    assert st.read_events() == _direct(st)
    assert [e["event_id"] for e in st.read_events(light=True)] == \
        [e["event_id"] for e in _direct(st) if e["kind"] != "observation"]
