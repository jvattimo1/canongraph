"""Switching projects: the Overview and Findings screens are served from the last answer, never computed on the
request while one exists; exact again once writes stop; never another project's. Counts, not times. Invented
data only (plants and trees)."""
import json
import sqlite3
import threading
import time

import pytest

from canongraph import findings, forgetting, lastgood, requestlist, startup
from canongraph.calls import summary
from canongraph.overview import personal, view as ovview
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg321_findings import _requests

SCREEN = findings.SCREEN


@pytest.fixture()
def D(S, monkeypatch):  # noqa: F811
    """The desktop engine, with two projects; every full collect is recorded with the thread that ran it."""
    from canongraph import bgworker, profile as P
    monkeypatch.setattr(bgworker, "ensure", lambda *a, **k: None)
    monkeypatch.setattr(bgworker, "watch", lambda *a, **k: None)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.05")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "0.05")
    P.create_profile("alder", topology_src="canongraph/topologies/universal.yaml")
    _requests(monkeypatch)
    S.ingest_document("fern.md", "Larch nursery sells ferns.", source="fern.md")
    S.ran = []
    real = findings._actions

    def spy(S_, calls, today):
        S.ran.append(threading.current_thread())
        return real(S_, calls, today)
    monkeypatch.setattr(findings, "_actions", spy)
    startup.join(20)
    yield S
    startup.join(20)


def _propose(S, pid, text):
    personal._write(S, {"action": "proposal", "pid": pid, "by": "Claude", "summary": text,
                        "op": {"type": "add_tab", "title": "Nursery"}, "doc_ids": []})


def _elsewhere(S, n=1, rewrite=False):
    """Another process adds fact events (or rewrites one)."""
    c = sqlite3.connect(S._store().db_path)
    try:
        if rewrite:
            c.execute("UPDATE event_log SET payload=payload WHERE event_id=(SELECT MIN(event_id) FROM event_log)")
        for _ in range(0 if rewrite else n):
            c.execute("INSERT INTO event_log(kind, payload) VALUES ('finding_sighted', '{}')")
        c.commit()
    finally:
        c.close()


def _mine(S):
    me = threading.current_thread()
    return sum(1 for t in S.ran if t is me)


def _settle(S):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        startup.join(20)
        r = findings.read_for_screen(S)
        if not r.get("updating"):
            return r
        time.sleep(0.05)
    raise AssertionError("never settled")


def _quiet(S, still=0.5):
    """Wait until nothing has been recomputed for `still` seconds."""
    end = time.monotonic() + 20
    seen, since = len(S.ran), time.monotonic()
    while time.monotonic() < end:
        busy = findings.read_for_screen(S).get("updating")
        if busy or len(S.ran) != seen:
            seen, since = len(S.ran), time.monotonic()
        elif time.monotonic() - since >= still:
            return
        time.sleep(0.02)
    raise AssertionError("never went quiet")


def _titles(r):
    return json.dumps([i["title"] for i in r["items"]])


def test_a_write_by_another_process_does_not_make_the_screen_compute(D, monkeypatch):
    _settle(D)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "600")
    D.ran.clear()
    for _ in range(4):
        _elsewhere(D, 5)
        r = findings.read_for_screen(D)
        assert r["updating"] is True and len(r["items"]) == 1
        ovview.read(D, screen=True)
    assert _mine(D) == 0


def test_it_is_exact_again_once_the_writes_stop(D):
    _settle(D)
    _elsewhere(D, 5)
    findings.read_for_screen(D)
    r = _settle(D)
    e = lastgood._entry(D._store(), (SCREEN, None))
    assert e.sig == D._store().log_signature()
    exact = findings.read_for_ai(D)
    assert r["items"] == exact["items"] and r["counts"] == exact["counts"]


def test_switching_back_serves_the_saved_list_and_computes_nothing_on_the_request(D):
    first = _settle(D)
    D._seed_process_target("alder")
    assert findings.read_for_screen(D)["items"] is not None
    startup.join(20)
    D._seed_process_target("larch")
    D.ran.clear()
    back = findings.read_for_screen(D)
    assert back["items"] == first["items"] and not back.get("updating")
    assert _mine(D) == 0
    startup.join(20)
    assert D.ran == []                                   # nothing moved: not even behind


def test_no_value_of_one_project_appears_in_the_other(D):
    _propose(D, "p1", "Add a tab for the Larch ferns")
    assert "Larch ferns" in _titles(_settle(D))
    D._seed_process_target("alder")
    assert "Larch" not in json.dumps(findings.read_for_screen(D))
    assert "Larch" not in json.dumps(ovview.read(D, screen=True))
    startup.join(20)
    assert "Larch" not in json.dumps(findings.read_for_screen(D))


def test_a_slow_compute_that_a_switch_overtakes_is_kept_nowhere(D, monkeypatch):
    _propose(D, "p1", "Add a tab for the Larch ferns")
    _settle(D)
    old = D._store()
    held, go = threading.Event(), threading.Event()
    real = findings._questions

    def slow(S_, calls):
        if threading.current_thread().name.startswith("cg-lastgood"):
            held.set()
            go.wait(20)
        return real(S_, calls)
    monkeypatch.setattr(findings, "_questions", slow)
    path = lastgood._saved_path(old, SCREEN, None)
    before = open(path, encoding="utf-8").read()
    _elsewhere(D)
    findings.read_for_screen(D)
    assert held.wait(20)
    D._seed_process_target("alder")
    findings.read_for_screen(D)
    go.set()
    time.sleep(0.3)
    startup.join(20)
    assert "Larch" not in json.dumps(findings.read_for_screen(D))
    assert open(path, encoding="utf-8").read() == before
    D._seed_process_target("larch")
    assert "Larch ferns" in _titles(findings.read_for_screen(D))


def test_a_page_read_a_switch_overtakes_answers_for_one_project_only(D, monkeypatch):
    from canongraph.overview import rest
    real, n = ovview.saved, []

    def switching(S_):
        if not n:
            n.append(1)
            D._seed_process_target("alder")
        return real(S_)
    monkeypatch.setattr(ovview, "saved", switching)
    out = rest._read(D)
    assert out["header"]["project"] == "alder" and out["header"]["state"] == "empty"


@pytest.mark.parametrize("how", ["rewrite", "redact", "marker"])
def test_nothing_is_served_across_a_rewrite_a_redaction_or_a_forget(D, how):
    _propose(D, "p1", "Add a tab for the Larch ferns")
    _settle(D)
    s = D._store()
    path = lastgood._saved_path(s, SCREEN, None)
    e = lastgood._entry(s, (SCREEN, None))
    with lastgood._G:                                    # a value only the old state could give
        e.value = dict(e.value, res=dict(e.value["res"], items=[], line="OLD FERNS"))
    lastgood._save(s, SCREEN, None, e.sig, e.value)
    if how == "rewrite":
        _elsewhere(D, rewrite=True)
    elif how == "redact":
        D.redact("fern.md")
    else:
        forgetting.forget_from_another_process(forgetting._data_dir_of(s))
    assert "OLD FERNS" not in json.dumps(findings.read_for_screen(D))
    D._seed_process_target("alder")
    D._seed_process_target("larch")
    assert "OLD FERNS" not in json.dumps(findings.read_for_screen(D))
    try:
        assert "OLD FERNS" not in open(path, encoding="utf-8").read()
    except FileNotFoundError:
        pass


def _open_ids(S):
    return {i["id"] for i in findings.read_for_screen(S)["items"]}


@pytest.mark.parametrize("switched", [False, True])
def test_the_persons_own_mark_shows_at_once(D, monkeypatch, switched):
    _settle(D)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "600")
    if switched:                                         # only the saved value is there, and it is behind
        D._seed_process_target("alder")
        D._seed_process_target("larch")
        _elsewhere(D)
        monkeypatch.setattr(startup, "enqueue", lambda *a, **k: False)
        findings.read_for_screen(D)
    fid = next(iter(_open_ids(D)))
    findings.mark(D, fid, "dismissed")
    assert fid not in _open_ids(D)
    findings.mark(D, fid, "open")
    assert fid in _open_ids(D)


def test_a_change_the_person_makes_after_switching_back_shows_at_once(D, monkeypatch):
    _settle(D)
    D._seed_process_target("alder")
    D._seed_process_target("larch")
    monkeypatch.setattr(startup, "enqueue", lambda *a, **k: False)
    D._store()
    _propose(D, "p9", "Add a tab for the birches")
    assert "birches" in _titles(findings.read_for_screen(D))


def test_a_tick_that_writes_only_a_file_shows_at_once(D, monkeypatch):
    _settle(D)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "600")
    d = summary._dir(D)
    d.mkdir(parents=True, exist_ok=True)
    D.ran.clear()
    (d / "x.ticks.json").write_text("{}")
    assert not findings.read_for_screen(D).get("updating")
    assert _mine(D) == 1
    (d / "x.json").write_text("{}")                      # a summary written behind: not the person's own edit
    assert findings.read_for_screen(D)["updating"] is True
    assert _mine(D) == 1


def test_a_list_made_from_requests_still_being_made_is_not_the_final_one(D, monkeypatch):
    _settle(D)
    rows = {"rows": [], "as_of": None, "updating": True}
    monkeypatch.setattr(requestlist, "view", lambda S_, fresh=False, persist=False: dict(rows))
    _elsewhere(D)
    findings.read_for_screen(D)
    time.sleep(0.5)
    assert findings.read_for_screen(D)["updating"] is True
    rows.pop("updating")
    assert _settle(D)["items"] == []


def test_an_ai_apps_answer_is_exact(D, monkeypatch):
    _settle(D)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "600")
    _elsewhere(D)
    D.ran.clear()
    assert "updating" not in findings.read_for_ai(D)
    assert _mine(D) == 1


def test_the_overview_without_a_saved_list_does_not_wait_for_a_long_one(D, monkeypatch):
    monkeypatch.setattr(findings, "FIRST_WAIT_S", 0.05)
    go = threading.Event()
    monkeypatch.setattr(findings, "_questions", lambda S_, calls: go.wait(20) and [])
    base = dict(ovview.B.pending_base(D, "ready"), state="ready", n_docs=1, on=False)
    monkeypatch.setattr(ovview, "saved", lambda S_: base)
    lastgood.drop(D._store())
    lastgood.forget_saved(D._store())
    D.ran.clear()
    out = ovview.read(D, screen=True)
    assert out["updating"] is True and out["findings"] is None and _mine(D) == 0
    go.set()
    _settle(D)
    out = ovview.read(D, screen=True)
    assert out["findings"]["counts"]["open"] >= 1 and _mine(D) == 0


def test_the_first_overview_after_a_switch_lists_no_documents_on_the_request(D, monkeypatch):
    from canongraph.briefing import view as BV
    from tests.test_cg166_startup import _Spy
    BV.build_now(D)
    BV.join(D)
    D._seed_process_target("alder")
    D._seed_process_target("larch")
    s = D._store()
    startup.join(20)
    s.__dict__.pop("_briefing_live", None)
    _elsewhere(D)
    spy = _Spy(s, monkeypatch)
    ovview.read(D, screen=True)
    assert spy.listed() == []


# ── review fixes ──────────────────────────────────────────────────────────────────────────────

def _marks_file(S):
    d = summary._dir(S)
    d.mkdir(parents=True, exist_ok=True)
    return d / "_since_marks.json"                       # what followup.mark writes: a file, no log event


@pytest.fixture()
def A(D, monkeypatch):
    """D, with one action whose state is the person's file-only mark."""
    prev = findings._actions

    def acts(S_, calls, today):
        prev(S_, calls, today)
        p = _marks_file(S_)
        done = p.exists() and "done" in p.read_text()
        return [{"id": "act-1", "kind": "action_open", "title": "Water the larch", "state": "done" if done else "open",
                 "since": "2026-03-02", "people": [], "where": [{"label": "Call (2 Mar)", "call": "c1", "ts": "01:00"}],
                 "ref": {"call": "c1", "item": "i1"}}]
    monkeypatch.setattr(findings, "_actions", acts)
    _forget(D)
    _settle(D)
    return D


def _forget(S):
    lastgood.drop(S._store())
    lastgood.forget_saved(S._store())
    findings.drop_cache(S)


def _hold(monkeypatch, background=True):
    """The first compute (of the background only, or of anyone) stops after it has read the actions."""
    held, go, n = threading.Event(), threading.Event(), []
    real = findings._questions

    def slow(S_, calls):
        if not n and (not background or threading.current_thread().name.startswith("cg-lastgood")):
            n.append(1)
            held.set()
            go.wait(20)
        return real(S_, calls)
    monkeypatch.setattr(findings, "_questions", slow)
    return held, go


def _act(r):
    return next(i["state"] for i in r["items"] if i["id"] == "act-1")


def test_r1_a_file_tick_during_a_background_list_is_in_the_final_answer(A, monkeypatch):
    held, go = _hold(monkeypatch)
    _elsewhere(A)
    findings.read_for_screen(A)
    assert held.wait(20)                                 # catching up: it has read the old mark
    _marks_file(A).write_text('{"c1":{"i1":{"status":"done"}}}')
    threading.Timer(0.3, go.set).start()
    r = findings.read_for_screen(A, state="all")
    assert _act(r) == "done" and not r.get("updating")


def test_r1_the_reply_to_a_mark_made_during_a_background_list_holds_the_mark(A, monkeypatch):
    from canongraph.calls import followup as F
    monkeypatch.setattr(F, "mark", lambda S_, c, i, st: _marks_file(S_).write_text(json.dumps({c: {i: {"status": st}}})))
    held, go = _hold(monkeypatch)
    _elsewhere(A)
    findings.read_for_screen(A)
    assert held.wait(20)
    threading.Timer(0.3, go.set).start()
    assert findings.mark(A, "act-1", "done")["item"]["state"] == "done"


def test_r2_nobody_looking_stops_the_work_and_the_next_visit_catches_up(D, monkeypatch):
    monkeypatch.setenv("CG_LASTGOOD_IDLE_S", "0.4")
    _settle(D)
    real = findings._screen_compute

    def importing(S_, st):                               # another process writes during every single list
        out = real(S_, st)
        _elsewhere(D)
        return out
    monkeypatch.setattr(findings, "_screen_compute", importing)
    _elsewhere(D)
    findings.read_for_screen(D)                          # one visit, then nobody looks
    time.sleep(1.5)
    assert D.ran                                         # it did go on for a while
    D.ran.clear()
    time.sleep(0.8)
    assert D.ran == []
    monkeypatch.setattr(findings, "_screen_compute", real)
    assert findings.read_for_screen(D)["updating"] is True
    assert _settle(D)["items"] == findings.read_for_ai(D)["items"]


def test_r2_the_pause_is_counted_from_the_end_of_the_last_list(D, monkeypatch):
    _settle(D)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.3")
    spans, real = [], findings._screen_compute

    def slow(S_, st):
        t = time.monotonic()
        time.sleep(0.4)
        out = real(S_, st)
        spans.append((t, time.monotonic()))
        return out
    monkeypatch.setattr(findings, "_screen_compute", slow)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        _elsewhere(D)
        findings.read_for_screen(D)
        time.sleep(0.03)
    pauses = [b[0] - a[1] for a, b in zip(spans, spans[1:])]
    assert pauses and min(pauses) >= 0.28


def test_r3_a_source_that_keeps_failing_is_tried_a_few_times_then_named(D, monkeypatch):
    monkeypatch.setattr(lastgood, "BACKOFF_S", (0.05, 0.05, 600.0, 600.0))
    real, broken = findings._said, [True]
    monkeypatch.setattr(findings, "_said", lambda S_, c: 1 / 0 if broken else real(S_, c))
    _forget(D)
    first = findings.read_for_screen(D)
    assert first["updating"] is True and first["skipped"] == ["figures said on calls"]
    r = _settle(D)
    assert r["skipped"] == ["figures said on calls"]     # final, and says which part is missing
    _quiet(D)                                            # a refresh asked for while it settled may still end
    D.ran.clear()
    for _ in range(6):
        assert not findings.read_for_screen(D).get("updating")
        time.sleep(0.02)
    assert D.ran == []                                   # backing off
    broken.clear()
    n, sig, _at = D._store().__dict__["_findings_tries"]
    D._store().__dict__["_findings_tries"] = (n, sig, 0.0)      # the ten minutes pass, without waiting
    findings.read_for_screen(D)                          # the wait is over: tried again, and whole
    assert _settle(D)["skipped"] == []


@pytest.mark.parametrize("switched", [False, True])
def test_r4_an_item_the_person_answered_is_not_listed_again(D, monkeypatch, switched):
    _propose(D, "p1", "Add a tab for the ferns")
    assert "ferns" in _titles(_settle(D))
    assert personal.answer_proposal(D, "p1", False)
    monkeypatch.setattr(startup, "enqueue", lambda *a, **k: False)      # the queue has not reached the list
    if switched:
        D._seed_process_target("alder")
        D._seed_process_target("larch")
    assert "ferns" not in _titles(findings.read_for_screen(D))


def test_r5_the_overview_waits_briefly_for_a_file_tick(A, monkeypatch):
    base = dict(ovview.B.pending_base(A, "ready"), state="ready", n_docs=1, on=False)
    monkeypatch.setattr(ovview, "saved", lambda S_: base)
    _settle(A)
    assert len(ovview.read(A, screen=True)["next_steps"]) == 1
    _marks_file(A).write_text('{"c1":{"i1":{"status":"done"}}}')
    assert ovview.read(A, screen=True)["next_steps"] == []


@pytest.mark.parametrize("have", [True, False])
def test_r6_a_redaction_during_a_read_never_serves_the_removed_words(D, monkeypatch, have):
    _propose(D, "p1", "Larch ferns words")
    _settle(D)
    if not have:
        _forget(D)
    held, go = _hold(monkeypatch, background=False)
    _marks_file(D).write_text("{}")                      # the person's own tick: computed on the request
    box = {}

    def ask():
        try:
            box["r"] = findings.read_for_screen(D)
        except Exception as exc:  # noqa: BLE001
            box["e"] = repr(exc)
    t = threading.Thread(target=ask)
    t.start()
    assert held.wait(20) and t.is_alive()
    real = personal.proposals                            # the redaction takes the words with it
    monkeypatch.setattr(personal, "proposals", lambda st: [p for p in real(st) if p["pid"] != "p1"])
    D.redact("fern.md")
    go.set()
    t.join(20)
    assert "e" not in box and "ferns" not in _titles(box["r"])


@pytest.mark.parametrize("bad", ["null", "[]", '{"basis":null}', '{"basis":{"own":[]},"res":{"items":[1]},"steps":[]}'])
def test_r7_a_saved_list_of_another_shape_is_made_again(D, bad):
    first = _settle(D)
    s = D._store()
    path = lastgood._saved_path(s, SCREEN, None)
    D._seed_process_target("alder")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('{"format":1,"key":"None","sig":%s,"value":%s}' % (json.dumps(list(s.log_signature())), bad))
    D._seed_process_target("larch")
    findings.read_for_screen(D)
    assert _settle(D)["items"] == first["items"]


# ── second review: an old list is never final, and a redaction never loses to a list in the making ──

def _overview_ready(S, monkeypatch):
    from canongraph.overview import view as V
    base = dict(V.B.pending_base(S, "ready"), state="ready", n_docs=1, on=False)
    monkeypatch.setattr(V, "saved", lambda S_: base)
    return V


def test_the_overview_says_updating_while_an_answered_item_is_still_counted(D, monkeypatch):
    from canongraph.overview import personal
    V = _overview_ready(D, monkeypatch)
    _propose(D, "p1", "Add a tab for the ferns")
    _settle(D)
    monkeypatch.setenv("CG_LASTGOOD_OWN_WAIT_S", "0.1")
    before = V.read(D, screen=True)["findings"]["counts"]["open"]
    real = findings._questions
    monkeypatch.setattr(findings, "_questions", lambda S_, c: time.sleep(1.5) or real(S_, c))
    assert personal.answer_proposal(D, "p1", False)
    got, late = findings._screen(D, wait=1.0)
    assert got["res"]["counts"]["open"] == before - 1 or late
    assert not _settle(D).get("updating")                          # and it does settle


@pytest.mark.parametrize("had", [True, False])
def test_a_value_overtaken_by_a_redaction_is_never_returned(had):
    from canongraph import lastgood

    class St:
        sig, db_path = (1, 1, 0), None

        def log_signature(self):
            return self.sig
    st, runs = St(), []
    if had:
        lastgood.serve(st, "documents", None, lambda: "removed words", fresh=True, stale_ok=True)
        st.sig = (2, 2, 0)

    def compute():
        runs.append(1)
        if len(runs) == 1:                                         # the redaction lands while the list is made
            lastgood.drop(st)
            st.sig = (3, 1, 1)
            return "removed words"
        return "clean"
    assert lastgood.serve(st, "documents", None, compute, stale_ok=True, fresh=had) == ("clean", False)
    assert len(runs) == 2


def test_a_project_switched_away_from_is_not_read_again():
    from canongraph import lastgood

    class St:
        sig, db_path = (1, 1, 0), None

        def log_signature(self):
            return self.sig
    st, runs = St(), []
    lastgood.serve(st, "documents", None, lambda: runs.append(1) or lastgood.drop(st, left=True), fresh=True, stale_ok=True)
    assert len(runs) == 1
