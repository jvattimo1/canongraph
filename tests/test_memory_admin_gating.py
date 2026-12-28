"""The memory-admin gate must hold AT THE CALL, not only at MCP tool registration.

This is the regression suite for a defect CLASS, not a defect. Seven times now, a memory-admin
verb has been reachable through a surface that never consulted the gate: the engine protects
`_MEMORY_ADMIN_TOOLS` by (a) declining to REGISTER them under `CG_READ_ONLY` /
`CANONGRAPH_LOCK_MEMORIES` and (b) wrapping the REGISTERED tool in a role guard — and both are
invisible to a direct Python call, a REST route, a CLI command, or the wizard's action layer.

So the tests below never go through MCP. They import the verb and CALL IT, which is exactly what
every leaking surface does.

The first block is PARAMETRISED OVER `authz.MEMORY_ADMIN_TOOLS` itself. That is the part that
closes the class rather than the instances: add a verb to that frozenset and forget to call
`require_memory_admin` in its body, and these tests fail on the new verb without anyone writing a
new test. `test_every_admin_verb_has_a_registered_invocation` is the tripwire that keeps the
parametrisation honest when a verb is added but not given a way to be invoked here.
"""
import os
import subprocess
import sys

import pytest

import canongraph.server as S
from canongraph import authz


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """An isolated CANONGRAPH_HOME with a real `default` memory and every gate env CLEARED, so a
    refusal in a test can only have come from what that test set."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("default")
    P.set_active_profile("default")
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


# ── how to invoke each admin verb directly ────────────────────────────────────────────────────
# Arguments are deliberately MINIMAL and mostly nonsense: the gate is the first statement of each
# verb, so a refusal must happen before any argument is looked at. A test that has to construct
# valid arguments to observe the refusal would be testing the wrong thing.
_INVOKE = {
    "use_profile":       lambda: S.use_profile("default"),
    "create_profile":    lambda: S.create_profile("gate-probe"),
    "delete_profile":    lambda: S.delete_profile("gate-probe", confirm=True),
    "rename_profile":    lambda: S.rename_profile("default", "gate-probe"),
    "extend":            lambda: S.extend("vertical: x\nentities: []\nrelationships: []\n",
                                          dry_run=True),
    "promote_property":  lambda: S.promote_property("company", "sector", "sector", "IN_SECTOR",
                                                    dry_run=True),
    "unify_property":    lambda: S.unify_property("person", "role", ["title"], dry_run=True),
    "schema":            lambda: S.schema("retire_type", {"type": "person"}),
    "configure_capture": lambda: S.configure_capture(min_turns=5),
    "setup_apply":       lambda: S.setup_apply("begin", {}),
    # Refused by the gate before the target is even built, so "model2vec" is never loaded.
    "embeddings_migrate": lambda: __import__("canongraph.embed_migrate",
                                             fromlist=["x"]).start_migration("model2vec",
                                                                             wait=True),
}

ADMIN_VERBS = sorted(authz.MEMORY_ADMIN_TOOLS)


def test_every_admin_verb_has_a_registered_invocation():
    """The tripwire for the parametrisation below.

    A new memory-admin verb is covered automatically ONLY if this table knows how to call it. If
    someone adds one to MEMORY_ADMIN_TOOLS and stops there, fail here with a message that says
    exactly what to do — rather than silently parametrising over nine verbs and calling it green."""
    missing = authz.MEMORY_ADMIN_TOOLS - set(_INVOKE)
    assert not missing, (
        f"new memory-admin verb(s) {sorted(missing)} have no entry in _INVOKE, so the "
        f"call-time gating tests below do not cover them. Add a minimal invocation.")
    assert set(_INVOKE) - authz.MEMORY_ADMIN_TOOLS == set(), "stale _INVOKE entry"


def test_server_exports_the_shared_set():
    """server._MEMORY_ADMIN_TOOLS and the CLI's gate must be the SAME object — one set, no drift."""
    assert S._MEMORY_ADMIN_TOOLS is authz.MEMORY_ADMIN_TOOLS


# ── the class-closing tests: every verb, called directly ──────────────────────────────────────

@pytest.mark.parametrize("verb", ADMIN_VERBS)
def test_direct_call_refuses_under_lock_memories(verb, home, monkeypatch):
    """CANONGRAPH_LOCK_MEMORIES=1 must refuse a DIRECT Python call to every memory-admin verb.

    Unregistering the MCP tool (the only enforcement before) does nothing to a caller that never
    looked the tool up — which is every non-MCP surface in the codebase."""
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    with pytest.raises(authz.MemoryAdminDenied) as exc:
        _INVOKE[verb]()
    msg = str(exc.value)
    assert "CANONGRAPH_LOCK_MEMORIES" in msg     # names the lock that refused...
    assert verb in msg                           # ...and the verb it refused
    assert "Unset" in msg                        # ...and the fix


@pytest.mark.parametrize("verb", ADMIN_VERBS)
def test_direct_call_refuses_under_read_only(verb, home, monkeypatch):
    """CG_READ_ONLY=1 is the universal blast-radius control: it drops EVERY write tool at
    registration, so a direct call must refuse too."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    with pytest.raises(authz.MemoryAdminDenied) as exc:
        _INVOKE[verb]()
    assert "CG_READ_ONLY" in str(exc.value)


@pytest.mark.parametrize("verb", ADMIN_VERBS)
@pytest.mark.parametrize("role", ["reader", "writer"])
def test_direct_call_refuses_for_a_non_admin_bound_role(verb, role, home):
    """A bound role BELOW admin must refuse a direct call.

    `_role_guarded` wraps the REGISTERED tool, so a writer token that reaches the verb any other
    way — a REST route, an internal composition like accept_proposal, the desktop runtime — used
    to cross the D1 boundary silently."""
    token = authz._REQUEST_ROLE.set(role)
    try:
        with pytest.raises(authz.MemoryAdminDenied) as exc:
            _INVOKE[verb]()
        assert "admin" in str(exc.value)
        assert verb in str(exc.value)
    finally:
        authz._REQUEST_ROLE.reset(token)


@pytest.mark.parametrize("verb", ADMIN_VERBS)
def test_admin_role_is_not_refused(verb, home):
    """The gate must not fire for an admin token. Whatever the verb then does with its nonsense
    arguments is irrelevant — it must not be a MemoryAdminDenied."""
    token = authz._REQUEST_ROLE.set("admin")
    try:
        try:
            _INVOKE[verb]()
        except authz.MemoryAdminDenied:
            pytest.fail(f"{verb} refused an admin caller")
        except Exception:
            pass            # any other failure is the verb's own business, not the gate's
    finally:
        authz._REQUEST_ROLE.reset(token)


# ── the regression that must NOT happen: local/stdio use keeps working ────────────────────────

@pytest.mark.parametrize("verb", ADMIN_VERBS)
def test_no_bound_role_and_no_lock_is_unrestricted(verb, home):
    """THE constraint on this whole change. `role_allows` returns True when NO role is bound, and
    that is the local/stdio human at their own terminal. If the gate ever refuses there, the fix
    has become a regression. Nothing is set in this test — no role, no lock — so no verb may raise
    MemoryAdminDenied."""
    try:
        _INVOKE[verb]()
    except authz.MemoryAdminDenied:
        pytest.fail(f"{verb} refused an unauthenticated LOCAL caller — local/stdio use is broken")
    except Exception:
        pass


def test_local_use_actually_succeeds_end_to_end(home):
    """Not merely 'did not raise the gate' — a real local create/switch/rename/delete round trip
    still works with no role bound and no lock set."""
    from canongraph import profile as P
    assert S.create_profile("localmem")["created"] == "localmem"
    assert S.use_profile("localmem")["active"] == "localmem"
    assert S.rename_profile("localmem", "localmem2")["renamed"] == "localmem"
    S.use_profile("default")
    assert S.delete_profile("localmem2", confirm=True)["deleted"] == "localmem2"
    assert "localmem2" not in P.list_profiles()


# ── the gate helper itself ────────────────────────────────────────────────────────────────────

def test_refusal_order_lock_before_role(home, monkeypatch):
    """With BOTH a lock and a low role, the env lock is named first — it is the one the user set
    and the one they can unset."""
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    token = authz._REQUEST_ROLE.set("reader")
    try:
        assert "CANONGRAPH_LOCK_MEMORIES" in authz.memory_admin_refusal("extend")
    finally:
        authz._REQUEST_ROLE.reset(token)


def test_helper_rejects_a_verb_it_does_not_know():
    """Guards against a typo'd verb name silently becoming an always-allow."""
    with pytest.raises(ValueError, match="not a memory-admin verb"):
        authz.memory_admin_refusal("ingest")


def test_gate_is_idempotent_for_an_internal_chain(home):
    """accept_proposal → _grow_schema_for → extend re-enters the gate. Re-passing the same checks
    must be a no-op, never a double refusal or a deadlock."""
    authz.require_memory_admin("extend")
    authz.require_memory_admin("extend")
    authz.require_memory_admin("extend")     # still fine


def test_memory_admin_denied_is_a_value_error():
    """The REST layer maps a ValueError naming 'admin'/'LOCK_MEMORIES' to 403 and the wizard's
    dispatch converts exceptions to {ok: False, error}. Both keep working only if this stays a
    ValueError subclass."""
    assert issubclass(authz.MemoryAdminDenied, ValueError)


# ── the CLI cluster (worst offender: zero gates before this change) ───────────────────────────
#
# These run the CLI in a SUBPROCESS, the way the shipped skills tell an agent to run it (Bash),
# so nothing about in-process import state can mask a missing check.

def _cli(args, env_extra, home_dir):
    env = dict(os.environ)
    env["CANONGRAPH_HOME"] = str(home_dir)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        env.pop(v, None)
    env.update(env_extra)
    return subprocess.run([sys.executable, "-m", "canongraph.cli", *args],
                          capture_output=True, text=True, env=env)


CLI_ADMIN_COMMANDS = [
    pytest.param(["profile", "use", "default"], id="profile-use"),
    pytest.param(["profile", "new", "other"], id="profile-new"),
    pytest.param(["profile", "rename", "default", "other"], id="profile-rename"),
    pytest.param(["init", "--name", "fresh"], id="init"),
    pytest.param(["extend", "--from-spec", "/nonexistent.yaml", "--dry-run"], id="extend"),
    pytest.param(["capture", "config", "--set", "min_turns=5"], id="capture-config-set"),
]


@pytest.mark.parametrize("argv", CLI_ADMIN_COMMANDS)
def test_cli_admin_commands_refuse_under_lock_memories(argv, home):
    """The gap that mattered most: the CLI had NO CANONGRAPH_LOCK_MEMORIES check anywhere, and the
    shipped skills instruct an agent to run precisely these commands via Bash. A user who set the
    lock to bound that agent was not protected at all.

    `capture config --set` is the half-fix in the same cluster: it checked CG_READ_ONLY but not the
    memory lock, for the identical write `configure_capture` performs."""
    r = _cli(argv, {"CANONGRAPH_LOCK_MEMORIES": "1"}, home / "cg")
    assert r.returncode != 0, f"{argv} succeeded under the lock:\n{r.stdout}"
    assert "CANONGRAPH_LOCK_MEMORIES" in r.stderr, r.stderr


@pytest.mark.parametrize("argv", CLI_ADMIN_COMMANDS)
def test_cli_admin_commands_refuse_under_read_only(argv, home):
    r = _cli(argv, {"CG_READ_ONLY": "1"}, home / "cg")
    assert r.returncode != 0, f"{argv} succeeded under CG_READ_ONLY:\n{r.stdout}"
    assert "CG_READ_ONLY" in r.stderr, r.stderr


def test_cli_refuses_before_touching_disk(home):
    """A refusal must be a REFUSAL, not a rollback: `profile new` under the lock must leave no
    profile behind."""
    from canongraph import profile as P
    r = _cli(["profile", "new", "sneaky"], {"CANONGRAPH_LOCK_MEMORIES": "1"}, home / "cg")
    assert r.returncode != 0
    assert "sneaky" not in P.list_profiles()


def test_cli_reads_stay_open_under_the_lock(home):
    """The lock forbids RESTRUCTURING memories, not looking at them. `profile ls` / `profile show`
    are reads and must keep working — otherwise the lock is unusable and users will just unset it."""
    for argv in (["profile", "ls"], ["profile", "show"]):
        r = _cli(argv, {"CANONGRAPH_LOCK_MEMORIES": "1"}, home / "cg")
        assert r.returncode == 0, f"{argv} refused a READ under the lock:\n{r.stderr}"


@pytest.mark.parametrize("argv", CLI_ADMIN_COMMANDS)
def test_cli_admin_commands_work_for_a_local_human(argv, home):
    """The other half of the constraint: with no lock set, every one of these must still run for
    the human at their own terminal. A CLI process binds no role, so the role check never fires."""
    r = _cli(argv, {}, home / "cg")
    assert "CANONGRAPH_LOCK_MEMORIES" not in r.stderr
    assert "requires the 'admin' role" not in r.stderr


def test_cli_profile_use_actually_switches_for_a_local_human(home):
    """Not just 'no refusal printed' — the unlocked CLI still does the job end to end."""
    from canongraph import profile as P
    assert _cli(["profile", "new", "work"], {}, home / "cg").returncode == 0
    assert _cli(["profile", "use", "default"], {}, home / "cg").returncode == 0
    assert P.read_active_profile() == "default"
    assert "work" in P.list_profiles()


def test_the_gate_is_open_for_a_local_human(home, monkeypatch):
    """The cheap, exhaustive version of the above: with no lock and no bound role, NO memory-admin
    verb is refused, without paying for an embedder load."""
    for v in ADMIN_VERBS:
        assert authz.memory_admin_refusal(v) is None, v
