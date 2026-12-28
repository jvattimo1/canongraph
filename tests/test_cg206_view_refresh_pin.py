"""cg206 — the background graph-view rebuild stays on the project it started with.

`_view_base_refresh` checked once that the project in `data_dir` was the active one and then let
`_view_base_build` call `S._store()` again and again: a project switch in the middle made it read
ANOTHER project and cache that project's graph under this one's key (and, in the test suite, a
thread left by one test opened the next test's project). The thread is now pinned to its store."""
import threading
from types import SimpleNamespace

import canongraph.server as S
from canongraph import server_rest as R


def test_the_rebuild_runs_pinned_to_the_store_it_started_with(monkeypatch, tmp_path):
    store = SimpleNamespace(db_path=str(tmp_path / "log.sqlite"))
    resolved = SimpleNamespace(data_dir=str(tmp_path), name="larch")
    seen = {}

    def build(data_dir, resolved=None):
        seen["pinned"] = getattr(S._PINNED, "store", None)
        seen["resolved"] = resolved
        seen["dir"] = data_dir
    monkeypatch.setattr(S, "_resolved", lambda: resolved)
    monkeypatch.setattr(S, "_store", lambda: store)
    monkeypatch.setattr(R, "_view_base_build", build)
    monkeypatch.setattr(S, "_VIEW_STATE", {})
    monkeypatch.setattr(S, "_VIEW_REFRESHING", set())
    t = threading.Thread(target=R._view_base_refresh, args=(str(tmp_path),))
    t.start()
    t.join(20)
    assert not t.is_alive()
    assert seen == {"pinned": store, "resolved": resolved, "dir": str(tmp_path)}
    assert getattr(S._PINNED, "store", None) is None          # this thread was never pinned


def test_a_store_of_another_project_is_not_built_under_this_key(monkeypatch, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    store = SimpleNamespace(db_path=str(other / "log.sqlite"))     # the switch won the race
    resolved = SimpleNamespace(data_dir=str(tmp_path / "mine"), name="larch")
    built = []
    monkeypatch.setattr(S, "_resolved", lambda: resolved)
    monkeypatch.setattr(S, "_store", lambda: store)
    monkeypatch.setattr(R, "_view_base_build", lambda *a, **k: built.append(a))
    monkeypatch.setattr(S, "_VIEW_STATE", {})
    monkeypatch.setattr(S, "_VIEW_REFRESHING", set())
    t = threading.Thread(target=R._view_base_refresh, args=(str(tmp_path / "mine"),))
    t.start()
    t.join(20)
    assert not t.is_alive() and built == []
    assert R._store_is_of(SimpleNamespace(db_path=":memory:"), "/x") and R._store_is_of(SimpleNamespace(), "/x")
