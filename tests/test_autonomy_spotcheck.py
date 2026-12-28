"""Deliverable 3 — the spot-check sampler and per-type precision.

The ENGINE picks the sample (stratified, hash-ordered, the same cards until answered); an answer
is accepted only for a card the engine is serving; answers are the only calibration data; enough
right answers promote a type (an event) and the sweep then auto-accepts on score."""
from starlette.testclient import TestClient

from canongraph.autonomy import logfold, policy, spotcheck
from tests.autonomy_fixtures import find, mem  # noqa: F401

PEOPLE_DOC = ("Maya Okonkwo, Tom Albrecht, Rachel Kim, Elena Brandt and Samuel Ortega met "
              "Daniel Ferreira. Kestrel Growth Partners and Northbeam Ventures attended.")


def test_the_engine_serves_a_stratified_deterministic_sample(mem):
    """Round-robin across types, the same cards on every request until answered.

    DELIBERATE-BREAK (applied, failed, restored): `next_cards` taking strata in plain sorted
    order without the round-robin — the first two cards were both `organization` and the
    stratification assert failed."""
    S = mem
    S.ingest_document("a.md", PEOPLE_DOC, source="a.md")
    c1 = spotcheck.next_cards(S, 4)
    c2 = spotcheck.next_cards(S, 4)
    assert [c["id"] for c in c1] == [c["id"] for c in c2]
    assert {c["type"] for c in c1[:2]} == {"person", "organization"}, [c["type"] for c in c1]
    card = c1[0]
    assert card["quote"] and card["claim"] and card["doc_id"] == "a.md"
    assert card["question"] and card["status"] == "tentative"      # round 2: written at once


def test_an_answer_must_be_for_a_card_the_engine_is_serving(mem, monkeypatch):
    """The user can answer the sample, never choose it.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `pid not in serving` refusal in
    `spotcheck.answer` (building a card for any proposal instead) — the rejected, never-served
    proposal's answer came back 200 and was recorded."""
    S = mem
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "off")
    S.ingest_document("a.md", PEOPLE_DOC, source="a.md")
    (tom,) = find(S, "Tom Albrecht")
    S.reject_proposal(tom["proposal_id"], reason="no")
    client = TestClient(S.build_rest_app())
    r = client.post("/v1/spotcheck/answer", json={"id": f"sc:{tom['proposal_id']}",
                                                   "verdict": "right"})
    assert r.status_code == 400 and "serving" in r.json()["error"]
    assert logfold.cached(S._store()).spotcheck_events == []


def test_answers_decide_the_finding_and_feed_only_its_stratum(mem, monkeypatch):
    """right -> accepted (confirmed) · wrong -> rejected · unsure -> recorded, uncounted."""
    S = mem
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "off")
    S.ingest_document("a.md", PEOPLE_DOC, source="a.md")
    client = TestClient(S.build_rest_app())
    cards = client.get("/v1/spotcheck/next?n=3").json()["cards"]
    verdicts = ["right", "wrong", "unsure"]
    for c, v in zip(cards, verdicts):
        r = client.post("/v1/spotcheck/answer", json={"id": c["id"], "verdict": v})
        assert r.status_code == 200, r.text
    rows = {p["proposal_id"]: p for p in S.list_proposals(None, None, 100)["proposals"]}
    assert rows[cards[0]["proposal_id"]]["status"] == "accepted"
    assert rows[cards[1]["proposal_id"]]["status"] == "rejected"
    assert rows[cards[2]["proposal_id"]]["status"] == "pending"
    name = cards[0]["change"]["entity_key"]
    assert S.describe_entity(name)["trust"] == "confirmed"
    f = logfold.cached(S._store())
    st = policy.stats(f.spotcheck_events)
    assert sum(s["n"] for s in st.values()) == 2 and sum(s["unsure"] for s in st.values()) == 1
    again = client.post("/v1/spotcheck/answer", json={"id": cards[0]["id"], "verdict": "wrong"})
    assert again.json().get("already_answered")


def test_a_wrong_answer_on_an_auto_accepted_finding_undoes_it(mem):
    """The engine's own acceptances stay in the sample (so precision keeps being measured after
    promotion). One answered `wrong` is undone — fact and decision purged — and rejected."""
    from canongraph.autonomy import engine
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", "Tom Albrecht runs sales.", source="a.md")
    (tom,) = find(S, "Tom Albrecht")
    assert tom["status"] == "accepted"
    card = next(c for c in spotcheck.next_cards(S, 10) if c["proposal_id"] == tom["proposal_id"])
    assert card["status"] == "auto"
    out = spotcheck.answer(S, card["id"], "wrong", "joe")
    assert out["effect"] == "undone_and_rejected"
    assert S.describe_entity("Tom Albrecht").get("found") is False
    assert find(S, "Tom Albrecht")[0]["status"] == "rejected"


def test_enough_right_answers_promote_the_type_and_the_sweep_follows(mem, monkeypatch):
    """With the bar reachable in a test (min_n 3, local_min 3, z 0.5, bar 0.7), three right answers on `person` promote
    it to `on` — an `autonomy_policy_changed` event — and the pending person findings above the
    threshold are accepted by the sweep as `auto` (rule `calibrated`).

    DELIBERATE-BREAK (applied, failed, restored): `spotcheck.answer` not calling
    `engine.apply_transitions` — no promotion event and the transitions assert failed."""
    S = mem
    monkeypatch.setenv("CG_AUTONOMY_MIN_N", "3")
    monkeypatch.setenv("CG_AUTONOMY_Z", "0.5")
    monkeypatch.setenv("CG_AUTONOMY_BAR", "0.7")        # Beta(4, 1) at q = 0.31 is 0.745
    monkeypatch.setenv("CG_AUTONOMY_LOCAL_MIN", "3")
    S.ingest_document("a.md", PEOPLE_DOC, source="a.md")
    S.ingest_document("b.md", "Priya Venkataraman leads the platform team.", source="b.md")
    for _ in range(3):
        c = next(c for c in spotcheck.next_cards(S, 20) if c["type"] == "person")
        spotcheck.answer(S, c["id"], "right", "joe")
    f = logfold.cached(S._store())
    assert [(e["cause"], e["type"], e["mode"]) for e in f.policy_events] == \
        [("promotion", "person", "on")]
    # round 2: the pending person findings were already TENTATIVE facts; promotion upgrades them
    rules = {u.get("rule") for u in f.upgrades.values()}
    assert "calibrated" in rules, f.upgrades
    trusts = {n: S.describe_entity(n)["trust"] for n in (
        "Maya Okonkwo", "Tom Albrecht", "Rachel Kim", "Elena Brandt", "Samuel Ortega",
        "Daniel Ferreira", "Priya Venkataraman")}
    assert sorted(set(trusts.values())) == ["auto", "confirmed"], trusts   # none left tentative
    body = TestClient(S.build_rest_app()).get("/v1/autonomy").json()
    person = next(x for x in body["strata"] if (x["kind"], x["type"]) == ("entity", "person"))
    assert person["mode"] == "on" and person["n"] == 3 and person["lower"] >= 0.7
    assert body["transitions"][0]["cause"] == "promotion"


def test_spotcheck_next_is_a_read_and_answer_is_a_write(mem, monkeypatch):
    S = mem
    S.ingest_document("a.md", PEOPLE_DOC, source="a.md")
    monkeypatch.setenv("CG_TOKENS", "r:tokR:reader")
    client = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer tokR"}
    cards = client.get("/api/v1/spotcheck/next?n=2", headers=h).json()["cards"]
    assert cards
    r = client.post("/api/v1/spotcheck/answer", json={"id": cards[0]["id"], "verdict": "right"},
                    headers=h)
    assert r.status_code == 403


def test_a_spotcheck_settles_a_tentative_fact(mem):
    """Round 2: `right` upgrades a TENTATIVE fact to `confirmed`; `wrong` removes it (fact and
    decision purged, as an undo does) and rejects the finding.

    DELIBERATE-BREAK (applied, failed, restored): `trust.resolution_trust` ignoring spot-check
    answers — the answered-right fact still read `tentative`."""
    S = mem
    S.ingest_document("a.md", PEOPLE_DOC, source="a.md")
    cards = [c for c in spotcheck.next_cards(S, 20) if c["status"] == "tentative"]
    right, wrong = cards[0], cards[1]
    assert spotcheck.answer(S, right["id"], "right", "joe")["effect"] == "confirmed"
    assert S.describe_entity(right["change"]["entity_key"])["trust"] == "confirmed"
    assert spotcheck.answer(S, wrong["id"], "wrong", "joe")["effect"] == "undone_and_rejected"
    assert S.describe_entity(wrong["change"]["entity_key"]).get("found") is False


def test_card_context_does_not_overlap_the_quote(mem):
    """2.1 gap 5: `context_before + quote + context_after` is contiguous document text — the
    context surrounds the quoted SENTENCE, not the extracted span inside it.

    DELIBERATE-BREAK (applied, failed, restored): taking the context around the span again —
    the joined text repeated part of the sentence and the contiguity assert failed."""
    S = mem
    text = ("The board met in Boston. Maya Okonkwo is the Chief Executive Officer and chairs the "
            "board. Tom Albrecht runs sales. The next meeting is in July.")
    S.ingest_document("a.md", text, source="a.md")
    for c in spotcheck.next_cards(S, 10):
        joined = c["context_before"] + c["quote"] + c["context_after"]
        assert joined in text, c
        assert c["quote"].endswith(".") and c["quote"] in text
