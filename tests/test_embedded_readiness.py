def test_embedded_readiness_needs_no_external_services(monkeypatch, tmp_path):
    """`/ready`'s report must pass on the embedded backend with ZERO external services.
    A zero-config plugin install must pass readiness with nothing else running."""
    import canongraph.server as S
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    try:
        ok, checks = S._readiness_report()
        assert ok, checks
        assert checks.get("graph") is True and checks.get("log") is True and checks.get("schema") is True
    finally:
        log, graph = S._backend()
        log.close()
        graph.close()
        S._reset_backend()


def test_doctor_reports_in_use_when_graph_locked_by_another_process(tmp_path, monkeypatch, caplog):
    """The embedded graph is single-writer: when a canongraph SERVER is already serving a
    profile it holds the Kùzu file lock, so the CLI `doctor` path (which builds a throwaway
    backend against the SAME profile) cannot also open it. That is NOT a fault — the profile is
    healthy and in active use. doctor must report a clear IN-USE state, not dump a raw traceback
    and declare the working install NOT-READY (the launch bug). We inject the exact Kùzu lock
    error make_backend raises (a real cross-process lock can't be reproduced in-process — Kùzu's
    lock is per-process)."""
    import logging
    import canongraph.server as S
    from canongraph.profile import resolve_profile
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    # Materialize the default profile so resolve_profile + load_topology succeed; only the graph
    # OPEN fails (as it would with a live server holding the lock).
    log, graph = S._backend()
    log.close(); graph.close()
    S._reset_backend()
    rp = resolve_profile()

    lock_err = RuntimeError(
        "IO exception: Could not set lock on file : "
        f"{rp.data_dir}/graph.kuzu\nSee the docs: https://docs.kuzudb.com/concurrency")

    def _boom(*a, **k):
        raise lock_err
    monkeypatch.setattr(S, "make_backend", _boom)

    with caplog.at_level(logging.ERROR):
        ok, checks = S._readiness_report(resolved=rp)

    # Graceful, honest state — NOT the old all-False NOT-READY, and NO traceback logged.
    assert checks.get("graph") == "in-use"
    assert checks.get("profile") == rp.name and checks.get("backend") == rp.backend
    assert "note" in checks and "lock" in checks["note"].lower()
    assert ok is True, "a live server holding the lock is a sign of life, not NOT-READY"
    assert "readiness check failed: backend build" not in caplog.text, "must not dump a traceback"


def test_doctor_still_fails_on_a_genuine_backend_build_error(tmp_path, monkeypatch, caplog):
    """A NON-lock backend build failure must keep the original fail-closed behavior: all-False,
    NOT-READY, and the diagnostic traceback logged. Only the lock case is special-cased."""
    import logging
    import canongraph.server as S
    from canongraph.profile import resolve_profile
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    log, graph = S._backend()
    log.close(); graph.close()
    S._reset_backend()
    rp = resolve_profile()

    monkeypatch.setattr(S, "make_backend",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk is on fire")))
    with caplog.at_level(logging.ERROR):
        ok, checks = S._readiness_report(resolved=rp)
    assert ok is False
    assert checks.get("graph") is False and checks.get("log") is False
    assert "readiness check failed: backend build" in caplog.text


def test_readiness_reports_effective_target(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    ok, checks = S._readiness_report()
    assert checks["profile"] == "default"       # effective target surfaced
    assert checks["backend"] == "embedded"
    S._reset_backend()


def test_ready_not_ready_when_projection_stale(tmp_path, monkeypatch):
    """Codex reliability bug: a stale projection (log head ahead of the projected watermark)
    must make /ready report NOT-ready, so orchestrators don't route traffic to a node serving a
    graph that's behind the log. It was previously only informational (never flipped ok)."""
    import canongraph.server as S
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    log, graph = S._backend()
    try:
        # Healthy first: a fresh store's projection is up to date and /ready is OK.
        ok0, checks0 = S._readiness_report()
        assert ok0, checks0
        assert checks0["projection_up_to_date"] is True

        # Advance the log head WITHOUT projecting -> the projection is now stale.
        with log.write_lock():
            log.append_events([{"kind": "document",
                                "payload": {"doc_id": "d_stale", "text": "hi",
                                            "source": None, "links": []}}])
        assert log.projection_lag()["up_to_date"] is False   # head > projected

        ok, checks = S._readiness_report()
        assert checks["projection_up_to_date"] is False
        assert ok is False   # stale projection => NOT-ready
    finally:
        log.close()
        graph.close()
        S._reset_backend()


def test_readiness_survives_ambient_change_after_caching(tmp_path, monkeypatch):
    """A post-startup ambient CG_* change must not make _readiness_report() raise out of the
    unauthenticated /ready path. It must use the already-cached _resolved() singleton (the
    profile actually backing the running process) rather than a fresh resolve_profile() call,
    and any ProfileError from that resolution must become a failed check, not an exception."""
    import canongraph.server as S
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    log, graph = S._backend()   # resolves + caches the default embedded profile
    try:
        ok0, checks0 = S._readiness_report()
        assert ok0, checks0
        assert checks0["profile"] == "default" and checks0["backend"] == "embedded"

        # ambient change AFTER the backend is cached: this would raise ProfileConflict if
        # resolve_profile() were re-run fresh.
        monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "elsewhere"))
        ok, checks = S._readiness_report()   # must NOT raise
        assert checks["profile"] == "default"
        assert checks["backend"] == "embedded"
    finally:
        log.close()
        graph.close()
        S._reset_backend()
