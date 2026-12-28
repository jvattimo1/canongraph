"""cg266 — independent review of cg265: defects found and fixed. Invented data only."""
import os

import pytest

from canongraph import bgworker
from tests.test_cg265_leftovers import api, _queue_imports  # noqa: F401 - fixture


# ── a refused or failed delete / rename / archive leaves the project supervised ─────────────────────

@pytest.mark.parametrize("verb", ["delete", "rename"])
def test_a_refused_action_puts_the_project_back_under_the_supervisor(api, monkeypatch, verb):
    """The action's stop() drops the project from `_WATCH`; refused ("in use elsewhere"), the project kept
    its queued import but nobody supervised it any more: the import stalled until some request called
    `ensure`. It is supervised again once the mark is let go."""
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()
    bgworker.watch(r)                                     # an import into it is being supervised
    monkeypatch.setattr(api.P, "graph_in_use", lambda *a, **k: True)
    path, body = (("/api/v1/profiles/delete", {"name": "Alder", "confirm": True}) if verb == "delete"
                  else ("/api/v1/profiles/rename", {"old": "Alder", "new": "Rowan"}))
    res = api.client.post(path, json=body)
    assert "in use" in res.text or res.status_code == 409
    assert not bgworker._GOING
    assert dd in bgworker._WATCH                          # the supervisor finishes the import


def test_a_watch_refused_during_the_mark_is_kept_when_the_action_is_refused(api):
    """A project opened while the mark was set (its start-up `watch`/`ensure` refused) is supervised once
    the action turns out not to happen."""
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()
    with bgworker.going_away(dd):
        assert bgworker.ensure(r, "ingest") is None
        assert dd not in bgworker._WATCH
    assert dd in bgworker._WATCH and not bgworker._GOING_WATCHED


@pytest.mark.parametrize("verb", ["delete", "rename"])
def test_a_project_that_went_is_not_supervised_again(api, verb):
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()
    bgworker.watch(r)
    if verb == "delete":
        res = api.client.post("/api/v1/profiles/delete", json={"name": "Alder", "confirm": True})
    else:
        res = api.client.post("/api/v1/profiles/rename", json={"old": "Alder", "new": "Rowan"})
    assert res.status_code == 200, res.text
    assert dd not in bgworker._WATCH and not bgworker._GOING_WATCHED and api.started == []


def test_a_refused_archive_puts_the_project_back_under_the_supervisor(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from canongraph import extraction_jobs as X, project_archive as A, profile as P
    from tests.test_cg259_archive import StubS, make_project, wait
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    monkeypatch.setattr(bgworker, "_WATCH", {})
    monkeypatch.setattr(bgworker, "_GOING_WATCHED", {})
    monkeypatch.setattr(bgworker, "_SUPERVISOR", SimpleNamespace(is_alive=lambda: True))
    P.create_profile("Open")
    P.set_active_profile("Open")
    dd = os.path.realpath(make_project("Acme"))
    X.JobStore(os.path.join(dd, "extraction_jobs.sqlite")).close()
    bgworker.watch(SimpleNamespace(data_dir=dd, name="Acme"))

    class S(StubS):
        def _stop_workers_for(self, name):
            super()._stop_workers_for(name)
            bgworker.stop(dd)                     # what the engine's does: drops it from _WATCH
    monkeypatch.setattr(P, "graph_in_use", lambda *a, **k: True)
    monkeypatch.setattr(A, "graph_in_use", lambda *a, **k: True, raising=False)
    A.start_archive(S(), "Acme")
    st = wait()
    assert st["state"] == "failed" and st["reason"] == "in_use", st
    assert dd in bgworker._WATCH and not bgworker._GOING


# ── an old page index is served only while every document it shows is still there: notes too ────────

from tests.test_cg265_leftovers import pages_room, PSV, PST  # noqa: E402,F401 - fixtures
from tests.test_cg255_subject_pages import mem, run  # noqa: E402,F401 - fixture


def test_a_forgotten_note_is_never_served_from_an_old_index(pages_room):
    """A page shows the first line of a person's note that names its vendor (`yours.notes`). The old
    index listed only the documents of facts, quotes and the documents list, so a note gone from the log
    (rows deleted before the pages are told, or a write-back by a build that missed the forget mark) was
    still served from the old page, marked "updating"."""
    S, tmp = pages_room
    run(S, "remember", text="Rowan Freight asked us to keep the new rate private.", title=None)
    PST.rebuild(S)
    one = PSV.one(S, "vendor:rowan-freight", person=True)
    note_id = one["yours"]["notes"][0]["id"]
    assert note_id.startswith("notes/")
    S._store().redact_document(note_id, "user")               # rows gone; pages not yet told
    again = PSV.one(S, "vendor:rowan-freight", person=True)
    assert "keep the new rate private" not in json.dumps(again or {})
    assert not (again or {}).get("updating")


import json  # noqa: E402


# ── restore: an "empty leftover" is removed only when it really is an empty real folder ──────────────

def test_clear_empty_leftover_never_removes_anything_with_content_or_a_link(tmp_path, monkeypatch):
    import fcntl
    from canongraph import project_archive as A, profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    P.create_profile("Open")
    home = os.path.dirname(P.profile_dir("Open"))

    def fresh(name):
        p = os.path.join(home, name)
        os.makedirs(p)
        return p
    hidden = fresh("Hid")
    open(os.path.join(hidden, ".hidden-leftover"), "w").close()
    sub = fresh("Sub")
    os.makedirs(os.path.join(sub, "empty"))
    locked = fresh("Lock")
    fd = os.open(os.path.join(locked, "engine.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_SH)
    target = tmp_path / "elsewhere"
    target.mkdir()
    os.symlink(str(target), os.path.join(home, "Link"))
    for n in ("Hid", "Sub", "Lock", "Link"):
        A._clear_empty_leftover(n)
    os.close(fd)
    assert os.path.exists(os.path.join(hidden, ".hidden-leftover"))
    assert os.path.isdir(os.path.join(sub, "empty"))
    assert os.path.exists(os.path.join(locked, "engine.lock"))
    assert os.path.islink(os.path.join(home, "Link")) and target.is_dir()
    fresh("Empty")
    A._clear_empty_leftover("Empty")
    assert not os.path.exists(os.path.join(home, "Empty"))
