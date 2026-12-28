"""cg330 (review of cg325): a person looking at the Overview counts as asking; the idle gate never refuses
the build that page read asks for. Invented data, no model."""
from canongraph import idle
from canongraph.overview import view as V
from tests.test_cg167_overview import S  # noqa: F401


def _settle(S):  # noqa: F811
    """The page's list of documents is refreshed behind a read: let it catch up first."""
    import threading
    V.read(S, build=False)
    for t in list(threading.enumerate()):
        if t.name.startswith("cg-briefing-live"):
            t.join(20.0)


def _first_build(S):  # noqa: F811
    S.ingest_document("Larch canteen menu.md", "# Canteen\n\nSoup on Mondays.", source="Larch canteen menu.md")
    V.read(S)                                  # nothing saved: schedule(now=True), a click
    V.join(S)
    assert V.saved(S) is not None
    return V._sched(S._store())


def test_the_page_read_builds_while_another_pass_holds_the_turn_during_an_import(S, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_IDLE_GAP_S", "0")      # the click build just ended: no rest to wait out here
    st = _first_build(S)
    S.ingest_document("Larch staff list.md", "# Staff\n\nTwo cooks and a porter.", source="Larch staff list.md")
    _settle(S)
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: None)
    held = idle.turn("reading")                # Reading started by itself and holds the turn
    assert held is not None
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: "importing")
    st.last_start = 0.0                        # the build's own pace allows one now
    n0 = st.builds
    try:
        V.read(S)                              # the person opens the page: the count moved
        V.join(S)
    finally:
        held.release()
    assert st.builds == n0 + 1, "the page read was refused by the idle gate"


def test_a_build_nobody_asked_for_that_the_gate_refused_does_not_hold_the_next_page_read(S, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_IDLE_GAP_S", "0")      # the click build just ended: no rest to wait out here
    st = _first_build(S)
    S.ingest_document("Larch staff list.md", "# Staff\n\nTwo cooks and a porter.", source="Larch staff list.md")
    _settle(S)
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: None)
    held = idle.turn("reading")
    st.last_start = 0.0
    n0 = st.builds
    assert V.schedule(S)                       # an import settled (index_built): self-started
    V.join(S)
    assert st.builds == n0                     # refused: Reading has the turn
    held.release()
    V.read(S)                                  # the person opens the page right after
    V.join(S)
    assert st.builds == n0 + 1, "a refused build counted as one and throttled the page's own"
