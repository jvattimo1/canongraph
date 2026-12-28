"""Multi-graph LLM verbs (Phase A3/A4/A6): switch the active memory, create a new memory, and pin
the served memory honestly — all from the MCP surface, no terminal, no restart."""
import os
import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield tmp_path / "cg"
    S._reset_backend()


def _entity(entity_type, name, **props):
    return {"kind": "entity", "entity_type": entity_type, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


# ── A6: honest --profile / _seed_process_target ───────────────────────────────────────────────

def test_seed_process_target_pins_the_default(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work"); P.create_profile("personal")
    P.set_active_profile("personal")
    S._reset_backend()
    assert S._resolved().name == "personal"          # active pointer by default
    S._seed_process_target("work")                    # what serve --profile work does
    assert S._resolved().name == "work"               # pinned, without touching the pointer
    assert P.read_active_profile() == "personal"      # serve override leaves the pointer alone


def test_seed_process_target_unknown_fails_fast(home):
    import canongraph.server as S
    from canongraph.profile import ProfileError
    with pytest.raises(ProfileError):
        S._seed_process_target("ghost")


def test_cmd_serve_threads_profile(monkeypatch):
    """cmd_serve must pass --profile to serve() (previously dropped)."""
    import canongraph.cli as C
    captured = {}
    monkeypatch.setattr("canongraph.server.serve", lambda profile=None: captured.setdefault("p", profile))
    C.cmd_serve(type("A", (), {"profile": "work"})())
    assert captured["p"] == "work"


# ── A3: use_profile ───────────────────────────────────────────────────────────────────────────

def test_use_profile_switches_active_and_default_write(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work"); P.create_profile("personal")
    P.set_active_profile("personal")
    S._reset_backend()
    S.ingest([_entity("person", "Bob")])              # lands in personal (active)

    res = S.use_profile("work")
    assert res["active"] == "work" and "error" not in res
    assert P.read_active_profile() == "work"          # pointer moved
    S.ingest([_entity("organization", "Acme")])       # UNQUALIFIED write now targets work
    assert S.describe_entity("Acme")["found"] is True         # in the (now active) work graph
    assert S.describe_entity("Bob")["found"] is False         # Bob stayed in personal
    assert S.describe_entity("Bob", profile="personal")["found"] is True


def test_use_profile_unknown_fails_closed(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("personal"); P.set_active_profile("personal")
    S._reset_backend()
    res = S.use_profile("ghost")
    assert "error" in res and "ghost" in res["error"]
    assert P.read_active_profile() == "personal"      # nothing switched


# ── A4: create_profile ────────────────────────────────────────────────────────────────────────

def test_create_profile_from_template(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    res = S.create_profile("clients", template="personal")
    assert "error" not in res
    assert res["created"] == "clients" and res["topology"] == "personal"
    assert os.path.exists(res["topology_path"])
    assert "clients" in P.list_profiles()
    # idempotent: creating again is a clean no-op, not an error
    assert "error" not in S.create_profile("clients", template="personal")


def test_create_profile_bad_template_errors(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    res = S.create_profile("x", template="does-not-exist")
    assert "error" in res and "unknown template" in res["error"]
    assert "x" not in P.list_profiles()               # nothing created on a bad template


def test_create_profile_from_spec_yaml(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    spec = open("topologies/personal.yaml").read()
    res = S.create_profile("mine", from_spec_yaml=spec)
    assert "error" not in res and res["topology"] == "personal"
    # invalid YAML fails closed without creating the profile
    bad = S.create_profile("broken", from_spec_yaml="::: not valid topology :::")
    assert "error" in bad and "broken" not in P.list_profiles()


def test_create_and_template_mutually_exclusive(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    res = S.create_profile("z", template="personal", from_spec_yaml="vertical: x")
    assert "error" in res and "not both" in res["error"]


# ── security / concurrency regressions (from adversarial review) ──────────────────────────────

def test_create_profile_template_traversal_blocked(home):
    """A model/injection-controlled `template` must not path-traverse to copy an arbitrary *.yaml.
    Only the bundled allowlist is accepted; a traversal name fails closed, creating nothing."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    for evil in ("../../../../etc/passwd", "../topologies/personal", "/etc/hosts", "..%2f..%2fx"):
        res = S.create_profile("x", template=evil)
        assert "error" in res and "unknown template" in res["error"], evil
    assert "x" not in P.list_profiles()


def test_lru_eviction_never_closes_an_in_use_bundle(home, monkeypatch):
    """LRU eviction (cap=1 here) must skip bundles pinned by a live call (refs>0) — no
    use-after-close. Once released, they become evictable."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CG_MAX_OPEN_PROFILES", "1")
    for n in ("default", "a", "b", "c"):
        P.create_profile(n)
    P.set_active_profile("default")
    S._reset_backend()

    ba = S._acquire_bundle("a")                 # refs=1
    bb = S._acquire_bundle("b")                 # refs=1; eviction can't drop "a" (in use)
    assert "a" in S._REGISTRY and "b" in S._REGISTRY   # soft cap exceeded, nothing closed
    assert ba.log is not None and ba.graph is not None

    S._release_bundle(ba); S._release_bundle(bb)        # both now refs=0
    bc = S._acquire_bundle("c")                 # now a & b are evictable
    assert "c" in S._REGISTRY
    assert "a" not in S._REGISTRY and "b" not in S._REGISTRY   # evicted once idle
    S._release_bundle(bc)


def test_cross_profile_write_works_under_ambient_env(home, monkeypatch, tmp_path):
    """Correctness review #2: with ambient CG_TOPOLOGY/CG_DATA_DIR set (env-configured server, e.g.
    docker-compose serve), a per-call `profile=` write must still open the NAMED profile from its
    OWN state — not raise ProfileConflict. _open_bundle uses resolve_read_profile (env-ignoring)."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("research")
    S._reset_backend()
    # Now flip the process into ad-hoc env mode (the trap that broke cross-profile writes).
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/personal.yaml")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "adhoc"))
    S._reset_backend()
    assert S._active_name() == "adhoc"                     # default target is the env ad-hoc one
    res = S.ingest([_entity("person", "Dana")], profile="research")   # must NOT raise
    assert res["appended"] == 1
    assert S.describe_entity("Dana", profile="research")["found"] is True


def test_list_profiles_active_reflects_process_target(home):
    """Correctness review #3: after `serve --profile X` (== _seed_process_target), list_profiles must
    report X as active (where writes go), even though the on-disk pointer is untouched."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work"); P.create_profile("personal")
    P.set_active_profile("personal")
    S._reset_backend()
    S._seed_process_target("work")                         # what `serve --profile work` does
    lp = S.list_profiles()
    assert lp["active"] == "work"                           # honest: writes go to work
    assert {p["name"]: p["active"] for p in lp["profiles"]}["work"] is True
    assert P.read_active_profile() == "personal"            # pointer untouched by the override


def test_reset_backend_does_not_close_an_in_use_bundle(home):
    """Correctness review #1: _reset_backend must not close a bundle a live call still holds
    (use-after-close). It retires it; the final _release_bundle closes it."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.create_profile("a")
    P.set_active_profile("default")
    S._reset_backend()

    ba = S._acquire_bundle("a")            # simulate an in-flight call bound to "a" (refs=1)
    assert ba.refs == 1
    S._reset_backend()                     # a concurrent use_profile/seed would do this
    assert ba.retired is True and "a" not in S._REGISTRY   # retired, not closed
    assert ba.log.head_event_id() is not None or ba.log.head_event_id() is None  # log STILL USABLE
    S._release_bundle(ba)                  # last user done → now it closes
    assert ba.refs == 0


def test_doctor_lists_all_memories(home, capsys):
    """C2: `doctor` shows every memory with counts and marks the default write target — the
    'where do my writes go' guarantee generalized across topologies."""
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work"); P.create_profile("life")
    P.set_active_profile("work")
    args = type("A", (), {"profile": None, "allow_env_override": False})()
    C.cmd_doctor(args)
    out = capsys.readouterr().out
    assert "memories:" in out
    assert "work" in out and "life" in out
    assert "default write target" in out


# ── read-only gating ──────────────────────────────────────────────────────────────────────────

def test_multigraph_verbs_suppressed_in_read_only(home, monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        registered = S.mcp._tool_manager._tools
        for t in ("use_profile", "create_profile", "delete_profile", "ingest"):
            assert t not in registered                     # all write tools gone
        for t in ("search", "get_topology", "list_profiles"):
            assert t in registered                         # read tools stay (decorator-registered)
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


def test_lock_memories_hides_admin_verbs_but_keeps_data_writes(home, monkeypatch):
    """CANONGRAPH_LOCK_MEMORIES=1 forbids the agent from switching/creating/deleting memories while
    STILL allowing data capture (ingest et al.) — the finer-grained control from the security review."""
    import canongraph.server as S
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    S._register_write_tools()
    try:
        registered = S.mcp._tool_manager._tools
        for t in ("use_profile", "create_profile", "delete_profile", "extend", "schema"):
            assert t not in registered           # memory-admin verbs gone
        for t in ("ingest", "ingest_document", "retract", "redact", "merge", "alias"):
            assert t in registered               # data writes still available
    finally:
        monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES", raising=False)
        S._register_write_tools()

# ── delete_profile + use_profile audit ────────────────────────────────────────────────────────

def test_delete_profile_removes_a_memory(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.create_profile("scratch")
    P.set_active_profile("default")
    S._reset_backend()
    # confirm guard: without confirm=True it no-ops
    prev = S.delete_profile("scratch")
    assert prev.get("confirm_required") is True and "scratch" in P.list_profiles()
    # with confirm=True it's gone
    res = S.delete_profile("scratch", confirm=True)
    assert res == {"deleted": "scratch", "was_active": False}
    assert "scratch" not in P.list_profiles()


def test_delete_active_profile_clears_the_pointer(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work"); P.set_active_profile("work")
    S._reset_backend()
    res = S.delete_profile("work", confirm=True)
    assert res["was_active"] is True
    assert P.read_active_profile() is None                 # cleared, not dangling
    assert S._resolved().name == "default"                 # next resolve falls back safely


def test_delete_evicts_a_cached_nonactive_bundle(home):
    """Review #1 (use-after-delete): deleting a NON-active profile that's open in the registry must
    evict its bundle, so a later write to a re-created same-name profile lands in real files, not
    the deleted inodes."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.create_profile("scratch")
    P.set_active_profile("default"); S._reset_backend()
    S.ingest([_entity("person", "Bob")], profile="scratch")    # opens scratch in _REGISTRY
    assert "scratch" in S._REGISTRY
    assert S.delete_profile("scratch", confirm=True)["deleted"] == "scratch"
    assert "scratch" not in S._REGISTRY                        # bundle evicted, not stale
    S.create_profile("scratch")                               # recreate same name
    S.ingest([_entity("person", "Carol")], profile="scratch")
    assert S.describe_entity("Carol", profile="scratch")["found"] is True   # write really landed


def test_profile_delete_refuses_default_at_profile_layer(home):
    """Review #4: the `default` refusal lives in profile.delete_profile too (defense in depth), not
    only in the server tool wrapper."""
    from canongraph import profile as P
    from canongraph.profile import ProfileError
    P.create_profile("default")
    with pytest.raises(ProfileError):
        P.delete_profile("default")


def test_delete_profile_guards(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    assert "error" in S.delete_profile("default", confirm=True)     # default is protected
    assert "error" in S.delete_profile("ghost", confirm=True)       # unknown fails closed


def test_delete_profile_refuses_when_in_use(home, monkeypatch):
    """Layer B: delete_profile must refuse when ANOTHER live server holds the profile's graph
    (rmtree would delete files out from under it), not just release this process's own handle."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("busy"); S._reset_backend()
    monkeypatch.setattr(P, "graph_in_use", lambda r: True)          # pretend another server holds it
    out = S.delete_profile("busy", confirm=True)
    assert "error" in out and "in use" in out["error"]
    assert "busy" in P.list_profiles()                             # nothing deleted


def test_use_profile_reports_previous_active(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work"); P.create_profile("home")
    P.set_active_profile("work")
    S._reset_backend()
    res = S.use_profile("home")
    assert res["active"] == "home" and res["previous"] == "work"    # auditable switch
