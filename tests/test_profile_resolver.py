import json
import os
import pytest
from canongraph import profile as P


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    # clear any ambient CG_* that would perturb resolution
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    return tmp_path / "cg"


def test_home_and_profile_dir(home):
    assert P.canongraph_home() == str(home)
    assert P.profile_dir("work") == os.path.join(str(home), "work")


def test_resolved_profile_is_frozen():
    rp = P.ResolvedProfile(name="x", root="/r", topology_path="/r/t.yaml",
                           data_dir="/r", backend="embedded", source="s", meta={})
    with pytest.raises(Exception):
        rp.name = "y"  # frozen dataclass


def test_profile_meta_round_trip(home):
    root = P.profile_dir("work")
    os.makedirs(root)
    assert P.read_profile_meta(root) == {}          # absent -> {}
    P.write_profile_meta(root, {"name": "work", "backend": "embedded"})
    assert P.read_profile_meta(root)["backend"] == "embedded"


def test_active_pointer(home):
    assert P.read_active_profile() is None            # no config yet
    P.set_active_profile("personal")
    assert P.read_active_profile() == "personal"


def test_create_profile_seeds_bundled_topology(home):
    root = P.create_profile("default")
    assert os.path.exists(os.path.join(root, "topology.yaml"))     # seeded from bundle
    meta = P.read_profile_meta(root)
    assert meta["name"] == "default"
    assert meta["backend"] == "embedded"
    assert meta["migration"]["status"] == "committed"


def test_create_profile_from_explicit_topology(home, tmp_path):
    src = tmp_path / "mine.yaml"
    src.write_text("vertical: t\nentities: []\nrelationships: []\n")
    root = P.create_profile("work", topology_src=str(src))
    assert "vertical: t" in open(os.path.join(root, "topology.yaml")).read()


def test_list_profiles(home):
    P.create_profile("default")
    P.create_profile("work")
    assert P.list_profiles() == ["default", "work"]


def test_resolve_default_autocreate(home):
    rp = P.resolve_profile()
    assert rp.name == "default"
    assert rp.source == "default-autocreate"
    assert rp.backend == "embedded"
    assert rp.data_dir == P.profile_dir("default")
    assert rp.topology_path == os.path.join(P.profile_dir("default"), "topology.yaml")
    assert os.path.exists(rp.topology_path)          # auto-created


def test_resolve_active_pointer(home):
    P.create_profile("personal")
    P.set_active_profile("personal")
    rp = P.resolve_profile()
    assert rp.name == "personal" and rp.source == "active-pointer"


def test_resolve_explicit_wins_over_active(home):
    P.create_profile("personal"); P.set_active_profile("personal")
    P.create_profile("work")
    rp = P.resolve_profile(explicit="work")
    assert rp.name == "work" and rp.source == "explicit-profile"


def test_resolve_explicit_missing_profile_errors(home):
    with pytest.raises(P.ProfileError, match="does not exist"):
        P.resolve_profile(explicit="nope")


def test_resolve_env_adhoc(home, tmp_path, monkeypatch):
    topo = tmp_path / "t.yaml"; topo.write_text("vertical: t\nentities: []\nrelationships: []\n")
    data = tmp_path / "d"
    monkeypatch.setenv("CG_TOPOLOGY", str(topo))
    monkeypatch.setenv("CG_DATA_DIR", str(data))
    rp = P.resolve_profile()
    assert rp.name == "adhoc" and rp.source == "env-adhoc"
    assert rp.topology_path == str(topo) and rp.data_dir == str(data)


def test_conflict_stale_data_dir_fails_closed(home, tmp_path, monkeypatch):
    P.create_profile("default")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "elsewhere"))
    with pytest.raises(P.ProfileConflict, match="CG_DATA_DIR"):
        P.resolve_profile()


def test_conflict_backend_mismatch_fails_closed(home, monkeypatch):
    P.create_profile("default")               # backend embedded
    monkeypatch.setenv("CG_BACKEND", "server")
    with pytest.raises(P.ProfileConflict, match="CG_BACKEND"):
        P.resolve_profile()


def test_conflict_allow_override_lets_env_win(home, tmp_path, monkeypatch):
    P.create_profile("default")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "elsewhere"))
    rp = P.resolve_profile(allow_env_override=True)
    assert rp.data_dir == str(tmp_path / "elsewhere")


def test_no_conflict_when_env_matches_profile(home, monkeypatch):
    root = P.create_profile("default")
    monkeypatch.setenv("CG_DATA_DIR", root)   # same as profile -> not a conflict
    rp = P.resolve_profile()
    assert rp.data_dir == root


def test_describe_resolution(home):
    d = P.describe_resolution()
    assert d["profile"] == "default"
    assert d["source"] == "default-autocreate"
    assert d["backend"] == "embedded"
    assert d["topology_path"].endswith("default/topology.yaml")
    assert set(d) == {"profile", "source", "backend", "topology_path", "data_dir"}


# --- Important 1: symlink false-positive conflicts -------------------------------------

def test_symlinked_data_dir_realpath_no_false_conflict(tmp_path, monkeypatch):
    """CG_DATA_DIR reaching the SAME on-disk profile dir through a symlinked path must not
    be treated as a conflict — abspath() doesn't resolve symlinks, realpath() does."""
    real_home = tmp_path / "real_home"
    real_home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(real_home))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    root = P.create_profile("default")

    link_home = tmp_path / "link_home"
    link_home.symlink_to(real_home)
    monkeypatch.setenv("CG_DATA_DIR", str(link_home / "default"))

    rp = P.resolve_profile()   # must NOT raise ProfileConflict
    assert rp.data_dir == root


# --- Important 2: named profile missing topology.yaml ----------------------------------

def test_resolve_named_profile_missing_topology_raises_friendly_error(home):
    """A profile dir that exists (e.g. from a crashed/partial init) but has no
    topology.yaml must raise the same friendly ProfileError as a missing dir, not a raw
    FileNotFoundError from deep inside topology loading."""
    root = P.profile_dir("broken")
    os.makedirs(root)   # dir exists, but no topology.yaml written
    with pytest.raises(P.ProfileError, match="broken"):
        P.resolve_profile(explicit="broken")


# --- Important 3: corrupt JSON -----------------------------------------------------------

def test_read_profile_meta_corrupt_json_raises_profile_error(home):
    root = P.profile_dir("work")
    os.makedirs(root)
    with open(os.path.join(root, "profile.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    with pytest.raises(P.ProfileError, match="profile.json"):
        P.read_profile_meta(root)


def test_read_active_profile_corrupt_json_raises_profile_error(home):
    os.makedirs(P.canongraph_home(), exist_ok=True)
    with open(os.path.join(P.canongraph_home(), "config.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    with pytest.raises(P.ProfileError, match="config.json"):
        P.read_active_profile()


def test_resolve_profile_corrupt_config_json_raises_profile_error(home):
    os.makedirs(P.canongraph_home(), exist_ok=True)
    with open(os.path.join(P.canongraph_home(), "config.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    with pytest.raises(P.ProfileError, match="config.json"):
        P.resolve_profile()


# --- Important 4: atomic writes -----------------------------------------------------------

def test_write_profile_meta_is_atomic_and_valid(home):
    root = P.profile_dir("work")
    P.write_profile_meta(root, {"name": "work", "backend": "embedded"})
    path = os.path.join(root, "profile.json")
    assert not os.path.exists(path + ".tmp")
    with open(path, encoding="utf-8") as f:
        assert json.load(f) == {"name": "work", "backend": "embedded"}


def test_set_active_profile_is_atomic_and_valid(home):
    P.set_active_profile("personal")
    path = P._config_path()
    assert not os.path.exists(path + ".tmp")
    with open(path, encoding="utf-8") as f:
        assert json.load(f) == {"active": "personal"}


# --- Minor 6: canongraph_home() doesn't normalize a relative CANONGRAPH_HOME -------------

def test_canongraph_home_normalizes_relative_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CANONGRAPH_HOME", "relhome")
    home_path = P.canongraph_home()
    assert os.path.isabs(home_path)
    assert home_path == os.path.realpath(str(tmp_path / "relhome"))


# --- Minor 7: corrupted-empty meta backend must not silently propagate -------------------

def test_resolve_profile_falls_back_to_embedded_when_meta_backend_is_empty(home, monkeypatch):
    """meta.get("backend", "embedded") only substitutes the default when the key is ABSENT.
    A corrupted profile.json with "backend": "" must still resolve to "embedded" rather than
    propagating an empty string that later blows up make_backend() with a confusing
    ValueError('unknown CG_BACKEND '')."""
    root = P.create_profile("work")
    P.write_profile_meta(root, {"name": "work", "backend": ""})
    monkeypatch.setenv("CG_BACKEND", "")   # ambient empty CG_BACKEND is silently-ignored-as-unset
    rp = P.resolve_profile(explicit="work")
    assert rp.backend == "embedded"


# --- L2: profile-name validation blocks path escape -------------------------------------

import stat


@pytest.mark.parametrize("bad", ["../evil", "..", ".", "a/b", "/abs", "..\\evil"])
def test_resolve_profile_rejects_path_escape_names(home, bad):
    # (An empty explicit means "unspecified" — it falls back to the active/default profile,
    # so it's intentionally not in this list.)
    with pytest.raises(P.ProfileError):
        P.resolve_profile(explicit=bad)


@pytest.mark.parametrize("bad", ["../evil", "..", ".", "sub/dir", "/abs"])
def test_create_profile_rejects_path_escape_names(home, bad):
    with pytest.raises(P.ProfileError):
        P.create_profile(bad)


@pytest.mark.parametrize("good", ["work", "default", "my.profile", "a_b-c", "v1.2"])
def test_normal_profile_names_still_work(home, good):
    root = P.create_profile(good)
    assert os.path.basename(root) == good


# --- M2: data-at-rest is owner-only (0o700 dirs / 0o600 files) --------------------------

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX-only file-mode assertions")


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@posix_only
def test_create_profile_secures_dirs_and_config_files(home):
    root = P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    assert _mode(P.canongraph_home()) == 0o700
    assert _mode(root) == 0o700
    assert _mode(os.path.join(P.canongraph_home(), "config.json")) == 0o600
    assert _mode(os.path.join(root, "profile.json")) == 0o600


@posix_only
def test_backend_secures_data_files(home):
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    root = P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    topo = load_topology(os.path.join(root, "topology.yaml"))
    log, graph = make_backend(topo, backend="embedded", data_dir=root)
    try:
        assert _mode(os.path.join(root, "log.sqlite")) == 0o600
    finally:
        log.close()
        graph.close()


# ── rename_profile ─────────────────────────────────────────────────────────────────────────

def test_rename_profile_moves_dir_and_updates_meta(home):
    root = P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    # a data file inside the profile must survive the move (position-independent on disk)
    with open(os.path.join(root, "log.sqlite"), "w") as f:
        f.write("data")
    P.rename_profile("old", "new")
    assert not os.path.isdir(P.profile_dir("old"))
    new_root = P.profile_dir("new")
    assert os.path.exists(os.path.join(new_root, "topology.yaml"))
    assert open(os.path.join(new_root, "log.sqlite")).read() == "data"
    assert P.read_profile_meta(new_root)["name"] == "new"          # cosmetic name rewritten
    assert P.list_profiles() == ["new"]


def test_rename_profile_repoints_active_pointer(home):
    P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("old")
    P.rename_profile("old", "new")
    assert P.read_active_profile() == "new"


def test_rename_profile_leaves_active_pointer_when_not_the_renamed_one(home):
    P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    P.create_profile("keepme", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("keepme")
    P.rename_profile("old", "new")
    assert P.read_active_profile() == "keepme"


@pytest.mark.parametrize("bad", ["default", "tutorial", "tutorial-2"])
def test_rename_profile_refuses_reserved_as_source_or_target(home, bad):
    P.create_profile("mine", topology_src="topologies/buyout-pe.yaml")
    with pytest.raises(P.ProfileError):
        P.rename_profile(bad, "whatever")           # reserved source
    with pytest.raises(P.ProfileError):
        P.rename_profile("mine", bad)               # reserved target


def test_rename_profile_refuses_missing_source(home):
    with pytest.raises(P.ProfileError):
        P.rename_profile("ghost", "new")


def test_rename_profile_refuses_existing_target(home):
    P.create_profile("a", topology_src="topologies/buyout-pe.yaml")
    P.create_profile("b", topology_src="topologies/buyout-pe.yaml")
    with pytest.raises(P.ProfileError):
        P.rename_profile("a", "b")
    assert os.path.isdir(P.profile_dir("a"))         # nothing moved


def test_rename_profile_refuses_noop(home):
    P.create_profile("a", topology_src="topologies/buyout-pe.yaml")
    with pytest.raises(P.ProfileError):
        P.rename_profile("a", "a")


# ── graph_in_use probe ─────────────────────────────────────────────────────────────────────

def test_graph_in_use_false_when_memory_never_opened(home):
    # Nobody has ever opened it, so nobody can be serving it — and probing must NOT create the
    # lock file (a probe that leaves a file behind would itself look like evidence of use).
    P.create_profile("fresh", topology_src="topologies/buyout-pe.yaml")
    r = P.resolve_read_profile("fresh")
    assert P.graph_in_use(r) is False
    assert not os.path.exists(os.path.join(r.data_dir, "engine.lock"))



@pytest.mark.skipif(os.name != "posix", reason="the engine lock is POSIX flock")
def test_graph_in_use_true_while_another_process_serves_it_and_false_after(home, tmp_path):
    """The job Kùzu's file lock used to do as a side effect, now done on purpose by
    canongraph/engine_lock.py. DELIBERATE-BREAK (applied, failed, restored): `hold()` taking no
    flock — the probe reported a live server's memory as free."""
    from tests._memory_holder import hold_memory
    P.create_profile("held", topology_src="topologies/buyout-pe.yaml")
    r = P.resolve_read_profile("held")
    with hold_memory(r.topology_path, r.data_dir, tmp_path):
        assert P.graph_in_use(r) is True
    assert P.graph_in_use(r) is False


def test_graph_in_use_never_reports_this_process_as_the_holder(home):
    # Same-process semantics match Kùzu's: callers drop their own handles first (delete/rename
    # call _reset_backend), and a probe must not mistake the caller for "another server".
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    P.create_profile("mine", topology_src="topologies/buyout-pe.yaml")
    r = P.resolve_read_profile("mine")
    log, graph = make_backend(load_topology(r.topology_path), backend="embedded",
                              data_dir=r.data_dir)
    try:
        assert P.graph_in_use(r) is False
    finally:
        graph.close(); log.close()


def test_rename_profile_rolls_back_active_pointer_on_move_failure(home, monkeypatch):
    # If the destructive move fails after the active pointer was repointed to `new`, the pointer is
    # restored to `old` (still on disk) and a clean ProfileError is raised — no dangling pointer.
    P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("old")
    monkeypatch.setattr(os, "rename",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(P.ProfileError):
        P.rename_profile("old", "new")
    assert P.read_active_profile() == "old"                      # pointer restored
    assert os.path.isdir(P.profile_dir("old"))                    # old still present
    assert not os.path.exists(P.profile_dir("new"))


def test_rename_profile_succeeds_despite_corrupt_dest_profile_json(home):
    # The move is done; the cosmetic profile.json rewrite is advisory. A corrupt destination
    # profile.json (read_profile_meta raises ProfileError, not OSError) must NOT be reported as a
    # failed rename to callers.
    root = P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    with open(os.path.join(root, "profile.json"), "w") as f:
        f.write("{not valid json")
    P.rename_profile("old", "new")                               # must not raise
    assert P.list_profiles() == ["new"]
    assert not os.path.isdir(P.profile_dir("old"))
