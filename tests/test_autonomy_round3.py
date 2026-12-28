"""Round 3: (1) TENTATIVE facts are reachable by spot-checks, in their own stratum, without
biasing the calibration; (2) the tentative tier defaults ON only while the local model can veto,
otherwise it is a person's explicit choice (env or the admin-only per-memory setting)."""
from starlette.testclient import TestClient

from canongraph.autonomy import engine, logfold, policy, spotcheck
from tests.autonomy_fixtures import FakeModel, find, mem  # noqa: F401

DOC = "Tom Albrecht and Rachel Kim met Kestrel Growth Partners."


def test_a_below_threshold_tentative_fact_is_sampled_and_settled_without_calibrating(mem):
    """Score 0.90 < the `on` threshold 0.95: not in the calibration population, but written as
    tentative — and now served in its own `tentative` stratum. `right` confirms it, `wrong`
    removes it, and neither answer moves the type's precision statistics or the machine pool.

    DELIBERATE-BREAK (applied, failed, restored): `population` without the tentative branch —
    no card was served and the first assert failed. DELIBERATE-BREAK (applied, failed,
    restored): `policy.stats` counting `calibrates: false` answers — the person stratum appeared with n = 2."""
    S = mem
    FakeModel.conf = 0.90
    S.ingest_document("a.md", DOC, source="a.md")
    cards = spotcheck.next_cards(S, 10)
    assert cards and all(c["status"] == "tentative" and c["calibrates"] is False
                         for c in cards), cards
    assert {c["type"] for c in cards[:2]} == {"person", "organization"}       # stratified
    person = [c for c in cards if c["type"] == "person"]
    assert spotcheck.answer(S, person[0]["id"], "right", "joe")["effect"] == "confirmed"
    assert S.describe_entity(person[0]["change"]["entity_key"])["trust"] == "confirmed"
    assert spotcheck.answer(S, person[1]["id"], "wrong", "joe")["effect"] == \
        "undone_and_rejected"
    assert S.describe_entity(person[1]["change"]["entity_key"]).get("found") is False
    f = logfold.cached(S._store())
    assert [e["calibrates"] for e in f.spotcheck_events] == [False, False]
    assert policy.stats(f.spotcheck_events) == {}
    assert engine.stat_rows(S, f) == {}                           # nothing reached the pool


def test_without_a_model_tentative_is_still_the_default_and_says_it_is_unchecked(mem, monkeypatch):
    """No local model, no env switch: findings are still written as tentative at once (a new
    user's graph must not stay empty until a 2.7 GB model is downloaded — measured 12 entities / 0
    relations from 7 documents with it off, 37 / 9 with it on), and /autonomy says the facts are
    unchecked. An admin can turn it OFF for this memory; a writer token cannot.

    DELIBERATE-BREAK (applied, failed, restored): `policy.tentative_mode` returning disabled for
    `auto` without the model (the round-3 rule) — Tom Albrecht stays pending and the trust
    assertion fails."""
    S = mem
    monkeypatch.delenv("CG_AUTONOMY_TENTATIVE")
    S.ingest_document("a.md", DOC, source="a.md")
    assert S.describe_entity("Tom Albrecht")["trust"] == "tentative"
    monkeypatch.setenv("CG_TOKENS", "w:tokW:writer,a:tokA:admin")
    client = TestClient(S.build_http_app())
    st = client.get("/api/v1/autonomy", headers={"Authorization": "Bearer tokA"}).json()
    assert st["tentative"]["enabled"] is True and st["tentative"]["source"] == "auto"
    assert st["tentative"].get("model_checks") is False and "unchecked" in st["tentative"]["reason"]
    r = client.post("/api/v1/autonomy", json={"tentative": "off"},
                    headers={"Authorization": "Bearer tokW"})
    assert r.status_code == 403
    r = client.post("/api/v1/autonomy", json={"tentative": "off"},
                    headers={"Authorization": "Bearer tokA"})
    assert r.status_code == 200 and r.json()["tentative"]["enabled"] is False
    assert r.json()["tentative"]["source"] == "memory"
    assert client.post("/api/v1/autonomy", json={"tentative": "maybe"},
                       headers={"Authorization": "Bearer tokA"}).status_code == 400


def test_with_a_model_that_can_veto_tentative_is_the_default(mem, monkeypatch):
    S = mem
    monkeypatch.delenv("CG_AUTONOMY_TENTATIVE")
    monkeypatch.setattr(engine, "model_can_veto", lambda: True)
    st = engine.tentative_mode(S)
    assert st["enabled"] and st["source"] == "auto" and "local model" in st["reason"]
    engine.set_tentative(S, "off", "joe")                   # the memory's choice wins
    assert engine.tentative_mode(S)["enabled"] is False
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")      # the operator's switch wins over both
    assert engine.tentative_mode(S)["source"] == "env"
