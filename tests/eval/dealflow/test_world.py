"""Invariants of the frozen deal-flow world (honesty rule 1: the world is the truth)."""
from __future__ import annotations

import json
import os

import pytest

from tests.eval.dealflow import lexicon as L
from tests.eval.dealflow import names as N
from tests.eval.dealflow.denylist import Deny
from tests.eval.dealflow.gold import Gold
from tests.eval.dealflow.world import STAGES, WORLD_JSON, build_world, firm_of, load_spec, load_world


@pytest.fixture(scope="module")
def world():
    return load_world()


def test_frozen_world_matches_generator(world):
    rebuilt = json.loads(json.dumps(build_world(load_spec()), sort_keys=True, default=sorted))
    assert rebuilt == world, "world.json is stale: regenerate with python -m tests.eval.dealflow.world"


def test_sizes(world):
    spec = load_spec()
    assert len(world["deals"]) == spec["world"]["deals"] + spec["world"]["reshows"]
    assert len(world["firms"]) == len(L.FIRMS) >= 40
    assert len(world["bankers"]) >= 110
    assert len(world["moves"]) == spec["world"]["banker_movers"]


def test_source_banker_was_at_the_credited_firm(world):
    g = Gold(world)
    for d in world["deals"]:
        firms = [firm_of(g.banker[b], d["received"]) for b in d["bankers"]]
        assert list(dict.fromkeys(firms)) == d["firms"], d["id"]


def test_stage_dates_ordered_and_decisions_consistent(world):
    for d in world["deals"]:
        dates = [d["stages"][s] for s in STAGES if s in d["stages"]]
        assert dates == sorted(dates), d["id"]
        assert d["stage_reached"] == [s for s in STAGES if s in d["stages"]][-1]
        if d["outcome"] == "active":
            assert d["decision_date"] is None and not d["reasons"]
        else:
            assert d["decision_date"] >= dates[-1]
        if d["outcome"] == "won":
            assert d["stage_reached"] == "ic" and not d["reasons"]
        if d["outcome"] == "lost":
            assert d["winner"] and d["reasons"] in (["outbid"], ["lost_strategic"])


def test_reshows_link_both_ways_and_change_banker(world):
    g = Gold(world)
    re = [d for d in world["deals"] if d["reshow_of"]]
    assert len(re) == load_spec()["world"]["reshows"]
    for d in re:
        o = g.deal[d["reshow_of"]]
        assert o["reshown_as"] == d["id"] and o["company"] == d["company"]
        assert not set(o["bankers"]) & set(d["bankers"]) and not set(o["firms"]) & set(d["firms"])
        assert d["received"] > o["decision_date"]


def test_planted_similar_names_are_distinct_people(world):
    names = [b["name"] for b in world["bankers"]]
    for a, b in L.SIMILAR_PAIRS:
        assert f"{a[0]} {a[1]}" in names and f"{b[0]} {b[1]}" in names
    assert len(names) == len(set(names))


def test_moves_to_target_firm(world):
    g = Gold(world)
    target = next(f["id"] for f in world["firms"] if f["name"] == L.FIRMS[L.MOVE_TARGET][0])
    assert sum(1 for m in world["moves"] if m["to_firm"] == target) == 3


def test_contradictions_point_at_present_crm_rows(world):
    crm = world["noise"]["crm"]
    for c in world["noise"]["contradictions"]:
        assert crm[c["deal"]]["present"]
    fields = {c["field"] for c in world["noise"]["contradictions"]}
    assert {"status", "sector", "pass_reason", "source_banker"} <= fields


def test_invented_names_avoid_real_vocabulary(world):
    """No invented token is an ordinary word; with the private denylist present, nothing in the world hits it."""
    words = N.dictionary()
    frozen = N.load()
    if words:
        for k in ("surnames", "firm_words", "fund", "sponsors", "strategics", "company_stems", "codenames"):
            assert not [t for t in frozen[k] if t.casefold() in words], k
    deny = Deny.from_env()
    if not deny.active:
        pytest.skip("DEALFLOW_DENYLIST not set: real-data check runs only on the coordinator's machine")
    with open(WORLD_JSON, encoding="utf-8") as f:
        assert deny.hits(f.read()) == []
