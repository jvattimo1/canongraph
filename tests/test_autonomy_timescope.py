"""Deliverable 6 — time-scoped single-valued properties. "CFO in Q2 2026" and "COO since July" are
both right: dated, ordered values are a HISTORY, not a conflict — in the review queue, in
describe_entity, and on the contradiction radar."""
import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import engine, timescope as T
from tests.autonomy_fixtures import find, mem  # noqa: F401

MINUTES = ("# Harbor Analytics — Board Minutes, Q2 2026\n\n"
           "Daniel Ferreira, Chief Financial Officer, presented the Q2 results.")
CALL = ("Customer reference call\nDate: 12 September 2026\n\n"
        "Samuel Ortega said invoices are handled by Daniel Ferreira, whom he described as "
        "Harbor's Chief Operating Officer since the reorganisation in July.")


@pytest.mark.parametrize("sentence,value,doc,want", [
    ("He has been Chief Operating Officer since July.", "Chief Operating Officer",
     (2026 * 12 + 8, 2026 * 12 + 8), {"valid_from": "2026-07"}),
    ("since the reorganisation in July", None, (2026 * 12 + 8, 2026 * 12 + 8),
     {"valid_from": "2026-07"}),
    ("Q2 2026 CFO report", "CFO", None, {"as_of": "2026-Q2"}),
    ("He became COO in July.", "COO", (2026 * 12 + 8, 2026 * 12 + 8), {"valid_from": "2026-07"}),
    ("Maya Okonkwo (CEO since 2017) spoke.", "CEO", None, {"valid_from": "2017-01"}),
    ("ARR was $38.4M at the end of June 2026.", "$38.4M", None, {"as_of": "2026-06"}),
    ("revenue grew in FY2025", None, None, {"as_of": "2025"}),
    ("Revenue in 2022 was flat.", None, None, {"as_of": "2022"}),
    ("since November", None, (2026 * 12 + 8, 2026 * 12 + 8), {"valid_from": "2025-11"}),
])
def test_dates_in_a_quote_become_scopes(sentence, value, doc, want):
    got = T.scope_in(sentence, value, doc)
    assert got is not None and {k: got[k] for k in want} == want, got


def test_no_date_no_scope_and_may_is_not_a_month():
    assert T.scope_in("Maya Okonkwo is the Chief Executive Officer.", "Chief Executive Officer") \
        is None
    assert T.scope_in("We may renew.", None) is None
    assert T.scope_in("since July", None, None) is None      # no year to anchor it: no guess


def test_a_document_is_dated_from_its_header():
    assert T._label(*T.document_date(MINUTES)) == "2026-Q2"
    assert T._label(*T.document_date(CALL)) == "2026-09"
    assert T.document_date("No dates in this header at all.") is None


def test_ordered_scopes_are_a_history_overlapping_ones_are_not():
    q2 = T.scope_in("the Q2 2026 results", None)
    july = T.scope_in("since July 2026", None)
    later = T.scope_in("as of September 2026", None)
    assert T.order_as_history(q2, july) == ("a", "b")
    assert T.order_as_history(july, q2) == ("b", "a")
    assert T.order_as_history(july, later) is None            # overlap: a real disagreement
    assert T.order_as_history(None, july) is None             # unscoped: stays a conflict


def test_cfo_then_coo_is_a_history_everywhere(mem):
    """The CFO -> COO case end to end: the COO finding is a suggested HISTORY in the queue (never
    auto-applied), describe_entity shows it as `suggested_history`; once a person accepts it,
    `property_history` reads "CFO as of 2026-Q2, then COO since 2026-07 (current)" and the
    contradiction radar (CG 2.7 recency rule) no longer reports the ordered pair.

    DELIBERATE-BREAK (applied, failed, restored): `timescope.order_as_history` returning None —
    the row read "conflict" and the verb assert failed. (Ignoring only the incoming quote's scope
    is NOT enough to break it: the call's own header date, 2026-09, still orders after Q2 — the
    document-date fallback, by design.)"""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("minutes.md", MINUTES, source="minutes.md")
    S.ingest_document("call.txt", CALL, source="call.txt")
    dan = S.describe_entity("Daniel Ferreira")
    assert dan["properties"]["role"] == "Chief Financial Officer"          # not auto-applied
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    row = next(p for p in body["proposals"] if p["status"] == "pending"
               and p["change"].get("entity_key") == "Daniel Ferreira")
    rec = row["reconcile"]
    assert rec["verb"] == "history", rec
    assert rec["history"]["role"]["previous"] == "Chief Financial Officer"
    assert rec["history"]["role"]["current"] == "Chief Operating Officer"
    assert rec["history"]["role"]["incoming_scope"]["valid_from"] == "2026-07"
    (sug,) = dan["suggested_history"]["role"]
    assert sug["value"] == "Chief Operating Officer" and sug["time_scope"]["valid_from"] == \
        "2026-07"
    assert "role" not in {k for k, v in dan["property_trust"].items() if v.get("contested")}

    S.accept_proposal(row["proposal_id"], actor="joe")
    dan = S.describe_entity("Daniel Ferreira")
    hist = dan["property_history"]["role"]
    assert [(h["value"], h["current"]) for h in hist] == [
        ("Chief Financial Officer", False), ("Chief Operating Officer", True)]
    # the CFO quote binds no date ("…, presented the Q2 results"): its history entry is dated by
    # the MINUTES' own header, and says so
    assert hist[0]["time_scope"] == {"as_of": "2026-Q2", "text": "document date"}
    assert hist[1]["time_scope"]["valid_from"] == "2026-07"
    # CG 2.7: Q2 2026 then September 2026 is a clear before/after of a changeable property —
    # the recency rule supersedes, so the radar reports no contradiction at all
    assert S.contradictions(entity_type="person", property="role")["contradictions"] == []


def test_an_undated_disagreement_stays_a_conflict(mem):
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", "Daniel Ferreira is the Chief Financial Officer.", source="a.md")
    S.ingest_document("b.md", "Daniel Ferreira is the Chief Operating Officer.", source="b.md")
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    row = next(p for p in body["proposals"] if p["status"] == "pending"
               and p["change"].get("entity_key") == "Daniel Ferreira")
    assert row["reconcile"]["verb"] == "conflict"


# ── round 2: a date scopes a value only when the quote BINDS it (the e2e corpus sentences) ─────

CORPUS = "desktop/app/e2e/corpus/"
OVERVIEW_CFO = ("Daniel Ferreira is the Chief Financial Officer and joined from Cortland Freight "
                "in 2022.")
CALL_COO = ("Asked about finance contacts, Samuel Ortega said invoices are handled by Daniel "
            "Ferreira, whom he described as Harbor's Chief Operating Officer since the "
            "reorganisation in July.")
MINUTES_CFO = ("Daniel Ferreira, Chief Financial Officer, presented the Q2 results: ARR of $38.4M "
               "and a net loss of $1.2M for the quarter.")


def _corpus_date(name):
    return T.document_date(open(CORPUS + name, encoding="utf-8").read())


def test_the_exact_corpus_sentences_bind_only_the_dates_that_belong_to_the_role():
    """"joined from Cortland Freight in 2022" dates the JOINING, not the role; "presented the Q2
    results" dates the results. Only "COO since the reorganisation in July" binds.

    DELIBERATE-BREAK (applied, failed, restored): the round-1 nearest-date rule (restored from
    git) — the Overview's CFO got valid_from 2022-01 and the first assert failed."""
    assert OVERVIEW_CFO in open(CORPUS + "Harbor Analytics - Management Overview.md").read()
    assert CALL_COO in open(CORPUS + "Customer Call - Meridian Freight.txt").read()
    assert MINUTES_CFO in open(CORPUS + "Board Minutes - Q2 2026.md").read()
    assert T.scope_in(OVERVIEW_CFO, "Chief Financial Officer",
                      _corpus_date("Harbor Analytics - Management Overview.md")) is None
    assert T.scope_in(MINUTES_CFO, "Chief Financial Officer",
                      _corpus_date("Board Minutes - Q2 2026.md")) is None
    coo = T.scope_in(CALL_COO, "Chief Operating Officer",
                     _corpus_date("Customer Call - Meridian Freight.txt"))
    assert coo["valid_from"] == "2026-07"


def _two_docs(S, first, first_text, second, second_text):
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document(first, first_text, source=first)
    S.ingest_document(second, second_text, source=second)
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    return next(p for p in body["proposals"] if p["status"] == "pending"
                and p["change"].get("entity_key") == "Daniel Ferreira")["reconcile"]


def test_the_september_overview_vs_the_call_is_a_conflict_again(mem):
    """The Overview (dated September 2026) says CFO with no bound date; the call says COO since
    July 2026. September is AFTER July, so the Overview still asserting CFO is a disagreement a
    person must see — not "previously CFO"."""
    overview = open(CORPUS + "Harbor Analytics - Management Overview.md").read()
    call = open(CORPUS + "Customer Call - Meridian Freight.txt").read()
    rec = _two_docs(mem, "overview.md", overview, "call.txt", call)
    assert rec["verb"] == "conflict", rec


def test_the_q2_minutes_vs_the_call_is_a_history(mem):
    """The minutes are dated Q2 2026 by their own header; the call's COO is bound to July 2026:
    CFO then COO — a history, suggested for a person, never auto-applied."""
    # The minutes' header and the exact Finance sentence (the fake extractor reports only a
    # name's first occurrence, which in the full minutes is the attendance line).
    minutes = "# Harbor Analytics — Board Minutes, Q2 2026\n\n" + MINUTES_CFO
    call = open(CORPUS + "Customer Call - Meridian Freight.txt").read()
    rec = _two_docs(mem, "minutes.md", minutes, "call.txt", call)
    assert rec["verb"] == "history", rec
