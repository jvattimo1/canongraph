"""The suite must never be able to reach the developer's real memories.

`profile.canongraph_home()` falls back to `~/.canongraph` when CANONGRAPH_HOME is unset, so a test that
touches the profile layer without setting it operates on real user data — creating, renaming, or
DELETING actual profiles. The autouse `_isolate_canongraph_home` fixture in conftest.py points
every test at a throwaway home so that forgetting is no longer dangerous.

These tests guard that fixture. They are cheap, and they fail loudly if someone removes it or
narrows its scope — which is the point: the protection is worthless if it can be deleted without
anything noticing.
"""
import os
from pathlib import Path

from canongraph import profile as P


def test_home_is_not_the_real_user_home():
    """The headline invariant: whatever this test sees as 'home', it is NOT ~/.canongraph."""
    real = Path("~/.canongraph").expanduser().resolve()
    assert Path(P.canongraph_home()).resolve() != real


def test_home_env_var_is_set_for_every_test():
    """Set, not merely different — an unset var means the next test to touch profiles silently
    falls back to the real home."""
    assert os.environ.get("CANONGRAPH_HOME")


def test_creating_a_profile_lands_in_the_throwaway_home():
    """End to end: the isolation has to hold through an actual profile write, not just the env
    var. This is the operation that would otherwise litter (or clobber) real memories."""
    P.create_profile("isolation-probe", topology_src="topologies/personal.yaml")
    root = Path(P.canongraph_home()) / "isolation-probe"
    assert root.is_dir()
    assert not (Path("~/.canongraph/isolation-probe").expanduser()).exists()


def test_each_test_gets_its_own_home(tmp_path):
    """Per-test homes, not one shared sandbox: a profile created by another test must not be
    visible here, or tests leak state into each other through the registry."""
    assert not (Path(P.canongraph_home()) / "isolation-probe").exists()
