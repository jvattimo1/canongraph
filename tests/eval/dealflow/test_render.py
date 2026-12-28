"""Audit of the render plan: every gold fact has a carrier; no document states a false fact except the
planned CRM contradictions (honesty rules 1 and 2)."""
from __future__ import annotations

import collections

import pytest

from tests.eval.dealflow import lexicon as L
from tests.eval.dealflow import render as R
from tests.eval.dealflow.denylist import Deny
from tests.eval.dealflow.world import load_spec, load_world


@pytest.fixture(scope="module")
def ctx():
    w = load_world()
    return w, R.plan(w, load_spec())


def _stated(docs, field):
    out = collections.defaultdict(set)
    for d in docs:
        for f in d.facts:
            if f[1] == field:
                out[f[0]].add(f[2])
    return out


def test_plan_is_deterministic(ctx):
    w, docs = ctx
    again = R.plan(w, load_spec())
    assert [(d.path, d.text) for d in docs] == [(d.path, d.text) for d in again]


def test_corpus_size_and_mix(ctx):
    _, docs = ctx
    assert 900 <= len(docs) <= 1200
    kinds = collections.Counter(d.kind for d in docs)
    for k in ("banker_email", "teaser", "pass_email", "weekly_notes", "ic_memo", "crm_export", "calendar",
              "coverage_list", "announcement"):
        assert kinds[k] > 0, k
    assert len({d.path for d in docs}) == len(docs)


def test_every_gold_fact_has_a_carrier(ctx):
    w, docs = ctx
    bankers, subs = _stated(docs, "banker"), _stated(docs, "subsector")
    outcomes, reasons = _stated(docs, "outcome"), _stated(docs, "reason")
    for d in w["deals"]:
        assert set(d["bankers"]) <= bankers[d["id"]], d["id"]
        assert d["subsector"] in subs[d["id"]], d["id"]
        if d["outcome"] != "active":
            assert d["outcome"] in outcomes[d["id"]], d["id"]
        assert set(d["reasons"]) <= reasons[d["id"]], d["id"]
        if d["reshow_of"]:
            assert d["reshow_of"] in _stated(docs, "reshow_of")[d["id"]]


def test_no_false_facts_outside_planned_contradictions(ctx):
    w, docs = ctx
    deal = {d["id"]: d for d in w["deals"]}
    contra = {(c["deal"], c["field"]) for c in w["noise"]["contradictions"]}
    for doc in docs:
        for did, field, val in doc.facts:
            if did not in deal:
                continue
            d = deal[did]
            if field == "banker":
                assert val in d["bankers"], (doc.id, did)
            elif field == "crm_banker":
                assert val in d["bankers"] or (did, "source_banker") in contra, (doc.id, did)
            elif field == "subsector":
                assert val == d["subsector"], (doc.id, did)
            elif field == "outcome":
                assert val == d["outcome"], (doc.id, did)
            elif field == "reason":
                assert val in d["reasons"], (doc.id, did)
            elif field == "risk":
                assert val in L.REASONS, (doc.id, did)
            elif field in ("company", "codename", "received", "decision_date", "winner"):
                assert val == {"decision_date": d["decision_date"]}.get(field, d.get(field)), (doc.id, did, field)
            elif field in ("nda", "mgmt_meeting", "ioi", "ic"):
                assert d["stages"].get(field) == val, (doc.id, did, field)


def test_planned_contradictions_are_rendered(ctx):
    w, docs = ctx
    crm = next(d for d in docs if d.id == "crm-final-xlsx")
    names = {r[0]: r for r in crm.rows[1:]}
    deal = {d["id"]: d for d in w["deals"]}
    for c in w["noise"]["contradictions"]:
        d = deal[c["deal"]]
        assert d["codename"] in names, c
        row = names[d["codename"]]
        if c["field"] == "sector":
            assert row[2] == c["crm_value"] and L.LABEL_TO_SECTOR[row[2]] != d["sector"]
            assert any(x.kind == "teaser" and (did := x.facts[0][0]) == d["id"] for x in docs)
        if c["field"] == "status":
            assert row[7] == "Active"


def test_templates_are_clean_of_real_data(ctx):
    _, docs = ctx
    deny = Deny.from_env()
    if not deny.active:
        pytest.skip("DEALFLOW_DENYLIST not set")
    bad = {}
    for d in docs:
        txt = d.text + "\n".join(",".join(str(x) for x in r) for r in (d.rows or []))
        h = deny.hits(txt)
        if h:
            bad[d.id] = h
    assert not bad, f"{len(bad)} documents hit the denylist"
