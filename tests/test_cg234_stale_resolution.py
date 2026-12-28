"""cg234: a job pinned to a project never resolves the profile, so a switch cannot be undone by it.

Before: a pinned worker (the Overview's) calling `_resolved()` while the resolution was empty
(after any `_reset_backend`) read the active pointer, and stored what it read AFTER a switch had
set the new project: the next import opened the old project."""
import threading

import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("larch")
    P.create_profile("alder")
    P.set_active_profile("larch")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_a_pinned_job_never_resolves_and_cannot_undo_a_switch(S, monkeypatch):
    from canongraph import profile as P
    s_larch = S._store()                                   # project A is open; a worker pins to it
    S._reset_backend()                                     # any reset: the resolution is now empty
    assert S._RESOLVED is None
    real = P.resolve_profile
    asked = []

    def resolve(explicit=None, **kw):
        out = real(explicit=explicit, **kw)                # read the pointer: still larch
        if not explicit:
            asked.append(out.name)
            S.use_profile("alder")                         # the person switches in the middle
        return out                                         # ... and this stale answer is returned
    monkeypatch.setattr(P, "resolve_profile", resolve)

    got = []

    def worker():
        with S._pin_thread(s_larch):
            try:
                S._resolved()
            except S.ProjectGone as e:
                got.append(e)
    t = threading.Thread(target=worker)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert got and not asked, "a pinned job must raise ProjectGone, not resolve the profile"

    S.use_profile("alder")                                 # the switch (idempotent if it ran)
    assert S._resolved().name == "alder"
    S.ingest_document("note", "The Larch plant is in Graz.")
    assert P.read_active_profile() == "alder"
    assert S._profile_counts("alder")["documents"] == 1
    assert S._profile_counts("larch")["documents"] == 0


def test_a_pinned_job_on_the_open_project_still_reads_its_resolution(S):
    s = S._store()
    with S._pin_thread(s):
        assert S._resolved() is S._RESOLVED
        assert S._resolved().name == "larch"
