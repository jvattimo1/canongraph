"""A per-memory fiscal-year start (cg27): the setting (a person's `fiscal_year_set` event, else
inferred from documents that state it), the FY / fiscal-quarter / fiscal-half readings under each
start month, re-dating on change, replay, and the REST gate. Fixtures are fictional.

DELIBERATE-BREAK checks actually performed (apply, run this file, see the named test fail, revert):
  1. fold._auto: returned the stored (calendar) date whatever the setting
       -> test_a_board_pack_re_dates_when_the_setting_moves_from_calendar_to_april (and three
          other engine tests) failed.
  2. fiscal.resolve_setting: a person's setting honoured only when nothing was inferred
       -> test_a_persons_setting_wins_over_inferred_and_clears_back_to_automatic failed.
  3. parse._fiscal_bounds: ignored `start` (always the calendar reading)
       -> test_the_setting_is_not_ignored and the parametrized parse cases failed.
"""
import pytest
from starlette.testclient import TestClient

from canongraph.docdates import fiscal as FY, fold as F, parse as P, resolve as R
from canongraph.autonomy import timescope as T
from canongraph.conflicts import normalize as N


def _span(d):
    return P.ym(d["from_month"]), P.ym(d["to_month"])


# ── parsing under each start month ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,start,want", [
    # the calendar default: today's readings, unchanged
    ("FY26", 1, ((2026, 1), (2026, 12))),
    ("FY2026", 1, ((2026, 1), (2026, 12))),
    ("Q3 FY26", 1, ((2026, 7), (2026, 9))),
    ("H1 FY26", 1, ((2026, 1), (2026, 6))),
    ("FY2025-26", 1, ((2025, 4), (2026, 3))),
    ("Q3 2025-26", 1, ((2025, 10), (2025, 12))),
    # April: FY2026 ENDS in March 2026
    ("FY26", 4, ((2025, 4), (2026, 3))),
    ("FY2026", 4, ((2025, 4), (2026, 3))),
    ("Q1 FY26", 4, ((2025, 4), (2025, 6))),
    ("Q3 FY26", 4, ((2025, 10), (2025, 12))),
    ("Q4 FY2026", 4, ((2026, 1), (2026, 3))),
    ("H2 FY26", 4, ((2025, 10), (2026, 3))),
    ("FY26 Q3", 4, ((2025, 10), (2025, 12))),
    ("FY2025-26", 4, ((2025, 4), (2026, 3))),
    # July
    ("FY2026", 7, ((2025, 7), (2026, 6))),
    ("Q1 FY26", 7, ((2025, 7), (2025, 9))),
    ("FY2025-26", 7, ((2025, 7), (2026, 6))),
    ("Q3 2025-26", 7, ((2026, 1), (2026, 3))),
    # October
    ("FY2026", 10, ((2025, 10), (2026, 9))),
    ("Q1 FY26", 10, ((2025, 10), (2025, 12))),
    ("H1 FY2026", 10, ((2025, 10), (2026, 3))),
])
def test_fiscal_labels_under_each_start_month(text, start, want):
    got = P.parse_one(text, fy_start=start)
    assert got and _span(got) == want, got


@pytest.mark.parametrize("text", ["Q3 2026", "2026 Q3", "3Q26", "H1 2026", "2026", "March 2026",
                                  "2026-03-31"])
def test_calendar_expressions_never_move(text):
    assert _span(P.parse_one(text, fy_start=4)) == _span(P.parse_one(text))


def test_the_setting_is_not_ignored():
    """The deliberate-break guard: the April reading of a single-year label differs from the
    calendar one, and its display names the fiscal year."""
    cal, apr = P.parse_one("Q3 FY26"), P.parse_one("Q3 FY26", fy_start=4)
    assert _span(cal) != _span(apr)
    assert apr["display"] == "Q3 FY2026 (Oct–Dec 2025)", apr
    assert cal["label"] == "2026-Q3"                       # the calendar label is unchanged


def test_timescope_and_normalize_take_the_setting_and_default_to_today():
    assert N.parse_period("revenue in FY26")["first"] == P.ordinal(2026, 1)
    per = N.parse_period("revenue in FY26", fy_start=4)
    assert (per["first"], per["last"]) == (P.ordinal(2025, 4), P.ordinal(2026, 3))
    q = N.parse_period("bookings in Q3 FY26", fy_start=4)
    assert (q["first"], q["last"]) == (P.ordinal(2025, 10), P.ordinal(2025, 12))
    assert N.parse_period("bookings in Q3 2026", fy_start=4)["first"] == P.ordinal(2026, 7)
    cal = T.scope_in("CFO since Q3 FY26", "CFO")
    apr = T.scope_in("CFO since Q3 FY26", "CFO", fy_start=4)
    assert cal["from_month"] == P.ordinal(2026, 7)
    assert apr["from_month"] == P.ordinal(2025, 10)


# ── inference ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,start", [
    ("Results for the fiscal year ending 31 March 2026 were strong.", 4),
    ("For the financial year ended 30 June 2025, revenue grew.", 7),
    ("The company's fiscal year ends in September.", 10),
    ("Our fiscal year begins July 1.", 7),
    ("Our FY runs April to March.", 4),
    ("The fiscal year runs from 1 October to 30 September.", 10),
    ("Consolidated accounts for the year ended 31 December 2025.", 1),
    ("Fiscal year-end: March 31", 4),
    ("FYE June 30", 7),
    ("the third quarter of the fiscal year ending March 31, 2026", 4),
])
def test_inference_reads_what_documents_state(text, start):
    got = FY.infer(text)
    assert got and got["start_month"] == start, (text, got)
    assert got["evidence"] and got["evidence"] in text


@pytest.mark.parametrize("text", [
    "Revenue for the quarter ended March 31 rose 12%.",
    "In the three months ended 30 June 2026 margins improved.",
    "Interim results for the half year ended 30 September 2025.",
    "The half-year ended 30 June 2025 was busy.",
    "The year ended in March with record sales.",
    "Our FY26 plan was approved.",
    "The fiscal year runs from April to June.",        # not a 12-month span
])
def test_inference_ignores_what_is_not_a_fiscal_year_statement(text):
    assert FY.infer(text) is None, (text, FY.infer(text))


def test_the_most_stated_start_wins_and_candidates_are_recorded():
    docs = [("a.md", "A.md", {"start_month": 4, "evidence": "fiscal year ending 31 March"}),
            ("b.md", "B.md", {"start_month": 7, "evidence": "fiscal year ended 30 June"}),
            ("c.md", "C.md", {"start_month": 4, "evidence": "year ended 31 March 2025"})]
    st = FY.resolve_setting([], docs)
    assert (st["start_month"], st["basis"]) == (4, "inferred")
    assert st["inferred"]["doc_id"] == "a.md"
    assert [(c["start_month"], c["documents"]) for c in st["candidates"]] == [(4, 2), (7, 1)]
    # a tie goes to the start stated FIRST (a later document never flips a settled reading)
    st = FY.resolve_setting([], docs[:2])
    assert st["start_month"] == 4
    assert FY.resolve_setting([], []) == {"start_month": 1, "basis": "default"}


# ── the engine ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_OLDER_MONTHS",
              "CG_RECENCY_TIEBREAK", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as Pr
    import canongraph.server as Srv
    Pr.create_profile("d", topology_src="canongraph/topologies/universal.yaml")
    Pr.set_active_profile("d")
    Srv._reset_backend()
    yield Srv
    Srv._reset_backend()


BOARD = "Board pack Q3 FY26\n\nKestrel Freight trading update for the board."
ANNUAL = ("Kestrel Freight annual report\n2025\n\nThe group's fiscal year ends on 31 March. "
          "Revenue for the year was up.")


def test_a_board_pack_re_dates_when_the_setting_moves_from_calendar_to_april(S):
    S.ingest_document("board.md", BOARD, source="Board pack.md")
    d = F.date_of(S._store(), "board.md")
    assert _span(d) == ((2026, 7), (2026, 9)) and d["basis"] == "title"
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/settings/fiscal-year", json={"start_month": 4})
    assert r.status_code == 200, r.text
    assert (r.json()["start_month"], r.json()["basis"]) == (4, "user")
    d = F.date_of(S._store(), "board.md")
    assert _span(d) == ((2025, 10), (2025, 12)), d
    assert d["display"] == "Q3 FY2026 (Oct–Dec 2025)"
    # the Library row follows
    row = {x["doc_id"]: x for x in S.list_documents()["documents"]}["board.md"]
    assert row["as_of"]["display"] == "Q3 FY2026 (Oct–Dec 2025)"
    # and back to automatic (nothing states a fiscal year: the calendar default)
    r = c.post("/v1/settings/fiscal-year", json={"start_month": None})
    assert r.json()["basis"] == "default"
    assert _span(F.date_of(S._store(), "board.md")) == ((2026, 7), (2026, 9))


def test_an_inferred_start_is_recorded_at_ingest_and_applies_to_other_documents(S):
    S.ingest_document("board.md", BOARD, source="Board pack.md")
    S.ingest_document("annual.md", ANNUAL, source="Annual report.md")
    ev = [e for e in S._store().read_events() if e["kind"] == "document_dated"
          and e["payload"]["doc_id"] == "annual.md"][0]
    assert ev["payload"]["fiscal_year"]["start_month"] == 4
    got = TestClient(S.build_rest_app()).get("/v1/settings/fiscal-year").json()
    assert got["start_month"] == 4 and got["basis"] == "inferred", got
    assert got["inferred"]["doc_id"] == "annual.md"
    assert got["inferred"]["document"] == "Annual report.md"
    assert "31 March" in got["inferred"]["evidence"]
    assert _span(F.date_of(S._store(), "board.md")) == ((2025, 10), (2025, 12))


def test_a_persons_setting_wins_over_inferred_and_clears_back_to_automatic(S):
    S.ingest_document("board.md", BOARD, source="Board pack.md")
    S.ingest_document("annual.md", ANNUAL, source="Annual report.md")
    c = TestClient(S.build_rest_app())
    got = c.post("/v1/settings/fiscal-year", json={"start_month": 7}).json()
    assert (got["start_month"], got["basis"]) == (7, "user")
    assert got["inferred"]["start_month"] == 4          # still shown, just not in force
    assert _span(F.date_of(S._store(), "board.md")) == ((2026, 1), (2026, 3))
    got = c.post("/v1/settings/fiscal-year", json={"start_month": None}).json()
    assert (got["start_month"], got["basis"]) == (4, "inferred")
    assert _span(F.date_of(S._store(), "board.md")) == ((2025, 10), (2025, 12))


def test_a_persons_date_correction_is_never_re_mapped(S):
    S.ingest_document("n.md", "Kestrel notes.", source="notes.md")
    c = TestClient(S.build_rest_app())
    assert c.post("/v1/documents/n.md/date", json={"date": "Q3 FY26"}).status_code == 200
    before = _span(F.date_of(S._store(), "n.md"))
    c.post("/v1/settings/fiscal-year", json={"start_month": 4})
    assert _span(F.date_of(S._store(), "n.md")) == before


def test_step_two_re_runs_on_the_re_mapped_label():
    """The file's stamp inside the stated interval refines it, outside it is ignored — decided
    again under the setting: a re-export stamped Aug 2026 sits inside calendar Q3 2026 but
    outside April-start Q3 FY26 (Oct–Dec 2025)."""
    meta = {"created": "2026-08-03T09:00:00Z"}
    cal = R.resolve("Board pack Q3 FY26\n\nBody.", "pack.pdf", meta)
    assert (cal["basis"], cal["label"]) == ("metadata_created", "2026-08-03"), cal
    assert cal["fiscal_src"]["basis"] == "title" and cal["fiscal_labels"]
    for got in (R.resolve("Board pack Q3 FY26\n\nBody.", "pack.pdf", meta, fy_start=4),
                R.refiscal(cal, meta, 4)):
        assert got["basis"] == "title" and _span(got) == ((2025, 10), (2025, 12)), got
        assert "ignored" in got["note"]
    assert R.refiscal(R.refiscal(cal, meta, 4), meta, 1)["label"] == "2026-08-03"


def test_a_label_the_upper_bound_rejected_can_win_under_the_setting(S, tmp_path):
    """Created Nov 2025: calendar Q3 2026 is after the file was made (a target, rejected), so the
    name's year stands; under an April start Q3 FY26 is Oct–Dec 2025 and the stamp refines it."""
    import datetime
    import docx
    d = docx.Document()
    d.add_paragraph("Board pack Q3 FY26")
    d.add_paragraph("Kestrel Freight trading update.")
    d.core_properties.created = datetime.datetime(2025, 11, 14)
    p = tmp_path / "pack - 2024.docx"
    d.save(str(p))
    S.ingest_file(str(p))
    got = F.date_of(S._store(), p.name)
    assert (got["basis"], got["label"]) == ("filename", "2024"), got
    TestClient(S.build_rest_app()).post("/v1/settings/fiscal-year", json={"start_month": 4})
    got = F.date_of(S._store(), p.name)
    assert (got["basis"], got["label"]) == ("metadata_created", "2025-11-14"), got
    assert got["corroborated_by"]["basis"] == "title"


def test_replay_reproduces_the_setting_and_the_dates(S):
    S.ingest_document("board.md", BOARD, source="Board pack.md")
    S.ingest_document("annual.md", ANNUAL, source="Annual report.md")
    TestClient(S.build_rest_app()).post("/v1/settings/fiscal-year", json={"start_month": 10})
    before = (F.dates(S._store()), FY.setting(S._store()))
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    assert (F.dates(S._store()), FY.setting(S._store())) == before
    assert before[1]["start_month"] == 10


def test_redaction_takes_the_inference_with_the_document(S):
    S.ingest_document("annual.md", ANNUAL, source="Annual report.md")
    assert FY.setting(S._store())["basis"] == "inferred"
    S.redact("annual.md")
    assert FY.setting(S._store())["basis"] == "default"


def test_the_route_validates_and_is_an_admin_write(S, monkeypatch):
    c = TestClient(S.build_rest_app())
    assert c.get("/v1/settings/fiscal-year").json() == {"start_month": 1, "basis": "default"}
    for bad in ({}, {"start_month": 13}, {"start_month": 0}, {"start_month": "4"},
                {"start_month": True}):
        assert c.post("/v1/settings/fiscal-year", json=bad).status_code == 400, bad
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/v1/settings/fiscal-year", json={"start_month": 4}).status_code == 403
    monkeypatch.delenv("CG_READ_ONLY")
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    assert c.post("/v1/settings/fiscal-year", json={"start_month": 4}).status_code == 403


def test_the_event_is_validated(S):
    s = S._store()
    with pytest.raises(ValueError):
        s.append_events([{"kind": "fiscal_year_set", "actor": "a",
                          "payload": {"start_month": 13, "actor": "a", "basis": "user"}}])
    with pytest.raises(ValueError):
        s.append_events([{"kind": "fiscal_year_set", "actor": "a",
                          "payload": {"start_month": 4, "basis": "user"}}])
