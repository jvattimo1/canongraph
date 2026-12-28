"""P6 review CRITICAL fix — demote/promote floor symmetry (restores the P4 invariant).

P6 moved capture config into profile.json with `profile.effective_capture_config`, but wired its
`demote_floor` into only the auto-PROMOTE side (`server._demote_floor()`). The auto-DEMOTE side
(`prune.PrunePolicy.resolve`, and the SessionEnd hook's bash-hardcoded `${CANONGRAPH_DEMOTE_FLOOR:-
0.35}`) never consulted it, so a profile-only `capture.demote_floor` override made the
promotion floor and the demotion floor two DIFFERENT numbers for the same fact -- breaking the P4
ratchet invariant (a fact re-asserted between the two floors would be wrongly promoted, or a
lowered floor could resurrect a still-unconfident fact).

These tests assert `S._demote_floor()` (promote side) and the floor `prune.PrunePolicy.resolve`
uses (demote side) are the SAME NUMBER for the same profile+env in every configuration, and that
the reproduced scenario (demote at the effective floor, re-assert below vs. at/above it) is now
internally consistent.
"""
import os
import shutil
import tempfile

import pytest

import canongraph.server as S
from canongraph import profile as P
from canongraph import prune as _prune


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
                "CANONGRAPH_LOCK_MEMORIES", "CG_PRUNE_MIN_CONFIDENCE", "CANONGRAPH_DEMOTE_FLOOR"):
        monkeypatch.delenv(var, raising=False)
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield str(tmp_path)
    S._reset_backend()


def _demote_side_floor(env=None):
    """The floor `PrunePolicy.resolve` (the demote side) would use RIGHT NOW for the active
    profile -- mirrors EXACTLY how `prune_preview`/`_prune_apply` resolve it in server.py,
    including the ``_prune_profile_meta`` freshness fix (a same-process `configure_capture` write
    isn't reflected in the cached ``r.meta`` until the next profile resolve, so this refreshes
    just the ``capture`` key from disk, exactly like production does)."""
    r = S._resolved()
    policy = _prune.PrunePolicy.resolve(S._topo(), profile_meta=S._prune_profile_meta(r),
                                        env=os.environ if env is None else env)
    return policy.min_confidence


# ── floor symmetry across every configuration ───────────────────────────────────────────────────

def test_no_config_floor_is_035_on_both_sides(home):
    assert S._demote_floor() == 0.35
    assert _demote_side_floor() == 0.35


def test_profile_only_floor_matches_on_both_sides(home):
    S.configure_capture(demote_floor=0.6)
    assert S._demote_floor() == 0.6
    assert _demote_side_floor() == 0.6


def test_profile_lowered_floor_matches_on_both_sides(home):
    """The direction the pre-fix suite was missing: LOWERING the floor via the profile (not just
    raising it) must also stay symmetric."""
    S.configure_capture(demote_floor=0.25)
    assert S._demote_floor() == 0.25
    assert _demote_side_floor() == 0.25


def test_env_override_wins_on_both_sides_over_a_profile_value(home, monkeypatch):
    S.configure_capture(demote_floor=0.25)
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.9")
    assert S._demote_floor() == 0.9
    assert _demote_side_floor() == 0.9


def test_legacy_env_alias_wins_on_both_sides(home, monkeypatch):
    """The legacy CANONGRAPH_DEMOTE_FLOOR alias (still supported for back-compat) must resolve
    identically on both sides too, not just CG_PRUNE_MIN_CONFIDENCE."""
    S.configure_capture(demote_floor=0.25)
    monkeypatch.setenv("CANONGRAPH_DEMOTE_FLOOR", "0.55")
    assert S._demote_floor() == 0.55
    assert _demote_side_floor() == 0.55


# ── the reproduced scenario, now consistent end-to-end ───────────────────────────────────────────

def test_repro_lowered_profile_floor_reassert_below_stays_demoted_at_or_above_promotes(home):
    """The CRITICAL bug's exact repro (P6 review), now fixed: `configure_capture(demote_floor=0.25)`
    (profile-only, NO env, NO explicit --min-confidence flag anywhere) -- a fact demoted under this
    profile stays demoted when re-asserted BELOW 0.25, and promotes when re-asserted AT/ABOVE it,
    because `S.prune()` (demote) and `S.ingest()`'s auto-promotion (promote) now resolve the SAME
    0.25 floor from the SAME profile config."""
    S.configure_capture(demote_floor=0.25)

    # Demote purely via the profile's floor -- NO --min-confidence / CG_PRUNE_MIN_CONFIDENCE at all.
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
              "payload": {"properties": {"name": "Acme"}}, "confidence": 0.2}])
    demoted = S.prune()
    assert demoted["demoted"] >= 1
    assert S.describe_entity("Acme")["demoted"] is True

    # Re-assert BELOW the effective floor (0.2 < 0.25) -> must stay demoted.
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
              "payload": {"properties": {"name": "Acme"}}, "confidence": 0.2}])
    assert S.describe_entity("Acme")["demoted"] is True

    # Re-assert AT the effective floor (0.3 >= 0.25) -> now a LEGITIMATE promote (0.3 would have
    # been WRONGLY promoted under the old bug too, but only by accident against a mismatched
    # demote floor of 0.35; here both sides agree it's 0.25, so this promotion is correct).
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
              "payload": {"properties": {"name": "Acme"}}, "confidence": 0.3}])
    assert S.describe_entity("Acme")["demoted"] is False


def test_repro_raised_profile_floor_blocks_reassert_that_would_have_cleared_the_old_default(home):
    """The other direction: RAISING the profile floor above the old hardcoded 0.35 must also block
    a reassertion that would have cleared the stale default -- demote and promote agree at 0.6."""
    S.configure_capture(demote_floor=0.6)

    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Beta",
              "payload": {"properties": {"name": "Beta"}}, "confidence": 0.2}])
    assert S.prune()["demoted"] >= 1
    assert S.describe_entity("Beta")["demoted"] is True

    # 0.4 clears the OLD bare 0.35 default but not the profile's 0.6 -> must stay demoted.
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Beta",
              "payload": {"properties": {"name": "Beta"}}, "confidence": 0.4}])
    assert S.describe_entity("Beta")["demoted"] is True

    # 0.65 clears the profile floor -> promotes.
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Beta",
              "payload": {"properties": {"name": "Beta"}}, "confidence": 0.65}])
    assert S.describe_entity("Beta")["demoted"] is False
