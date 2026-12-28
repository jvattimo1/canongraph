"""Opt-in multi-profile access (pre-launch #59).

Isolation is the DEFAULT: with no `profile` param every tool answers from the ACTIVE profile
exactly as before. Cross-profile access is opt-in, READ-ONLY, and answered from the target
profile's LOG STORE (coexistence-safe — never its graph). Writes stay active-profile-only; the
graph-only tools (`query`/`benchmark`) stay active-only.

The full isolation suite runs on the EMBEDDED backend (per-directory SQLite — the real
multi-profile architecture; no external services).
"""
import inspect
import os

import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """Isolated CANONGRAPH_HOME with no ambient CG_* (so named-profile resolution is clean)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield tmp_path / "cg"
    S._reset_backend()


def _seed(profile_name, *, backend="embedded", entities=None, documents=None):
    """Create + activate `profile_name`, ingest the given entities/documents through the REAL
    engine (materialize + project → keyword index), then drop the cached backend. Leaves the
    profile as the active one on return (callers set the active profile explicitly afterwards)."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile(profile_name, backend=backend)
    P.set_active_profile(profile_name)
    S._reset_backend()
    if entities:
        S.ingest(entities)
    for d in documents or []:
        S.ingest_document(**d)
    S._reset_backend()


def _entity_event(entity_type, name, **props):
    return {"kind": "entity", "entity_type": entity_type, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


# ──────────────────────────────────────────────────────────────────────── embedded suite ─────

@pytest.fixture()
def two_profiles(home):
    """Seed two isolated embedded memories and leave `personal` active:
      - work:     organization 'Acme Robotics' + a doc mentioning 'zephyr'
      - personal: person 'Bob Q'             + a doc mentioning 'gardening'
    """
    import canongraph.server as S
    from canongraph import profile as P
    _seed("work", entities=[_entity_event("organization", "Acme Robotics", kind="startup")],
          documents=[{"doc_id": "w1", "text": "Project zephyr is Acme Robotics flagship effort.",
                      "source": "work-note",
                      "links": [{"entity_type": "organization", "entity_key": "Acme Robotics"}]}])
    _seed("personal", entities=[_entity_event("person", "Bob Q", role="friend")],
          documents=[{"doc_id": "p1", "text": "Bob Q loves gardening on weekends.",
                      "source": "personal-note",
                      "links": [{"entity_type": "person", "entity_key": "Bob Q"}]}])
    P.set_active_profile("personal")
    S._reset_backend()
    yield


def test_list_profiles_counts_and_active(two_profiles):
    import canongraph.server as S
    out = S.list_profiles()
    assert out["active"] == "personal"
    by_name = {p["name"]: p for p in out["profiles"]}
    assert set(by_name) == {"work", "personal"}
    assert by_name["personal"]["active"] is True
    assert by_name["work"]["active"] is False
    # Correct per-profile counts, read cheaply from each log store.
    assert by_name["work"]["counts"]["entities"] == 1
    assert by_name["work"]["counts"]["documents"] == 1
    assert by_name["personal"]["counts"]["entities"] == 1
    assert by_name["personal"]["counts"]["documents"] == 1
    # topology name (vertical) surfaced per profile.
    assert by_name["work"]["topology"] == "personal"  # both use the bundled 'personal' starter


def test_get_topology_default_vs_cross(two_profiles):
    import canongraph.server as S
    active = S.get_topology()
    cross = S.get_topology(profile="work")
    keys = {e["key"] for e in active["entities"]}
    assert "person" in keys and "organization" in keys
    assert {e["key"] for e in cross["entities"]} == keys  # same bundled topology


def test_resolve_isolation_default_vs_cross(two_profiles):
    import canongraph.server as S
    # Acme lives ONLY in work; from the active (personal) profile it must be invisible.
    active = S.resolve("Acme Robotics", "organization")
    assert active["is_new"] is True and active["exact"] is None
    # Opt-in cross-profile read finds it in work.
    cross = S.resolve("Acme Robotics", "organization", profile="work")
    assert cross["is_new"] is False
    assert cross["entity_id"] is not None
    # And the reverse: Bob lives only in personal (the active profile).
    assert S.resolve("Bob Q", "person")["is_new"] is False
    assert S.resolve("Bob Q", "person", profile="work")["is_new"] is True


def test_describe_entity_isolation_default_vs_cross(two_profiles):
    import canongraph.server as S
    # From active personal, Acme is not found; with profile=work it is.
    assert S.describe_entity("Acme Robotics")["found"] is False
    d = S.describe_entity("Acme Robotics", profile="work")
    assert d["found"] is True
    assert d["entity_type"] == "organization"
    assert d["properties"].get("kind") == "startup"


def test_active_search_unchanged_is_hybrid(two_profiles):
    import canongraph.server as S
    out = S.search("gardening")   # active = personal, full hybrid, unchanged shape
    assert "cross_profile" not in out
    assert "search_mode" not in out
    assert out["notice"]
    assert any("gardening" in (p["text"] or "").lower() for p in out["passages"])
    # The active-profile doc from `work` ('zephyr') is NOT visible from personal.
    assert all("zephyr" not in (p["text"] or "").lower() for p in out["passages"])


def test_cross_profile_search_keyword_attributed(two_profiles):
    import canongraph.server as S
    # The 'zephyr' doc lives ONLY in work; from active personal it's invisible until we opt in.
    # (Active hybrid search may still return personal's own doc via vector kNN — but never work's.)
    active = S.search("zephyr")
    assert all(p.get("source") != "work-note" for p in active["passages"])
    assert all("zephyr" not in (p["text"] or "").lower() for p in active["passages"])
    cross = S.search("zephyr", profile="work")
    assert cross["search_mode"] == "keyword"
    assert cross["cross_profile"] is True
    assert cross["profiles"] == ["work"]
    assert cross["passages"], "expected a keyword hit in work"
    assert all(p["profile"] == "work" for p in cross["passages"])
    assert any("zephyr" in (p["text"] or "").lower() for p in cross["passages"])
    # mentions are resolved from the log store (no graph opened).
    names = {m["name"] for p in cross["passages"] for m in p["mentions"]}
    assert "Acme Robotics" in names


def test_cross_profile_search_all(two_profiles):
    import canongraph.server as S
    out = S.search("Acme OR Bob OR gardening OR zephyr", profile="all")
    assert out["cross_profile"] is True
    assert set(out["profiles"]) == {"work", "personal"}
    profs = {p["profile"] for p in out["passages"]}
    assert profs == {"work", "personal"}


def test_cross_read_does_not_mutate_target(two_profiles):
    import canongraph.server as S
    from canongraph.server import _read_profile_store

    def snapshot():
        with _read_profile_store("work") as log:
            return (log.head_event_id(), len(log.current_entities()),
                    len(log.current_documents()))

    before = snapshot()
    # A battery of cross-profile READS against work.
    S.resolve("Acme Robotics", "organization", profile="work")
    S.describe_entity("Acme Robotics", profile="work")
    S.search("zephyr", profile="work")
    S.list_profiles()
    assert snapshot() == before   # head watermark + counts unchanged → no mutation


def test_write_tools_accept_profile_param(home):
    """Phase A: write tools now take an optional `profile=` for per-call multi-graph targeting.
    Omitting it keeps the active-profile-only behavior (isolation is still the default)."""
    import canongraph.server as S
    for fn in (S.ingest, S.ingest_document, S.merge, S.alias, S.retract, S.redact,
               S.prune, S.prune_undo, S.prune_commit):
        params = inspect.signature(fn).parameters
        assert "profile" in params, fn.__name__
        assert params["profile"].default is None, fn.__name__   # optional; defaults to active


def test_nonexistent_profile_clean_errors(two_profiles):
    import canongraph.server as S
    from canongraph.profile import ProfileError
    # Read tools that resolve the profile eagerly raise a clean ProfileError.
    for call in (lambda: S.resolve("x", "person", profile="ghost"),
                 lambda: S.describe_entity("x", profile="ghost"),
                 lambda: S.get_topology(profile="ghost")):
        with pytest.raises(ProfileError):
            call()
    # search returns a clean error dict (not an exception).
    err = S.search("x", profile="ghost")
    assert "error" in err and "ghost" in err["error"]


def test_graph_tools_cross_profile_now_supported(two_profiles):
    """A7: query/benchmark now RUN against a NON-active profile's graph (via the registry), instead
    of the old flat 'cross-profile not supported' refusal."""
    import canongraph.server as S
    q = S.query("people_in_org", {"name": "Acme Robotics"}, profile="work")   # 'work' has that org
    assert "error" not in q and "rows" in q                    # ran against work's graph
    assert "cross-profile not supported" not in str(q)
    b = S.benchmark("revenue", profile="work")                 # reached work (whose topology has
    assert "cross-profile not supported" not in str(b)         # no Metric — a real error, not the wall)
    # A nonexistent target still fails cleanly (fail-closed).
    assert "ghost" in S.query("people_in_org", profile="ghost").get("error", "")
    # Naming the ACTIVE profile is NOT cross-profile → runs normally.
    assert "error" not in S.query("people_in_org", {"name": "none"}, profile="personal")


def test_coexistence_log_only_open_needs_no_graph(two_profiles):
    """Opening a non-active profile read-only uses the log store only (no Kùzu graph file)."""
    import canongraph.server as S
    from canongraph.server import _read_profile_store
    from canongraph import profile as P
    with _read_profile_store("work") as log:
        assert log.head_event_id() >= 1
    # The cross-read never created/opened work's graph.kuzu directory beyond what seeding built,
    # and the SQLite log is openable concurrently — assert the log file exists and is the source.
    assert os.path.exists(os.path.join(P.profile_dir("work"), "log.sqlite"))


# ── rename_profile MCP tool ──────────────────────────────────────────────────────────────────

def test_rename_profile_tool(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("old")
    S._reset_backend()
    out = S.rename_profile("old", "new")
    assert out == {"renamed": "old", "to": "new"}
    assert P.list_profiles() == ["new"]
    assert P.read_active_profile() == "new"


def test_rename_profile_tool_refuses_reserved(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("mine", topology_src="topologies/buyout-pe.yaml")
    assert "error" in S.rename_profile("default", "x")          # reserved source
    assert "error" in S.rename_profile("mine", "tutorial")      # reserved target
    assert P.list_profiles() == ["mine"]                        # nothing moved


def test_rename_profile_tool_refuses_when_in_use(home, monkeypatch):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("busy", topology_src="topologies/buyout-pe.yaml")
    S._reset_backend()
    monkeypatch.setattr(P, "graph_in_use", lambda r: True)      # pretend another server holds it
    out = S.rename_profile("busy", "free")
    assert "error" in out and "in use" in out["error"]
    assert P.list_profiles() == ["busy"]                        # nothing moved


def test_rename_profile_is_memory_admin_gated_at_the_call(home, monkeypatch):
    """rename_profile is a memory-admin verb. Phase 2 took it off the MCP surface (the app and
    `canongraph profile rename` own it); CANONGRAPH_LOCK_MEMORIES=1 still refuses it AT THE CALL."""
    import canongraph.server as S
    from canongraph.authz import MemoryAdminDenied
    assert "rename_profile" not in S.mcp._tool_manager._tools
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    with pytest.raises(MemoryAdminDenied):
        S.rename_profile("a", "b")

