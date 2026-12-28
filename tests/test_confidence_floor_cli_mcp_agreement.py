"""Tier 1 #5 FIX 2: CLI/MCP confidence-floor split-brain.

Before this fix, canongraph/cli.py's ~14 apply_incremental()/rebuild_from_log() call sites passed
NO floor, so they fell back to the env-only default_confidence_floor() (0.35) -- silently IGNORING
a profile's `capture.demote_floor`. server.py's MCP call sites, by contrast, already threaded the
fully profile<env-resolved floor via _demote_floor(). On a profile with a custom demote_floor, a
CLI write/rebuild and an MCP write/rebuild of the SAME profile could therefore materialize
DIFFERENT property values depending on which path last touched a fact.

cli._cli_demote_floor(r) now resolves the SAME profile<env precedence server.py's _demote_floor()
uses (profile.effective_capture_config), so both surfaces agree.
"""
import contextlib
import io

import pytest

import canongraph.cli as C
import canongraph.server as S
from canongraph import profile as P


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def work_profile(monkeypatch, tmp_path):
    """A NAMED embedded profile ("work") with a custom capture.demote_floor=0.6 -- so any
    materialization call that falls back to the env-only default (0.35) instead of the profile's
    floor is instantly detectable: a 0.5-confidence update sits strictly BETWEEN the two floors
    (>= 0.35, < 0.6), so which floor actually gets applied changes the materialized winner."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.write_capture_config(P.profile_dir("work"), {"demote_floor": 0.6})
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    with contextlib.suppress(Exception):
        log, graph = S._backend()
        log.close()
        graph.close()
    S._reset_backend()


def _sam(confidence, **props):
    ev = {"kind": "entity", "entity_type": "company", "entity_key": "Sam",
          "payload": {"properties": {"name": "Sam", **props}}}
    ev["confidence"] = confidence
    return ev


def test_cli_rebuild_honors_profile_demote_floor_matching_mcp(work_profile):
    """An MCP ingest (0.9 CTO -> 0.5 VP) on a profile whose capture.demote_floor=0.6 guards the
    0.5 update (0.5 < 0.6, so MCP keeps "CTO"). 0.5 is ABOVE the env-only default (0.35) though,
    so a CLI rebuild that ignored the profile's floor and fell back to 0.35 would let the 0.5
    "rumor" win instead ("VP") -- silently diverging from what MCP already materialized. After
    Fix 2, `canongraph rebuild` reproduces the SAME "CTO" value MCP holds."""
    S.ingest([_sam(0.9, role="CTO")])
    S.ingest([_sam(0.5, role="VP")])   # below the profile's 0.6 floor -- guarded by MCP at write
    out = S.describe_entity("Sam")
    assert out["properties"]["role"] == "CTO"    # MCP materialized this with floor=0.6 (Part A)

    # A full CLI rebuild of the SAME profile from the SAME log -- must reproduce "CTO", not "VP".
    S._reset_backend()   # the CLI opens its own backend against the same on-disk profile
    code, cli_out = _run(["--profile", "work", "rebuild"])
    assert code == 0

    S._reset_backend()
    rebuilt = S.describe_entity("Sam")
    assert rebuilt["properties"]["role"] == "CTO"    # CLI rebuild agrees with MCP (Fix 2)


def test_cli_demote_floor_helper_matches_server_demote_floor(work_profile):
    """cli._cli_demote_floor(r) and server._demote_floor() must resolve to the EXACT same value
    for the same profile -- the ONE precedence resolver, not two independently-drifting copies."""
    from canongraph.profile import resolve_profile
    r = resolve_profile(explicit="work")
    assert C._cli_demote_floor(r) == 0.6
    assert S._demote_floor() == 0.6
    assert C._cli_demote_floor(r) == S._demote_floor()


def test_cli_demote_floor_no_profile_config_stays_default_035(monkeypatch, tmp_path):
    """No-default-change guarantee: a profile with NO capture.demote_floor and no env override
    still resolves to exactly 0.35 through the CLI helper -- unchanged from before Fix 2."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    P.create_profile("plain", topology_src="topologies/buyout-pe.yaml")
    from canongraph.profile import resolve_profile
    r = resolve_profile(explicit="plain")
    assert C._cli_demote_floor(r) == 0.35


# ── Tier 1 #5 FIX 4: an explicit `== floor` boundary is treated as TRUSTED, both directions ────

def test_fold_entity_properties_boundary_equal_to_floor_both_directions():
    """A value exactly AT the floor must be treated as TRUSTED in both roles fold_entity_properties
    plays: (1) a NEW write whose confidence == floor always wins (the `>=` in the write-side
    check), and (2) an EXISTING value whose confidence == floor is itself trusted enough to block
    a later below-floor update (the `>=` in the guard-side check). Pins today's `>=` semantics so
    a future accidental `>=` -> `>` refactor on EITHER side is caught."""
    from canongraph.backends.log_base import fold_entity_properties
    floor = 0.5

    # (1) New write AT the floor wins over an empty property.
    merged, conf = fold_entity_properties({}, {}, {"role": "CTO"}, 0.5, floor)
    assert merged["role"] == "CTO" and conf["role"] == 0.5

    # (2) An EXISTING value recorded AT the floor is trusted -- a later BELOW-floor write must be
    # guarded (rejected), not allowed to clobber it.
    merged2, conf2 = fold_entity_properties(
        {"role": "CTO"}, {"role": 0.5}, {"role": "VP"}, 0.49, floor)
    assert merged2["role"] == "CTO"          # guard held: 0.5 (== floor) counts as trusted
    assert conf2["role"] == 0.5              # confidence unchanged -- the below-floor write lost

    # Sanity: strictly below the floor on BOTH sides is NOT trusted -- a later below-floor write
    # against it is NOT guarded (the existing value is itself a guess).
    merged3, conf3 = fold_entity_properties(
        {"role": "CTO"}, {"role": 0.49}, {"role": "VP"}, 0.2, floor)
    assert merged3["role"] == "VP"           # no guard: the current value wasn't trusted either
