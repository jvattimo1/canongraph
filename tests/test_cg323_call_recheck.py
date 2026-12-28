"""cg323 - a document once taken for a call is checked again (canongraph/calls/recheck.py).
Every name is invented (plants and trees). No model is called, nothing leaves the Mac."""
import json
import os
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from canongraph import idle, sample
from canongraph.calls import calllist, importer as IM, inword, notcall, parsers as PA, recheck as RC, rest as RST, service, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (two projects, a queue folder)
from tests._calm_memory import calm_memory  # noqa: F401  (memory pressure reads "ok")

_AT = ["9:00", "9:45", "10:30", "11:15", "11:45", "12:00"]
_QS = ["Why did the alder yield drop?", "How do we price the maple tier?", "What does the larch roadmap need?",
       "Who owns the cedar rollout?", "Where do we hold the fir sale?", "What is left for lunch?"]


def _agenda(tag):
    return json.dumps({"title": f"{tag} growers forum", "segments": [
        {"speaker": f"{hm} AM ET", "start": hm, "text": f"Session {i + 1}: {q} ({tag}, 45 min)"}
        for i, (hm, q) in enumerate(zip(_AT, _QS))]}).encode()


def _old_call(S, tmp_path, monkeypatch, tag, project=None):
    """A call made from a file the way the OLD reader made it (before the schedule checks)."""
    p = tmp_path / f"{tag}-agenda.json"
    p.write_bytes(_agenda(tag))
    assert PA.detect(p.read_bytes(), p.name) is None                  # today's reader refuses it
    with monkeypatch.context() as m:
        m.setattr(PA, "times_of_day_speak", lambda segs: False)
        out = S.ingest_file(str(p), profile=project) if project else S.ingest_file(str(p))
    assert out["extracted"] and isinstance(out.get("call"), dict), out
    return out["doc_id"], p


def _is_call(S, doc_id, project=None):
    with S._bind_profile(project):
        ems = next((d for d in S._store().current_documents() if d["doc_id"] == doc_id), None)
        return bool(ems) and service.is_call(ems)


def _is_document(S, doc_id, project=None):
    with S._bind_profile(project):
        ems = next((d for d in S._store().current_documents() if d["doc_id"] == doc_id), None)
        return ems is not None and not service.is_call(ems)


def _state(S, project=None):
    with S._bind_profile(project):
        return RC._read_state(S._store())


@pytest.fixture(autouse=True)
def _fresh(S):
    calllist.reset()
    yield
    calllist.reset()


# -- the move, once and only once; undo; versions ------------------------------------------------

def test_a_call_the_reader_now_refuses_is_moved_once_and_undone(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "alder")
    assert _is_call(S, doc)
    out = RC.check_project(S)
    assert out["moved"] == 1 and out["done"] is True
    assert _is_document(S, doc)
    st = _state(S)
    rec = st["moved"][0]
    assert st["version"] == PA.READER_VERSION and rec["by"] == "app" and rec["reason"] == RC.REASON
    assert RC.notice(S)["line"] == ("1 document was listed as a call by mistake and is now a document "
                                    "again: alder-agenda.json.")
    # once and only once: the version stamp stops a second pass
    again = RC.check_project(S)
    assert again["ran"] is False and again["moved"] == 0
    # undo: "It is a call", at the person's word, and no later pass moves it again
    res = RC.undo(S, doc)
    assert res["restored"] is True and _is_call(S, doc)
    assert RC.notice(S)["moved"] == []
    monkeypatch.setattr(PA, "READER_VERSION", PA.READER_VERSION + 1)
    bumped = RC.check_project(S)
    assert bumped["ran"] is True and bumped["moved"] == 0 and _is_call(S, doc)
    assert RC.undo(S, doc)["code"] == "no_undo"


def test_a_bumped_version_runs_again(S, tmp_path, monkeypatch):
    RC.check_project(S)                                              # nothing stored: stamped
    assert _state(S)["version"] == PA.READER_VERSION
    assert RC.check_project(S)["ran"] is False
    doc, _p = _old_call(S, tmp_path, monkeypatch, "birch")
    assert RC.check_project(S)["ran"] is False and _is_call(S, doc)   # same version: not looked at
    monkeypatch.setattr(PA, "READER_VERSION", PA.READER_VERSION + 1)
    assert RC.check_project(S)["moved"] == 1 and _is_document(S, doc)


def test_the_move_is_the_persons_not_a_call_and_is_recorded_as_the_apps(S, tmp_path, monkeypatch):
    doc, p = _old_call(S, tmp_path, monkeypatch, "cedar")
    import hashlib
    h = hashlib.sha256(p.read_bytes()).hexdigest()
    RC.check_project(S)
    assert notcall.is_marked(p.read_bytes())                         # the same list the person's click writes
    assert _state(S)["moved"][0]["hash"] == h
    ems = next(d for d in S._store().current_documents() if d["doc_id"] == doc)
    assert "call" not in (ems.get("extraction_meta") or {})
    # the in-session undo of the person's own action is not left behind (it would restore a plain document)
    assert notcall._key(S, doc) not in notcall._UNDO
    # a call listed as one is gone from the Calls list
    assert doc not in [c["doc_id"] for c in calllist.list_all(S)["calls"]]


def test_a_written_summary_is_kept_beside_the_project_and_comes_back_with_the_undo(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "larch")
    dd = Path(S._resolved().data_dir)
    d = dd / "call-summaries"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{summary._key(doc)}.json"
    f.write_text(json.dumps({"engine": "rules", "summary": "A forum about larch."}))
    RC.check_project(S)
    assert not f.exists()                                            # as "Not a call" leaves it: gone from the list
    assert (dd / "call-recheck" / f"{RC._key(doc)}.json").exists()   # but kept, so the undo can return it
    RC.undo(S, doc)
    assert json.loads(f.read_text())["summary"] == "A forum about larch."
    assert not (dd / "call-recheck" / f"{RC._key(doc)}.json").exists()


def test_forgetting_the_document_drops_the_kept_summary(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "fir")
    d = Path(S._resolved().data_dir) / "call-summaries"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{summary._key(doc)}.json").write_text(json.dumps({"engine": "rules"}))
    RC.check_project(S)
    kept = Path(S._resolved().data_dir) / "call-recheck" / f"{RC._key(doc)}.json"
    assert kept.exists()
    S.forget_document(doc, cascade=True)
    assert not kept.exists()


# -- who is left alone ----------------------------------------------------------------------------

def test_an_imported_call_is_left_alone(S, tmp_path):
    from tests.test_cg211_call_list import _call
    calllist.reset()
    import tests.test_cg211_call_list as T
    T._S[0] = S
    doc = _call("Maple sync", "2026-11-02T10:00:00Z", S._active_name())["doc_id"]
    out = RC.check_project(S)
    assert out["moved"] == 0 and _is_call(S, doc)


def test_a_call_the_person_confirmed_is_left_alone(S, tmp_path, monkeypatch):
    doc, p = _old_call(S, tmp_path, monkeypatch, "willow")
    S.forget_document(doc, cascade=True)
    out = inword.import_anyway(S, str(p))                            # "It is a call"
    assert out["at_your_word"] is True
    assert RC.check_project(S)["moved"] == 0 and _is_call(S, out["doc_id"])
    # even without the flag in its record, the file's hash is the person's word
    monkeypatch.setattr(PA, "READER_VERSION", PA.READER_VERSION + 1)
    ems = next(d for d in S._store().current_documents() if d["doc_id"] == out["doc_id"])
    ems["extraction_meta"]["call"].pop("at_your_word")
    assert RC.judge(S, ems) is None


def test_a_recorded_call_is_left_alone():
    base = {"format": "json", "turns": 6}
    assert RC.from_a_file(base) is True
    assert RC.from_a_file({**base, "recording": {"id": "x"}}) is False
    assert RC.from_a_file({**base, "audio": {"engine": "e"}}) is False
    assert RC.from_a_file({**base, "format": "audio"}) is False
    assert RC.from_a_file({**base, "format": "imported", "imported_from": {"platform": "Notion"}}) is False
    assert RC.from_a_file({**base, "at_your_word": True}) is False


def test_a_recorded_looking_record_is_not_judged(S, tmp_path, monkeypatch):
    import copy
    doc, _p = _old_call(S, tmp_path, monkeypatch, "oak")
    ems = next(d for d in S._store().current_documents() if d["doc_id"] == doc)
    assert RC.judge(S, ems) is not None
    rec = copy.deepcopy(ems)
    rec["extraction_meta"]["call"]["recording"] = {"id": "r1"}
    assert RC.judge(S, rec) is None


def test_a_call_whose_original_is_gone_is_left_alone(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "pine")
    monkeypatch.setattr(RC, "_original", lambda S_, d: None)
    out = RC.check_project(S)
    assert out["moved"] == 0 and _is_call(S, doc)


def test_a_file_that_cannot_be_read_is_skipped_and_retried_at_the_next_version_only(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "spruce")
    real = RC._original
    monkeypatch.setattr(RC, "_original", lambda S_, d: (_ for _ in ()).throw(OSError("unreadable")))
    assert RC.check_project(S)["moved"] == 0 and _is_call(S, doc)
    monkeypatch.setattr(RC, "_original", real)
    assert RC.check_project(S)["ran"] is False and _is_call(S, doc)   # not retried at this version
    monkeypatch.setattr(PA, "READER_VERSION", PA.READER_VERSION + 1)
    assert RC.check_project(S)["moved"] == 1                          # the next version tries again


# -- when it runs ---------------------------------------------------------------------------------

def test_nothing_runs_during_a_recording_or_an_import(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "elm")
    real = idle.busy_reason
    for why in ("recording", "importing"):
        monkeypatch.setattr(idle, "busy_reason", lambda *a, w=why, **k: w)
        assert RC.run_once(S) == {"did": None, "reason": "busy"}
        out = RC.check_project(S)
        assert out["moved"] == 0 and out["checked"] == 0 and out["done"] is False
        assert _is_call(S, doc) and _state(S)["version"] is None
    monkeypatch.setattr(idle, "busy_reason", real)
    from canongraph import import_queue
    monkeypatch.setattr(import_queue, "readers_alive", lambda: True)   # a file import is reading
    assert RC.run_once(S) == {"did": None, "reason": "busy"} and _is_call(S, doc)
    monkeypatch.setattr(import_queue, "readers_alive", lambda: False)
    assert RC.run_once(S)["moved"] == 1 and _is_document(S, doc)


def test_a_pass_is_bounded_and_resumes(S, tmp_path, monkeypatch):
    docs = [_old_call(S, tmp_path, monkeypatch, t)[0] for t in ("a1", "b2", "c3")]
    first = RC.check_project(S, limit=2)
    assert first["checked"] == 2 and first["done"] is False and first["moved"] == 2
    assert _state(S)["version"] is None
    second = RC.check_project(S, limit=2)
    assert second["moved"] == 1 and second["done"] is True
    assert _state(S)["version"] == PA.READER_VERSION
    assert all(_is_document(S, d) for d in docs)


def test_the_limit_is_two_hundred_calls_a_pass():
    assert RC.PASS_LIMIT == 200


def test_one_project_at_a_time_the_open_one_first(S, tmp_path, monkeypatch):
    other = next(n for n in ("tidewater", "copperline") if n != S._active_name())
    d_open, _ = _old_call(S, tmp_path, monkeypatch, "open")
    d_other, _ = _old_call(S, tmp_path, monkeypatch, "other", project=other)
    assert RC.project_order(S)[0] == S._active_name()
    one = RC.run_once(S)
    assert one["did"] == S._active_name() and _is_document(S, d_open) and _is_call(S, d_other, other)
    two = RC.run_once(S)
    assert two["did"] == other and _is_document(S, d_other, other)
    assert S._active_name() != other                                   # the open project was not switched
    assert RC.run_once(S) == {"did": None, "reason": "idle"}


def test_a_walled_project_is_checked_in_its_own_scope_and_the_sample_and_archived_are_not(S, tmp_path, monkeypatch):
    from canongraph import cards
    other = next(n for n in ("tidewater", "copperline") if n != S._active_name())
    cards.set_share(other, "off")                                      # walled
    d_other, _ = _old_call(S, tmp_path, monkeypatch, "walled", project=other)
    assert other in RC.project_order(S)
    RC.run_once(S)
    RC.run_once(S)
    assert _is_document(S, d_other, other)
    # the sample project is not looked at; an archived project is not a project of the list at all
    from canongraph import profile as P
    P.create_profile("sampleton", topology_src="canongraph/topologies/universal.yaml")
    Path(P.profile_dir("sampleton"), sample.MARK).write_text("{}")
    assert "sampleton" not in RC.project_order(S)
    from canongraph import project_archive
    assert set(RC.project_order(S)) <= set(P.list_profiles())
    assert project_archive.ARCHIVE_DIR not in RC.project_order(S)


def test_the_scheduler_starts_and_stops(S):
    RC.watch(S)
    assert RC._WATCH.get("thread") is not None
    RC.stop_watch()
    assert RC._WATCH.get("thread") is None


# -- REST -----------------------------------------------------------------------------------------

def test_the_notice_and_its_undo_over_rest(S, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(S.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    doc, _p = _old_call(S, tmp_path, monkeypatch, "hazel")
    assert c.get("/api/v1/calls/recheck").json() == {"moved": [], "line": None}
    RC.check_project(S)
    got = c.get("/api/v1/calls/recheck").json()
    assert got["moved"] == [{"doc_id": doc, "name": "hazel-agenda.json", "project": S._active_name(), "can_undo": True}] and "by mistake" in got["line"]
    assert c.post("/api/v1/calls/recheck/undo", json={"id": doc}).status_code == 200
    assert _is_call(S, doc)
    assert c.get("/api/v1/calls/recheck").json()["moved"] == []
    assert c.post("/api/v1/calls/recheck/undo", json={"id": doc}).status_code == 404


def test_the_line_is_said_once(S, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(S.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    _old_call(S, tmp_path, monkeypatch, "yew")
    RC.check_project(S)
    assert len(RC.notice(S)["moved"]) == 1
    assert c.post("/api/v1/calls/recheck/dismiss", json={}).status_code == 200
    assert RC.notice(S) == {"moved": [], "line": None}


def test_the_line_names_several():
    assert RC.line([]) is None
    assert RC.line(["a.docx", "b.docx"]).startswith("2 documents were listed as calls by mistake")


def test_the_listing_can_include_what_was_dismissed(S, tmp_path, monkeypatch):
    """cg331: after Dismiss the Documents screen still needs the ids, so it can offer 'This is a call'."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(S.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    doc, _p = _old_call(S, tmp_path, monkeypatch, "sorrel")
    RC.check_project(S)
    assert c.post("/api/v1/calls/recheck/dismiss", json={}).status_code == 200
    assert c.get("/api/v1/calls/recheck").json() == {"moved": [], "line": None}         # the line is not said again
    got = c.get("/api/v1/calls/recheck?all=1").json()
    assert got["line"] is None
    assert got["moved"] == [{"doc_id": doc, "name": "sorrel-agenda.json", "project": S._active_name(), "can_undo": True, "seen": True}]
    assert c.post("/api/v1/calls/recheck/undo", json={"id": doc}).status_code == 200      # the existing undo still works
    assert _is_call(S, doc)
    assert c.get("/api/v1/calls/recheck?all=1").json()["moved"] == []
