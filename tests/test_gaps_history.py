"""2.1 gaps 1 + 2: `record_history` accept mode, and which value of a property's history is
current when one value is quote-dated and another only has its document's date."""
from starlette.testclient import TestClient

from canongraph.autonomy import engine
from tests.autonomy_fixtures import find, mem  # noqa: F401

CORPUS = "desktop/app/e2e/corpus/"


def _doc(name):
    return open(CORPUS + name, encoding="utf-8").read()


OVERVIEW = "Harbor Analytics - Management Overview.md"
LEADERSHIP = "Leadership Update - July 2026.md"
MINUTES_SENTENCE = ("# Harbor Analytics — Board Minutes, Q2 2026\n\n"
                    "Daniel Ferreira, Chief Financial Officer, presented the Q2 results: ARR of "
                    "$38.4M and a net loss of $1.2M for the quarter.")


def _pending_dan(S):
    return next(p for p in S.list_proposals("pending", None, 100)["proposals"]
                if p["change"].get("entity_key") == "Daniel Ferreira")


def test_a_quote_dated_value_outranks_a_later_documents_undated_value(mem):
    """The Leadership Update binds "became Chief Operating Officer … in July 2026"; the
    September Overview says CFO with no bound date. Even when a person accepts the Overview's CFO
    LAST (so the graph last wrote CFO), the history says CFO then COO, COO current — an undated
    fallback never supersedes a quote-bound date — and describe_entity reports it in
    `current_by_date`.

    DELIBERATE-BREAK (applied, failed, restored): the round-2 ordering (sort every value by
    from_month, fallbacks included; current = the graph's value) — CFO (Sept) sorted after COO
    (July) and was flagged current; the order assert failed."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("leadership.md", _doc(LEADERSHIP), source="leadership.md")
    dan = S.describe_entity("Daniel Ferreira")
    assert dan["properties"]["role"] == "Chief Operating Officer"
    S.ingest_document("overview.md", _doc(OVERVIEW), source="overview.md")
    S.accept_proposal(_pending_dan(S)["proposal_id"], actor="joe")      # the graph now says CFO
    dan = S.describe_entity("Daniel Ferreira")
    assert dan["properties"]["role"] == "Chief Financial Officer"
    hist = dan["property_history"]["role"]
    assert [(h["value"], h["current"]) for h in hist] == [
        ("Chief Financial Officer", False), ("Chief Operating Officer", True)], hist
    assert hist[1]["time_scope"]["valid_from"] == "2026-07"
    assert hist[0]["time_scope"]["text"] == "document date"
    assert dan["current_by_date"] == {"role": "Chief Operating Officer"}


def test_with_no_quote_dated_value_the_graph_decides_as_before(mem):
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", "Daniel Ferreira is the Chief Financial Officer.", source="a.md")
    S.ingest_document("b.md", "Daniel Ferreira is the Chief Operating Officer.", source="b.md")
    S.accept_proposal(_pending_dan(S)["proposal_id"], actor="joe")
    dan = S.describe_entity("Daniel Ferreira")
    cur = [h["value"] for h in dan["property_history"]["role"] if h["current"]]
    assert cur == ["Chief Operating Officer"] and "current_by_date" not in dan


def test_an_older_finding_is_recorded_as_history_by_itself_and_undo_gives_it_back(mem):
    """CG 2.7 (gap: suggested history was not automatic). COO since July is current; the Q2
    minutes' CFO is an OLDER value — the engine records it as dated history itself (the current
    value never moves), says so in the activity feed, and the group's undo sends the finding back
    to Review, where a person's `record_history` does the same thing by hand.

    DELIBERATE-BREAK (applied, failed, restored): `engine.older_history_plan` returning None —
    the CFO finding stayed pending and the first assert failed; `_accept_batch` ignoring
    `drop_properties` — the role became CFO and the current-value assert failed."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("leadership.md", _doc(LEADERSHIP), source="leadership.md")
    S.ingest_document("minutes.md", MINUTES_SENTENCE, source="minutes.md")
    assert not [p for p in S.list_proposals("pending", None, 100)["proposals"]
                if p["change"].get("entity_key") == "Daniel Ferreira"]
    dan = S.describe_entity("Daniel Ferreira")
    assert dan["properties"]["role"] == "Chief Operating Officer"
    hist = dan["property_history"]["role"]
    assert [(h["value"], h["current"]) for h in hist] == [
        ("Chief Financial Officer", False), ("Chief Operating Officer", True)]
    client = TestClient(S.build_rest_app())
    entry = next(e for e in client.get("/v1/activity").json()["entries"]
                 if (e.get("counts") or {}).get("history_recorded"))
    assert "1 older value recorded as history" in entry["title"]
    # replay-deterministic like any decision
    S._projector().rebuild_from_log(floor=S._demote_floor())
    assert S.describe_entity("Daniel Ferreira")["property_history"]["role"] == hist
    # undo: back to a person, never re-recorded by the engine
    assert client.post("/v1/activity/undo", json={"group_id": entry["group_id"]}).status_code \
        == 200
    engine.sweep(S)
    row = _pending_dan(S)
    r = client.post("/v1/proposals/accept", json={"proposal_id": row["proposal_id"],
                                                   "mode": "record_history"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["recorded_as_history"]["role"]["value"] == "Chief Financial Officer"
    assert body["recorded_as_history"]["role"]["order"] == "earlier"
    dan = S.describe_entity("Daniel Ferreira")
    assert dan["properties"]["role"] == "Chief Operating Officer"
    assert [(h["value"], h["current"]) for h in dan["property_history"]["role"]] == [
        ("Chief Financial Officer", False), ("Chief Operating Officer", True)]


def test_record_history_applies_a_value_the_dates_say_is_later(mem):
    """Minutes' CFO first (current), then the Leadership Update's "COO since July 2026": the
    finding is the LATER value, so record_history applies it as current."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("minutes.md", MINUTES_SENTENCE, source="minutes.md")
    S.ingest_document("leadership.md", _doc(LEADERSHIP), source="leadership.md")
    out = S.accept_as_history(_pending_dan(S)["proposal_id"], actor="joe")
    assert out["applied_as_current"] == ["role"] and out["recorded_as_history"] == {}
    assert S.describe_entity("Daniel Ferreira")["properties"]["role"] == "Chief Operating Officer"


def test_record_history_refuses_what_is_not_a_dispute(mem):
    S = mem
    S.ingest_document("a.md", "Tom Albrecht runs sales.", source="a.md")
    (tom,) = find(S, "Tom Albrecht")
    r = TestClient(S.build_rest_app()).post(
        "/v1/proposals/accept", json={"proposal_id": tom["proposal_id"], "mode": "record_history"})
    assert r.status_code == 400
    r = TestClient(S.build_rest_app()).post(
        "/v1/proposals/accept", json={"proposal_id": tom["proposal_id"], "mode": "nope"})
    assert r.status_code == 400


def test_the_leadership_update_sentence_binds_its_date():
    """ "became Chief Operating Officer of Harbor Analytics in July 2026" — the role's own
    organization between value and date does not break the binding; "…and joined from X in 2022"
    still binds nothing."""
    from canongraph.autonomy import timescope as T
    text = _doc(LEADERSHIP)
    sent = next(s for s in text.split("\n") if s.startswith("Daniel Ferreira became"))
    got = T.scope_in(sent, "Chief Operating Officer", T.document_date(text))
    assert got["valid_from"] == "2026-07"
    assert T.scope_in("Daniel Ferreira is the Chief Financial Officer and joined from Cortland "
                      "Freight in 2022.", "Chief Financial Officer") is None
