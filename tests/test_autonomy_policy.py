"""Deliverable 4 — the policy engine: per-(kind, type) modes, promotion/demotion on a Wilson lower
bound, user overrides, hard exclusions, and the rule that only spot-checks calibrate."""
import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import engine, logfold, policy
from tests.autonomy_fixtures import find, mem  # noqa: F401


def _f(**kw):
    base = {"change_kind": "entity", "stratum": ("entity", "person"), "extractor": "gliner2",
            "verified_quote": True, "name_like": True, "ambiguous": False, "far": False,
            "ends_exist": True, "conflict": False, "history": False, "changes_existing": False,
            "undone": False, "corroborated": False, "min_independent": 1, "policy_score": 0.99,
            "score": 0.99, "scorer_veto": False, "awaiting_scorer": False}
    return {**base, **kw}


def _state(mode="earning", override=None, **kw):
    return {"kind": "entity", "type": "person", "mode": mode, "override": override,
            "effective": {"review": "off", "trust": "on"}.get(override, mode),
            "n": 0, "lower": 0.0, "precision": None, **kw}


def test_wilson_lower_bound_needs_about_25_perfect_answers_for_0_90():
    """One-sided 95% (z = 1.645): n/(n + z²) >= 0.9 needs n >= 25 with no errors — the reason
    `min_n` (20) alone never promotes."""
    assert policy.wilson_lower(20, 20, 1.645) < 0.90 <= policy.wilson_lower(25, 25, 1.645)
    assert policy.wilson_lower(0, 0) == 0.0
    assert policy.wilson_lower(90, 100, 1.645) < 0.90         # 90% observed is not 90% proven


def test_modes_decide_as_documented():
    """off: never · earning: only corroborated · on: calibrated score · overrides win.

    DELIBERATE-BREAK (applied, failed, restored): `decide` accepting in `earning` on score alone
    (its `mode == ON` branch widened to `mode in (ON, EARNING)`) — the uncorroborated earning
    finding auto-accepted and the second assert failed."""
    assert policy.decide(_f(corroborated=True, min_independent=2), _state())["auto"]
    assert not policy.decide(_f(), _state())["auto"]
    assert policy.decide(_f(), _state("on"))["auto"]
    assert not policy.decide(_f(policy_score=0.80), _state("on"))["auto"]
    assert not policy.decide(_f(corroborated=True), _state("off"))["auto"]
    assert not policy.decide(_f(corroborated=True), _state("on", override="review"))["auto"]
    assert policy.decide(_f(), _state("earning", override="trust"))["auto"]


@pytest.mark.parametrize("kind", ["merge", "alias", "extend", "schema_change"])
def test_identity_and_schema_decisions_are_never_automatic_even_when_trusted(kind):
    f = _f(change_kind=kind, corroborated=True, min_independent=3)
    v = policy.decide(f, _state("on", override="trust"))
    assert not v["auto"] and "never" in v["reason"]


@pytest.mark.parametrize("gate,value", [
    ("verified_quote", False), ("ambiguous", True), ("name_like", False), ("conflict", True),
    ("history", True), ("changes_existing", True), ("undone", True), ("scorer_veto", True),
    ("awaiting_scorer", True)])
def test_every_gate_blocks_whatever_the_mode(gate, value):
    v = policy.decide(_f(**{gate: value}, corroborated=True, min_independent=2),
                      _state("on", override="trust"))
    assert not v["auto"], (gate, v)


def test_a_relationship_needs_one_sentence_with_both_endpoints_and_both_ends_in_the_graph():
    rel = dict(change_kind="relationship", stratum=("relationship", "works_at"),
               corroborated=True, min_independent=2)
    assert policy.decide(_f(**rel), _state())["auto"]
    assert not policy.decide(_f(**rel, far=True), _state())["auto"]
    assert not policy.decide(_f(**rel, ends_exist=False), _state())["auto"]


def test_promotion_and_demotion_are_computed_from_spotcheck_answers():
    """earning -> on at n >= min_n and LB >= bar; on -> earning as soon as LB < bar. Round 2: the
    bound is the 5% quantile of the Beta(1 + right, 1 + wrong) posterior (with no pool), which for
    R perfect answers is 0.05^(1/(R+1)): 27 give 0.899, 28 give 0.902."""
    ans = [{"proposal_id": f"p{i}", "kind": "entity", "type": "person", "verdict": "right"}
           for i in range(28)]
    assert policy.transitions({}, policy.stats(ans[:27])) == []
    t = policy.transitions({}, policy.stats(ans))
    assert [(x["cause"], x["mode"]) for x in t] == [("promotion", "on")]
    modes = {("entity", "person"): {"mode": "on", "override": None}}
    worse = ans + [{"proposal_id": f"w{i}", "kind": "entity", "type": "person",
                    "verdict": "wrong"} for i in range(3)]
    t2 = policy.transitions(modes, policy.stats(worse))
    assert [(x["cause"], x["mode"]) for x in t2] == [("demotion", "earning")]
    # an answer given twice for one proposal counts once
    assert policy.stats(ans + ans[:1])[("entity", "person")]["n"] == 28
    # unsure is recorded, excluded from the precision
    s = policy.stats(ans[:3] + [{"proposal_id": "u", "kind": "entity", "type": "person",
                                 "verdict": "unsure"}])[("entity", "person")]
    assert (s["n"], s["unsure"], s["precision"]) == (3, 1, 1.0)


def test_bulk_accepts_and_rejects_are_never_calibration_data(mem, monkeypatch):
    """The Review queue's bulk accept is a person NOT looking; it must not move any statistic.

    DELIBERATE-BREAK (applied, failed, restored): folding `proposal_resolved` human accepts into
    `policy.stats` (counting them as right) — the person stratum showed n=3 after the bulk
    accept and the assert failed."""
    S = mem
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "off")        # keep them in the queue to bulk
    S.ingest_document("a.md", "Maya Okonkwo, Tom Albrecht and Rachel Kim met.", source="a.md")
    ids = [p["proposal_id"] for p in S.list_proposals("pending", None, 100)["proposals"]]
    r = TestClient(S.build_rest_app()).post("/v1/proposals/accept", json={"ids": ids})
    assert r.status_code == 200, r.text
    f = logfold.cached(S._store())
    assert policy.stats(f.spotcheck_events) == {}
    body = TestClient(S.build_rest_app()).get("/v1/autonomy").json()
    person = next(x for x in body["strata"] if (x["kind"], x["type"]) == ("entity", "person"))
    assert person["n"] == 0 and person["findings"]["confirmed"] == 3


def test_an_override_is_an_admin_act_and_an_event(mem, monkeypatch):
    """A `trust` override lets a type write unseen, so it is admin-only; it is recorded as an
    `autonomy_policy_changed` event and replays."""
    S = mem
    monkeypatch.setenv("CG_TOKENS", "w:tokW:writer,a:tokA:admin")
    client = TestClient(S.build_http_app())
    r = client.post("/api/v1/autonomy/override", json={"kind": "entity", "type": "person",
                                                        "mode": "trust"},
                    headers={"Authorization": "Bearer tokW"})
    assert r.status_code == 403
    r = client.post("/api/v1/autonomy/override", json={"kind": "entity", "type": "person",
                                                        "mode": "trust"},
                    headers={"Authorization": "Bearer tokA"})
    assert r.status_code == 200, r.text
    f = logfold.cached(S._store())
    assert [(e["cause"], e["override"]) for e in f.policy_events] == [("override", "trust")]
    st = client.get("/api/v1/autonomy", headers={"Authorization": "Bearer tokA"}).json()
    person = next(x for x in st["strata"] if (x["kind"], x["type"]) == ("entity", "person"))
    assert person["effective"] == "on" and person["override"] == "trust"


def test_autonomy_off_sends_everything_to_review(mem, monkeypatch):
    S = mem
    monkeypatch.setenv("CG_AUTONOMY", "off")
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", "Maya Okonkwo is the Chief Executive Officer.", source="a.md")
    assert all(p["status"] == "pending" for p in find(S, "Maya Okonkwo"))
