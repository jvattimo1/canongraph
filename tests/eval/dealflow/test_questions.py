"""The committed question file is exactly what the world produces (gold from the world, frozen split)."""
from __future__ import annotations

import collections
import os

import yaml

from tests.eval.dealflow import questions as Q
from tests.eval.dealflow.render import plan
from tests.eval.dealflow.world import load_spec, load_world


def test_questions_file_is_current_and_split():
    world = load_world()
    qs = Q.build(world, plan(world, load_spec()))
    Q.assign_split(qs)
    with open(Q.OUT, encoding="utf-8") as f:
        frozen = yaml.safe_load(f)
    assert yaml.safe_load(yaml.safe_dump(qs, sort_keys=False)) == frozen, "regenerate: python -m tests.eval.dealflow.questions"
    assert 55 <= len(frozen) <= 70
    split = collections.Counter(q["split"] for q in frozen)
    assert abs(split["dev"] - split["test"]) <= 4
    for q in frozen:
        assert q["citations"] and q["kind"] in ("population", "similar_named", "list_all", "conflict")
        if q["answer_type"] == "set":
            assert q["set"]["items"], q["id"]
