"""cg34 — the background curator: two queues, the doubts batch with lone nodes, the run's
credential, stratum pausing and the health
report. Fictional names only.

Every guard names the mutation that was applied, seen to fail, and reverted (DELIBERATE-BREAK)."""
import json
import os
import stat
import sys
import textwrap

import pytest
from starlette.testclient import TestClient

from tests.autonomy_fixtures import mem  # noqa: F401

DOC = ("Harbor Analytics hired Maya Okonkwo as Chief Financial Officer. Maya Okonkwo works at "
       "Harbor Analytics in Oslo. Cortland Freight supplies Harbor Analytics. The roadmap "
       "mentions synergy plans. Kestrel Growth Partners invested in Harbor Analytics.")


def _chunk(S):
    return S._store().query("SELECT chunk_id, doc_id FROM document_chunk")[0]


def _ev(S, surface):
    c = _chunk(S)
    i = DOC.index(surface)
    return [{"doc_id": c["doc_id"], "chunk_id": c["chunk_id"], "char_start": i,
             "char_end": i + len(surface)}]


def _ent(S, name, etype="organization", score=0.99):
    return {"change": {"kind": "entity", "entity_type": etype, "entity_key": name,
                       "properties": {"name": name}},
            "evidence": _ev(S, name), "score": score,
            "extra": {"signals": {"extractor": "gliner2"}}}


@pytest.fixture()
def cur(mem, monkeypatch):
    S = mem
    monkeypatch.setenv("CG_SPOTTER", "off")
    S.ingest_document("a.md", DOC, source="a.md")
    S._propose_batch("document_extraction", [_ent(S, "synergy plans", "organization", 0.6),
                                             _ent(S, "Cortland Freight")])
    return S


def _settings(S, **kw):
    from canongraph.curator.store import CuratorStore
    return CuratorStore(S._resolved().data_dir).set_settings(kw)


# ── 1. two queues ────────────────────────────────────────────────────────────────────────────

def test_with_the_curator_off_everything_is_the_persons(cur):
    S = cur
    from canongraph.curator import queues
    q = queues.counts(S)
    assert q["enabled"] is False and q["doubts"] == 0 and q["person"] >= 2


def test_with_the_curator_on_only_what_it_held_reaches_the_person(cur):
    """Nothing reaches Needs you until the curator has looked; an item it was unsure of comes to
    the person with its recommendation; an item it decided leaves both queues.

    DELIBERATE-BREAK: `route_proposal` returning PERSON for every row — the doubts count was 0
    and the second assert failed."""
    S = cur
    from canongraph.curator import queues
    _settings(S, enabled=True)
    q = queues.counts(S)
    assert q["person"] == 0 and q["doubts"] >= 2, q
    pids = [r["proposal_id"] for r in S._store().proposals(status="pending", limit=100)]
    synergy = next(p for p in pids if "synergy" in json.dumps(S._store().proposal(p)["change"]))
    other = next(p for p in pids if p != synergy)
    out = S.review_decide([{"id": synergy, "decision": "reject",
                            "reason": "a phrase about plans, not an organization's name"},
                           {"id": other, "decision": "unsure",
                            "reason": "the passage names it once with nothing about it"}],
                          run_id="ar:test")
    assert out["applied"] == 1 and out["unsure"] == 1, out
    q = queues.counts(S)
    assert q["person"] == 1, q
    c = TestClient(S.build_rest_app())
    body = c.get("/v1/proposals?status=pending&queue=person&facets=1&limit=50").json()
    assert [r["proposal_id"] for r in body["proposals"]] == [other]
    assert body["queues"]["person"] == 1
    assert body["proposals"][0].get("agent_review", {}).get("decision") == "unsure"
    doubts = c.get("/v1/proposals?status=pending&queue=doubts&limit=50").json()
    assert other not in [r["proposal_id"] for r in doubts["proposals"]]
    assert c.get("/v1/proposals?queue=bogus").status_code == 400


# ── 2. the doubts batch, lone nodes ─────────────────────────────────────────────────────────

def _lone(S, name="Kestrel Growth Partners"):
    """Make `name` a live, tentative, unconnected node (the policy's accept path)."""
    S._propose_batch("document_extraction", [_ent(S, name)])
    pid = next(p["proposal_id"] for p in S._store().proposals(status="pending", limit=100)
               if p["change"].get("entity_key") == name)
    res = {"proposal_id": pid, "deduped": False, "auto_accepted": False,
           "auto_accept_reason": "test", "trust": "tentative"}
    S._accept_batch([(res, {"confidence": None}, "test", None,
                      {"trust": "tentative", "policy": {"rule": "tentative"}})],
                    {"auto_accepted": 0})
    S._projector().flush_linked() if hasattr(S._projector(), "flush_linked") else None
    return next(r["entity_id"] for r in S._store().query(
        "SELECT entity_id, json_extract(properties,'$.name') n FROM entity") if r["n"] == name)


def test_the_doubts_batch_serves_findings_with_full_context(cur):
    S = cur
    b = S.review_batch(item="doubts", size=10)
    assert b["item"] == "doubts" and b["count"] >= 2, b
    prop = next(i for i in b["items"] if i["item"] == "proposal")
    psg = prop["passages"][0]
    assert "read_more" in psg and psg["read_more"]["doc_id"] == psg["doc_id"]


def test_a_lone_node_is_connected_with_a_cited_relation_and_undone_with_its_run(cur):
    """`connect` files a relationship citing the agent's quote (verified verbatim, naming both
    ends) and accepts it with trust `agent`; the run's undo removes it.

    DELIBERATE-BREAK: dropping the "must name both ends" check — a quote naming only one end was
    accepted and the `failed` assert failed."""
    S = cur
    kid = _lone(S)
    hid = _lone(S, "Harbor Analytics")
    out = S.review_decide([{"id": f"node:{kid}", "decision": "connect", "other": hid,
                            "rel_key": "advises", "direction": "out",
                            "quote": "Kestrel Growth Partners invested in Harbor Analytics.",
                            "doc_id": _chunk(S)["doc_id"],
                            "reason": "the sentence says Kestrel invested in Harbor Analytics"}],
                          run_id="ar:conn")
    assert out["applied"] == 1, out
    edges = S._store().query("SELECT rel_key FROM relationship WHERE demoted = 0")
    assert any(e["rel_key"] == "advises" for e in edges)
    bad = S.review_decide([{"id": f"node:{kid}", "decision": "connect", "other": hid,
                            "rel_key": "advises", "direction": "out",
                            "quote": "Cortland Freight supplies Harbor Analytics.",
                            "doc_id": _chunk(S)["doc_id"], "reason": "a wrong quote here"}],
                          run_id="ar:conn2")
    assert bad["failed"] == 1, bad
    from canongraph.autonomy import activity
    activity.undo(S, "ar:conn", "tester")
    edges = S._store().query("SELECT rel_key FROM relationship WHERE demoted = 0")
    assert not any(e["rel_key"] == "advises" for e in edges)


def test_a_lone_node_set_aside_is_reversible_and_audited(cur):
    """`set_aside` demotes the node (a reversible marker by the agent); the person's audit
    `wrong` promotes it back; the run's undo purges the marker.

    DELIBERATE-BREAK: undo_run skipping node items — the node stayed demoted after the undo and
    the last assert failed."""
    S = cur
    kid = _lone(S)
    out = S.review_decide([{"id": f"node:{kid}", "decision": "set_aside",
                            "reason": "a heading on the slide, not a firm"}], run_id="ar:aside")
    assert out["applied"] == 1, out["results"]
    demoted = lambda: S._store().query("SELECT demoted FROM entity WHERE entity_id = ?",  # noqa
                                       (kid,))[0]["demoted"]
    assert demoted()
    from canongraph.autonomy import activity, agent_review
    cards = agent_review.audit_cards(S, 10)
    assert any(c["id"] == f"node:{kid}" for c in cards)
    activity.undo(S, "ar:aside", "tester")
    assert not demoted()


def test_a_false_duplicate_is_rejected_by_the_agent(cur):
    """Saying two names are NOT one thing is applied (it changes nothing in the graph); a merge
    stays the person's (held)."""
    S = cur
    _lone(S, "Harbor Analytics")
    _lone(S, "Cortland Freight")
    S._propose_batch("duplicate", [{"change": {"kind": "merge", "entity_type": "organization",
                                               "winner_key": "Harbor Analytics",
                                               "loser_key": "Cortland Freight"},
                                    "evidence": []}])
    mp = next(p["proposal_id"] for p in S._store().proposals(status="pending", limit=100)
              if p["change"].get("kind") == "merge")
    held = S.review_decide([{"id": mp, "decision": "merge", "reason": "looks like one firm?"}],
                           run_id="ar:m1")
    assert held["held"] == 1
    out = S.review_decide([{"id": mp, "decision": "reject",
                            "reason": "a supplier and its customer — two different firms"}],
                          run_id="ar:m2")
    assert out["applied"] == 1 and S._store().proposal(mp)["status"] == "rejected"


# ── 3. a stratum the person found wrong is paused ───────────────────────────────────────────

def test_a_stratum_below_the_bar_is_paused(cur, monkeypatch):
    """Five audited `wrong` answers on the agent's entity rejections pause that stratum: the next
    rejection is held for the person with the reason.

    DELIBERATE-BREAK: `paused_reason` returning None — the sixth rejection was applied and the
    assert failed."""
    S = cur
    from canongraph.autonomy import doubts
    from canongraph.autonomy.logfold import cached
    fold = cached(S._store())
    monkeypatch.setattr("canongraph.autonomy.agent_review.stats", lambda f: {
        ("entity", "organization", "reject"): {"right": 1, "wrong": 4, "n": 5, "accuracy": 0.2,
                                              "lower": 0.0}})
    assert doubts.paused_reason(fold, "entity", "organization", "reject")
    pid = next(p["proposal_id"] for p in S._store().proposals(status="pending", limit=100))
    out = S.review_decide([{"id": pid, "decision": "reject", "reason": "not stated anywhere"}],
                          run_id="ar:p")
    assert out["held"] == 1 and "paused" in out["results"][0]["held"], out


# ── 4. the run's credential ─────────────────────────────────────────────────────────────────

def test_a_curation_credential_records_review_decisions_only(cur):
    """With a curator grant bound, every data write but review_decide is refused at the call,
    and naming another memory is refused.

    DELIBERATE-BREAK: removing the CURATOR_WRITES check from `_data_write_refusal` — `retract`
    passed the gate and the first assert failed."""
    S = cur
    from canongraph.curator import tokens
    tok = tokens.mint("ar:t", "auto", S._resolved().data_dir, 600)
    g = tokens.match(("Bearer " + tok).encode())
    assert g is not None and g.role == "writer"
    t = tokens.CURRENT.set(g)
    try:
        assert S._data_write_refusal("retract")["reason"] == "forbidden"
        assert S._data_write_refusal("review_decide") is None
        with pytest.raises(PermissionError):
            S._is_cross_profile("another-memory")
    finally:
        tokens.CURRENT.reset(t)
    assert tokens.revoke(run_id="ar:t") == 1 and tokens.match(("Bearer " + tok).encode()) is None


def test_the_credential_reaches_mcp_only_and_only_its_memory(cur, monkeypatch):
    S = cur
    from canongraph.curator import tokens
    monkeypatch.setenv("CG_AUTH_TOKEN", "app-admin-token")
    app = S.build_http_app()
    c = TestClient(app)
    tok = tokens.mint("ar:t2", "auto", S._resolved().data_dir, 600)
    r = c.get("/api/v1/health", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403
    other = tokens.mint("ar:t3", "x", "/nowhere", 600)
    r = c.post("/mcp", headers={"Authorization": f"Bearer {other}"}, json={})
    assert r.status_code == 409
    assert c.get("/api/v1/health").status_code == 401
    tokens.revoke(run_id="ar:t2")
    tokens.revoke(run_id="ar:t3")


# ── 6. health ───────────────────────────────────────────────────────────────────────────────

def test_the_health_report_is_counts_only(cur):
    S = cur
    c = TestClient(S.build_rest_app())
    rep = c.get("/v1/health").json()
    for k in ("nodes", "edges", "isolated_share", "components", "largest_component_share",
              "property_fill", "pending_proposals", "queues", "conflicts", "agent_accuracy"):
        assert k in rep, k
    blob = json.dumps(rep)
    assert "Harbor" not in blob and "Cortland" not in blob


# ── 7. tier 1: one date written two ways is not a change ───────────────────────────────────

@pytest.mark.parametrize("a,b,same", [
    ("31/03/2027", "2027-03-31", True),
    ("2027-03-31 00:00:00", "31/03/2027", True),
    ("31/03/27", "2027-03-31", True),
    ("05/05/2026", "2026-05-05", True),
    ("05/06/2026", "2026-06-05", False),     # May 6 or June 5: never assumed
    ("31/03/2027", "2027-03-30", False),
    ("Q1 FY27", "2027-03-31", False),
])
def test_one_date_written_two_ways_agrees(a, b, same):
    """Measured on a real memory: ~370 pending table findings "re-opened" close dates that were the
    same date in two formats. They agree now, so the engine's own passes settle them.

    DELIBERATE-BREAK: `_same_date` returning False — the first case failed."""
    from canongraph.contradictions import values_agree
    assert values_agree(a, b) is same
    assert values_agree(b, a) is same


def test_the_run_budget_is_enforced_by_the_engine(cur):
    """With a run's credential bound (budget 1), review_decide records ONE decision under the
    run's own id whatever run_id the agent passes, says the budget is spent, and review_batch then
    tells the agent to stop — so a run ends cleanly and reports its usage.

    DELIBERATE-BREAK: ignoring `max_items` in `_run_budget` (left = None) — both decisions were
    recorded and the first assert failed."""
    S = cur
    from canongraph.curator import tokens
    tok = tokens.mint("ar:budget", "auto", S._resolved().data_dir, 600, max_items=1)
    g = tokens.match(("Bearer " + tok).encode())
    pids = [r["proposal_id"] for r in S._store().proposals(status="pending", limit=100)][:2]
    t = tokens.CURRENT.set(g)
    try:
        out = S.review_decide([{"id": p, "decision": "unsure", "reason": "cannot tell from this"}
                               for p in pids], run_id="ar:somethingelse")
        assert out["unsure"] == 1 and out.get("budget_spent") and out["run_id"] == "ar:budget"
        b = S.review_batch(item="doubts", size=10)
        assert b.get("budget_spent") and b["count"] == 0
    finally:
        tokens.CURRENT.reset(t)
        tokens.revoke(run_id="ar:budget")


def test_the_default_curator_model_is_sonnet_and_overridable(tmp_path):
    """Headless Claude runs default to sonnet (the owner's plan limits); Opus stays selectable;
    Codex is never handed a Claude alias."""
    from canongraph.curator import agents
    assert agents.effective_model("claude-code", "") == "sonnet"
    assert agents.effective_model("claude-code", None) == "sonnet"
    assert agents.effective_model("claude-code", "opus") == "opus"
    assert agents.effective_model("codex", "") is None
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    a = agents.argv("claude-code", str(fake), "hi", config_path="/tmp/c.json",
                    model=agents.effective_model("claude-code", ""))
    assert a[a.index("--model") + 1] == "sonnet"
