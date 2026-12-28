"""CG 2.6 — the adversarial audit of the temporal layer (autonomy/timescope, trust histories,
features, conflicts, the contradiction radar). Each test pins a case that was WRONG before this
change; the docstring says what the old code did. Run against the pre-2.6 code, every assertion
marked (was: …) fails."""
import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import engine, timescope as T
from tests.autonomy_fixtures import mem  # noqa: F401

SEP26 = (2026 * 12 + 8, 2026 * 12 + 8)
Q1_26 = (2026 * 12, 2026 * 12 + 2)
DOC23 = (2023 * 12 + 5, 2023 * 12 + 5)


def _lab(p):
    return None if p is None else T._label(*p)


# ── document dates read from text ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("header,want", [
    ("ISO 27001:2022 certified supplier. Overview of Acme.", None),        # was: 2022
    ("Acme Ltd — call +44 2071 234 567 for enquiries", None),              # was: 2071
    ("Units shipped 2019 across Europe; founded in 1998", None),           # was: 2019
    ("Harbor Board Meeting Q3 2025-26", "2025-Q4"),                          # was: 2025-Q3
    ("Annual plan FY2025-26", "2025-04..2026-03"),                          # was: 2025
    ("Report date: 2026-03-03", "2026-03"),                                # was: 2026 (year)
    ("Board Minutes — Q3 FY26", "2026-Q3"),                                # was: 2026 (year)
])
def test_document_date_false_positives_and_fiscal_labels(header, want):
    assert _lab(T.document_date(header)) == want


# ── dates bound to values ───────────────────────────────────────────────────────────────────

def test_a_name_is_not_a_month():
    """was: {"valid_from": "2026-01", "text": "since Jan"} — Jan Kowalski read as January."""
    assert T.scope_in("Anna Berg has been CFO since Jan Kowalski left the firm.", "CFO",
                      SEP26) is None
    assert T.scope_in("CFO since June", "CFO", SEP26)["valid_from"] == "2026-06"


def test_a_partial_date_never_completes_into_the_future():
    """was: "Q4" in a Q1-2026 document -> Q4 2026; "since Q4" -> a start in Oct 2026."""
    assert T.scope_in("Revenue target for Q4 is set.", None, Q1_26)["as_of"] == "2025-Q4"
    assert T.scope_in("COO since Q4", "COO", Q1_26)["valid_from"] == "2025-10"
    assert T.scope_in("since November", None, SEP26)["valid_from"] == "2025-11"   # unchanged


def test_ended_values_are_scoped_as_ended():
    """was: "until 2023" -> as_of 2023 (a point, still possibly current); "former CFO" -> no
    scope at all (read as a current CFO)."""
    u = T.scope_in("Tom Reed was CFO until 2023.", "CFO", SEP26)
    assert u["ended"] and u["valid_until"] == "2023"
    f = T.scope_in("Tom Reed, former CFO, now advises the board.", "CFO", SEP26)
    assert f["ended"] and f["text"] == "former"
    assert T.scope_in("Tom Reed stepped down as CFO in 2023.", "CFO", SEP26)["valid_until"] == \
        "2023"
    assert T.scope_in("the ex-CFO", "CFO", SEP26)["ended"]
    # "the former owner's CFO" does not end the CFO: the marker must sit right before the value
    assert T.scope_in("Maya, the former owner's CFO, joined in 2022.", "CFO", SEP26) is None


def test_an_ended_value_is_always_previous():
    """was: CFO(until 2023) vs an undated value dated by a 2021 document -> CFO CURRENT."""
    until = T.scope_in("Tom Reed was CFO until 2023.", "CFO", SEP26)
    doc21 = {"as_of": "doc", "from_month": 2021 * 12, "to_month": 2021 * 12 + 11,
             "text": "document date"}
    assert T.order_as_history(until, doc21) == ("a", "b")
    assert T.order_as_history(doc21, until) == ("b", "a")


def test_an_open_start_is_bounded_by_the_document_that_asserts_it():
    """was: "CFO since 2022" (open) vs "COO as of Q2 2026" -> never ordered (a conflict even when
    the CFO statement is from 2023); and two starts always ordered, even when the earlier one's
    document says it still held AFTER the later start."""
    cfo23 = T.scope_in("CFO since 2022", "CFO", DOC23)
    coo = T.scope_in("COO as of Q2 2026", "COO", SEP26)
    assert T.order_as_history(cfo23, coo) == ("a", "b")               # stated in 2023: history
    cfo26 = T.scope_in("CFO since 2022", "CFO", SEP26)
    assert T.order_as_history(cfo26, coo) is None                     # still said in 2026
    coo_july = T.scope_in("COO since July 2026", "COO", SEP26)
    assert T.order_as_history(cfo26, coo_july) is None                # both current in Sep 2026
    assert T.order_as_history(cfo23, coo_july) == ("a", "b")


# ── the authoritative document date feeds every temporal path ──────────────────────────────

CALL_NO_HEADER = ("Samuel Ortega said invoices are handled by Daniel Ferreira, whom he described "
                  "as Harbor's Chief Operating Officer since July.")
MINUTES = ("# Harbor Analytics — Board Minutes, Q2 2026\n\n"
           "Daniel Ferreira, Chief Financial Officer, presented the Q2 results.")


def test_a_file_name_date_completes_a_partial_date(mem):
    """was: the call notes carry their date only in the FILE NAME, so "since July" had no year,
    the COO value was unscoped, and CFO-then-COO read as a conflict.

    DELIBERATE-BREAK (applied, failed, restored): BOTH readers of the document date (the
    extraction pass in server.py and features.Context.doc_date) back on `document_date(text)` —
    the verb read "conflict". Either one alone still passes: each reads the authoritative date."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("minutes.md", MINUTES, source="minutes.md")
    S.ingest_document("call.txt", CALL_NO_HEADER, source="Customer call - 2026-09-12.txt")
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    row = next(p for p in body["proposals"] if p["status"] == "pending"
               and p["change"].get("entity_key") == "Daniel Ferreira")
    assert row["reconcile"]["verb"] == "history", row["reconcile"]
    assert row["reconcile"]["history"]["role"]["incoming_scope"]["valid_from"] == "2026-07"


def test_former_does_not_corroborate_a_current_value(mem):
    """was: "the former Chief Financial Officer" in a later document deduped onto the same finding
    as a SIGHTING — a second independent source for "CFO is current" (independent_sources 2).
    Now the sighting records that it ENDS the value: one source, shown as ended, and an
    engine-only value is re-opened for a person.

    DELIBERATE-BREAK (applied, failed, restored): `engine.sightings` dropping the `ended` key —
    independent_sources read 2 and the first assert failed."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", "People, March 2026\n\nDaniel Ferreira is the Chief Financial "
                      "Officer.", source="a.md")
    assert S.describe_entity("Daniel Ferreira")["properties"]["role"] == "Chief Financial Officer"
    S.ingest_document("b.md", "People, September 2026\n\nDaniel Ferreira, the former Chief "
                      "Financial Officer, now advises the board.", source="b.md")
    row = S.describe_entity("Daniel Ferreira")["property_trust"]["role"]
    assert row["independent_sources"] == 1, row
    assert row["ended"]["text"] == "former" and row["contested"] and row["reopened"]


def test_the_newer_source_wins_over_an_engine_written_value(mem):
    """The owner's rule end to end: the engine held "CFO" from a 2021 report; a 2026 document says
    COO. was: a conflict re-opened for a person, the 2021 value still current. Now the newer
    value lands (the policy still decides), the older stays in the history.

    DELIBERATE-BREAK (applied, failed, restored): `newer_source_wins` always False — COO stayed
    pending and the role assert failed."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("dd.md", "Harbor Analytics diligence, February 2021\n\nDaniel Ferreira is "
                      "the Chief Financial Officer.", source="dd.md")
    assert S.describe_entity("Daniel Ferreira")["property_trust"]["role"]["trust"] in (
        "auto", "tentative")
    S.ingest_document("deck.md", "Harbor Analytics board pack, March 2026\n\nDaniel Ferreira is "
                      "the Chief Operating Officer.", source="deck.md")
    d = S.describe_entity("Daniel Ferreira")
    assert d["properties"]["role"] == "Chief Operating Officer"
    hist = {h["value"]: h for h in d["property_history"]["role"]}
    assert hist["Chief Operating Officer"]["current"]
    assert not hist["Chief Financial Officer"]["current"]


def test_an_agents_value_is_never_overwritten_by_the_date_rule(mem):
    """Only a value the ENGINE alone vouched for gives way to a newer source automatically; an
    agent's (or a person's) stays, and the newer extractor finding is a CONFLICT for a person
    (CG 2.7 recency rule: a person/agent-written held value is never replaced by itself)."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("dd.md", "Harbor Analytics diligence, February 2021\n\nDaniel Ferreira is "
                      "the Chief Financial Officer.", source="dd.md")
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Daniel Ferreira",
               "payload": {"properties": {"name": "Daniel Ferreira",
                                          "role": "Chief Financial Officer"}}}])
    S.ingest_document("deck.md", "Harbor Analytics board pack, March 2026\n\nDaniel Ferreira is "
                      "the Chief Operating Officer.", source="deck.md")
    d = S.describe_entity("Daniel Ferreira")
    assert d["properties"]["role"] == "Chief Financial Officer"
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    row = next(p for p in body["proposals"] if p["status"] == "pending"
               and p["change"].get("entity_key") == "Daniel Ferreira")
    assert row["reconcile"]["verb"] == "conflict", row["reconcile"]
    held = (row["reconcile"].get("held") or {}).get("role") or ""
    assert "agent" in held, row["reconcile"]


def test_everything_temporal_replays_identically(mem):
    """Dates, histories, conflicts and badges are folds of the log: a rebuild reproduces them."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("dd.md", "Harbor Analytics diligence, February 2021\n\nDaniel Ferreira is "
                      "the Chief Financial Officer.", source="dd.md")
    S.ingest_document("deck.md", "Harbor Analytics board pack, March 2026\n\nDaniel Ferreira is "
                      "the Chief Operating Officer.", source="deck.md")
    from canongraph.conflicts import service

    def snap():
        d = S.describe_entity("Daniel Ferreira")
        return (d["properties"], d.get("property_history"),
                [(c["id"], c["verdict"]) for c in service.index(S)["conflicts"]],
                [(r["doc_id"], r["as_of"], r["older"]) for r in
                 S.list_documents()["documents"]])
    before = snap()
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    assert snap() == before
