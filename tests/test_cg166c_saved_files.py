"""cg166c: the answers saved for the next launch do not pile up, and one that can no longer be
served is deleted when it is refused. Invented data only."""
import json
import os
import time

from canongraph import lastgood as LG


class _Store:
    """Just enough of a store for lastgood's file helpers."""
    def __init__(self, root):
        self.db_path = os.path.join(root, "log.sqlite")


def _files(store):
    d = LG._saved_dir(store)
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def test_a_route_whose_key_changes_every_visit_keeps_only_its_newest_few(tmp_path):
    s = _Store(str(tmp_path))
    for i in range(12):                       # twelve visits, each with a new "since"
        LG._save(s, "what-changed", ("since", i), (i, i, 0), {"new": [f"Larch note {i}.md"]})
        time.sleep(0.002)
    LG._save(s, "what-changed-imports", ("x",), (1, 1, 0), {"imports": ["Alder plan.xlsx"]})
    LG._save(s, "gaps", (25,), (1, 1, 0), {"gaps": []})
    names = _files(s)
    mine = [f for f in names if f.startswith("what-changed-") and not f.startswith("what-changed-imports")]
    assert len(mine) == LG.SAVED_PER_NAME
    kept = sorted(json.load(open(os.path.join(LG._saved_dir(s), f)))["value"]["new"][0] for f in mine)
    assert kept == [f"Larch note {i}.md" for i in (10, 11, 8, 9)]          # the newest four
    assert any(f.startswith("what-changed-imports-") for f in names)       # another route: untouched
    assert any(f.startswith("gaps-") for f in names)


def test_a_saved_value_refused_after_a_rewrite_is_deleted_at_once(tmp_path, monkeypatch):
    s = _Store(str(tmp_path))
    LG._save(s, "gaps", (25,), (5, 5, 0), {"gaps": ["quotes Larch Holdings"]})
    path = LG._saved_path(s, "gaps", (25,))
    assert os.path.exists(path)
    monkeypatch.setattr(LG, "_sig", lambda store: (9, 9, 1))               # a redaction since
    monkeypatch.setattr(LG, "_rewrites_ok", lambda store, old, cur: False)
    monkeypatch.setattr(LG, "_queue_first", lambda *a, **k: None)
    body = LG._first(s, "gaps", (25,), lambda: {"gaps": []}, True, {"gaps": []})
    assert body["startup"] == "building"                                   # never the refused value
    assert not os.path.exists(path)


def test_the_desktop_status_poll_reuses_a_healthy_readiness_answer_briefly(monkeypatch):
    """The app polls the status route; the readiness probe ran on every poll. In the desktop engine
    a healthy answer is reused for a few seconds; an unhealthy one never; elsewhere always exact."""
    from types import SimpleNamespace
    from canongraph import server as SV
    calls = []
    state = {"ok": True}

    def probe(resolved=None):
        calls.append(1)
        return state["ok"], {"log_store": state["ok"], "graph": True}
    monkeypatch.setattr(SV, "_readiness_report", probe)
    SV._READY_MEMO.clear()
    r = SimpleNamespace(data_dir="/tmp/larch")
    monkeypatch.delenv("CG_EXTRACTION_MODE", raising=False)          # not the desktop engine
    assert SV._readiness_polled(r)[0] and SV._readiness_polled(r)[0] and len(calls) == 2
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")              # the desktop engine
    calls.clear()
    for _ in range(5):
        ok, checks = SV._readiness_polled(r)
        assert ok and checks == {"log_store": True, "graph": True}
    assert len(calls) == 1                                           # one probe, four reuses
    SV._READY_MEMO.clear()
    state["ok"] = False
    calls.clear()
    assert not SV._readiness_polled(r)[0] and not SV._readiness_polled(r)[0]
    assert len(calls) == 2                                           # a problem is never reused
    state["ok"] = True
    assert SV._readiness_polled(r)[0] and len(calls) == 3            # and recovery shows at once
