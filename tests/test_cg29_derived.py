"""cg29 — the conflicts index while another process writes (canongraph/derived.py).

In the desktop engine (process mode) a search must not rebuild the whole-memory conflicts index
(~35 s on a 280-document memory) because the extract worker appended something. It takes the
newest index while only OTHER processes wrote, and asks the worker for a fresh one; a write by the
engine itself (a person resolving a conflict) always rebuilds. Elsewhere nothing changes.

Deliberate break (applied, failed, reverted): `external_only` ignoring this connection's own
writes — after the in-process write the stale index was served.
"""
import pytest

from canongraph import derived


def _ent(name):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name}}}


@pytest.fixture
def mem(monkeypatch, tmp_path):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_SPOTTER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("d", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("d")
    S._reset_backend()
    yield S
    S._reset_backend()


def _other_process_appends(S, name):
    from canongraph.viewer import _open_log_store
    log = _open_log_store(S._resolved())
    try:
        log.append_events([_ent(name)])
    finally:
        log.close()


def test_stale_index_only_for_other_processes_writes(mem, monkeypatch):
    S = mem
    from canongraph.conflicts import service as C
    S.ingest([_ent("Acme")])
    built = []
    real = C.D.compare_all if hasattr(C, "D") else None
    first = C.index(S)
    assert first is not None
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    asked = []
    monkeypatch.setattr(derived, "request", lambda S_, name: asked.append(name))
    _other_process_appends(S, "Beta")
    # another process wrote: the decoration read takes the index it has, and asks for a new one
    assert C.index(S, allow_stale=True) is first
    assert asked == ["conflicts_index"]
    # a full read (the conflicts view) still rebuilds
    fresh = C.index(S)
    assert fresh is not first
    # this process writes: a decoration read must rebuild too, never serve the stale one
    _other_process_appends(S, "Gamma")
    stale_ok = C.index(S, allow_stale=True)
    assert stale_ok is fresh
    S.ingest([_ent("Delta")])
    assert C.index(S, allow_stale=True) is not fresh


def test_outside_process_mode_nothing_is_stale(mem, monkeypatch):
    S = mem
    from canongraph.conflicts import service as C
    monkeypatch.delenv("CG_EXTRACTION_MODE", raising=False)
    S.ingest([_ent("Acme")])
    first = C.index(S, allow_stale=True)
    _other_process_appends(S, "Beta")
    assert C.index(S, allow_stale=True) is not first


def test_a_saved_index_is_loaded_at_the_same_signature(mem, monkeypatch):
    S = mem
    from canongraph.conflicts import service as C
    S.ingest([_ent("Acme")])
    built = C.index(S)
    s = S._store()
    s._conflicts_index = None                          # a different process: nothing in memory
    got = C.index(S)
    assert got == built and got is not built            # read back from derived/conflicts_index


# ── cg92: an agent's own MCP server never builds the index on a search either ───────────────

def _wait_for_builds():
    import time
    deadline = time.time() + 30
    while derived.building() and time.time() < deadline:
        time.sleep(0.02)
    assert not derived.building()


def test_an_agents_server_decorates_from_the_saved_index_and_rebuilds_behind(mem, monkeypatch):
    S = mem
    from canongraph.conflicts import service as C
    S.ingest([_ent("Acme")])
    first = C.index(S)
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    monkeypatch.setenv("CG_DERIVED_IDLE_S", "0")
    S.ingest([_ent("Beta")])                      # this process's own write moves the log
    built = []
    real = C._build_base
    monkeypatch.setattr(C, "_build_base", lambda *a, **k: built.append(1) or real(*a, **k))
    got = C.index(S, allow_stale=True)            # a search decoration: the index it has, at once
    assert got is not None and got["conflicts"] == first["conflicts"]
    _wait_for_builds()
    assert built == [1]                           # ...and one rebuild ran behind it
    fresh = C.index(S, allow_stale=True)          # now current: served as is, nothing more built
    _wait_for_builds()
    assert fresh is not None and built == [1]


def test_with_no_saved_index_an_agents_search_decorates_nothing_and_builds_behind(mem, monkeypatch):
    S = mem
    from canongraph.conflicts import service as C
    S.ingest([_ent("Acme")])
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    monkeypatch.setenv("CG_DERIVED_IDLE_S", "0")
    assert C.index(S, allow_stale=True) is None
    _wait_for_builds()
    assert C.index(S, allow_stale=True) is not None
    # a full read (the conflicts list) is unchanged: it builds what it needs
    S.ingest([_ent("Gamma")])
    assert C.index(S) is not None


def test_a_background_rebuild_waits_for_a_quiet_spell(monkeypatch):
    import time
    monkeypatch.setenv("CG_DERIVED_IDLE_S", "0.4")
    ran = []

    class _Store:
        db_path = "/nowhere/quiet/log.sqlite"

    class _S:
        def _store(self):
            return _Store()
    derived.used()
    derived.build_in_background(_S(), "conflicts_index", fn=lambda: ran.append(time.monotonic()))
    derived.build_in_background(_S(), "conflicts_index", fn=lambda: ran.append("twice"))
    time.sleep(0.15)
    assert ran == []                              # a tool call was just served: not yet
    _wait_for_builds()
    assert len(ran) == 1                          # ran once, after the quiet spell
