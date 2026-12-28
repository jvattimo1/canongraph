"""cg32 — review volume: zero-value findings set aside, restatements recorded as corroboration,
table strata that earn autonomy faster, Needs you grouped, and the agent reviewer (review_batch /
review_decide) with its audit loop. Fictional names only.

Every guard below names the mutation that was applied, seen to fail, and reverted
(DELIBERATE-BREAK)."""
import json

import pytest
from starlette.testclient import TestClient

from tests.autonomy_fixtures import mem  # noqa: F401

DOC = ("Harbor Analytics hired Maya Okonkwo as Chief Financial Officer. The roadmap mentions "
       "synergy plans and the widget team. Cortland Freight supplies Harbor Analytics.")
DOC2 = ("Kestrel Growth Partners reviewed the synergy plans with Harbor Analytics in March. "
        "HARBOR ANALYTICS is the buyer.")


def _chunk(S, source):
    rows = S._store().query("SELECT chunk_id, doc_id FROM document_chunk WHERE doc_id = ?",
                            (source,))
    return rows[0]


def _ev(S, source, surface, text):
    c = _chunk(S, source)
    i = text.index(surface)
    return [{"doc_id": c["doc_id"], "chunk_id": c["chunk_id"], "char_start": i,
             "char_end": i + len(surface)}]


def _ent(S, source, text, name, etype="organization", score=0.6, extractor="gliner2",
         props=None, signals=None):
    return {"change": {"kind": "entity", "entity_type": etype, "entity_key": name,
                       "properties": {"name": name, **(props or {})}},
            "evidence": _ev(S, source, name, text), "score": score,
            "extra": {"signals": {"extractor": extractor, **(signals or {})}}}


def _rel(S, source, text, rk, ft, fk, tt, tk, extractor="gliner2"):
    c = _chunk(S, source)
    return {"change": {"kind": "relationship", "rel_key": rk, "from_type": ft, "from_key": fk,
                       "to_type": tt, "to_key": tk},
            "evidence": [{"doc_id": c["doc_id"], "chunk_id": c["chunk_id"], "char_start": 0,
                          "char_end": min(len(text), 60)}],
            "score": 0.7, "extra": {"signals": {"extractor": extractor}}}


def _pid(S, name=None, rel=None):
    for p in S._store().proposals(status=None, limit=10000):
        c = p["change"]
        if name and c.get("kind") == "entity" and c.get("entity_key") == name:
            return p["proposal_id"]
        if rel and c.get("kind") == "relationship" and (c.get("from_key"), c.get("to_key")) == rel:
            return p["proposal_id"]
    raise AssertionError(f"no proposal for {name or rel}")


def _status(S, pid):
    return S._store().proposal(pid)["status"]


@pytest.fixture()
def queue(mem, monkeypatch):
    """A memory with one document and a hand-made queue: a common-noun one-off, a confident
    proper name, a relationship to a role noun that was never filed, and a real relationship."""
    S = mem
    monkeypatch.setenv("CG_SPOTTER", "off")
    # cg34's endpoint policy (tests/test_cg34_endpoints.py) changes what an edge may wait on;
    # these tests pin cg32's set-aside semantics on their own
    monkeypatch.setenv("CG_ENDPOINT_POLICY", "off")
    # cg80's `not_stated` rule (tests/test_cg80_core.py) also sets aside what the quote does not
    # clearly state; these tests pin cg32's zero-value semantics on their own
    monkeypatch.setenv("CG_SET_ASIDE_UNCLEAR", "off")
    S.ingest_document("a.md", DOC, source="a.md")
    items = [_ent(S, "a.md", DOC, "synergy plans"),
             _ent(S, "a.md", DOC, "Harbor Analytics", score=0.99),
             _ent(S, "a.md", DOC, "Cortland Freight", score=0.99),
             _rel(S, "a.md", DOC, "works_at", "person", "widget team", "organization",
                  "Harbor Analytics"),
             _rel(S, "a.md", DOC, "supplier_of", "organization", "Cortland Freight",
                  "organization", "Harbor Analytics")]
    r = S._propose_batch("document_extraction", items)
    assert r["first_error"] is None, r
    return S


# ══ 1. set aside ═════════════════════════════════════════════════════════════════════════════

def test_zero_value_findings_are_set_aside_and_stay_findable(queue):
    """A common noun mentioned once with nothing said about it, and a relationship whose endpoint
    was never filed, leave Needs you — status `set_aside`, counted in the status facet, listed
    under the Set aside filter with the reason. The confident proper name and the relationship
    between two filed names stay.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `looks_like_a_name … low_salience`
    guard in volume.plan_set_aside — "Harbor Analytics" (score 0.99, two words) was set aside
    and the second assert failed."""
    S = queue
    from canongraph.autonomy import volume
    rep = volume.review_volume_pass(S)
    assert rep["set_aside"]["set_aside"] == 2, rep
    assert _status(S, _pid(S, "synergy plans")) == "set_aside"
    assert _status(S, _pid(S, "Harbor Analytics")) == "pending"
    assert _status(S, _pid(S, rel=("widget team", "Harbor Analytics"))) == "set_aside"
    assert _status(S, _pid(S, rel=("Cortland Freight", "Harbor Analytics"))) == "pending"
    c = TestClient(S.build_rest_app())
    body = c.get("/v1/proposals?status=pending&facets=1&limit=50").json()
    assert body["facets"]["status"]["set_aside"] == 2
    aside = c.get("/v1/proposals?status=set_aside&facets=1&limit=50").json()["proposals"]
    assert {r["set_aside"]["code"] for r in aside} == {"one_off", "endpoint_never_filed"}
    assert all("needs_you" not in r for r in aside)
    # the pass is idempotent
    assert volume.set_aside_pass(S)["set_aside"] == 0


def test_set_aside_survives_a_rebuild(queue):
    """The status is a projection of the log: replaying it lands on the same rows.

    DELIBERATE-BREAK: registering `proposal_set_aside` with materializes=False / apply=None —
    the status was set at append (nothing) and the first assert failed."""
    S = queue
    from canongraph.autonomy import volume
    volume.set_aside_pass(S)
    before = {p["proposal_id"]: p["status"] for p in S._store().proposals(status=None,
                                                                         limit=1000)}
    assert "set_aside" in before.values()
    S._projector().rebuild_from_log(floor=S._demote_floor())
    after = {p["proposal_id"]: p["status"] for p in S._store().proposals(status=None,
                                                                        limit=1000)}
    assert before == after


def test_a_set_aside_finding_comes_back_when_it_earns_a_place(queue):
    """A second passage naming it (another document) brings it back to Needs you — the policy's
    own restore, in the next pass's activity entry."""
    S = queue
    from canongraph.autonomy import volume
    volume.set_aside_pass(S)
    pid = _pid(S, "synergy plans")
    assert _status(S, pid) == "set_aside"
    S.ingest_document("b.md", DOC2, source="b.md")
    S._propose_batch("document_extraction", [_ent(S, "b.md", DOC2, "synergy plans",
                                                  etype="project")])
    rep = volume.set_aside_pass(S)
    assert rep["restored"] >= 1 and _status(S, pid) == "pending", rep
    entries = TestClient(S.build_rest_app()).get("/v1/activity").json()["entries"]
    e = next(e for e in entries if e["kind"] == "set_aside" and e["counts"]["restored"])
    assert "back in Needs you" in e["title"]


def test_undo_restores_and_pins_and_the_switch_turns_it_off(queue):
    """Undo of the pass brings every finding back, PINNED — the next pass never sets them aside
    again (a person's undo is never overridden). Turning the switch off restores the rest and
    stops the pass.

    DELIBERATE-BREAK: `plan_set_aside` ignoring `fold.pinned` — the re-run set the undone
    findings aside again and the third assert failed."""
    S = queue
    from canongraph.autonomy import volume
    rep = volume.set_aside_pass(S)
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/activity/undo", json={"group_id": rep["group_id"]})
    assert r.status_code == 200 and r.json()["undone"] == 2, r.text
    assert _status(S, _pid(S, "synergy plans")) == "pending"
    assert volume.set_aside_pass(S)["set_aside"] == 0
    feed = c.get("/v1/activity").json()["entries"]
    assert any(e["title"].startswith("Undid: Set aside 2") for e in feed)
    # the memory switch (admin) — on a fresh queue item
    S.ingest_document("c.md", "The cost base grew.", source="c.md")
    S._propose_batch("document_extraction", [_ent(S, "c.md", "The cost base grew.",
                                                  "cost base")])
    assert volume.set_aside_pass(S)["set_aside"] == 1
    r = c.post("/v1/autonomy", json={"set_aside": "off"})
    assert r.status_code == 200, r.text
    assert r.json()["volume"]["set_aside"]["enabled"] is False
    assert _status(S, _pid(S, "cost base")) == "pending"
    assert volume.set_aside_pass(S).get("skipped")


def test_a_set_aside_row_is_still_decidable(queue):
    """Accept and reject work on a set-aside row exactly as on a pending one.

    DELIBERATE-BREAK: `_UNDECIDED = ("pending",)` in server.py — the accept came back
    already_resolved and the assert failed."""
    S = queue
    from canongraph.autonomy import volume
    volume.set_aside_pass(S)
    pid = _pid(S, "synergy plans")
    r = S.reject_proposal(pid, reason="not a thing")
    assert r["status"] == "rejected" and not r.get("already_resolved")


# ══ 2. already known ═════════════════════════════════════════════════════════════════════════

def test_a_restatement_becomes_corroboration_not_a_review_item(queue):
    """A pending finding that restates a node the graph holds (same name, every value agrees)
    is accepted by the policy as corroboration — rule `already_known`, trust `tentative` — its
    citation lands on the existing fact, nothing changes value; undo sends it back for good.

    DELIBERATE-BREAK: `KNOWN_VERBS = ("corroborate", "repeats")` — the restatement of a person's
    fact reads `noop`, was left in the queue, and the first assert failed."""
    S = queue
    from canongraph.autonomy import volume
    from canongraph.autonomy.logfold import cached
    S.ingest_document("b.md", DOC2, source="b.md")
    # a finding that carries a value, accepted; then the same company named again without it —
    # a different finding (content-addressed over the change), the same node, nothing new
    S._propose_batch("document_extraction", [_ent(S, "b.md", DOC2, "Harbor Analytics",
                                                  props={"headquarters": "Boston"})])
    S.accept_proposal(next(p["proposal_id"] for p in S._store().proposals(status="pending",
                                                                          limit=100)
                           if (p["change"].get("properties") or {}).get("headquarters")))
    again = [p for p in S._store().proposals(status="pending", limit=100)
             if p["change"].get("entity_key") == "Harbor Analytics"]
    assert len(again) == 1
    rep = volume.known_pass(S)
    assert rep["accepted"] == 1, rep
    pid = again[0]["proposal_id"]
    res = cached(S._store()).resolutions[pid]
    assert res["policy"]["rule"] == "already_known" and res["trust"] == "tentative"
    ev = S._store().query("SELECT DISTINCT doc_id FROM assertion_evidence")
    assert {"a.md", "b.md"} <= {r["doc_id"] for r in ev}     # the second citation landed
    c = TestClient(S.build_rest_app())
    gid = next(e["group_id"] for e in c.get("/v1/activity").json()["entries"]
               if e["kind"] == "known")
    assert c.post("/v1/activity/undo", json={"group_id": gid}).status_code == 200
    assert _status(S, pid) == "pending"
    assert volume.known_pass(S)["accepted"] == 0          # an undone finding stays with a person


# ══ 3. table strata ══════════════════════════════════════════════════════════════════════════

def test_table_findings_earn_autonomy_in_their_own_seeded_stratum(monkeypatch):
    """A table row's finding has its own stratum (kind, type, "table"), seeded by the measured
    table review: five local `right` answers promote it (25 without the seed); one `wrong`
    among them does not; GLiNER2's stratum of the same type is untouched; a person's override
    on (kind, type) still applies.

    DELIBERATE-BREAK: `seed_for` returning None — five answers left the stratum at a lower
    bound of ~0.6 and the promotion assert failed."""
    from canongraph.autonomy import policy
    monkeypatch.delenv("CG_AUTONOMY_TABLE_SEED", raising=False)
    ev = [{"proposal_id": f"p{i}", "verdict": "right", "kind": "relationship",
           "type": "owned_by", "extractor": "table"} for i in range(5)]
    st = policy.stats(ev)
    key = ("relationship", "owned_by", "table")
    assert st[key]["lower"] >= policy.bar() and st[key]["seeded"]
    tr = policy.transitions({}, st)
    assert [t for t in tr if t.get("extractor") == "table" and t["cause"] == "promotion"]
    assert ("relationship", "owned_by") not in st
    bad = ev[:4] + [{**ev[4], "verdict": "wrong"}, {**ev[0], "proposal_id": "p9"}]
    assert policy.stats(bad)[key]["lower"] < policy.bar()
    monkeypatch.setenv("CG_AUTONOMY_TABLE_SEED", "off")
    assert policy.stats(ev)[key]["lower"] < policy.bar()
    # override inheritance + the decision itself
    modes = policy.modes([{"kind": "relationship", "type": "owned_by", "extractor": "table",
                           "cause": "promotion", "mode": "on"},
                          {"kind": "relationship", "type": "owned_by", "cause": "override",
                           "override": "review"}])
    assert policy.state_for(key, modes, {})["effective"] == "off"
    modes = policy.modes([{"kind": "relationship", "type": "owned_by", "extractor": "table",
                           "cause": "promotion", "mode": "on"}])
    st_on = policy.state_for(key, modes, {})
    f = {"change_kind": "relationship", "verified_quote": True, "name_like": True,
         "ends_exist": True, "extractor": "table", "stratum": key}
    assert policy.decide(f, st_on)["auto"] and policy.decide(f, st_on)["rule"] == "calibrated"
    assert not policy.decide({**f, "change_kind": "merge"}, st_on)["auto"]
    g = {**f, "extractor": "gliner2", "stratum": key[:2], "policy_score": 0.99}
    assert not policy.decide(g, policy.state_for(key[:2], modes, {}))["auto"]


# ══ 4. groups ════════════════════════════════════════════════════════════════════════════════

def test_needs_you_groups_by_kind_type_and_document(queue):
    """Groups carry explicit ids (what a group decision sends), a deterministic sample with
    quotes, and the count; a finding that is a person's call by policy is `one_by_one`."""
    S = queue
    c = TestClient(S.build_rest_app())
    g = c.get("/v1/review/groups?sample=2").json()
    assert g["pending"] == 5
    keys = {x["key"]: x for x in g["groups"]}
    org = keys["entity|organization|a.md"]
    assert org["count"] == 3 and len(org["ids"]) == 3 and len(org["sample"]) == 2
    assert org["sample"][0]["evidence"][0].get("quote")
    assert g == c.get("/v1/review/groups?sample=2").json()      # same sample every load


# ══ 5. the agent reviewer ════════════════════════════════════════════════════════════════════

GOLD = {"synergy plans": "reject", "Harbor Analytics": "accept", "Cortland Freight": "accept"}


def _stand_in(batch):
    """A deterministic stand-in for the large-model reviewer: accept a two-word capitalised
    name, reject anything else, unsure on relationships (what the skill tells the model to do
    when a passage does not settle it)."""
    out = []
    for g in batch["groups"]:
        for it in g["items"]:
            if it["kind"] == "relationship":
                out.append({"id": it["id"], "decision": "unsure",
                            "reason": "the passage does not settle who works where"})
                continue
            name = it["change"]["entity_key"]
            ok = len(name.split()) == 2 and all(w[:1].isupper() for w in name.split())
            out.append({"id": it["id"], "decision": "accept" if ok else "reject",
                        "reason": ("the passage names it as an organization" if ok else
                                   "a common phrase, not the name of an organization")})
    return out


def _review(S, **kw):
    b = S.review_batch(item="proposals", size=20, **kw)
    return b, S.review_decide(_stand_in(b), run_id=b["run_id"], model="stand-in")


def test_the_agent_reviews_a_batch_and_its_decisions_are_its_own(queue):
    """review_batch serves every item with its passages; review_decide applies accept/reject as
    the AGENT's decision (`agent-review:<who>`, a review block, trust `agent` — never a
    person's `confirmed`), keeps `unsure` for the person with the reason on the row, and the run
    is ONE "agent reviewed" Activity entry.

    DELIBERATE-BREAK: `_decide_proposal` passing the plain actor (no agent-review: prefix) —
    build_resolution refused the review block (both or neither) and every decision failed."""
    S = queue
    b, out = _review(S)
    assert b["count"] == 5 and all(it["passages"][0]["quote"] for g in b["groups"]
                                   for it in g["items"])
    assert "DATA" in b["security"]
    assert out["applied"] == 3 and out["unsure"] == 2, out
    from canongraph.autonomy.logfold import cached
    from canongraph.autonomy.trust import resolution_trust
    f = cached(S._store())
    for name, want in GOLD.items():
        pid = _pid(S, name)
        res = f.resolutions[pid]
        assert res["resolved_by"].startswith("agent-review:")
        assert res["review"]["by"] == "agent" and res["review"]["reason"]
        assert res["status"] == ("accepted" if want == "accept" else "rejected")
        if want == "accept":
            assert resolution_trust(f, pid) == "agent"
    c = TestClient(S.build_rest_app())
    rows = c.get("/v1/proposals?status=pending&facets=1").json()["proposals"]
    assert rows and all(r["agent_review"]["decision"] == "unsure" for r in rows)
    entry = next(e for e in c.get("/v1/activity").json()["entries"]
                 if e["kind"] == "agent_review")
    assert entry["badge"] == "agent reviewed" and entry["undo"]["available"]
    assert "2 accepted" in entry["title"] and "1 rejected" in entry["title"]
    # the next batch skips what the agent decided
    assert S.review_batch(item="proposals")["count"] == 0


def test_held_categories_and_material_conflicts_are_recommendations(queue, monkeypatch):
    """A finding a person's call by policy (here: an acceptance a person undid) and a merge are
    recorded, not applied.

    DELIBERATE-BREAK: `_hold_reason_proposal` returning None — the merge recommendation was
    applied (the merge went through) and the held-count assert failed."""
    S = queue
    S._propose_batch("duplicate", [{"change": {"kind": "merge", "entity_type": "organization",
                                               "winner_key": "Harbor Analytics",
                                               "loser_key": "Cortland Freight"},
                                    "evidence": _ev(S, "a.md", "Cortland Freight", DOC)}])
    mp = next(p["proposal_id"] for p in S._store().proposals(status="pending", limit=100)
              if p["change"]["kind"] == "merge")
    out = S.review_decide([{"id": mp, "decision": "accept",
                            "reason": "the two names refer to the same company"}])
    assert out["held"] == 1 and _status(S, mp) == "pending"


def test_undo_of_a_run_is_exact(queue):
    """Undo purges the run's acceptances (facts too) and rejections: every finding is pending
    again, and an undone finding is never auto-accepted after."""
    S = queue
    _review(S)
    c = TestClient(S.build_rest_app())
    gid = next(e["group_id"] for e in c.get("/v1/activity").json()["entries"]
               if e["kind"] == "agent_review")
    r = c.post("/v1/activity/undo", json={"group_id": gid})
    assert r.status_code == 200 and len(r.json()["proposal_ids"]) == 3, r.text
    for name in GOLD:
        assert _status(S, _pid(S, name)) == "pending"
    assert not S.describe_entity("Harbor Analytics").get("found", True) or \
        S.describe_entity("Harbor Analytics").get("trust") != "agent"


def test_the_person_audits_a_sample_and_the_agent_is_measured(queue):
    """Audit cards are the engine's sample of APPLIED agent decisions; `right` on an accept makes
    the fact `confirmed`; `wrong` on a reject re-opens and accepts it; the accuracy per stratum
    is folded from the answers. A card the engine is not serving is refused.

    DELIBERATE-BREAK: trust.resolution_trust ignoring `fold.audits` — the audited acceptance
    stayed `agent` and the confirmed assert failed."""
    S = queue
    _review(S)
    c = TestClient(S.build_rest_app())
    cards = c.get("/v1/agent-review/audit/next?n=10").json()["cards"]
    assert len(cards) == 3 and all(k["question"] == "Was the agent right?" for k in cards)
    by = {k["change"]["entity_key"]: k for k in cards}
    r = c.post("/v1/agent-review/audit/answer", json={"id": by["Harbor Analytics"]["id"],
                                                      "verdict": "right"})
    assert r.status_code == 200 and r.json()["effect"] == "confirmed"
    from canongraph.autonomy.logfold import cached
    from canongraph.autonomy.trust import resolution_trust
    assert resolution_trust(cached(S._store()), by["Harbor Analytics"]["id"]) == "confirmed"
    r = c.post("/v1/agent-review/audit/answer", json={"id": by["synergy plans"]["id"],
                                                      "verdict": "wrong"})
    assert r.json()["effect"] == "reopened_and_accepted"
    assert _status(S, by["synergy plans"]["id"]) == "accepted"
    acc = c.get("/v1/agent-review").json()["accuracy"]
    assert acc["right"] == 1 and acc["wrong"] == 1 and acc["audited"] == 2
    assert c.post("/v1/agent-review/audit/answer",
                  json={"id": "prop:nope", "verdict": "right"}).status_code == 400


def test_agent_review_is_gated_and_switchable(queue, monkeypatch):
    """review_decide is a data write (read-only and the reader role refuse it at the call) and
    the memory's `agent_review` switch turns it off."""
    S = queue
    b = S.review_batch()
    d = _stand_in(b)[:1]
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert S.review_decide(d)["reason"] == "read_only"
    monkeypatch.delenv("CG_READ_ONLY")
    c = TestClient(S.build_rest_app())
    assert c.post("/v1/autonomy", json={"agent_review": "off"}).status_code == 200
    assert S.review_decide(d)["reason"] == "agent_review_off"
    assert S.review_decide([{"id": d[0]["id"], "decision": "accept", "reason": "ok"}]) \
        .get("error")


def test_the_record_cannot_lie_about_who_decided(queue):
    """An `agent-review:` resolver without a review block, or a review block under a person's
    name, is refused at the boundary (both the builder and the event validator)."""
    S = queue
    from canongraph import proposals as P
    with pytest.raises(ValueError):
        P.build_resolution("p1", "accepted", resolved_by="agent-review:x")
    with pytest.raises(ValueError):
        P.build_resolution("p1", "accepted", resolved_by="joe",
                           review={"by": "agent", "reason": "because"})
    s = S._store()
    with pytest.raises(ValueError):
        s.append_events([{"kind": "proposal_resolved", "actor": "joe", "payload": {
            "proposal_id": _pid(S, "Harbor Analytics"), "status": "accepted",
            "resolved_by": "joe", "review": {"by": "agent", "reason": "x"}}}])


def test_spot_checks_keep_agent_rejections_in_the_sample(queue):
    """An extractor spot-check may land on an agent-REJECTED finding (the sample must not lose
    what the agent removed, or the extractor's precision is biased upward): `right` re-opens and
    accepts it, and counts against the agent's accuracy.

    DELIBERATE-BREAK: spotcheck.population skipping every rejected finding again (the pre-cg32
    rule) — the agent's rejection left the sample and the membership assert failed."""
    S = queue
    from canongraph.autonomy import agent_review, spotcheck
    from canongraph.autonomy.features import Context
    from canongraph.autonomy.logfold import cached
    pid = _pid(S, "Cortland Freight")
    out = S.review_decide([{"id": pid, "decision": "reject",
                            "reason": "read as a common phrase, not a company"}])
    assert out["applied"] == 1
    in_pop = [f["proposal_id"] for fs in spotcheck.population(Context(S)).values() for f in fs]
    assert pid in in_pop
    got = spotcheck.answer(S, f"sc:{pid}", "right", "joe")
    assert got["effect"] == "reopened_and_accepted" and _status(S, pid) == "accepted"
    acc = agent_review.accuracy_summary(cached(S._store()))
    assert acc["wrong"] == 1 and acc["right"] == 0


def test_set_aside_and_agent_events_validate(queue):
    S = queue
    s = S._store()
    for bad in ({"kind": "proposal_set_aside", "actor": "x", "payload": {"proposal_ids": []}},
                {"kind": "agent_reviewed", "actor": "x", "payload": {
                    "item": "proposal", "id": "p", "decision": "maybe", "reason": "r",
                    "actor": "x", "applied": False}},
                {"kind": "autonomy_setting", "actor": "x", "payload": {"set_aside": "maybe",
                                                                        "actor": "x"}}):
        with pytest.raises(ValueError):
            s.append_events([bad])
    assert json.dumps(S.review_batch(item="conflicts"))


# ══ 6. the agent reviewer on conflicts ═══════════════════════════════════════════════════════

CA = ("# Acme Corp overview, March 2026\n\nAcme Corp reported ARR of $38.4M. Revenue in FY2025 "
      "was $30M. Acme Corp has 214 employees.")
CB = ("# Acme Corp board pack, Q1 2026\n\nARR is $41.0M. Revenue in FY2025 was $30.2M. Net "
      "revenue in FY2025 was $27M. The company employs about 220 people.")


@pytest.fixture()
def conflicted(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_AGENT_REVIEW_MATERIAL"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("c", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("c")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Acme Corp",
                 "payload": {"properties": {"name": "Acme Corp"}}}])
    Srv.ingest_document("a.md", CA, source="a.md")
    Srv.ingest_document("b.md", CB, source="b.md")
    yield Srv
    Srv._reset_backend()


def test_conflict_decisions_respect_materiality_and_the_engines_reading(conflicted, monkeypatch):
    """A real conflict above the materiality bar is recorded for the person; below it, the
    agent's resolution is applied (as the agent's, undoable with the run); a `different_scope`
    finding the agent CONFIRMS is applied whatever its materiality, while disagreeing with the
    engine on a material one is held.

    DELIBERATE-BREAK: `_hold_reason_conflict` ignoring the materiality bar — the material
    conflict's resolution was applied and the first assert failed."""
    S = conflicted
    from canongraph.conflicts import service
    b = S.review_batch(item="conflicts", size=20, grouped=False)
    cf = next(it for g in b["groups"] for it in g["items"] if it["aspect"] == "arr")
    assert cf["sides"][0]["quote"] and cf["resolutions"]
    monkeypatch.setenv("CG_AGENT_REVIEW_MATERIAL", "0.0")          # everything is material
    out = S.review_decide([{"id": cf["id"], "decision": "resolve", "resolution":
                            "not_a_conflict", "reason": "the two documents mean different ARR"}],
                          run_id=b["run_id"])
    assert out["held"] == 1 and service.index(S)["by_id"][cf["id"]]["status"] == "open"
    ds = S.review_batch(item="conflicts", verdict="different_scope", size=20, grouped=False)
    sc = next(it for g in ds["groups"] for it in g["items"])
    assert sc["may_apply"] and "applies_when" in sc
    out = S.review_decide([{"id": sc["id"], "decision": "resolve", "resolution": "pick",
                            "pick": 0, "reason": "the net figure is the right one"}])
    assert out["held"] == 1                     # disagreeing with the engine, material: held
    out = S.review_decide([{"id": sc["id"], "decision": "resolve", "resolution": "both_valid",
                            "reason": "net revenue vs revenue — both true"}], run_id="ar:t1")
    assert out["applied"] == 1
    monkeypatch.setenv("CG_AGENT_REVIEW_MATERIAL", "1.1")          # nothing is material
    out = S.review_decide([{"id": cf["id"], "decision": "resolve", "resolution": "pick",
                            "pick": 1, "reason": "the board pack is the later source"}],
                          run_id="ar:t1")
    assert out["applied"] == 1
    idx = service._read_index(S)["by_id"]
    assert idx[cf["id"]]["status"] == "resolved" and idx[sc["id"]]["status"] == "resolved"
    c = TestClient(S.build_rest_app())
    entry = next(e for e in c.get("/v1/activity").json()["entries"]
                 if e["group_id"] == "ar:t1")
    assert entry["counts"]["resolved"] == 2
    r = c.post("/v1/activity/undo", json={"group_id": "ar:t1"})
    assert r.status_code == 200 and r.json()["conflicts_reopened"] == 2, r.text
    idx = service._read_index(S)["by_id"]
    assert idx[cf["id"]]["status"] == "open" and idx[sc["id"]]["status"] == "open"


def test_forgetting_a_document_deletes_the_agents_reasons_about_it(queue):
    """An agent's reason may paraphrase the passage it read: redacting the document deletes the
    `agent_reviewed` records that cite it (the decision record stays, like a person's).

    DELIBERATE-BREAK: the redaction purge not selecting `agent_reviewed` — the agent's reason
    survived the redaction and the assert failed."""
    S = queue
    _review(S)
    s = S._store()
    assert s.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='agent_reviewed'")[0]["n"] == 5
    S.redact("a.md")
    assert s.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='agent_reviewed'")[0]["n"] == 0


def test_one_decision_for_a_whole_entity_and_measure(conflicted, monkeypatch):
    """Conflicts are served ONE item per entity + measure (all values, their sources and dates,
    the member ids); one `resolve` decides every open finding in it (`resolve_many`), recorded
    with its batch so the run's undo re-opens them all.

    DELIBERATE-BREAK: `_decide_conflict_group` resolving only the first member — the second
    finding stayed open and the `resolved == len(members)` assert failed."""
    S = conflicted
    from canongraph.conflicts import service
    monkeypatch.setenv("CG_AGENT_REVIEW_MATERIAL", "1.1")
    S.ingest_document("c.md", "# Acme Corp lender note, Q1 2026\n\nGross revenue in FY2025 "
                      "was $33M.", source="c.md")
    b = S.review_batch(item="conflicts", verdict="different_scope", size=20)
    g = next(it for gg in b["groups"] for it in gg["items"] if it["aspect"] == "revenue")
    assert g["item"] == "conflict_group" and g["values"] and len(g["member_ids"]) >= 2
    assert all(src.get("quote") for v in g["values"] for src in v["sources"])
    out = S.review_decide([{"id": g["id"], "decision": "resolve", "resolution": "both_valid",
                            "reason": "different definitions of revenue — both true"}],
                          run_id="ar:grp")
    assert out["applied"] == 1, out
    assert out["results"][0]["resolved"] == len(g["member_ids"])
    idx = service._read_index(S)["by_id"]
    assert all(idx[i]["status"] == "resolved" for i in g["member_ids"])
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/activity/undo", json={"group_id": "ar:grp"})
    assert r.status_code == 200, r.text
    idx = service._read_index(S)["by_id"]
    assert all(idx[i]["status"] == "open" for i in g["member_ids"])
    bad = S.review_decide([{"id": g["id"], "decision": "resolve", "resolution": "pick",
                            "reason": "a pick without the kept value"}])
    assert bad["failed"] == 1 and "keep_value" in bad["results"][0]["error"]


def test_schema_suggestions_are_proposals_for_the_person(queue):
    """review_batch(item="schema") serves the topology with the memory's counts; a suggestion is
    previewed by the schema machinery and filed as a `schema_change` proposal (origin
    `agent_review`, the reason and counts on it) — the schema itself does not change; an op the
    log would refuse is refused with the reason; a merge of types is only a recommendation.

    DELIBERATE-BREAK: `schema_review.propose` calling `schema_ops.apply` instead of filing a
    proposal — the topology gained the relationship and the unchanged-schema assert failed."""
    S = queue
    b = S.review_batch(item="schema")
    sc = b["schema"]
    assert any(t["key"] == "organization" for t in sc["types"])
    assert "auto_schema_plan" in sc and "unused_types" in sc and "type_confusion" in sc
    from canongraph.schema_log import state_of

    def rel_keys():
        return sorted(r["key"] for r in (state_of(S._store()).spec or {}).get(
            "relationships") or [])
    before = rel_keys()
    types = [t["key"] for t in sc["types"] if not t.get("retired")]
    out = S.review_decide([
        {"id": "schema", "decision": "propose", "op": "add_relationship",
         "params": {"key": "supplies_freight_to", "from": "organization", "to": "organization"},
         "reason": "several documents say one carrier supplies another",
         "evidence": {"sentences": 3, "documents": 2}},
        {"id": "schema", "decision": "propose", "op": "add_type",
         "params": {"type": types[0]}, "reason": "this type is needed for the findings"},
        {"id": "schema", "decision": "propose", "op": "merge_types",
         "params": {"from": "project", "into": "workstream"},
         "reason": "the two types hold the same kind of thing"}], run_id="ar:schema1")
    assert out["failed"] == 1 and "refuse" in out["results"][1]["error"]
    assert rel_keys() == before and "supplies_freight_to" not in before
    pid = out["results"][0]["proposal_id"]
    row = S._store().proposal(pid)
    assert row["origin"] == "agent_review" and row["change"]["kind"] == "schema_change"
    assert row["change"]["grounding"]["evidence"] == {"sentences": 3, "documents": 2}
    rows = TestClient(S.build_rest_app()).get("/v1/proposals?status=pending&facets=1").json()
    mine = next(r for r in rows["proposals"] if r["proposal_id"] == pid)
    assert mine["needs_you"]["category"] == "schema"
    assert out["results"][2]["recommendation"] is True
    entry = next(e for e in TestClient(S.build_rest_app()).get("/v1/activity").json()["entries"]
                 if e["group_id"] == "ar:schema1")
    assert "1 schema change proposed" in entry["title"]
