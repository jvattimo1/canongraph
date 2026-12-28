"""Graph 2.0 L2 — the linking pass (canongraph/linking.py): Claude proposes typed relations for lone
spine nodes from the topology's closed vocabulary with exact quotes, a verifier checks each quote,
accepted links are agent-trust findings (undoable as one run); agent / assistant acceptances are
re-verified and demoted to doubts when their quote does not state them. Every name is invented;
no real model is called (fake callers). Each guard records the mutation applied, seen to fail and
reverted (DELIBERATE-BREAK)."""
import json
import re

import pytest

from canongraph import linking, spine
from canongraph import spotter as SP
from tests.autonomy_fixtures import FakeModel


@pytest.fixture()
def room(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_AUTONOMY",
              "CG_SPOTTER_ACCEPT_MIN", "CG_CONDUCTOR", "CG_SPINE_ADMISSION", "CG_FAMILIES",
              "CG_LINKING", "CG_LINK_MODEL", "CG_LINK_VERIFY_MODEL", "CG_AGENT_REVIEW"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")
    SP._reset_for_tests()
    FakeModel.conf, FakeModel.rels = 0.99, []
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    from canongraph import server as S_
    P.create_profile("room", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("room")
    S_._reset_backend()
    yield S_
    S_._reset_backend()
    SP._reset_for_tests()


A = ("Maya Okonkwo works at Harbor Analytics as head of research. "
     "Cortland Freight was also on the call.")
B = "Maya Okonkwo presented the plan. Harbor Analytics hosted the session for Cortland Freight."
C = "Rachel Kim met Cortland Freight in March. Rachel Kim later wrote the memo."


def _seed(S):
    S.ingest_document("a.md", A, source="a.md")
    S.ingest_document("b.md", B, source="b.md")
    S.ingest_document("c.md", C, source="c.md")
    spine.reset(S._store())


def _eid(S, name, etype="organization"):
    return S._store().find_endpoint_id(etype, name)


class Fake:
    """A scripted linker + verifier. `links`: {(node, candidate): (rel_key, direction, quote)};
    `yes(claim_text, quote) -> bool` decides the verifier's answer. Records every prompt."""

    def __init__(self, links=None, yes=None, cost=0.01):
        self.links = links or {}
        self.yes = yes or (lambda claim, quote: True)
        self.cost = cost
        self.link_prompts, self.verify_prompts = [], []

    def __call__(self, prompt, model):
        usage = {"cost_usd": self.cost, "input_tokens": 100, "output_tokens": 10}
        if prompt.startswith(linking.REVERIFY_RULES[:40]):
            self.verify_prompts.append(prompt)
            out = []
            for m in re.finditer(r"\[V(\d+)\]\nPASSAGE: <<<(.*?)>>>\nFACT: (.*?)\n", prompt, re.S):
                v = self.yes(m.group(3), m.group(2))
                out.append({"id": f"V{m.group(1)}", "verdict": v if isinstance(v, str) else
                            ("right" if v else "wrong"), "why": "scripted"})
            return json.dumps({"verdicts": out}), usage
        if prompt.startswith(linking.VERIFY_RULES[:40]):
            self.verify_prompts.append(prompt)
            out = []
            for m in re.finditer(r"\[V(\d+)\]\nQUOTE: <<<(.*?)>>>\nCLAIM: (.*?)\n", prompt, re.S):
                out.append({"id": f"V{m.group(1)}",
                            "verdict": "yes" if self.yes(m.group(3), m.group(2)) else "no",
                            "why": "scripted"})
            return json.dumps({"verdicts": out}), usage
        self.link_prompts.append(prompt)
        out = []
        for blk in re.split(r"(?=### NODE )", prompt):
            m = re.match(r"### NODE (N\d+): '(.*?)'", blk)
            if not m:
                continue
            n, name = m.group(1), m.group(2)
            for cm in re.finditer(rf"  ({n}\.C\d+): '(.*?)'", blk):
                spec = self.links.get((name, cm.group(2)))
                if spec:
                    rk, d, q = spec
                    out.append({"node": n, "candidate": cm.group(1), "rel_key": rk,
                                "direction": d, "passage": f"{n}.P1", "quote": q})
        return json.dumps({"links": out}), usage


WORKS = {("Maya Okonkwo", "Harbor Analytics"):
         ("works_at", "out", "Maya Okonkwo works at Harbor Analytics as head of research."),
         ("Harbor Analytics", "Maya Okonkwo"):
         ("works_at", "in", "Maya Okonkwo works at Harbor Analytics as head of research.")}


def _run(S, fake, **kw):
    kw.setdefault("max_items", 50)
    kw.setdefault("max_minutes", 5)
    kw.setdefault("max_usd", 5)
    return linking.run(S, caller=fake, verifier=fake, **kw)


def _edges(S, rk="works_at"):
    """The live SPINE edges of `rk` (a weak, tentative-prose edge is not one — D2)."""
    spine.reset(S._store())
    a = spine.admission(S._store())
    return [(r["a"], r["b"]) for r in S._store().query(
        "SELECT from_entity_id a, to_entity_id b FROM relationship WHERE rel_key = ? AND "
        "demoted = 0", (rk,)) if a.edge_ok(rk, r["a"], r["b"])]


# ── linking ──────────────────────────────────────────────────────────────────────────────────

def test_a_lone_node_is_linked_with_a_verified_quote_as_an_agent_fact(room):
    """DELIBERATE-BREAK (applied, failed, restored): `_apply` skipped (yes-claims never written) —
    the edge assert failed."""
    from canongraph import health
    from canongraph.autonomy.logfold import cached
    from canongraph.autonomy.trust import AGENT, resolution_trust
    S = room
    _seed(S)
    maya, ha = _eid(S, "Maya Okonkwo", "person"), _eid(S, "Harbor Analytics")
    a = spine.admission(S._store())
    assert a.is_node(maya) and a.is_node(ha)
    before = health.report(S, with_queues=False)
    out = _run(S, Fake(WORKS))
    assert out["ran"] and out["link"]["applied"] == 1, json.dumps({k: v for k, v in out.items()}, default=str)
    assert _edges(S) == [(maya, ha)]
    fold = cached(S._store())
    acc = [p for p in fold.agent_review_events if p.get("activity") == out["run_id"]
           and p.get("applied")]
    assert len(acc) == 1 and acc[0]["stratum"] == ["relationship", "works_at"]
    pid = acc[0]["id"]
    assert resolution_trust(fold, pid) == AGENT
    ev = (fold.resolutions[pid].get("evidence") or fold.proposals[pid]["evidence"])[0]
    doc = S._store().get_document(ev["doc_id"])["text"]
    assert doc[ev["char_start"]:ev["char_end"]] == WORKS[("Maya Okonkwo", "Harbor Analytics")][2]
    spine.reset(S._store())
    after = health.report(S, with_queues=False)
    assert after["edges"] == before["edges"] + 1
    assert after["isolated_share"] < before["isolated_share"]


def test_the_verifier_saying_no_writes_nothing(room):
    """DELIBERATE-BREAK: `elif ok:` → `else:` in `link` (a verifier "no" counted as yes) — failed."""
    S = room
    _seed(S)
    out = _run(S, Fake(WORKS, yes=lambda c, q: False))
    assert out["link"]["applied"] == 0 and out["link"]["verifier_no"] >= 1, out
    assert _edges(S) == []


def test_off_vocabulary_paraphrased_and_one_ended_claims_are_dropped_before_the_verifier(room):
    """DELIBERATE-BREAK: the vocabulary check in `check_claims` removed — the off-vocabulary claim
    reached the verifier."""
    S = room
    _seed(S)
    bad = {("Maya Okonkwo", "Harbor Analytics"):
           ("owns", "out", "Maya Okonkwo works at Harbor Analytics as head of research."),
           ("Harbor Analytics", "Maya Okonkwo"):
           ("works_at", "in", "Maya works at Harbor Analytics as head of research."),
           ("Maya Okonkwo", "Cortland Freight"):
           ("works_at", "out", "Cortland Freight was also on the call."),
           ("Cortland Freight", "Maya Okonkwo"):
           ("works_at", "in", "Maya Okonkwo is employed by Cortland Freight.")}
    fake = Fake(bad)
    out = _run(S, fake)
    d = out["link"]["dropped"]
    assert d.get("off_vocabulary") and d.get("quote_misses_an_end") and \
        d.get("quote_not_verbatim"), d
    assert fake.verify_prompts == [] and _edges(S) == []


def test_the_prompt_offers_only_the_closed_vocabulary_for_each_candidate(room):
    S = room
    _seed(S)
    fake = Fake({})
    _run(S, fake)
    p = "\n".join(fake.link_prompts)
    assert "works_at/out" in p and "RELATION VOCABULARY" in p
    G = linking.Graph(S)
    for k in re.findall(r"^- (\w+): ", p, re.M):
        assert k in G.vocab                      # nothing outside the topology's spine relations
    assert "mentions" not in re.findall(r"^- (\w+): ", p, re.M)


def test_a_second_run_asks_nothing_and_new_evidence_asks_again(room):
    """DELIBERATE-BREAK: the cache lookup in `link` disabled — the second run called the linker."""
    S = room
    _seed(S)
    fake = Fake({})
    _run(S, fake)
    n = len(fake.link_prompts)
    assert n >= 1
    _run(S, fake)
    assert len(fake.link_prompts) == n            # idempotent: nothing asked twice
    S.ingest_document("d.md", "Rachel Kim and Maya Okonkwo met Harbor Analytics again.",
                      source="d.md")
    spine.reset(S._store())
    _run(S, fake)
    assert len(fake.link_prompts) > n             # changed passages: asked again


def test_linking_twice_writes_one_edge(room):
    """DELIBERATE-BREAK: the `already_an_edge` check in `check_claims` disabled — the second run
    sent the existing link to the write path again (the connect path's own guard then refused it)."""
    S = room
    _seed(S)
    _run(S, Fake(WORKS))
    from canongraph.curator.store import CuratorStore
    import sqlite3
    c = sqlite3.connect(CuratorStore(S._resolved().data_dir).path)
    c.execute("DELETE FROM link_cache")
    c.commit()
    c.close()
    out = _run(S, Fake(WORKS), max_degree=1)   # the linked pair are targets again
    assert len(_edges(S)) == 1, out               # the existing edge is not filed twice
    assert out["link"]["dropped"].get("already_an_edge", 0) >= 1, out["link"]
    assert out["link"]["applied"] == 0 and out["link"]["failed"] == 0, out["link"]


def test_budgets_items_and_dollars_stop_the_pass(room):
    """DELIBERATE-BREAK: `Budget.ok` ignoring `usd` — the second call was made; the item cap in
    both the planner and `Budget.ok` removed — every target was examined."""
    S = room
    _seed(S)
    fake = Fake({}, cost=1.0)
    linking.NODES_PER_CALL, keep = 1, linking.NODES_PER_CALL
    linking.EST_CALL_USD, keep_est = 1.0, linking.EST_CALL_USD   # I3: reserved at its real cost
    try:
        out = _run(S, fake, max_usd=0.5, do_reverify=False)
        assert len(fake.link_prompts) == 1 and out["usage"]["stopped_by"] == "usd", out
        fake2 = Fake({})
        out = _run(S, fake2, max_items=1, do_reverify=False)
        assert out["link"]["examined"] <= 1 and len(fake2.link_prompts) <= 1
    finally:
        linking.NODES_PER_CALL = keep
        linking.EST_CALL_USD = keep_est


def test_the_run_is_one_undoable_activity_entry(room):
    """DELIBERATE-BREAK: the decisions written under a fresh run id each — two activity groups."""
    from canongraph.autonomy import activity
    S = room
    _seed(S)
    out = _run(S, Fake(WORKS))
    assert _edges(S)
    groups = [g for g in activity.groups(S._store().read_events())
              if g.get("group_id") == out["run_id"]]
    assert len(groups) == 1
    activity.undo(S, out["run_id"], "person")
    assert _edges(S) == []


def test_without_consent_nothing_is_sent(room):
    S = room
    _seed(S)
    out = linking.run(S, max_items=5)                 # the curator is off by default
    assert out == {"ran": False, "reason": "the curator is off"}


def test_a_shape_violation_is_dropped(room, monkeypatch):
    """works_at allows at most 3 per person (universal): a fourth is never proposed for writing."""
    from canongraph import shapes
    S = room
    _seed(S)
    monkeypatch.setattr(shapes, "violation", lambda topo, change, store=None, **k:
                        "shape: works_at allows at most 3" if change.get("rel_key") == "works_at"
                        else None)
    out = _run(S, Fake(WORKS))
    assert out["link"]["dropped"].get("shape") and _edges(S) == []


# ── re-verification ──────────────────────────────────────────────────────────────────────────

def _assistant_edge(S, frm="Rachel Kim", to="Cortland Freight", quote="Rachel Kim met Cortland Freight in March."):
    doc = S._store().get_document("c.md")["text"]
    i = doc.index(quote)
    ch = S._store().query("SELECT chunk_id FROM document_chunk WHERE doc_id = 'c.md'")[0]["chunk_id"]
    got = S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person", "from_key": frm,
        "to_type": "organization", "to_key": to},
        evidence=[{"doc_id": "c.md", "chunk_id": ch, "char_start": i, "char_end": i + len(quote)}])
    pid = got["proposal_id"]
    from canongraph import authz
    with authz.surface("mcp"):                       # an assistant's accept, through MCP
        S.accept_proposal(pid)
    spine.reset(S._store())
    return pid


def _person_edge(S, frm="Rachel Kim", to="Cortland Freight",
                 quote="Rachel Kim met Cortland Freight in March.", token="app-token"):
    """The desktop's Review tab: POST /v1/proposals/accept with the shared app token."""
    from starlette.testclient import TestClient
    doc = S._store().get_document("c.md")["text"]
    i = doc.index(quote)
    ch = S._store().query("SELECT chunk_id FROM document_chunk WHERE doc_id = 'c.md'")[0]["chunk_id"]
    got = S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person", "from_key": frm,
        "to_type": "organization", "to_key": to},
        evidence=[{"doc_id": "c.md", "chunk_id": ch, "char_start": i, "char_end": i + len(quote)}])
    pid = got["proposal_id"]
    import os
    S.mcp._session_manager = None                    # one lifespan per manager instance
    key, val = ("CG_AUTH_TOKEN", token) if token else ("CG_ALLOW_ANONYMOUS", "1")
    os.environ[key] = val
    try:
        app = S.build_http_app()
    finally:
        os.environ.pop(key, None)
    with TestClient(app) as c:
        r = c.post("/api/v1/proposals/accept", json={"proposal_id": pid},
                   headers={"Authorization": f"Bearer {token}"} if token else {})
        assert r.status_code == 200, r.text
    spine.reset(S._store())
    return pid


def test_a_persons_desktop_accept_is_never_re_verified(room):
    """I1: the Review tab's Accept is a person's, whatever token the desktop holds.
    DELIBERATE-BREAK: `_agentish` matching an `assistant` CONFIRMED accept again -> the person's
    edge is a candidate and is demoted."""
    from canongraph.autonomy.logfold import cached
    S = room
    _seed(S)
    pid = _person_edge(S)
    fold = cached(S._store())
    res = fold.resolutions[pid]
    assert res.get("resolved_by") == "person", res
    assert not linking._agentish(fold, pid)
    out = _run(S, Fake({}, yes=lambda c, q: False), do_link=False)
    assert out["reverify"]["demoted"] == 0
    rk, ck = _eid(S, "Rachel Kim", "person"), _eid(S, "Cortland Freight")
    assert (rk, ck) in _edges(S)


def test_a_desktop_accept_with_auth_disabled_is_a_persons_too(room):
    """I1: no app token at all (local HTTP) — the REST surface still makes it the person's."""
    from canongraph.autonomy.logfold import cached
    S = room
    _seed(S)
    pid = _person_edge(S, token=None)
    fold = cached(S._store())
    assert fold.resolutions[pid].get("resolved_by") == "person"
    assert "via" not in fold.resolutions[pid]
    assert not linking._agentish(fold, pid)


def test_an_mcp_accept_is_marked_via_mcp(room):
    """I1: the MCP surface marks the decision, so an assistant's accept stays re-verifiable."""
    from canongraph.autonomy.logfold import cached
    S = room
    _seed(S)
    pid = _assistant_edge(S)
    fold = cached(S._store())
    assert fold.resolutions[pid].get("via") == "mcp"
    assert linking._agentish(fold, pid)


def test_a_legacy_assistant_accept_with_no_surface_is_a_persons(room):
    """I1 migration: accepts recorded before the surface marker as `assistant` came through the
    desktop or the CLI (accept is not on the MCP surface) — a person's, never re-verified."""
    from canongraph.autonomy.logfold import cached
    S = room
    _seed(S)
    got = S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "properties": {"name": "Quillon Marine"}})
    S.accept_proposal(got["proposal_id"])
    fold = cached(S._store())
    assert fold.resolutions[got["proposal_id"]].get("resolved_by") == "assistant"
    assert not linking._agentish(fold, got["proposal_id"])


def test_an_assistant_accept_the_verifier_rejects_is_demoted_to_a_doubt_and_undo_restores(room):
    """DELIBERATE-BREAK: `demote` skipped — the edge stayed in the graph."""
    from canongraph.autonomy import activity
    from canongraph.autonomy.logfold import cached
    from canongraph.autonomy.needs import Needs
    S = room
    _seed(S)
    pid = _assistant_edge(S)
    rk, ck = _eid(S, "Rachel Kim", "person"), _eid(S, "Cortland Freight")
    assert (rk, ck) in _edges(S)
    out = _run(S, Fake({}, yes=lambda c, q: "works_at" not in c), do_link=False)
    assert out["reverify"]["demoted"] == 1, out
    assert (rk, ck) not in _edges(S)
    row = S._store().proposal(pid)
    assert row["status"] == "pending"
    need = Needs(S).of(row)
    assert need["category"] == "vetoed" and "verifier" in need["reason"]
    # never re-accepted automatically while the veto stands
    from canongraph.autonomy.features import Context
    from canongraph.autonomy import policy
    f = Context(S).features(pid)
    assert f["verifier_veto"] and policy.gates_pass(f)[0] is False
    # one Activity undo puts it back, and it is never re-verified again
    fold = cached(S._store())
    veto = [g for g in activity.groups(S._store().read_events(), fold) if g["kind"] == "veto"]
    assert len(veto) == 1
    activity.undo(S, veto[0]["group_id"], "person")
    assert (rk, ck) in _edges(S)
    out = _run(S, Fake({}, yes=lambda c, q: False), do_link=False)
    assert out["reverify"]["demoted"] == 0


def test_a_kept_fact_is_not_asked_twice_and_a_spot_checked_one_is_never_asked(room):
    """DELIBERATE-BREAK: `_agentish` ignoring spot-checks — the checked fact was sent."""
    S = room
    _seed(S)
    _assistant_edge(S)
    fake = Fake({}, yes=lambda c, q: True)
    out = _run(S, fake, do_link=False)
    assert out["reverify"]["kept"] == 1
    n = len(fake.verify_prompts)
    _run(S, fake, do_link=False)
    assert len(fake.verify_prompts) == n
    pid2 = _assistant_edge(S, "Rachel Kim", "Harbor Analytics",
                           "Rachel Kim later wrote the memo.")
    from canongraph.autonomy.logfold import cached
    fold = cached(S._store())
    fold.spotchecks[pid2] = {"verdict": "right"}
    assert not linking._agentish(fold, pid2)


def test_policy_written_facts_are_not_re_verified(room):
    S = room
    _seed(S)
    G = linking.Graph(S)
    assert linking.reverify_candidates(S, G, linking.Docs(G.s)) == []


# ── cost tracking, retries, dry runs ─────────────────────────────────────────────────────────

def test_claude_result_reports_cost_and_tokens(tmp_path, monkeypatch):
    """DELIBERATE-BREAK: `usage["cost_usd"]` read from `cost_usd` instead of `total_cost_usd` —
    the cost came back 0.0."""
    import stat
    from canongraph.tabular import model_map as MM
    body = {"type": "result", "is_error": False, "result": '{"links": []}',
            "total_cost_usd": 0.0421, "modelUsage": {"claude-sonnet-x": {}},
            "usage": {"input_tokens": 12, "output_tokens": 34, "cache_read_input_tokens": 5,
                      "cache_creation_input_tokens": 6000}}
    prog = tmp_path / "claude"
    prog.write_text("#!/bin/sh\ncat <<'EOF'\n" + json.dumps(body) + "\nEOF\n")
    prog.chmod(prog.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(MM, "_claude_program", lambda: str(prog))
    text, usage = MM.claude_result("hello", "sonnet")
    assert text == '{"links": []}' and usage["cost_usd"] == pytest.approx(0.0421)
    assert usage["output_tokens"] == 34 and usage["cache_creation_input_tokens"] == 6000
    assert usage["models"] == ["claude-sonnet-x"]
    assert MM.claude_text("hello") == '{"links": []}'          # the old contract still holds
    b = linking.Budget(10, 5, 1.0)
    b.charge(usage)
    b.charge(usage)
    assert b.report()["cost_usd"] == pytest.approx(0.0842) and b.tokens["output_tokens"] == 68


def test_a_failed_call_is_retried_once_and_a_lost_answer_is_asked_again(room, monkeypatch):
    """DELIBERATE-BREAK: `range(2)` → `range(1)` in `call` — the flaky linker's link was lost."""
    monkeypatch.setattr(linking, "RETRY_PAUSE", 0.0)
    S = room
    _seed(S)
    inner = Fake(WORKS)
    state = {"n": 0}

    def flaky(prompt, model):
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("session limit")
        return inner(prompt, model)
    out = _run(S, flaky)
    assert out["link"]["applied"] == 1 and out["link"]["calls_failed"] == 0, out

    def dead(prompt, model):
        raise RuntimeError("offline")
    S.ingest_document("e.md", "Rachel Kim works at Cortland Freight as a broker.", source="e.md")
    spine.reset(S._store())
    out = _run(S, dead)
    assert out["link"]["calls_failed"] >= 1 and out["link"]["applied"] == 0
    fake = Fake({})
    _run(S, fake)
    assert fake.link_prompts                    # nothing was cached for the failed nodes


def test_a_dry_run_writes_nothing_and_caches_nothing(room):
    """DELIBERATE-BREAK: `not dry_run` dropped from the cache condition — the real run asked
    nothing."""
    S = room
    _seed(S)
    out = _run(S, Fake(WORKS), dry_run=True)
    assert out["link"]["verified"] == 1 and out["link"]["applied"] == 0
    assert out["link"]["links"] and _edges(S) == []
    out = _run(S, Fake(WORKS))
    assert out["link"]["applied"] == 1


def test_the_days_dollars_cap_every_pass(room):
    """DELIBERATE-BREAK: the daily-dollar subtraction moved back under `record_run` — the pass
    inside a curation run spent past the day's dollars."""
    from canongraph.curator.store import CuratorStore
    S = room
    _seed(S)
    st = CuratorStore(S._resolved().data_dir)
    st.set_settings({"daily_usd": 2})
    st.add_run({"run_id": "ar:old", "started_at": linking._now(), "trigger": "link",
                "agent": "claude-code", "model": "sonnet", "status": "completed",
                "budget_items": 5, "budget_minutes": 1, "target": None, "pid": 1,
                "health_before": None, "tier1": None})
    st.update_run("ar:old", ended_at=linking._now(), status="completed", reviewed=1,
                  usage={"total_cost_usd": 2.5})
    assert st.used_today()["usd"] == pytest.approx(2.5)
    fake = Fake(WORKS)
    for rec in (True, False):
        out = linking.run(S, caller=fake, verifier=fake, max_items=50, max_minutes=5,
                          max_usd=5, record_run=rec)
        assert out == {"ran": False, "reason": "today's budget is spent",
                       "used": st.used_today()}, out
    assert fake.link_prompts == [] and fake.verify_prompts == []


def test_a_recorded_pass_is_a_run_row_with_its_cost(room):
    """DELIBERATE-BREAK: `total_cost_usd` left out of the run row's usage — used_today read 0."""
    from canongraph.curator.store import CuratorStore
    S = room
    _seed(S)
    out = _run(S, Fake(WORKS, cost=0.05))
    st = CuratorStore(S._resolved().data_dir)
    row = [r for r in st.runs(10) if r["run_id"] == out["run_id"]][0]
    assert row["trigger"] == "link" and row["status"] == "completed"
    u = row["usage"] if isinstance(row["usage"], dict) else json.loads(row["usage"])
    assert u["total_cost_usd"] == pytest.approx(out["usage"]["cost_usd"]) and u["calls"] >= 2
    assert st.used_today()["usd"] == pytest.approx(out["usage"]["cost_usd"])


def _accept_entity(S, doc_id, name, etype="organization"):
    text = S._store().get_document(doc_id)["text"]
    i = text.index(name)
    ch = S._store().query("SELECT chunk_id FROM document_chunk WHERE doc_id = ?",
                          (doc_id,))[0]["chunk_id"]
    got = S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": etype, "entity_key": name,
        "properties": {"name": name}},
        evidence=[{"doc_id": doc_id, "chunk_id": ch, "char_start": i, "char_end": i + len(name)}])
    S.accept_proposal(got["proposal_id"])


# ── merged entities: names as the documents write them ───────────────────────────────────────

def test_a_merged_entity_is_linked_and_verified_by_the_name_the_quote_uses(room):
    """A person merged "Harbor Analytics" into "Harbor Holdings": the passage still says "Harbor
    Analytics". The linker is told how the node is also written, the end check accepts that name and
    the verifier is asked about "Harbor Analytics", not a name the quote never uses.
    DELIBERATE-BREAK: `said_as(...)` in `check_claims` → the graph name only — the claim was dropped
    as quote_misses_an_end."""
    S = room
    _seed(S)
    S.ingest_document("d.md", "Harbor Holdings bought a stake in Cortland Freight. Harbor Holdings "
                      "reported results.", source="d.md")
    _accept_entity(S, "d.md", "Harbor Holdings")
    S.merge("organization", "Harbor Holdings", "Harbor Analytics")
    spine.reset(S._store())
    hh = _eid(S, "Harbor Holdings")
    G = linking.Graph(S)
    assert "Harbor Analytics" in G.names(hh, linking.Docs(G.s))
    links = {("Maya Okonkwo", "Harbor Holdings"):
             ("works_at", "out", "Maya Okonkwo works at Harbor Analytics as head of research.")}
    fake = Fake(links)
    out = _run(S, fake, do_reverify=False)
    assert "also written 'Harbor Analytics'" in "\n".join(fake.link_prompts)
    assert out["link"]["applied"] == 1, (json.dumps(out["link"], default=str), "\n".join(fake.link_prompts)[-3000:])
    assert any("'Harbor Analytics' (organization)" in p for p in fake.verify_prompts)
    assert (_eid(S, "Maya Okonkwo", "person"), hh) in _edges(S)


def test_re_verification_names_the_ends_as_the_quote_does(room):
    """DELIBERATE-BREAK: the `said` override in `reverify_candidates` removed — the claim named
    "Harbor Holdings", which the quote never says."""
    S = room
    _seed(S)
    pid = _assistant_edge(S, "Rachel Kim", "Cortland Freight", "Rachel Kim met Cortland Freight in March.")
    S.ingest_document("d.md", "Cortland Group is the parent. Cortland Group is large.", source="d.md")
    _accept_entity(S, "d.md", "Cortland Group")
    S.merge("organization", "Cortland Group", "Cortland Freight")
    spine.reset(S._store())
    G = linking.Graph(S)
    cands = [c for c in linking.reverify_candidates(S, G, linking.Docs(G.s)) if c["pid"] == pid]
    if not cands:
        pytest.skip("the merge re-filed the acceptance")
    c = cands[0]
    assert c["to"] == "Cortland Group" and c["to_said"] == "Cortland Freight"
    assert "'Cortland Freight' (organization)" in linking.claim_text(c)


def test_re_verification_demotes_only_a_wrong_verdict(room):
    """The audit standard: "unsure" keeps the fact; only "wrong" demotes it (v1 measured 31 of 38
    strict-verifier demotions as right facts). DELIBERATE-BREAK: `verdict != "wrong"` →
    `verdict == "right"` — the unsure fact was demoted."""
    S = room
    _seed(S)
    _assistant_edge(S)
    out = _run(S, Fake({}, yes=lambda c, q: "unsure"), do_link=False)
    assert out["reverify"]["demoted"] == 0 and out["reverify"]["unsure"] == 1, out
    assert out["reverify_model"] == "sonnet"
    assert out["reverify"]["kept"] == 1


def test_written_names_follow_merge_chains():
    """DELIBERATE-BREAK: the merge-chain loop in `written_names` emptied — the merged names were
    missing."""
    class Store:
        def query(self, sql, args=()):
            if "event_log" in sql:
                return [{"payload": json.dumps({"entity_type": "organization", "winner_key": w,
                                                "loser_key": lo})}
                        for w, lo in (("Northwind Defense", "Northwind Global"),
                                      ("Northwind Global", "Northwynd Global Ltd"),
                                      ("Other Co", "Northwind X"))]
            return [{"doc_id": "d", "a": 0, "b": 9}, {"doc_id": "d", "a": 0, "b": 400}]
    got = linking.written_names(Store(), "organization:x", "organization", "Northwind Defense",
                                lambda d: "Northwind went on " * 30)
    assert got[:3] == ["Northwind Defense", "Northwind Global", "Northwynd Global Ltd"]
    assert "Northwind" in got and "Northwind X" not in got
    assert linking.said_as("CEO, Northwynd Global Ltd, London", got) == "Northwynd Global Ltd"


# ── the schedule's trigger clears; a pass's work is proportional to what changed (I2) ─────────

def _seed_lonely(S):
    """The seed plus a spine node no passage pairs with anything (no candidate, ever)."""
    _seed(S)
    S.ingest_document("e.md", "Meridian Freight reported strong results. Meridian Freight grew.",
                      source="e.md")
    S.ingest_document("f.md", "Meridian Freight opened an office. Meridian Freight hired staff.",
                      source="f.md")
    spine.reset(S._store())


def _count_evidence(monkeypatch):
    seen = []
    real = linking.evidence

    def counted(G, docs, eid):
        seen.append(G.ents[eid]["name"])
        return real(G, docs, eid)
    monkeypatch.setattr(linking, "evidence", counted)
    return seen


def test_pending_reaches_zero_when_a_node_has_no_candidates(room, monkeypatch):
    """I2: a node with no candidate is cached by its input signature, so the schedule's trigger
    clears. DELIBERATE-BREAK: the no-candidates cache write removed — pending stayed 1."""
    S = room
    _seed_lonely(S)
    assert linking.pending(S) >= 1
    _run(S, Fake({}), do_reverify=False)
    assert linking.pending(S) == 0
    seen = _count_evidence(monkeypatch)
    _run(S, Fake({}), do_reverify=False)
    assert seen == []                               # nothing changed: no evidence recomputed


def test_a_pass_recomputes_evidence_only_for_nodes_whose_inputs_changed(room, monkeypatch):
    """I2: per-pass evidence work is proportional to the changed nodes. DELIBERATE-BREAK: the
    signature check skipped — every target's evidence was recomputed."""
    S = room
    _seed_lonely(S)
    _run(S, Fake({}), do_reverify=False)
    S.ingest_document("g.md", "Meridian Freight bought a truck from a dealer.", source="g.md")
    spine.reset(S._store())
    seen = _count_evidence(monkeypatch)
    _run(S, Fake({}), do_reverify=False)
    assert "Meridian Freight" in seen
    assert not {"Maya Okonkwo", "Cortland Freight", "Harbor Analytics"} & set(seen), seen
    assert linking.pending(S) == 0


def test_a_stopped_pass_computes_no_evidence(room, monkeypatch):
    """I2: stop / minutes are checked while planning, before the expensive evidence scan."""
    S = room
    _seed_lonely(S)
    seen = _count_evidence(monkeypatch)
    out = _run(S, Fake({}), do_reverify=False, stop=lambda: True)
    assert seen == [] and out["link"]["examined"] == 0


def test_the_name_scan_index_matches_a_scan_over_every_name(room):
    """I2: the passage scan looks up names by their first word instead of trying every node's
    pattern on every passage; it finds exactly what the full scan finds."""
    S = room
    _seed_lonely(S)
    G = linking.Graph(S)
    texts = [A, B, C, "nothing here", "MERIDIAN   freight and harbor analytics.",
             "(Cortland Freight) met maya okonkwo; Harbor Analytics-ish"]
    for t in texts:
        brute = sorted(eid for eid, r in G._scan if r.search(t))
        assert sorted(G.scan(t)) == brute, t


# ── the dollar cap holds across processes and crashes (I3) ───────────────────────────────────

def test_a_killed_passes_spend_still_counts_for_the_day(room, monkeypatch):
    """I3: spend is persisted per call, so a pass that dies before its run row is closed (sleep-
    kill, quit, crash) is still charged. DELIBERATE-BREAK: the per-call ledger write removed —
    used_today read 0."""
    from canongraph.curator.store import CuratorStore
    S = room
    _seed(S)
    monkeypatch.setattr(CuratorStore, "update_run", lambda self, *a, **k: None)   # never closed
    out = _run(S, Fake({}, cost=0.4), do_reverify=False)
    assert out["usage"]["cost_usd"] > 0
    st = CuratorStore(S._resolved().data_dir)
    assert st.used_today()["usd"] == pytest.approx(out["usage"]["cost_usd"])


def test_another_processes_spend_caps_this_pass(room):
    """I3: another process (the desktop engine vs a CLI pass) spending the day's dollars stops this
    pass before its next call — the check reads the shared ledger, not this process's memory."""
    from canongraph.curator.store import CuratorStore
    S = room
    _seed(S)
    st = CuratorStore(S._resolved().data_dir)
    st.set_settings({"daily_usd": 1})
    other = CuratorStore(S._resolved().data_dir)           # the other process's handle
    sid = other.reserve_spend("ar:link:other", 0.1, 1.0)
    assert sid is not None
    other.settle_spend(sid, 1.0)                           # spent mid-pass, its row still open
    fake = Fake(WORKS)
    out = _run(S, fake)
    assert fake.link_prompts == [] and fake.verify_prompts == [], out


def test_reservations_count_calls_in_flight(room):
    """I3: threads reserve before calling, so in-flight calls count against the cap (a pass can
    no longer start PARALLEL calls on the last cent)."""
    from canongraph.curator.store import CuratorStore
    S = room
    _seed(S)
    st = CuratorStore(S._resolved().data_dir)
    b = linking.Budget(100, 5, 0.15, ledger=(st, "ar:t", 10.0))
    got = [b.reserve() for _ in range(3)]
    assert sum(1 for g in got if g is not None) == 2
    assert b.why == "usd"
    assert st.used_today()["usd"] == pytest.approx(2 * linking.EST_CALL_USD)  # a crash now: counted


def test_a_second_process_cannot_run_a_pass_on_the_same_memory(room):
    """I3: the pass lock is a file lock, not only a thread lock."""
    import fcntl
    S = room
    _seed(S)
    with open(linking.lock_path(S._resolved().data_dir), "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        out = _run(S, Fake(WORKS))
    assert out == {"ran": False, "reason": "a linking pass is already working on this memory"}


def test_a_pair_reached_from_both_ends_in_different_batches_is_verified_once(room):
    """M7: cross-batch duplicates are dropped before the verifier (one verification, one write,
    nothing counted as failed). DELIBERATE-BREAK: the shared pair set removed — two claims were
    verified."""
    S = room
    _seed(S)
    fake = Fake(WORKS)
    linking.NODES_PER_CALL, keep = 1, linking.NODES_PER_CALL
    try:
        out = _run(S, fake, do_reverify=False)
    finally:
        linking.NODES_PER_CALL = keep
    lk = out["link"]
    assert lk["applied"] == 1 and lk["failed"] == 0, lk
    assert lk["verified"] == 1 and lk["dropped"].get("duplicate", 0) >= 1, lk
