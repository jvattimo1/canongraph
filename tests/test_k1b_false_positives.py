"""Graph 2.0 K1b — the false-positive sources the K1 hand-check found in the 'genuine' list:
works_at from CRM columns / nonsense targets, dates of different fields, line-mapping errors
among record figures, 'superseded' across different cells, role changes over time.

Synthetic data only. Each test was written failing first."""
import pytest

from canongraph.conflicts import authority as AU
from canongraph.conflicts import classify as K

from tests.test_k1_conflict_classes import (CONFLICT, DR, DF, Info, _doc, _claim, _row, FY24,
                                             FY25, Q1FY24)


# ── 1. works_at needs employer evidence ──────────────────────────────────────────────────────

def _w(quote, person="Dana Reyes", org="Globex"):
    return {"entity": person, "value_text": org, "quote": quote, "aspect": "works_at"}


@pytest.mark.parametrize("quote,cls,ok", [
    # a CRM / pipeline row: the customer and the account owner are columns, not an employer
    ("Q3 | New Business | Globex | Dana Reyes | Deal A | Proposal | 31/07/2026 | 10000",
     "crm_export", False),
    ("Dana Reyes", "crm_export", False),
    ("Dana Reyes works at Globex | Deal A | Proposal", "crm_export", False),
    # an email header: the sender, not an employer
    ("From: Dana Reyes <dreyes@x.example>\nTo: a@b.example\nSubject: Globex", "email", False),
    # a "lead" label on a product line, a loan, a managed-by sentence
    ("5.6 Globex Lead: Dana Reyes | Team: 5 members |", None, False),
    ("a loan of $4,000 made by Globex to Dana Reyes", "contract", False),
    ("Globex Ltd is member managed by Dana Reyes.", "dd_report", False),
    ("", None, False),
    # real employer evidence
    ("Came in via email from Dana Reyes at Globex.", "meeting_notes", True),
    ("Dana Reyes works at Globex as head of sales.", None, True),
    ("Dana Reyes joined Globex in 2024", "email", True),
    ("Dana Reyes, Chief Financial Officer of Globex", None, True),
    # HR records state employment by being the employer's roster
    ("Dana Reyes", "hr_records", True),
    ("Dana Reyes | Chief Financial Officer | London | FINANCE", "hr_records", True),
])
def test_employer_evidence(quote, cls, ok):
    got, why = K.employer_evidence(_w(quote), cls)
    assert got is ok, (quote, why)


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_RECORD_CONFLICTS"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("k", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("k")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": t, "entity_key": n,
                 "payload": {"properties": {"name": n}}}
                for t, n in (("person", "Dana Reyes"), ("organization", "Acme Corp"),
                             ("organization", "Globex"))])
    yield Srv
    Srv._reset_backend()


def _propose(S, doc, org, phrase):
    text = S._store().get_document(doc)["text"]
    chunk = next(c for c in S._store().document_chunks_all() if c["doc_id"] == doc)
    a = text.index(phrase)
    S.propose(origin="document_extraction", change={
        "kind": "relationship", "rel_key": "works_at", "from_type": "person",
        "from_key": "Dana Reyes", "to_type": "organization", "to_key": org},
        evidence=[{"chunk_id": chunk["chunk_id"], "doc_id": doc, "char_start": a,
                   "char_end": a + len(phrase)}])


def _rel(S):
    from canongraph.conflicts import service
    return [c for c in service.index(S)["conflicts"] if c["detector"] == "relation"]


def test_a_crm_customer_or_owner_column_never_contradicts_works_at(S):
    """DELIBERATE-BREAK: `employer_evidence` always True -> the CRM row's customer 'employed'
    Dana at Globex and the pair read as a conflict; failed."""
    S.ingest_document("hr roster.md", "Dana Reyes works at Acme Corp as head of sales.",
                      source="hr roster.md")
    S.ingest_document("pipeline_export_q3.csv",
                      "Q3 | New Business | Globex | Dana Reyes | Deal A | Proposal | 10000",
                      source="pipeline_export_q3.csv")
    _propose(S, "hr roster.md", "Acme Corp", "Dana Reyes works at Acme Corp")
    _propose(S, "pipeline_export_q3.csv", "Globex", "Globex | Dana Reyes")
    assert _rel(S) == []


def test_two_prose_employers_still_conflict(S):
    S.ingest_document("a.md", "Dana Reyes works at Acme Corp as head of sales.", source="a.md")
    S.ingest_document("b.md", "Dana Reyes works at Globex, leading its data team.", source="b.md")
    _propose(S, "a.md", "Acme Corp", "Dana Reyes works at Acme Corp")
    _propose(S, "b.md", "Globex", "Dana Reyes works at Globex")
    rel = _rel(S)
    assert len(rel) == 1 and rel[0]["verdict"] == "conflict" and rel[0]["klass"] == "genuine"


# ── 2. dates: only within the same field ─────────────────────────────────────────────────────

def _dc(doc, text, quote, aspect="prop:close_date"):
    return {**_claim(doc, text, 0, quote=quote, vtype="date"), "aspect": aspect}


def test_a_pipeline_close_date_is_not_a_contract_completion_date():
    """DELIBERATE-BREAK: `_date_field` always None -> FY2026-Q3 vs 2020 stayed genuine; failed."""
    info = Info({"p": _doc("p", "crm_export", name="Pipeline_Methodology.docx"),
                 "c": _doc("c", None, name="CPARS 2017-2018.pdf")})
    k = K.classify_pair(_dc("p", "FY2026-Q3", "In View A (Close Date), it appears in Q3 FY26."),
                        _dc("c", "2020", "Completion Date: 08/31/2020 Estimated/Actual"),
                        CONFLICT, info, DR)
    assert k["klass"] == "different_basis" and k["klass_code"] == "date_field" and k["auto"]
    # the same field in both -> still genuine
    info = Info({"p": _doc("p", "crm_export", name="Pipeline_Q3.xlsx"),
                 "q": _doc("q", "crm_export", name="Pipeline_Q4.xlsx")})
    k = K.classify_pair(_dc("p", "FY2026-Q3", "Expected close date: Q3 FY26"),
                        _dc("q", "FY2027-Q1", "Close Date moved to Q1 FY27"),
                        CONFLICT, info, DR)
    assert k["klass"] == "genuine"


def test_start_and_end_dates_are_different_fields():
    info = Info({"a": _doc("a"), "b": _doc("b")})
    k = K.classify_pair(_dc("a", "2024-01-01", "Start date: 1 Jan 2024", "prop:start_date"),
                        _dc("b", "2026-12-31", "End date: 31 Dec 2026", "prop:start_date"),
                        CONFLICT, info, DR)
    assert k["klass"] == "different_basis" and k["klass_code"] == "date_field"


# ── 3. a material gap that is a line-mapping error ───────────────────────────────────────────

MA = _doc("ma", "management_accounts", covers=FY24)
FM = _doc("fm", "financial_model")


def test_an_order_of_magnitude_gap_with_different_row_labels_is_a_suspect_mapping():
    """DELIBERATE-BREAK: `line_evidence` always None -> different row labels no longer settled
    a mapping error and 459 vs 5257 stayed genuine; failed. (K1 fix round: a ratio alone is
    only a hint — tests/test_k1c_review_fixes.py.)"""
    info = Info({"ma": MA, "fm": FM})
    k = K.classify_slot([{**_row("o1", "ma", 459.5), "measure_raw": "Insurance"},
                         {**_row("o2", "fm", 5257.0), "measure_raw": "Insurance cover"}], info,
                        DR, Q1FY24)
    assert k["klass"] == "mapping_suspect" and k["auto"]
    assert "different row labels" in k["klass_reason"]
    assert k["rows"]["o2"]["klass_code"] == "mapping_suspect"


def test_a_sign_flip_or_threefold_gap_alone_is_genuine_with_a_hint():
    info = Info({"ma": MA, "fm": FM, "m2": _doc("m2", "management_accounts")})
    k = K.classify_slot([_row("o1", "ma", -0.37), _row("o2", "fm", 0.30)], info, DR, Q1FY24)
    assert k["klass"] == "genuine" and "opposite signs" in k["klass_reason"]
    k = K.classify_slot([_row("o1", "ma", -348.4), _row("o2", "fm", -1047.0)], info, DR, Q1FY24)
    assert k["klass"] == "genuine" and "~3×" in k["klass_reason"]
    # 20 % apart, same sign: a plausible same-line comparison -> the person decides
    k = K.classify_slot([_row("o1", "ma", 100.0), _row("o2", "fm", 120.0)], info, DR, Q1FY24)
    assert k["klass"] == "genuine" and k["klass_code"] == "material"
    # same authority, 1.7x -> still genuine
    k = K.classify_slot([_row("o1", "ma", 289.4), _row("o2", "m2", 501.6)], info, DR, Q1FY24)
    assert k["klass"] == "genuine"
    # two values inside one document stay genuine however far apart
    k = K.classify_slot([_row("o1", "ma", 10.0), _row("o2", "ma", 500.0, seq=2)], info, DR,
                        Q1FY24)
    assert k["klass"] == "genuine" and k["klass_code"] == "same_document"


def test_mapping_suspect_is_an_auto_class():
    assert "mapping_suspect" in K.CLASSES and "mapping_suspect" in K.AUTO
    assert K.LABELS["mapping_suspect"]


# ── 4. superseded only for the same cell ─────────────────────────────────────────────────────

SER = {"e1": _doc("e1", "management_accounts", covers=FY24, series_id="s", series_rank=0),
       "e2": _doc("e2", "management_accounts", covers=FY25, series_id="s", series_rank=1)}
Q1FY25 = (24291, 24293)


def test_superseded_needs_the_same_cell():
    """DELIBERATE-BREAK: the cell comparison removed -> different cells read 'superseded'."""
    info = Info(SER)
    k = K.classify_slot([_row("o1", "e1", 100.0, "P&L!G8"), _row("o2", "e2", 104.0, "P&L!G8")],
                        info, DR, Q1FY25)
    assert k["klass"] == "superseded"
    k = K.classify_slot([_row("o1", "e1", 100.0, "P&L!G8"), _row("o2", "e2", 104.0, "P&L!K41")],
                        info, DR, Q1FY25)
    assert k["klass"] != "superseded"


# ── 5. a role at different times is a change ────────────────────────────────────────────────

def test_a_role_in_a_document_years_older_is_history():
    info = Info({"a": _doc("a", "contract", as_of=(24276, 24276), as_of_display="Feb 2023"),
                 "b": _doc("b", None, as_of=(24169, 24192), as_of_display="2014-2015")})
    a = {**_claim("a", "President", 0, vtype="text", entity="Dana Reyes"), "aspect": "prop:role"}
    b = {**_claim("b", "Head of Sales", 0, vtype="text", entity="Dana Reyes"),
         "aspect": "prop:role"}
    k = K.classify_pair(a, b, CONFLICT, info, DR)
    assert k["klass"] == "superseded" and k["current"] == 0 and k["auto"]
    # an undated side stays a genuine disagreement
    info = Info({"a": _doc("a", "contract", as_of=(24276, 24276)), "b": _doc("b", None)})
    assert K.classify_pair(a, b, CONFLICT, info, DR)["klass"] == "genuine"
