"""CG 2.6 — one authoritative "as of" date per document (canongraph/docdates): the resolution
rules, the ingest event and a person's correction (replayable), the "older — may be out of date"
badge, newer-source-wins in the conflicts engine / radar / autonomy, recency as a tie-break in
search, and the dates on every read surface."""
import datetime
import io
import json

import pytest
from starlette.testclient import TestClient

from canongraph.docdates import fold as F, meta as M, parse as P, rank, resolve as R, \
    staleness as ST


# ── the parser ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,compact,want", [
    ("Route Plan - 250914", True, ("2025-09-14", "day")),
    ("3.2.1.4_241009_Rates", True, ("2024-10-09", "day")),
    ("Earnings review - Nov 2020", False, ("2020-11", "month")),
    ("Fleet-ops-review-Aug-2022-v1", False, ("2022-08", "month")),
    ("2023-11-Depot-Plan-Public", False, ("2023-11", "month")),
    ("Telematics-Plan-2026-April", False, ("2026-04", "month")),
    ("Depot PlanNovember, 2023", False, ("2023", "year")),   # glued: the year only…
    (P.unglue("Depot PlanNovember, 2023"), False, ("2023-11", "month")),  # …unglued
    ("November 2024", False, ("2024-11", "month")),
    ("Oct 9th, 2024", False, ("2024-10-09", "day")),
    ("As at 1 June 2026", False, ("2026-06-01", "day")),
    ("Q3 2025-26", False, ("FY2025-26 Q3", "quarter")),
    ("FY2025-26", False, ("FY2025-26", "year")),
    ("Q3 FY26", False, ("2026-Q3", "quarter")),
    ("H1 2024", False, ("2024-H1", "half")),
    ("13/04/2026", False, ("2026-04-13", "day")),
    ("03/04/2026", False, None),                               # day/month order unknowable
    ("ISO 27001:2022", False, None),
    ("call +44 2071 234 567", False, None),
    ("revenue of $2019m", False, None),
])
def test_the_parser_reads_the_real_shapes_and_refuses_lookalikes(text, compact, want):
    got = P.find(text, compact=compact)
    if want is None:
        assert not got, got
        return
    best = sorted(got, key=lambda d: P.rank(d["precision"]))[0]
    assert (best["label"], best["precision"]) == want, best


def test_fiscal_rule_is_april_to_march_for_split_years_and_calendar_for_single():
    q3 = P.parse_one("Q3 2025-26")
    assert (P.ym(q3["from_month"]), P.ym(q3["to_month"])) == ((2025, 10), (2025, 12))
    fy = P.parse_one("FY2025-26")
    assert (P.ym(fy["from_month"]), P.ym(fy["to_month"])) == ((2025, 4), (2026, 3))
    fy26 = P.parse_one("FY26")
    assert (P.ym(fy26["from_month"]), P.ym(fy26["to_month"])) == ((2026, 1), (2026, 12))
    assert "Oct–Dec 2025" in q3["display"]


# ── the resolution rules ────────────────────────────────────────────────────────────────────

def test_title_first_then_file_name_then_text():
    r = R.resolve("Board Update\nMarch 2026\n\nBody.", "board - 260115.pdf")
    assert (r["basis"], r["label"]) == ("title", "2026-03")
    assert r["candidates"][0]["basis"] == "filename"
    r = R.resolve("Body text with no date.", "Harbor review - Feb 2021.pdf")
    assert (r["basis"], r["label"], r["precision"]) == ("filename", "2021-02", "month")
    r = R.resolve("Intro\n" + "x " * 500 + "\nLast updated: 12 March 2024\n", "notes.md")
    assert (r["basis"], r["label"]) == ("text", "2024-03-12")


def test_metadata_inside_the_stated_date_refines_it_outside_it_is_ignored():
    """DELIBERATE-BREAK (applied, failed, restored): metadata winning whenever present (no
    inside-the-interval check) — the re-exported 2021 report was dated June 2026."""
    # a re-exported 2021 report: the PDF says 2026, the name says Feb 2021 — the stamp is the copy's
    r = R.resolve("", "Harbor review - Feb 2021.pdf", {"created": "D:20260511093015+01'00'"})
    assert (r["basis"], r["label"]) == ("filename", "2021-02")
    assert "ignored" in r["note"]
    # agreeing metadata makes the date day-precise and records what it agreed with
    r = R.resolve("", "Harbor review - Feb 2021.pdf", {"created": "D:20210226090000Z"})
    assert (r["basis"], r["label"], r["precision"]) == ("metadata_created", "2021-02-26", "day")
    assert r["corroborated_by"]["basis"] == "filename"
    # metadata alone
    r = R.resolve("no dates", "notes.docx", {"created": "2025-10-02T08:11:05Z",
                                            "modified": "2025-11-20T16:40:12Z"})
    assert (r["basis"], r["label"]) == ("metadata_created", "2025-10-02")
    r = R.resolve("no dates", "notes.docx", {"modified": "2025-11-20T16:40:12Z"})
    assert r["basis"] == "metadata_modified"


def test_metadata_is_an_upper_bound_a_future_target_is_not_the_documents_date():
    r = R.resolve("2030 Fleet Vision\nOur roadmap", "vision.pptx",
                  {"created": "2025-08-02T10:00:00Z"})
    assert r["basis"] == "metadata_created" and r["label"] == "2025-08-02", r
    assert any(c.get("rejected") for c in r["candidates"])


def test_cover_rules_skip_prose_years_founding_dates_and_rows_of_dates():
    assert R.resolve("Launched in 2021, the platform now serves 400 customers across the "
                     "maritime sector worldwide and keeps growing.", None) is None
    assert R.resolve("Acme — founded in 1998", None) is None
    row = "Status | 2025-10-31 | 2025-11-30 | 2025-12-31 | 2026-01-31"
    assert R.resolve(row, "RELOCATIONS - JUN 2026.xlsx")["basis"] == "filename"
    assert R.resolve("Market Report 2025", None)["label"] == "2025"


def test_file_metadata_is_read_from_the_bytes_of_pdf_and_office_files():
    from pypdf import PdfWriter
    import docx
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.add_metadata({"/CreationDate": "D:20210215103000+01'00'"})
    b = io.BytesIO()
    w.write(b)
    assert M.read(b.getvalue(), "r.pdf") == {"created": "D:20210215103000+01'00'"}
    d = docx.Document()
    d.add_paragraph("hello")
    d.core_properties.created = datetime.datetime(2021, 2, 15)
    b = io.BytesIO()
    d.save(b)
    got = M.read(b.getvalue(), "r.docx")
    assert got["created"].startswith("2021-02-15")
    assert M.read(b"not a file", "x.txt") == {}


# ── the engine ──────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_OLDER_MONTHS",
              "CG_RECENCY_TIEBREAK"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as Pr
    import canongraph.server as Srv
    Pr.create_profile("d", topology_src="canongraph/topologies/universal.yaml")
    Pr.set_active_profile("d")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for n in ("Harbor Analytics", "Globex")])
    yield Srv
    Srv._reset_backend()


OLD = ("# Harbor Analytics — commercial due diligence\n\nHarbor Analytics has 120 employees. "
       "Harbor Analytics ARR was $12.0M. Revenue in FY2020 was $9M.")
NEW = ("Harbor Analytics — board update\nMarch 2026\n\nHarbor Analytics has 410 employees. "
       "Harbor Analytics ARR is $38.0M. Revenue in FY2025 was $31M.")


def _dated_events(S):
    return [e for e in S._store().read_events() if e["kind"] == "document_dated"]


def test_ingest_records_the_date_as_an_event_and_replay_reproduces_it(S, tmp_path):
    import docx
    d = docx.Document()
    d.add_paragraph("Harbor Analytics tax review. Nothing dates this text.")
    d.core_properties.created = datetime.datetime(2021, 2, 22)
    p = tmp_path / "Harbor review - Feb 2021.docx"
    d.save(str(p))
    S.ingest_file(str(p))
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    (ev,) = [e for e in _dated_events(S) if e["payload"]["doc_id"] == p.name]
    assert ev["payload"]["meta"]["created"].startswith("2021-02-22")
    assert ev["payload"]["date"]["basis"] == "metadata_created"      # inside "Feb 2021"
    before = F.dates(S._store())
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    assert F.dates(S._store()) == before
    rows = {r["doc_id"]: r for r in S.list_documents()["documents"]}
    assert rows[p.name]["as_of"]["label"] == "2021-02-22"
    assert rows["new.md"]["as_of"]["basis"] == "title"


def test_a_person_corrects_the_date_over_rest_it_replays_and_a_new_version_ends_it(S):
    """DELIBERATE-BREAK (applied, failed, restored): the fold keeping a correction across a new
    version — the re-ingested notes stayed "Feb 2021" and the last assert failed."""
    S.ingest_document("n.md", "Harbor Analytics notes.", source="notes.md")
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/documents/n.md/date", json={"date": "Q3 2025-26"})
    assert r.status_code == 200, r.text
    assert r.json()["as_of"]["basis"] == "user" and "Oct–Dec 2025" in r.json()["as_of"]["display"]
    assert c.post("/v1/documents/n.md/date", json={"date": "someday"}).status_code == 400
    assert c.post("/v1/documents/nope/date", json={"date": "Feb 2021"}).status_code == 400
    S._projector().rebuild_from_log(floor=S._demote_floor())
    assert F.date_of(S._store(), "n.md")["basis"] == "user"
    r = c.post("/v1/documents/n.md/date", json={"revert": True})
    assert r.json()["as_of"] is None
    c.post("/v1/documents/n.md/date", json={"date": "Feb 2021"})
    S.ingest_document("n.md", "Harbor Analytics notes, revised.\nDate: 3 March 2026",
                      source="notes.md")
    assert F.date_of(S._store(), "n.md")["label"] == "2026-03-03"   # the new version, re-dated


def test_the_date_route_is_a_gated_write(S, monkeypatch):
    S.ingest_document("n.md", "Harbor Analytics notes.", source="notes.md")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    r = TestClient(S.build_rest_app()).post("/v1/documents/n.md/date", json={"date": "2021"})
    assert r.status_code == 403


def test_redaction_removes_the_date_event_too(S):
    """The event carries a snippet of the document (its evidence) and its file name, so it goes
    with the document. DELIBERATE-BREAK (applied, failed, restored): `document_dated` dropped
    from the redaction purge list in sqlite_log_store — the event survived."""
    S.ingest_document("old.md", OLD, source="Harbor DD - Feb 2021.md")
    assert _dated_events(S)
    S.redact("old.md")
    assert not [e for e in _dated_events(S) if e["payload"]["doc_id"] == "old.md"]


def test_older_badge_is_relative_to_newer_documents_about_the_same_things(S):
    """DELIBERATE-BREAK (applied, failed, restored): staleness ignoring shared entities (always
    memory-wide) — the unrelated 2019 Globex overview was badged too."""
    S.ingest_document("old.md", OLD, source="Harbor DD - Feb 2021.md")
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    S.ingest_document("glob.md", "Globex overview\nJanuary 2019\n\nGlobex sells widgets.",
                      source="Globex overview.md")
    rows = {r["doc_id"]: r for r in S.list_documents()["documents"]}
    older = rows["old.md"]["older"]
    assert older and older["about"] == "Harbor Analytics"
    assert older["sentence"].startswith("Dated Feb 2021 — 5 years older than the newest "
                                        "documents about Harbor Analytics (Mar 2026)")
    assert rows["new.md"]["older"] is None
    assert rows["glob.md"]["older"] is None          # older, but about something else
    assert S.list_documents()["dates"] == {"dated": 3, "undated": 0, "older": 1}


def test_recency_tiebreak_reorders_only_comparable_passages():
    """Rule 1: within 1 logit (reranked) / 3% (fused), newest first; undated keep their slots.

    DELIBERATE-BREAK (applied, failed, restored): `_comparable` returning True always — the
    clearly-better old passage fell to second and the first assert failed."""
    key = {"old": (100, 100, ""), "new": (200, 200, ""), "und": None}
    kf = lambda p: key[p["d"]]  # noqa: E731
    clear = [{"d": "old", "score": 7.0}, {"d": "new", "score": 3.0}]
    assert [p["d"] for p in rank.tiebreak(clear, kf, True)[0]] == ["old", "new"]
    tie = [{"d": "old", "score": 7.0}, {"d": "und", "score": 6.9}, {"d": "new", "score": 6.5}]
    got, moved = rank.tiebreak(tie, kf, True)
    assert [p["d"] for p in got] == ["new", "und", "old"] and moved == 2
    rrf = [{"d": "old", "score": 0.0330}, {"d": "new", "score": 0.0325}]
    assert [p["d"] for p in rank.tiebreak(rrf, kf, False)[0]] == ["new", "old"]


def test_an_out_of_date_passage_gives_way_to_a_confident_newer_answer():
    """Rule 2b: both confidently relevant (logit >= 4.6), within 2.5 logits, and the leader's
    document at least the older-document gap (12 months, CG 2.7) older -> the newer first. Not for
    a merely older document (9 months), not for a weak newer passage.

    DELIBERATE-BREAK (applied, failed, restored): `_out_of_date_pass` returning its input — the
    2021 passage stayed first and the first assert failed."""
    o = lambda y, m: y * 12 + m - 1  # noqa: E731
    key = {"dd21": (o(2021, 2), o(2021, 2), ""), "deck26": (o(2026, 3), o(2026, 3), ""),
           "memo25": (o(2025, 6), o(2025, 6), "")}
    kf = lambda p: key[p["d"]]  # noqa: E731
    got = rank.tiebreak([{"d": "dd21", "score": 9.0}, {"d": "deck26", "score": 6.8}], kf, True)[0]
    assert [p["d"] for p in got] == ["deck26", "dd21"]
    got = rank.tiebreak([{"d": "memo25", "score": 9.0}, {"d": "deck26", "score": 6.8}], kf,
                        True)[0]
    assert [p["d"] for p in got] == ["memo25", "deck26"]
    got = rank.tiebreak([{"d": "dd21", "score": 9.0}, {"d": "deck26", "score": 4.0}], kf, True)[0]
    assert [p["d"] for p in got] == ["dd21", "deck26"]


def test_search_prefers_the_newer_source_and_dates_every_passage(S):
    S.ingest_document("old.md", OLD, source="Harbor DD - Feb 2021.md")
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    r = S.search("How many employees does Harbor Analytics have?", 5)
    docs = [p["doc_id"] for p in r["passages"]]
    assert docs.index("new.md") < docs.index("old.md")
    by = {p["doc_id"]: p for p in r["passages"]}
    assert by["old.md"]["as_of"]["display"] == "Feb 2021" and by["old.md"]["older"]
    assert by["new.md"]["as_of"]["display"] == "Mar 2026" and by["new.md"]["older"] is None


def test_search_keeps_the_only_relevant_old_document_first(S):
    S.ingest_document("old.md", OLD + " The warehouse lease in Rotterdam expires in 2027.",
                      source="Harbor DD - Feb 2021.md")
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    r = S.search("When does the Rotterdam warehouse lease expire?", 5)
    assert r["passages"][0]["doc_id"] == "old.md"


def _conflicts(S):
    from canongraph.conflicts import service
    return service.index(S)["conflicts"]


def test_newer_source_wins_in_the_conflicts_engine(S):
    """ARR from a 2021 report vs a 2026 deck: the newer is current, the older kept as history —
    not a conflict for a person. Two documents a few months apart still conflict.

    DELIBERATE-BREAK (applied, failed, restored): `newer_wins` returning its input unchanged —
    the ARR pair read `conflict` and the first assert failed."""
    S.ingest_document("old.md", OLD, source="Harbor DD - Feb 2021.md")
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    arr = next(c for c in _conflicts(S) if c["aspect"] == "arr")
    assert arr["verdict"] == "change_over_time" and arr["basis"] == "newer_source", arr
    assert arr["sides"][arr["current"]]["doc_id"] == "new.md"
    assert arr["sides"][1 - arr["current"]]["document_date_display"] == "Feb 2021"
    # the time-scoped pair is NOT a conflict at all: FY2020 revenue vs FY2025 revenue
    rev = [c for c in _conflicts(S) if c["aspect"] == "revenue"]
    assert all(c["verdict"] == "different_scope" for c in rev), rev
    # passages from the older side say what replaced them
    p = next(p for p in S.search("Harbor Analytics ARR", 8)["passages"]
             if p["doc_id"] == "old.md")
    assert {d["aspect"]: d["current"]["value"] for d in p["superseded"]}["arr"] == "$38.0M"


def test_close_dates_and_event_dates_stay_conflicts(S):
    """CG 2.7: at ANY gap a clear before/after of a changeable value is an update (January then
    April); the SAME period (Q1 2026 and March 2026 overlap) stays a conflict, and an event's
    date never changes however far apart the documents are."""
    S.ingest_document("a.md", "Harbor Analytics — overview\nJanuary 2026\n\nHarbor Analytics "
                      "ARR is $30.0M. Harbor Analytics was founded in 2014.", source="a.md")
    S.ingest_document("b.md", "Harbor Analytics — board pack\nApril 2026\n\nHarbor Analytics "
                      "ARR is $34.0M.", source="b.md")
    S.ingest_document("c.md", "Harbor Analytics — history\nMarch 2019\n\nHarbor Analytics was "
                      "founded in 2016.", source="c.md")
    S.ingest_document("d.md", "Harbor Analytics — lender note\nQ1 2026\n\nHarbor Analytics "
                      "ARR is $31.5M.", source="d.md")
    got = {(c["aspect"], tuple(sorted(sd["value"] for sd in c["sides"]))): c
           for c in _conflicts(S)}
    upd = got[("arr", ("$30.0M", "$34.0M"))]
    assert upd["verdict"] == "change_over_time" and upd["basis"] == "newer_source"
    assert upd["update"]["sentence"] == "updated from $30.0M (Jan 2026) to $34.0M (Apr 2026)"
    assert got[("arr", ("$30.0M", "$31.5M"))]["verdict"] == "conflict"   # the same period
    assert got[("founded", ("2014", "2016"))]["verdict"] == "conflict"   # an event's date


def test_ended_relationship_is_history_in_the_dossier(S):
    """DELIBERATE-BREAK (applied, failed, restored): `ended_in` never finding a marker — the
    "former CFO of Harbor Analytics" edge read as current."""
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
               "payload": {"properties": {"name": "Dana Reyes"}}}])
    S.ingest_document("x.md", "Harbor Analytics — people\nMarch 2026\n\nDana Reyes, former CFO "
                      "of Harbor Analytics, now advises Globex.", source="x.md")
    p = next(p for p in S.search("Dana Reyes Harbor Analytics", 5)["passages"]
             if p["doc_id"] == "x.md")
    prop = S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person",
        "from_key": "Dana Reyes", "to_type": "organization", "to_key": "Harbor Analytics"},
        evidence=[{"chunk_id": p["chunk_id"], "doc_id": "x.md", "char_start": p["char_start"],
                   "char_end": p["char_end"]}])
    S.accept_proposal(prop["proposal_id"], actor="joe")
    d = S.describe_entity("Dana Reyes")
    n = next(n for n in d["neighbors"] if n["name"] == "Harbor Analytics")
    assert n["ended"]["text"] == "former" and n["ended"]["as_of"] == "Mar 2026"
    ev = d["evidence"][0] if d.get("evidence") else None
    assert ev is None or ev["as_of"]["display"] == "Mar 2026"


def _two_role_facts(S, docs):
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
               "payload": {"properties": {"name": "Dana Reyes"}}}])
    for d, text, role in docs:
        S.ingest_document(d, text, source=d)
        p = next(p for p in S.search("Dana Reyes " + role, 5)["passages"] if p["doc_id"] == d)
        pr = S.propose(origin="document_extraction", change={
            "kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
            "properties": {"name": "Dana Reyes", "role": role}},
            evidence=[{"chunk_id": p["chunk_id"], "doc_id": d, "char_start": p["char_start"],
                       "char_end": p["char_end"]}])
        S.accept_proposal(pr["proposal_id"], actor=f"reviewer-{d}")


def _radar(S):
    from canongraph.contradictions import find_contradictions
    return find_contradictions(S._store(), S._topo(), entity_type="person",
                               property_name="role")["contradictions"]


def test_the_contradiction_radar_uses_document_time_not_ingest_time(S):
    """Two role facts read from a 2021 and a 2026 document: superseded (the newer wins), however
    close together they were ingested — and the dossier's history says the newer is current.

    DELIBERATE-BREAK (applied, failed, restored): `_fact_document_dates` returning {} — the radar
    fell back to ingest time (seconds apart) and reported the pair."""
    _two_role_facts(S, (("r1.md", "People\nFebruary 2021\n\nDana Reyes is the CFO.", "CFO"),
                        ("r2.md", "People\nMarch 2026\n\nDana Reyes is the COO.", "COO")))
    assert _radar(S) == []
    hist = S.describe_entity("Dana Reyes")["property_history"]["role"]
    cur = next(h for h in hist if h["current"])
    assert cur["value"] == "COO" and cur["current_by"] == "newer_source"
    assert next(h for h in hist if not h["current"])["as_of"]["display"] == "Feb 2021"


def test_the_radar_reports_same_period_documents_however_far_apart_ingested(S):
    """Q1 2026 and March 2026 overlap: the same period, a real disagreement. (March then April
    is a clear before/after — superseded since CG 2.7, see the test above.)"""
    _two_role_facts(S, (("r1.md", "People\nQ1 2026\n\nDana Reyes is the CFO.", "CFO"),
                        ("r2.md", "People\nMarch 2026\n\nDana Reyes is the COO.", "COO")))
    (c,) = _radar(S)
    assert {v["value"] for v in c["values"]} == {"CFO", "COO"}


def test_the_radar_never_supersedes_a_fixed_fact(S):
    """A date of birth is a fixed fact: two documents a year apart that disagree about it are a
    contradiction, not an update (docdates.recency.FIXED_NAMES)."""
    from canongraph.contradictions import _closest_disagreement, _Belief
    import datetime as dt
    now = dt.datetime(2026, 1, 1)

    def b(v, iv, src):
        return _Belief(src=(src, None), source=src, actor=None, value=v, norm=v, confidence=None,
                       verified=False, observed_at=now.isoformat(), stamp=now, event_id=1,
                       doc_iv=iv)
    o = lambda y, m: y * 12 + m - 1  # noqa: E731
    pair = [b("1980", (o(2025, 1), o(2025, 1)), "a"), b("1981", (o(2026, 3), o(2026, 3)), "b")]
    assert _closest_disagreement(pair, 30, prop="date_of_birth") is not None
    assert _closest_disagreement(pair, 30, prop="role") is None


def test_dates_are_json_clean_on_every_surface(S):
    S.ingest_document("old.md", OLD, source="Harbor DD - Feb 2021.md")
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    json.dumps(S.list_documents())
    json.dumps(S.get_document("old.md"))
    json.dumps(S.search("Harbor Analytics", 5))
    json.dumps(S.describe_entity("Harbor Analytics"))
    assert S.get_document("old.md")["as_of"]["explain"] == "Feb 2021 · from the file name"


def test_a_question_about_a_time_is_left_to_relevance(S):
    """"Revenue in FY2020?" must not be answered with FY2025's newer figure: the cross-encoder
    scores the two FY sentences within a fraction of a logit, so recency must stand aside when
    the question names a time.

    DELIBERATE-BREAK (applied, failed, restored): search without the `query_is_dated` guard —
    the 2026 deck's FY2025 sentence came first."""
    assert rank.query_is_dated("What was revenue in FY2020?")
    assert rank.query_is_dated("ARR as of March 2024") and rank.query_is_dated("Q3 bookings")
    assert not rank.query_is_dated("How many employees does Harbor Analytics have?")
    S.ingest_document("old.md", OLD, source="Harbor DD - Feb 2021.md")
    S.ingest_document("new.md", NEW, source="Harbor board update.md")
    r = S.search("What was Harbor Analytics revenue in FY2020?", 5)
    assert r["passages"][0]["doc_id"] == "old.md"


def test_the_labelled_corpus_dates_resolve_exactly(tmp_path):
    """tests/eval/doc_dates_corpus: file-name codes, covers, fiscal quarters, metadata that agrees
    or contradicts, undated look-alikes — every expected label, precision and basis. The full
    evaluation (conflicts, badges, ranking) is scripts/eval/doc_dates_eval.py."""
    import importlib.util
    import os
    spec = importlib.util.spec_from_file_location("dde", os.path.join(
        "scripts", "eval", "doc_dates_eval.py"))
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    gold = json.load(open(ev.GOLD, encoding="utf-8"))
    from canongraph.extract import from_bytes
    got = {}
    for c in gold["documents"]:
        path = ev.build_file(c, str(tmp_path))
        data = open(path, "rb").read()
        got[c["file"]] = R.resolve(from_bytes(data, c["file"]).text or "", c["file"],
                                   M.read(data, c["file"]))
    score = ev.score_dates(gold["documents"], got)
    assert score["accuracy"] == 1.0 and score["basis_accuracy"] == 1.0, score["misses"]


def test_the_answer_model_sees_each_sources_date():
    from canongraph.conductor.answer import _dated
    assert _dated({"as_of": {"display": "Feb 2021"}, "older": "Dated Feb 2021 — …"}) == \
        "[source dated Feb 2021 — older, may be out of date] "
    assert _dated({"as_of": None}) == ""


# ── cg34: US-style dates in file names ────────────────────────────────────────────────────

@pytest.mark.parametrize("name,want", [
    ("Harbor Whitespace Review 4.13.26.xlsx", "2026-04-13"),
    ("Harbor Review 4.13.2026.xlsx", "2026-04-13"),
    ("Harbor Review 4-13-26.xlsx", "2026-04-13"),
    ("Harbor Review_4_13_26.xlsx", "2026-04-13"),
    ("1.1.13.2.1_Harbor Review 9.30.26_AB.xlsx", "2026-09-30"),
])
def test_us_filename_dates_are_read(name, want):
    r = R.resolve("", name, {"created": "2026-02-11T10:00:00Z"})
    assert (r["basis"], r["label"]) == ("filename", want)    # ranked above the copy's stamp
    assert "11 Feb 2026" in r["note"]


@pytest.mark.parametrize("name", [
    "1.1.13.1 Harbor Review.xlsx", "1.2.5.2.13 Harbor Review.xlsx", "1.1.13.1_Harbor.xlsx",
    "Harbor Review v4.3.12.xlsx", "Harbor Review Version 4.3.12.xlsx", "Harbor 4.13.26.1.xlsx",
    "Harbor 2.13.5.xlsx", "Project Harbor - 6.4 - SLAs.docx", "Harbor 13.13.26.xlsx",
])
def test_outline_prefixes_versions_and_section_numbers_are_not_dates(name):
    assert R.resolve("", name, {"created": "2026-02-11T10:00:00Z"})["basis"] == "metadata_created"
    assert R.resolve("", name, {}) is None


def test_month_day_takes_its_year_from_the_metadata_never_after_the_file():
    r = R.resolve("", "Harbor Review 9.30.xlsx", {"created": "2026-02-11T10:00:00Z"})
    assert (r["basis"], r["label"]) == ("filename", "2025-09-30")     # not after the copy
    r = R.resolve("", "Harbor Review 9.30.xlsx", {"created": "2026-11-11T10:00:00Z"})
    assert r["label"] == "2026-09-30"
    assert R.resolve("", "Harbor Review 9.30.xlsx", {}) is None        # no year, no guess


def test_two_versions_of_one_workbook_no_longer_tie():
    meta = {"created": "2026-02-11T10:00:00Z"}
    a = R.resolve("", "1.1.13.1_Harbor Whitespace 4.13.26.xlsx", meta)
    b = R.resolve("", "1.1.13.2.1_Harbor Whitespace 9.30.26.xlsx", meta)
    assert a["label"] != b["label"] and a["label"] < b["label"]
