"""Graph 2.0 K1 — every disagreement classified (superseded / restated / different basis /
different period / resolved by authority / genuine) from two dates per fact and a per-memory
source-authority order; only a genuine contradiction reaches a person.

Every name is invented. Each DELIBERATE-BREAK note records a mutation that was applied, seen to
fail the test, and reverted (tests/k1_breaks.py replays them)."""
import json

import pytest
from starlette.testclient import TestClient

from canongraph.conflicts import authority as AU
from canongraph.conflicts import classify as K


# ── a fake DocInfo: {doc_id: facts} ──────────────────────────────────────────────────────────

class Info:
    def __init__(self, docs):
        self.docs = docs

    def get(self, d):
        return self.docs.get(d, {"doc_id": d})


def _doc(d, cls=None, **kw):
    return {"doc_id": d, "name": d, "cls": cls, **kw}


DR = AU.fold([], "data_room")
DF = AU.fold([], "deal_flow")


def _num(text, value, tol=0.05):
    return {"value": value, "low": value - tol, "high": value + tol, "tol": tol,
            "qualifier": "exact", "text": text}


def _claim(doc, text, value, quote=None, trust=None, entity="Acme Freight", vtype="number",
           **kw):
    return {"doc_id": doc, "value": _num(text, value) if vtype == "number" else None,
            "value_text": text, "quote": quote or f"ARR was {text}", "trust": trust,
            "vtype": vtype, "entity": entity, "scope": kw.pop("scope", {}), **kw}


CONFLICT = {"verdict": "conflict", "reason": "x vs y", "gap": 0.02}


# ── source classes ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,dtype,want", [
    ("1.5.4.1_TOPCO - ANNUAL REPORT - 31 MARCH 2025.pdf", None, "audited_accounts"),
    ("Audited financial statements FY24.pdf", "financial_model", "audited_accounts"),
    ("1.5.2.1_2024-25 MANAGEMENT ACCOUNTS - 260624.xlsx", "financial_model", "management_accounts"),
    ("Board pack Q3 FY26.pdf", "board_pack", "board_pack"),
    ("2027-31 FORECAST - 102.xlsx", None, "financial_model"),
    ("IC_memo_Project_Flanda_2024-07-08.docx", "deal_note", "ic_memo"),
    ("Project_Fulel_teaser.docx", "investor_deck", "teaser"),
    ("2024-08-01_Project_Berweandum.eml", None, "email"),
    ("2025-05-19_RE_Project_Grandix.txt", None, "email"),
    # a meeting note whose name says "pipeline" is notes, not a CRM export
    ("2023-08-14_pipeline_meeting.md", "pipeline_export", "meeting_notes"),
    ("pipeline_export_2026-06-30.xlsx", "pipeline_export", "crm_export"),
    ("pipeline_2025-01-15.csv", "pipeline_export", "crm_export"),
    ("PS - EMPLOYEE CENSUS - JUN 2026.xlsx", "census", "hr_records"),
    ("Product overview.pptx", "deck", "deck"),
    ("Random notes", "other", "meeting_notes"),
    ("Something.pdf", "other", None),
])
def test_source_class(name, dtype, want):
    """DELIBERATE-BREAK: the meeting-notes cue moved after the CRM cue -> the pipeline meeting
    read as a CRM export and this failed."""
    assert AU.source_class(name, "", dtype) == want


def test_default_order_by_memory_kind_and_the_setting_folds_from_events():
    assert DR["order"][:4] == ["audited_accounts", "contract", "management_accounts", "board_pack"]
    assert DF["order"] == ["ic_memo", "email", "meeting_notes", "crm_export", "teaser"]
    ev = AU.set_event(["deck", "audited_accounts"], 0.1, "joe")["payload"]
    st = AU.fold([ev], "data_room")
    assert st["order"] == ["deck", "audited_accounts"] and st["material_gap"] == 0.1
    assert st["basis"] == "user" and st["set_by"] == "joe"
    reset = AU.set_event(None, None, "joe", reset=True)["payload"]
    assert AU.fold([ev, reset], "data_room") == DR
    with pytest.raises(ValueError):
        AU.set_event(["deck", "deck"], None, "joe")
    with pytest.raises(ValueError):
        AU.set_event(["not_a_class"], None, "joe")
    with pytest.raises(ValueError):
        AU.set_event(["deck"], 3.0, "joe")


def test_memory_kind_from_the_schema_or_the_documents():
    from types import SimpleNamespace as NS
    assert AU.memory_kind(NS(event_schema="deal_flow", entities=[])) == "deal_flow"
    assert AU.memory_kind(NS(entities=[NS(key="opportunity")])) == "deal_flow"
    assert AU.memory_kind(NS(entities=[NS(key="opportunity"), NS(key="business_unit")])) == \
        "data_room"

    class Store:
        def __init__(self, names):
            self.names = names

        def query(self, sql, *a):
            return [{"doc_id": n, "source": n} for n in self.names]
    teasers = Store(["Project_A_teaser.docx", "Project_B_teaser.pdf", "IC_memo_Project_A.docx",
                     "2024-01-01_pipeline_meeting.md"])
    room = Store(["FY25 MANAGEMENT ACCOUNTS.xlsx", "Board pack Q1.pdf", "Project_A_teaser.docx"])
    topo = NS(entities=[NS(key="opportunity")])
    assert AU.memory_kind(topo, teasers) == "deal_flow"
    assert AU.memory_kind(topo, room) == "data_room"


def test_names_carry_periods_cores_and_subjects():
    a = "1.2.5.3.1_Product Technology Priority Commitments FYQ12026.pptx"
    b = "1.2.5.3.2_Product Technology Priority Commitments FYQ42025.pptx"
    assert AU.name_core(a) == AU.name_core(b) == "product technology priority commitments"
    assert AU.name_periods(a) != AU.name_periods(b)
    assert AU.titled_subject("Project_Fulel_teaser.docx", "PROJECT FULEL\nPrepared by X",
                             "teaser") == "project fulel"
    assert AU.titled_subject("Truldora_Infrastructure_teaser_2025.docx", "", "teaser") == \
        "truldora infrastructure"
    assert AU.titled_subject("Board pack.pdf", "", "board_pack") is None


# ── the detectors' verdicts map onto classes ────────────────────────────────────────────────

def test_settled_verdicts_map_onto_classes():
    assert K.from_verdict({"verdict": "same_value"})["klass"] == "agree"
    assert K.from_verdict({"verdict": "rounding"})["klass"] == "different_basis"
    assert K.from_verdict({"verdict": "different_scope", "reason": "different periods: FY24 vs "
                                                                   "FY25"})["klass"] == \
        "different_period"
    assert K.from_verdict({"verdict": "different_scope", "reason": "different currencies"})[
        "klass"] == "different_basis"
    up = K.from_verdict({"verdict": "change_over_time", "basis": "newer_source", "current": 1})
    assert up["klass"] == "superseded" and up["current"] == 1 and up["auto"]
    assert K.from_verdict({"verdict": "change_over_time"})["klass"] == "different_period"
    assert K.from_verdict({"verdict": "conflict"}) is None


# ── one pair the detectors call a conflict ───────────────────────────────────────────────────

def test_explicit_restatement_wins():
    info = Info({"a": _doc("a"), "b": _doc("b")})
    k = K.classify_pair(_claim("a", "$4.2M", 4.2e6), _claim(
        "b", "$4.0M", 4.0e6, quote="FY25 ARR, as restated, was $4.0M"), CONFLICT, info, DR)
    assert (k["klass"], k["current"], k["auto"]) == ("restated", 1, True)


def test_budget_vs_actual_is_a_different_basis():
    info = Info({"a": _doc("a"), "b": _doc("b")})
    k = K.classify_pair(_claim("a", "$4.2M", 4.2e6, quote="FY25 budget revenue $4.2M"),
                        _claim("b", "$3.9M", 3.9e6, quote="FY25 actual revenue $3.9M"),
                        CONFLICT, info, DR)
    assert k["klass"] == "different_basis" and k["klass_code"] == "basis"


def test_the_same_number_in_different_units():
    """DELIBERATE-BREAK: the 1e6 scale dropped from `_units` -> genuine, failed."""
    info = Info({"a": _doc("a"), "b": _doc("b")})
    k = K.classify_pair(_claim("a", "$13.2M", 13.2e6), _claim("b", "13.2", 13.2), CONFLICT,
                        info, DR)
    assert k["klass_code"] == "units"
    k2 = K.classify_pair(_claim("a", "$13.2M", 13.2e6), _claim("b", "14.9", 14.9), CONFLICT,
                         info, DR)
    assert k2["klass"] == "genuine"


def test_two_deals_teasers_are_different_subjects():
    info = Info({"a": _doc("a", "teaser", subject="project fulel"),
                 "b": _doc("b", "teaser", subject="project thondus")})
    k = K.classify_pair(_claim("a", "19.9", 19.9, entity="Guvmere Lane Advisors"),
                        _claim("b", "35.9", 35.9, entity="Guvmere Lane Advisors"),
                        {**CONFLICT, "gap": 0.45}, info, DF)
    assert k["klass"] == "different_basis" and k["klass_code"] == "subject"
    # the entity IS one of the subjects: not this rule
    k2 = K.classify_pair(_claim("a", "19.9", 19.9, entity="Project Fulel"),
                         _claim("b", "35.9", 35.9, entity="Project Fulel"),
                         {**CONFLICT, "gap": 0.45}, info, DF)
    assert k2["klass_code"] != "subject"


def test_two_editions_of_one_document_are_different_periods():
    info = Info({"a": _doc("a", core="tech commitments", periods=("fyq12026",)),
                 "b": _doc("b", core="tech commitments", periods=("fyq42025",))})
    k = K.classify_pair(_claim("a", "30%", 30), _claim("b", "40%", 40),
                        {**CONFLICT, "gap": 0.25}, info, DR)
    assert k["klass"] == "different_period"
    # the sentence states its period: the edition says nothing more — but (cg49b) the other
    # sentence states none, so the two are not known to be for one period
    k2 = K.classify_pair(_claim("a", "30%", 30, scope={"period_first": 1, "period": "Q1"}),
                         _claim("b", "40%", 40), {**CONFLICT, "gap": 0.25}, info, DR)
    assert (k2["klass"], k2["klass_code"]) == ("different_period", "one_period")
    # both state the same period: genuine
    k3 = K.classify_pair(_claim("a", "30%", 30, scope={"period_first": 1, "period": "Q1"}),
                         _claim("b", "40%", 40, scope={"period_first": 1, "period": "Q1"}),
                         {**CONFLICT, "gap": 0.25}, info, DR)
    assert k3["klass"] == "genuine"


def test_authority_resolves_a_small_gap_and_never_a_material_one():
    """DELIBERATE-BREAK: the material-gap check removed -> the 20 % pair was auto-resolved."""
    info = Info({"ma": _doc("ma", "management_accounts"), "dk": _doc("dk", "deck")})
    k = K.classify_pair(_claim("dk", "$4.1M", 4.1e6), _claim("ma", "$4.2M", 4.2e6),
                        {**CONFLICT, "gap": 0.024}, info, DR)
    assert (k["klass"], k["current"]) == ("authority", 1)
    k2 = K.classify_pair(_claim("dk", "$5.0M", 5.0e6), _claim("ma", "$4.0M", 4.0e6),
                         {**CONFLICT, "gap": 0.2}, info, DR)
    assert k2["klass"] == "genuine" and k2["klass_code"] == "material"
    # a person's order flips it; a bigger threshold admits it
    st = AU.fold([AU.set_event(["deck", "management_accounts"], 0.25, "joe")["payload"]],
                 "data_room")
    k3 = K.classify_pair(_claim("dk", "$5.0M", 5.0e6), _claim("ma", "$4.0M", 4.0e6),
                         {**CONFLICT, "gap": 0.2}, info, st)
    assert (k3["klass"], k3["current"]) == ("authority", 0)
    # text values have no gap: authority alone
    k4 = K.classify_pair(_claim("dk", "Active", None, vtype="status"),
                         _claim("ma", "Closed", None, vtype="status"), CONFLICT, info, DR)
    assert k4["klass"] == "authority"


def test_a_persons_value_is_never_made_history_by_a_rule():
    """DELIBERATE-BREAK: `guard` returned the rule's result unchanged -> the confirmed deck
    value became history; failed."""
    info = Info({"ma": _doc("ma", "management_accounts"), "dk": _doc("dk", "deck")})
    k = K.classify_pair(_claim("dk", "$4.1M", 4.1e6, trust="confirmed"),
                        _claim("ma", "$4.2M", 4.2e6), {**CONFLICT, "gap": 0.024}, info, DR)
    assert k["klass"] == "genuine" and k["klass_code"] == "protected"
    # the confirmed side winning is fine
    k2 = K.classify_pair(_claim("dk", "$4.1M", 4.1e6),
                         _claim("ma", "$4.2M", 4.2e6, trust="confirmed"),
                         {**CONFLICT, "gap": 0.024}, info, DR)
    assert k2["klass"] == "authority" and k2["current"] == 1
    # an agent's value is protected like a person's
    k3 = K.classify_pair(_claim("dk", "$4.1M", 4.1e6, trust="agent"),
                         _claim("ma", "$4.2M", 4.2e6), {**CONFLICT, "gap": 0.024}, info, DR)
    assert k3["klass"] == "genuine"


def test_unranked_sources_stay_genuine():
    info = Info({"a": _doc("a", None), "b": _doc("b", "deck")})
    assert K.classify_pair(_claim("a", "1", 1.0), _claim("b", "2", 2.0), CONFLICT, info,
                           DR)["klass"] == "genuine"
    info = Info({"a": _doc("a", "deck"), "b": _doc("b", "deck")})
    assert K.classify_pair(_claim("a", "1", 1.0), _claim("b", "2", 2.0), CONFLICT, info,
                           DR)["klass"] == "genuine"


# ── record slots ─────────────────────────────────────────────────────────────────────────────

FY24 = {"start": 24279, "end": 24290, "label": "FY24"}
FY25 = {"start": 24291, "end": 24302, "label": "FY25"}
Q1FY24 = (24279, 24281)


def _row(oid, doc, value, cell=None, seq=1, rel=None):
    return {"obs_id": oid, "doc_id": doc, "value": value, "cell": cell, "seq": seq,
            "period_rel": rel}


def test_a_zero_outside_the_documents_period_is_an_unfilled_column():
    """DELIBERATE-BREAK: `_covers` always None -> the 0 was a genuine disagreement; failed."""
    info = Info({"m24": _doc("m24", "management_accounts", covers=FY24),
                 "m25": _doc("m25", "management_accounts", covers=FY25)})
    k = K.classify_slot([_row("o1", "m24", 263.5), _row("o2", "m25", 0.0)], info, DR, Q1FY24)
    assert k["klass"] == "different_period" and k["current_obs"] == "o1"
    assert k["rows"]["o2"]["klass_code"] == "outside_coverage"


def test_a_blank_from_a_lower_or_equal_source_is_not_a_figure():
    info = Info({"m": _doc("m", "management_accounts", covers=FY24),
                 "f": _doc("f", "financial_model")})
    k = K.classify_slot([_row("o1", "m", 263.5), _row("o2", "f", 0.0)], info, DR, Q1FY24)
    assert k["klass"] == "different_basis" and k["rows"]["o2"]["klass_code"] == "blank"
    # but a 0 from a MORE authoritative source is a statement
    info = Info({"m": _doc("m", "management_accounts", covers=FY24),
                 "f": _doc("f", "audited_accounts", covers=FY24)})
    k = K.classify_slot([_row("o1", "m", 263.5), _row("o2", "f", 0.0)], info, DR, Q1FY24)
    assert k["klass"] == "genuine"


def test_perimeters_are_different_scopes():
    info = Info({"a": _doc("a", "management_accounts"), "b": _doc("b", "management_accounts")})
    k = K.classify_slot([_row("o1", "a", 100.0, "CONSOL - P&L!G8"),
                         _row("o2", "b", 40.0, "CWD - P&L!G8")], info, DR, Q1FY24)
    assert k["klass"] == "different_basis" and k["klass_code"] == "perimeter"


def test_a_series_later_edition_restates_or_supersedes():
    info = Info({"e1": _doc("e1", "management_accounts", covers=FY24, series_id="s",
                            series_rank=0),
                 "e2": _doc("e2", "management_accounts", covers=FY25, series_id="s",
                            series_rank=1)})
    k = K.classify_slot([_row("o1", "e1", 100.0), _row("o2", "e2", 104.0)], info, DR, Q1FY24)
    assert k["klass"] == "restated" and k["current_obs"] == "o2"
    # the older edition did not cover the period (it forecast it): superseded
    q1fy25 = (24291, 24293)
    k = K.classify_slot([_row("o1", "e1", 100.0), _row("o2", "e2", 104.0)], info, DR, q1fy25)
    assert k["klass"] == "superseded" and k["current_obs"] == "o2"


def test_relative_periods_of_documents_covering_different_periods():
    info = Info({"a": _doc("a", "management_accounts", covers=FY24),
                 "b": _doc("b", "management_accounts", covers=FY25)})
    k = K.classify_slot([_row("o1", "a", 10.0, rel="current"), _row("o2", "b", 12.0,
                                                                      rel="current")],
                        info, DR, (24309, 24309))
    assert k["klass"] == "different_period" and k["klass_code"] == "relative"


def test_same_authority_different_values_are_genuine_and_rounding_is_not():
    info = Info({"a": _doc("a", "management_accounts"), "b": _doc("b", "management_accounts")})
    k = K.classify_slot([_row("o1", "a", 100.0), _row("o2", "b", 130.0)], info, DR, Q1FY24)
    assert k["klass"] == "genuine"
    k = K.classify_slot([_row("o1", "a", 100.0), _row("o2", "b", 100.2)], info, DR, Q1FY24)
    assert k["klass"] == "different_basis" and k["klass_code"] == "rounding"
    k = K.classify_slot([_row("o1", "a", 100.0), _row("o2", "a", 130.0, seq=2)], info, DR,
                        Q1FY24)
    assert k["klass"] == "genuine" and k["klass_code"] == "same_document"


# ── deal flow: CRM export vs prose ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("a,b,same", [
    ("Joett, Daniel", "Dan Joett", True), ("A. Nenury", "Tony Nenury", True),
    ("Prandith, Andrew", "Drew Prandith", True), ("Druvery, Ingrid", "I. Drvuery", True),
    ("Nikhil Grimcombe", "Nikhil Girmcombe", True), ("V. Zeane", "Tori Zeane", True),
    ("A. Prandith", "Ingrid Druvery", False), ("T. Fornane", "W. Stiasett", False),
    ("Joett, Daniel", "Danielle Joett", False), ("B. Kole", "C. Kole", False),
    ("Mike Nash", "Mike Bash", False)])
def test_same_person(a, b, same):
    """DELIBERATE-BREAK: the surname slip allowance raised to 3 -> "Mike Nash" / "Mike Bash"
    matched; failed."""
    assert bool(K.same_person(a, b)) is same


def test_crm_vs_prose_rows():
    info = Info({"crm.xlsx": _doc("crm.xlsx", "crm_export", as_of_display="30 Jun 2026"),
                 "notes.md": _doc("notes.md", "meeting_notes"),
                 "teaser.pdf": _doc("teaser.pdf", "teaser")})
    stale = {"Field": "status", "CRM Value": "Active", "Prose Value": "pass",
             "CRM Source": "crm.xlsx", "_doc": "notes.md"}
    k = K.classify_crm_vs_prose(stale, info, DF)
    assert (k["klass"], k["current"]) == ("authority", "prose")
    assert "does not become active again" in k["klass_reason"] and k["crm_as_of"]
    nick = {"Field": "banker", "CRM Value": "Joett, Daniel", "Prose Value": "Dan Joett",
            "CRM Source": "crm.xlsx", "_doc": "notes.md"}
    assert K.classify_crm_vs_prose(nick, info, DF)["klass"] == "agree"
    other = {**nick, "Prose Value": "Ingrid Druvery"}
    assert K.classify_crm_vs_prose(other, info, DF)["klass"] == "authority"
    # a person ranks the CRM above notes: the CRM stands
    st = AU.fold([AU.set_event(["crm_export", "meeting_notes"], None, "joe")["payload"]],
                 "deal_flow")
    assert K.classify_crm_vs_prose(other, info, st)["current"] == "crm"
    # unranked prose source: genuine
    odd = {**other, "_doc": "x.bin"}
    assert K.classify_crm_vs_prose(odd, info, DF)["klass"] == "genuine"


# ── end to end: the index, the overlay, the setting, replay ────────────────────────────────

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
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
                 "payload": {"properties": {"name": n}}} for n in ("Acme Corp", "Globex")])
    yield Srv
    Srv._reset_backend()


MA = ("# Acme Corp management accounts, March 2026\n\nAcme Corp reported ARR of $40.0M.")
DECK = ("# Acme Corp investor deck, March 2026\n\nAcme Corp ARR is $41.0M.")


def _arr(S):
    from canongraph.conflicts import service
    return next(c for c in service.index(S)["conflicts"] if c["aspect"] == "arr"
                and c["verdict"] == "conflict")


def test_authority_resolution_is_visible_reversible_and_a_person_wins(S):
    """A management-accounts ARR and a deck ARR 2.4 % apart: resolved by authority (the accounts
    stand), out of the default list and every count, listed under Auto-resolved with its reason;
    `reopen` sends it to the person; undo puts it back; a person's pick of the deck value wins."""
    from canongraph.conflicts import service
    S.ingest_document("Acme management accounts Mar 2026.md", MA,
                      source="Acme management accounts Mar 2026.md")
    S.ingest_document("Acme investor deck Mar 2026.md", DECK,
                      source="Acme investor deck Mar 2026.md")
    c = _arr(S)
    assert (c["klass"], c["status"], c["auto"]) == ("authority", "auto", True)
    keep = c["sides"][c["current"]]
    assert keep["value"] == "$40.0M" and keep["authority"] == "management_accounts"
    for sd in c["sides"]:
        assert "as_of" in sd and "period" in sd           # the two dates every side carries
    lst = service.listing(S)
    assert lst["total"] == 0 and lst["auto"] >= 1 and lst["by_class"].get("authority") == 1
    auto = service.listing(S, status="auto")
    assert [x["id"] for g in auto["groups"] for x in g["conflicts"]] == [c["id"]]
    from canongraph import health
    assert health.report(S)["conflicts"]["open"] == 0
    # nothing disputes a passage that only states the history side; the kept side labels it
    assert not service.disputed_by_chunk(S)
    # reopen -> the person's
    with pytest.raises(ValueError):
        service.resolve(S, "cf:nope", "reopen", "joe")
    service.resolve(S, c["id"], "reopen", "joe")
    assert _arr(S)["status"] == "open" and service.listing(S)["total"] == 1
    service.undo(S, c["id"], "joe")
    assert _arr(S)["status"] == "auto"
    # a person's pick of the OTHER side wins over authority
    other = 1 - c["current"]
    service.resolve(S, c["id"], "pick", "joe", pick=other)
    got = _arr(S)
    assert got["status"] == "resolved" and got["resolution"]["pick"] == other


def test_reopen_is_only_for_auto_findings_and_agents_cannot_use_it(S):
    from canongraph.conflicts import service
    S.ingest_document("a.md", "# Acme Corp memo, March 2026\n\nAcme Corp ARR is $40.0M.",
                      source="a.md")
    S.ingest_document("b.md", "# Acme Corp note, March 2026\n\nAcme Corp ARR is $55.0M.",
                      source="b.md")
    c = _arr(S)
    assert c["klass"] == "genuine" and c["status"] == "open"
    with pytest.raises(ValueError):
        service.resolve(S, c["id"], "reopen", "joe")
    from canongraph.autonomy import agent_review as AR
    assert "reopen" not in AR._conflict_item(c)["resolutions"]


def test_the_authority_setting_is_an_event_and_reclassifies(S):
    """DELIBERATE-BREAK: `setting` ignored the log (always the default) -> the flip below did
    not happen; failed."""
    from canongraph.conflicts import service
    S.ingest_document("Acme management accounts Mar 2026.md", MA,
                      source="Acme management accounts Mar 2026.md")
    S.ingest_document("Acme investor deck Mar 2026.md", DECK,
                      source="Acme investor deck Mar 2026.md")
    before = _arr(S)
    AU.apply_setting(S, ["deck", "management_accounts"], None, "joe")
    after = _arr(S)
    assert after["klass"] == "authority" and after["current"] == 1 - before["current"]
    assert after["sides"][after["current"]]["value"] == "$41.0M"
    st = AU.setting(S._store())
    assert st["basis"] == "user" and st["order"][0] == "deck"
    # replay == incremental: rebuild every projection from the log, the classes are the same
    sig = {c["id"]: (c["klass"], c.get("current"), c["status"])
           for c in service.index(S)["conflicts"]}
    S._projector().rebuild_from_log()
    S._store()._conflicts_index = None
    try:
        import shutil, os
        d = os.path.join(os.path.dirname(S._store().db_path), "derived")
        shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass
    again = {c["id"]: (c["klass"], c.get("current"), c["status"])
             for c in service.index(S)["conflicts"]}
    assert again == sig


def test_rest_source_authority_and_auto_listing(S):
    S.ingest_document("Acme management accounts Mar 2026.md", MA,
                      source="Acme management accounts Mar 2026.md")
    S.ingest_document("Acme investor deck Mar 2026.md", DECK,
                      source="Acme investor deck Mar 2026.md")
    c = TestClient(S.build_rest_app())
    got = c.get("/v1/settings/source-authority").json()
    assert got["basis"] == "default" and got["ranked"][0]["key"] == "audited_accounts"
    assert {x["key"] for x in got["classes"]} == set(AU.CLASS_KEYS)
    bad = c.post("/v1/settings/source-authority", json={"order": ["nope"]})
    assert bad.status_code == 400
    ok = c.post("/v1/settings/source-authority", json={"order": ["deck", "management_accounts"], "material_gap": 0.1})
    assert ok.status_code == 200 and ok.json()["order"] == ["deck", "management_accounts"]
    lst = c.get("/v1/conflicts?status=auto").json()
    assert lst["total"] >= 1
    assert c.get("/v1/conflicts?status=bogus").status_code == 400
    back = c.post("/v1/settings/source-authority", json={"reset": True}).json()
    assert back["basis"] == "default"


def test_an_index_saved_by_an_older_engine_is_rebuilt(S):
    from canongraph import derived
    from canongraph.conflicts import service
    S.ingest_document("Acme management accounts Mar 2026.md", MA,
                      source="Acme management accounts Mar 2026.md")
    S.ingest_document("Acme investor deck Mar 2026.md", DECK,
                      source="Acme investor deck Mar 2026.md")
    s = S._store()
    sig = service._sig(s)
    derived.save(s, "conflicts_index", sig, {"conflicts": [], "by_id": {}})   # no version
    s._conflicts_index = None
    assert any(c["aspect"] == "arr" for c in service.index(S)["conflicts"])


# ── records: observation slots as findings, the query tool's flags ─────────────────────────

def _obs(S, sid, value, doc, period="FY25", cell=None):
    from canongraph.observations import service as OS
    OS.record_observation(S._store(), sid, "revenue", period, "actual", value,
                          source={"doc_id": doc, "quote": f"Revenue {value}", "char_start": 0,
                                  "char_end": 5, **({"cell": cell} if cell else {})})


def _acme(S):
    return S._store().query("SELECT entity_id FROM entity WHERE natural_key LIKE '%acme%' "
                            "OR json_extract(properties,'$.name')='Acme Corp'")[0]["entity_id"]


def test_record_slots_are_classified_and_the_query_tool_flags_only_genuine_ones(S):
    """DELIBERATE-BREAK: `_slot_flags` returned conflict=True for every multi-valued slot ->
    the authority-resolved slot was flagged; failed."""
    from canongraph.conflicts import records as RC, service
    from canongraph import querytool as Q
    S.ingest_document("Acme management accounts FY25.md", "# Acme Corp management accounts FY25",
                      source="Acme management accounts FY25.md")
    S.ingest_document("Acme investor deck FY25.md", "# Acme Corp investor deck",
                      source="Acme investor deck FY25.md")
    S.ingest_document("Acme board pack FY25.md", "# Acme Corp board pack FY25",
                      source="Acme board pack FY25.md")
    S.ingest_document("Acme note.md", "# Acme Corp note", source="Acme note.md")
    sid = _acme(S)
    _obs(S, sid, 100.0, "Acme management accounts FY25.md")
    _obs(S, sid, 101.0, "Acme investor deck FY25.md")              # 1 % below: authority
    _obs(S, sid, 7.0, "Acme management accounts FY25.md", period="FY24")
    _obs(S, sid, 9.0, "Acme note.md", period="FY24")               # unranked: genuine
    idx = service.index(S)
    rec = {c["slot"]["period"]: c for c in idx["conflicts"] if c["detector"] == "record"}
    assert rec["FY25"]["klass"] == "authority" and rec["FY25"]["status"] == "auto"
    assert rec["FY24"]["klass"] == "genuine" and rec["FY24"]["status"] == "open"
    out = Q.run(S._store(), {"source": "observations", "where": [
        {"field": "measure", "op": "=", "value": "revenue"}]})
    flags = {(r["period"], r["value"]): (r["conflict"], r.get("conflict_class"), r.get("stands"))
             for r in out["rows"]}
    assert flags[("FY25", 100.0)] == (False, "authority", True)
    assert flags[("FY25", 101.0)] == (False, "authority", False)
    assert flags[("FY24", 7.0)][0] is True and flags[("FY24", 9.0)][1] == "genuine"
    # a person decides the genuine one: the query tool stops flagging it
    service.resolve(S, rec["FY24"]["id"], "pick", "joe", pick=0)
    out = Q.run(S._store(), {"source": "observations", "where": [
        {"field": "period", "op": "=", "value": "FY24"}]})
    assert all(r["conflict"] is False and r["conflict_class"] == "decided" for r in out["rows"])
    # memo: a rebuild re-classifies only slots that changed
    RC.stats.update(classified=0, reused=0)
    _obs(S, sid, 50.0, "Acme board pack FY25.md", period="FY23")
    _obs(S, sid, 52.0, "Acme note.md", period="FY23")
    service.index(S)
    assert RC.stats["classified"] == 1 and RC.stats["reused"] >= 2


def test_record_conflicts_can_be_switched_off(S, monkeypatch):
    from canongraph.conflicts import service
    S.ingest_document("a.md", "# Acme Corp a", source="a.md")
    S.ingest_document("b.md", "# Acme Corp b", source="b.md")
    sid = _acme(S)
    _obs(S, sid, 1.0, "a.md")
    _obs(S, sid, 2.0, "b.md")
    assert any(c["detector"] == "record" for c in service.index(S)["conflicts"])
    monkeypatch.setenv("CG_RECORD_CONFLICTS", "off")
    S._store()._conflicts_index = None
    import shutil, os
    shutil.rmtree(os.path.join(os.path.dirname(S._store().db_path), "derived"),
                  ignore_errors=True)
    assert not any(c["detector"] == "record" for c in service.index(S)["conflicts"])
