"""Round 2, deliverable 2 — pooled calibration across memories. Spot-check answers are about the
extractor, so a machine-local store pools them (counts and verdicts only — no content) and each
memory's promotion uses the pooled prior + its own evidence."""
import os
import sqlite3

import pytest

from canongraph.autonomy import calibration as C, engine, logfold, policy, spotcheck
from tests.autonomy_fixtures import mem  # noqa: F401


def test_the_beta_quantile_is_right():
    # Beta(a, 1): CDF x^a, so the q-quantile is q^(1/a)
    assert C.beta_lower(29, 1, 0.05) == pytest.approx(0.05 ** (1 / 29), abs=1e-9)
    # symmetric Beta(10, 10): the median is 0.5
    assert C.beta_lower(10, 10, 0.5) == pytest.approx(0.5, abs=1e-9)


def test_the_pool_is_a_capped_prior_local_evidence_still_counts():
    """A pool of 200 right answers counts as PRIOR_STRENGTH (30) pseudo-answers, so a memory
    whose own answers are mostly wrong is not carried by it."""
    good = C.posterior({"right": 0, "wrong": 0}, {"right": 200, "wrong": 0})
    assert good["pool_weight"] == pytest.approx(30 / 200) and good["effective_n"] == 30
    bad = C.posterior({"right": 2, "wrong": 8}, {"right": 200, "wrong": 0})
    assert bad["mean"] < 0.9


def test_promotion_needs_local_evidence_even_with_a_perfect_pool(monkeypatch):
    """The pooled prior may make a handful of local answers enough — never zero of them.

    DELIBERATE-BREAK (applied, failed, restored): dropping `s["n"] >= local_min` from
    `policy.transitions` — four local answers promoted on the pool and the first assert failed."""
    pool = {("entity", "person"): {"right": 60, "wrong": 0, "memories": 3}}
    local = [{"proposal_id": f"p{i}", "kind": "entity", "type": "person", "verdict": "right"}
             for i in range(5)]
    assert policy.transitions({}, policy.stats(local[:4], pool)) == []          # local_min 5
    (t,) = policy.transitions({}, policy.stats(local, pool))
    assert t["cause"] == "promotion" and t["stats"]["pooled_memories"] == 3
    assert policy.transitions({}, policy.stats(local, None)) == []              # alone: not yet


def _answer_all(S, verdict="right", typ="person", n=100):
    for _ in range(n):
        cards = [c for c in spotcheck.next_cards(S, 50) if c["type"] == typ]
        if not cards:
            return
        spotcheck.answer(S, cards[0]["id"], verdict, "joe")


PEOPLE = ("Maya Okonkwo, Tom Albrecht, Rachel Kim, Elena Brandt, Samuel Ortega and Daniel "
          "Ferreira met.")


def test_answers_in_one_memory_are_a_prior_in_another(mem, monkeypatch):
    """Memory A's person answers land in the machine store; memory B, which has answered only
    LOCAL_MIN of its own, is promoted on the pooled posterior — and its transition event records
    the pool that justified it. The store holds no names, quotes, proposal or document ids.

    DELIBERATE-BREAK (applied, failed, restored): `engine.stat_rows` ignoring the pool
    (`pool = None`) — memory B was not promoted and the transitions assert failed."""
    S = mem
    # Reachable on a toy memory: A's six answers alone reach 0.05^(1/7) = 0.65; B's three alone
    # 0.47; B's three on A's pool 0.05^(1/10) = 0.74 >= 0.70, effective n 9 >= 8.
    monkeypatch.setenv("CG_AUTONOMY_LOCAL_MIN", "3")
    monkeypatch.setenv("CG_AUTONOMY_MIN_N", "8")
    monkeypatch.setenv("CG_AUTONOMY_BAR", "0.7")
    from canongraph import profile as P
    for i in range(5):                      # memory A: five documents of people, all answered
        S.ingest_document(f"a{i}.md", PEOPLE.replace("met", f"met on day {i}"),
                          source=f"a{i}.md")
    _answer_all(S)
    fa = logfold.cached(S._store())
    a_stats = policy.stats(fa.spotcheck_events)[("entity", "person")]
    assert a_stats["right"] == 6
    assert not [e for e in fa.policy_events if e.get("cause") == "promotion"]
    P.create_profile("b", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("b")
    S._reset_backend()
    S.ingest_document("b.md", PEOPLE, source="b.md")
    _answer_all(S, n=3)
    f = logfold.cached(S._store())
    promos = [e for e in f.policy_events if e.get("cause") == "promotion"
              and e.get("type") == "person"]
    assert promos and promos[0]["stats"]["pooled_right"] >= 6, [
        (e.get("cause"), e.get("stats")) for e in f.policy_events]
    assert promos[0]["stats"]["n"] == 3
    # privacy: nothing but hashes, extractor, kind, type, verdict and time
    conn = sqlite3.connect(os.path.join(os.environ["CANONGRAPH_HOME"], C.FILENAME))
    dump = " ".join(str(v) for row in conn.execute("SELECT * FROM answer") for v in row)
    for leak in ("Maya", "Okonkwo", "prop:", "a0.md", "b.md", "harbor"):
        assert leak not in dump


def test_the_pool_is_machine_local_and_never_in_a_memory_log(mem):
    S = mem
    S.ingest_document("a.md", PEOPLE, source="a.md")
    _answer_all(S, n=2)
    kinds = {e["kind"] for e in S._store().read_events()}
    assert "spotcheck_answered" in kinds and not any("calibration" in k for k in kinds)
    assert os.path.exists(os.path.join(os.environ["CANONGRAPH_HOME"], C.FILENAME))
