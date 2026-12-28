"""Gate-2 hardening for the template allowlist the CLI and the MCP tools share.

F-13 — `canongraph init --template` skipped the bundled-template allowlist that BOTH the MCP
`server.create_profile` path and the `--from-manifest` path apply, so a traversal name reached
`_template_path`'s raw `os.path.join` and copied an arbitrary *.yaml in as the new memory's
topology. There is ONE allowlist (`cli._available_templates`); `cmd_init` now consults it.

Every test below carries its deliberate-break mutation in its own docstring (STANDING RULE 2).
"""
import json
import os

import pytest


# ── fixtures ───────────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    return tmp_path


class _Args:
    """The argparse namespace `cmd_init` reads — only the attributes it touches."""

    def __init__(self, name, template=None, from_spec=None):
        self.name = name
        self.template = template
        self.from_spec = from_spec
        self.from_manifest = None


def _rogue_template(tmp_path):
    """A *.yaml OUTSIDE every template dir, plus the traversal name that would reach it.

    `_template_path` does `os.path.join(<template dir>, f"{name}.yaml")`, so a `..`-relative name
    escapes the dir. Returns (name, path) where `<name>.yaml` == path."""
    import canongraph.cli as C
    secret_dir = tmp_path / "private"
    secret_dir.mkdir()
    secret = secret_dir / "secrets.yaml"
    secret.write_text("vertical: stolen\nentity_types: []\nrelationship_types: []\n")
    base = C._template_dirs()[0]                       # the repo-checkout `topologies/`
    name = os.path.relpath(str(secret_dir / "secrets"), start=base)
    # The exploit precondition: this name really does reach the rogue file through the raw join
    # `_template_path` performs. If this ever stops holding, the tests below prove nothing.
    assert os.path.realpath(os.path.join(base, f"{name}.yaml")) == os.path.realpath(str(secret))
    assert os.path.exists(os.path.join(base, f"{name}.yaml"))
    return name, secret


# ── F-13: `init --template` honours the SAME allowlist the MCP path applies ────────────────────

def test_mcp_create_profile_refuses_the_traversal_template(home, tmp_path):
    """Establishes the reference behaviour the CLI must match: the MCP path refuses this exact
    name. (Not the fix under test — the baseline the next test is measured against.)

    DELIBERATE BREAK: none applied to this test; it pins pre-existing behaviour in `server.py`,
    which this task does not own. Its partner test below carries the mutation record.
    """
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default")
    P.set_active_profile("default")
    S._reset_backend()
    name, _secret = _rogue_template(tmp_path)
    res = S.create_profile("viamcp", template=name)
    assert res == {"error": f"unknown template {name!r}; "
                            f"available: {', '.join(sorted(set(_avail())))}"}
    assert "viamcp" not in P.list_profiles()
    S._reset_backend()


def _avail():
    import canongraph.cli as C
    return C._available_templates()


def test_cli_init_refuses_the_same_traversal_template_the_mcp_path_refuses(home, tmp_path):
    """F-13. `cmd_init` must refuse a traversal `--template` exactly as `server.create_profile`
    does — exit 2, nothing created, and the rogue YAML never copied into a topology.

    DELIBERATE BREAK: in `cli.cmd_init`, delete the `if args.template not in set(avail): ... return 2`
    allowlist check (restoring the pre-fix `topology_src = _resolve_template(args.template, stack)`
    as the first statement of the branch). Then `cmd_init` returns 0, `traversed` lands in
    `list_profiles()`, and its `topology.yaml` contains `vertical: stolen` -> this test FAILS on
    all three assertions. Confirmed FAILING with the mutation, PASSING restored.
    """
    import canongraph.cli as C
    from canongraph import profile as P
    name, secret = _rogue_template(tmp_path)

    rc = C.cmd_init(_Args("traversed", template=name))

    assert rc == 2                                       # exit 2, same as an unknown template
    assert "traversed" not in P.list_profiles()          # nothing created
    # And nothing copied: the profile dir (and its topology.yaml) must not exist at all.
    assert not (tmp_path / "cg" / "traversed").exists()
    assert not (tmp_path / "cg" / "traversed" / "topology.yaml").exists()
    assert secret.read_text().startswith("vertical: stolen")   # source untouched


def test_cli_init_refusal_message_matches_the_mcp_refusal(home, tmp_path, capsys):
    """The refusal is the SAME sentence the MCP path emits (one allowlist, one message), pinned
    in full rather than by substring.

    DELIBERATE BREAK: change the CLI's f-string to `f"bad template {args.template!r}"`. The exact
    equality below then fails. Confirmed FAILING with the mutation, PASSING restored.
    """
    import canongraph.cli as C
    name, _secret = _rogue_template(tmp_path)
    C.cmd_init(_Args("traversed", template=name))
    err = capsys.readouterr().err.strip()
    assert err == f"unknown template {name!r}; available: {', '.join(_avail())}"
    assert err == (f"unknown template {name!r}; "
                   f"available: {', '.join(sorted(set(_avail())))}")   # == the MCP wording


def test_cli_init_still_accepts_a_legitimate_bundled_template(home):
    """The other half of the guard: a refuse-everything implementation must NOT pass. A bundled
    template still installs, activates, and lands the right topology on disk.

    DELIBERATE BREAK: change the allowlist check to the unconditional `if True:` (i.e. refuse
    every template). `rc` becomes 2 and the profile is never created -> this test FAILS.
    Confirmed FAILING with the mutation, PASSING restored.
    """
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.topology import load_topology
    assert "personal" in _avail()                        # the fixture of the test itself

    rc = C.cmd_init(_Args("mine", template="personal"))

    assert rc == 0
    assert "mine" in P.list_profiles()
    assert P.read_active_profile() == "mine"             # init also moves the active pointer
    r = P.resolve_profile(explicit="mine")
    assert load_topology(r.topology_path).vertical == \
        load_topology("topologies/personal.yaml").vertical


def test_cli_init_absolute_template_name_is_refused(home, tmp_path):
    """`os.path.join(dir, "/abs/path.yaml")` lets an ABSOLUTE name win outright — the traversal's
    simpler sibling. Same allowlist, same refusal.

    DELIBERATE BREAK: same as the traversal test (delete the allowlist check). `cmd_init` then
    returns 0 and creates `absolute` from the rogue file -> FAILS. Confirmed FAILING with the
    mutation, PASSING restored.
    """
    import canongraph.cli as C
    from canongraph import profile as P
    secret = tmp_path / "abs-secrets.yaml"
    secret.write_text("vertical: stolen\nentity_types: []\nrelationship_types: []\n")
    abs_name = str(tmp_path / "abs-secrets")
    assert os.path.join("topologies", f"{abs_name}.yaml") == f"{abs_name}.yaml"   # join loses dir

    assert C.cmd_init(_Args("absolute", template=abs_name)) == 2
    assert "absolute" not in P.list_profiles()


def test_cli_init_from_spec_path_is_unchanged(home, tmp_path):
    """STANDING RULE 4 — do not widen the fix. `--from-spec` takes an arbitrary path BY DESIGN
    (the user typed it); the new allowlist must not touch it.

    DELIBERATE BREAK: move the allowlist check above the `if args.from_spec:` branch so it also
    gates `from_spec`. `rc` becomes 2 and `spec` is never created -> FAILS. Confirmed FAILING
    with the mutation, PASSING restored.
    """
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.topology import load_topology
    spec = tmp_path / "hand-written.yaml"
    spec.write_text(open("topologies/personal.yaml", encoding="utf-8").read())

    assert C.cmd_init(_Args("spec", from_spec=str(spec))) == 0
    assert "spec" in P.list_profiles()
    assert load_topology(P.resolve_profile(explicit="spec").topology_path).vertical == \
        load_topology(str(spec)).vertical


def test_cli_init_no_template_still_gets_the_starter(home):
    """STANDING RULE 4 — the no-template path (generic starter topology) is untouched.

    DELIBERATE BREAK: drop the `elif` and run the allowlist check unconditionally, so
    `args.template is None` fails the membership test. `rc` becomes 2 -> FAILS. Confirmed
    FAILING with the mutation, PASSING restored.
    """
    import canongraph.cli as C
    from canongraph import profile as P
    assert C.cmd_init(_Args("plain")) == 0
    assert "plain" in P.list_profiles()


# ── the cwd is NOT a template source (gate 2, follow-up to F-13) ──────────────────────────────

def test_the_current_directory_is_not_a_template_source(tmp_path, monkeypatch):
    """`_available_templates()` is the allowlist ALL THREE surfaces share — `init --template`, the
    manifest path, and the MCP `create_profile`. While the cwd was in `_template_dirs()`, that
    allowlist contained whatever a `topologies/` directory in the current working directory held,
    so running a command inside a downloaded repo or a shared folder let someone else's file become
    an installable template. The assistant resolves templates through the same function.

    DELIBERATE-BREAK (applied, failed, restored): re-adding
    `os.path.join(os.getcwd(), "topologies")` to `_template_dirs()` makes 'rogue' appear in
    `_available_templates()` and fails this with
    "a topologies/ dir in the cwd is being treated as a template source".
    """
    import canongraph.cli as C

    planted = tmp_path / "topologies"
    planted.mkdir()
    (planted / "rogue.yaml").write_text(
        "vertical: rogue\nentity_types: []\nrelationship_types: []\n")
    monkeypatch.chdir(tmp_path)

    assert str(planted) not in C._template_dirs(), (
        "a topologies/ dir in the cwd is being treated as a template source")
    assert "rogue" not in set(C._available_templates()), (
        "a template planted in the cwd reached the shared allowlist")


def test_a_dev_checkout_still_finds_its_own_templates_from_anywhere(tmp_path, monkeypatch):
    """The other direction, and the reason this could be deleted outright rather than put behind a
    flag: the surviving entry is derived from __file__, not from where you are standing."""
    import canongraph.cli as C

    from_repo = set(C._available_templates())
    monkeypatch.chdir(tmp_path)
    from_elsewhere = set(C._available_templates())

    assert from_repo == from_elsewhere, "template resolution now depends on the cwd"
    assert "personal" in from_elsewhere, f"the bundled templates went missing: {from_elsewhere}"
