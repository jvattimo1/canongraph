"""cg236 — a graph-view rebuild stopped by a switch is not a failure shown to the person.

The view-base refresh is pinned to its project's store (cg206). After a switch its next store read
raises ProjectGone; that was recorded as the build's `error` under the OLD project's key, and the
first Graph-tab request after the person came back to that project (no snapshot yet: the first
build of a big project is exactly the one a quick switch interrupts) answered with "the project
this job started on is no longer open". The build was abandoned, not failed: nothing is recorded,
and the next request simply starts a build.
"""
import threading
from types import SimpleNamespace

import canongraph.server as S
from canongraph import server_rest as R


def test_a_rebuild_stopped_by_a_switch_leaves_no_error_for_the_page(monkeypatch, tmp_path):
    data_dir = str(tmp_path)
    store = SimpleNamespace(db_path=str(tmp_path / "log.sqlite"))
    resolved = SimpleNamespace(data_dir=data_dir, name="larch")

    def build(data_dir, resolved=None):
        raise S.ProjectGone("the project this job started on is no longer open")
    monkeypatch.setattr(S, "_resolved", lambda: resolved)
    monkeypatch.setattr(S, "_store", lambda: store)
    monkeypatch.setattr(R, "_view_base_build", build)
    monkeypatch.setattr(S, "_VIEW_STATE", {})
    monkeypatch.setattr(S, "_VIEW_CACHE", {})
    monkeypatch.setattr(S, "_VIEW_REFRESHING", set())
    t = threading.Thread(target=R._view_base_refresh, args=(data_dir,))
    t.start()
    t.join(20)
    assert not t.is_alive()
    assert "error" not in S._VIEW_STATE[data_dir], S._VIEW_STATE[data_dir]
    assert not S._VIEW_STATE[data_dir].get("building")

    # the person is back on this project, no snapshot yet: the page asks and is told "building"
    started = []
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(R, "_view_request_refresh", lambda d, queue=True: started.append(d))
    store.log_signature = lambda: (1, 1)
    assert R._view_base_cached(data_dir, wait=False) is None
    assert started == [data_dir]


def test_a_real_failure_is_still_reported_once(monkeypatch, tmp_path):
    data_dir = str(tmp_path)
    store = SimpleNamespace(db_path=str(tmp_path / "log.sqlite"))
    resolved = SimpleNamespace(data_dir=data_dir, name="larch")
    monkeypatch.setattr(S, "_resolved", lambda: resolved)
    monkeypatch.setattr(S, "_store", lambda: store)
    monkeypatch.setattr(R, "_view_base_build",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("disk full")))
    monkeypatch.setattr(S, "_VIEW_STATE", {})
    monkeypatch.setattr(S, "_VIEW_REFRESHING", set())
    t = threading.Thread(target=R._view_base_refresh, args=(data_dir,))
    t.start()
    t.join(20)
    assert S._VIEW_STATE[data_dir]["error"] == "disk full"
