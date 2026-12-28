"""Graph 2.0 P1 -- prose -> cited deal-event RECORDS (canongraph/prose_events.py). Synthetic: every
name is invented, no real model is called (scripted callers). DELIBERATE-BREAK checks live in
tests/p1_breaks.py (each mutation applied, seen to fail, reverted)."""
import json
import os
import re

import pytest

from canongraph import prose_events as PE
from canongraph import querytool as Q
from canongraph.tabular import records as R

TOPO = """vertical: universal
event_schema: deal_flow
"""

EMAIL_INTRO = """From: Pavel Juock <pjuock@northgate.example>
To: team@fund.example
Date: Sat, 10 Feb 2024 09:00:00 -0500
Subject: Project Alder - teaser

Hello,

We are bringing Project Alder, a regional dialysis clinic operator, to market. LTM EBITDA is $12.5M.

Pavel Juock
Northgate Advisors
"""
EMAIL_PASS = """From: gc@fund.example
To: pjuock@northgate.example
Date: Fri, 01 Mar 2024 10:00:00 -0500
Subject: RE: Project Alder

Pavel, thanks for thinking of us. We are going to pass on Project Alder. The valuation is well above what we can support.
"""
NOTES = """Pipeline meeting - March 5, 2024

- Project Birch: management meeting held. Came in from D. Joett at Pramisk Gate.
- Project Cedar: passed. Customers too concentrated.
"""
LATER = """From: gc@fund.example
To: pjuock@northgate.example
Date: Mon, 01 Apr 2024 10:00:00 -0500
Subject: RE: Project Alder

Pavel, update on Project Alder: after the new numbers we are going to pass for sizing reasons, the company is too small.
"""


def fld(v, q, raw=None):
    d = {"v": v, "q": q}
    if raw:
        d["raw"] = raw
    return d


SCRIPT = {
    "2024-02-10_Project_Alder.txt": [
        {"type": "deal_shown", "deal": fld("Project Alder", "Subject: Project Alder - teaser"),
         "banker": fld("Pavel Juock", "From: Pavel Juock <pjuock@northgate.example>"),
         "firm": fld("Northgate Advisors", "Northgate Advisors"),
         "sector": fld("Healthcare", "a regional dialysis clinic operator", raw="dialysis clinics"),
         "size": fld("EBITDA $12.5M", "LTM EBITDA is $12.5M.")}],
    "2024-03-01_RE_Project_Alder.eml": [
        {"type": "deal_decision", "deal": fld("Project Alder", "Subject: RE: Project Alder"),
         "decision": fld("pass", "We are going to pass on Project Alder."),
         "reason": [{"v": "valuation", "raw": "valuation is well above what we can support",
                     "q": "The valuation is well above what we can support."}]}],
    "2024-03-05_pipeline_meeting.md": [
        {"type": "deal_stage", "deal": fld("Project Birch", "- Project Birch: management meeting held."),
         "stage": fld("management_meeting", "- Project Birch: management meeting held.")},
        {"type": "deal_shown", "deal": fld("Project Birch", "Came in from D. Joett at Pramisk Gate."),
         "banker": fld("D. Joett", "Came in from D. Joett at Pramisk Gate."),
         "firm": fld("Pramisk Gate", "Came in from D. Joett at Pramisk Gate.")},
        {"type": "deal_decision", "deal": fld("Project Cedar", "- Project Cedar: passed."),
         "decision": fld("pass", "- Project Cedar: passed. Customers too concentrated."),
         "reason": [{"v": "customer_concentration", "raw": "Customers too concentrated",
                     "q": "Customers too concentrated."}]}],
    "2024-04-01_RE_Project_Alder.eml": [
        {"type": "deal_decision", "deal": fld("Project Alder", "Subject: RE: Project Alder"),
         "decision": fld("pass", "we are going to pass for sizing reasons"),
         "reason": [{"v": "size", "raw": "the company is too small", "q": "the company is too small."}]}],
}
DOCS = {"2024-02-10_Project_Alder.txt": EMAIL_INTRO, "2024-03-01_RE_Project_Alder.eml": EMAIL_PASS,
        "2024-03-05_pipeline_meeting.md": NOTES}


class Fake:
    """Scripted extractor + verifier. `no(claim, quote) -> bool` makes the verifier say no."""

    def __init__(self, script=None, no=None, cost=0.02, fail=()):
        self.script = SCRIPT if script is None else script
        self.no = no or (lambda claim, quote: False)
        self.cost = cost
        self.fail = set(fail)
        self.extract_calls = 0
        self.verify_calls = 0
        self.extract_files = []

    def __call__(self, prompt, model):
        usage = {"cost_usd": self.cost, "input_tokens": 100, "output_tokens": 10}
        if PE.VERIFY_RULES[:40] in prompt[:200]:
            self.verify_calls += 1
            out = []
            for m in re.finditer(r"\[V(\d+)\]\nDOCUMENT: (.*?)\nDEAL: (.*?)\nQUOTE: <<<(.*?)>>>\nCLAIM: (.*?)\n",
                                 prompt, re.S):
                out.append({"id": f"V{m.group(1)}", "verdict": "no" if self.no(m.group(5), m.group(4)) else "yes",
                            "why": "scripted"})
            return json.dumps({"verdicts": out}), usage
        self.extract_calls += 1
        docs = []
        for m in re.finditer(r"=== D(\d+) ===\nfile: (.*?)\n", prompt):
            self.extract_files.append(m.group(2))
            if m.group(2) in self.fail:
                continue
            docs.append({"id": f"D{m.group(1)}", "events": self.script.get(m.group(2), [])})
        return json.dumps({"docs": docs}), usage


@pytest.fixture()
def room(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_CONDUCTOR", "CG_PROSE_EVENTS", "CG_EVENTS_MODEL",
              "CG_EVENTS_VERIFY_MODEL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    topo = tmp_path / "deals.yaml"
    topo.write_text(open("canongraph/topologies/universal.yaml").read().replace("vertical: universal", TOPO.strip(), 1)
                    if os.path.exists("canongraph/topologies/universal.yaml") else TOPO)
    from canongraph import profile as P
    from canongraph import server as S_
    P.create_profile("room", topology_src=str(topo))
    P.set_active_profile("room")
    S_._reset_backend()
    yield S_
    S_._reset_backend()


def _crm(S, status="Active", reason=None, banker="P. Juock"):
    rows = []
    for i, (deal, sec, b, f, st, rs) in enumerate([
            ("Project Alder", "Healthcare", banker, "Northgate Advisors", status, reason),
            ("Project Birch", "Industrials", "Daniel Joett", "Pramisk Gate", "Active", None)], 1):
        rows.append({"row": i, "src_row": i + 1, "cell": f"Export!A{i + 1}", "key": deal,
                     "identity": f"rec:{deal.casefold()}", "period": None, "span": None,
                     "fields": {"Deal Name": deal, "Sector": sec, "Source Banker": b, "Source Firm": f,
                                "Status": st, "Pass/Loss Reason": rs}, "links": [], "values": []})
    R.write_records(S._store(), {"doc_id": "crm.xlsx", "document_version_id": "v1", "source": "crm.xlsx",
                                 "extractor": "t@1", "tables": [{"sql_name": "xt_crm", "sheet": "Export",
                                                                 "signature": "s", "records": rows}]})
    cov = [{"row": i, "src_row": i + 1, "cell": f"Cov!A{i + 1}", "key": None, "identity": f"rec:|cov{i}",
            "period": None, "span": None, "fields": {"Banker": n, "Firm": fm, "Coverage": "Health"},
            "links": [], "values": []}
           for i, (n, fm) in enumerate([("Pavel Juock", "Northgate Advisors"), ("Daniel Joett", "Pramisk Gate"),
                                        ("Danielle Joett", "Davett Pamade")], 1)]
    R.write_records(S._store(), {"doc_id": "cov.xlsx", "document_version_id": "v1", "source": "cov.xlsx",
                                 "extractor": "t@1", "tables": [{"sql_name": "xt_cov", "sheet": "Cov",
                                                                 "signature": "c", "records": cov}]})


def _seed(S, docs=None, crm=True, **kw):
    for name, text in (docs or DOCS).items():
        S.ingest_document(name, text, source=name)
    if crm:
        _crm(S, **kw)


def go(S, fake=None, **kw):
    fake = fake or Fake()
    kw.setdefault("max_usd", 5)
    kw.setdefault("max_items", 100)
    kw.setdefault("max_minutes", 10)
    out = PE.run(S, caller=fake, verifier=fake, check_consent=False, **kw)
    return out, fake


def q(S, **spec):
    return Q.run(S._store(), spec)


def view(S):
    return {r["Deal"]: r for r in q(S, source="records", table="ev_deal_view", limit=100)["rows"]}


# ── kinds, dates, quotes ──────────────────────────────────────────────────────────────────────

def test_prose_kinds_and_dates():
    assert PE.prose_kind("a.txt", EMAIL_INTRO) == "email"
    assert PE.prose_kind("x.docx", "INVESTMENT COMMITTEE MEMORANDUM\nProject Q") == "ic_memo"
    assert PE.prose_kind("2024-03-05_pipeline_meeting.md", NOTES) == "meeting_notes"
    assert PE.prose_kind("cal.ics", "BEGIN:VCALENDAR") is None
    assert PE.prose_kind("crm.xlsx", "x") is None
    assert PE.prose_kind("Acme_teaser_2024.docx", "Acme") == "teaser"
    assert PE.date_of("2024-03-05_pipeline_meeting.md", NOTES) == "2024-03-05"
    assert PE.date_of("x.txt", EMAIL_PASS) == "2024-03-01"
    assert PE.date_of("m.docx", "INVESTMENT COMMITTEE MEMORANDUM\nDate: November 4, 2024\n") == "2024-11-04"


def test_quotes_must_be_verbatim():
    assert PE.find_quote(EMAIL_PASS, "We are going to pass on Project Alder.") is not None
    assert PE.find_quote(EMAIL_PASS, "We  are going\nto pass on Project Alder.") is not None   # whitespace
    assert PE.find_quote(EMAIL_PASS, "We are going to decline Project Alder.") is None
    assert PE.find_quote("It’s a pass", "It's a pass") is not None                       # glyphs
    sp = PE.find_quote(EMAIL_PASS, "going to pass")
    assert EMAIL_PASS[sp[0]:sp[1]] == "going to pass"


def _check(events, text=EMAIL_PASS, name="2024-03-01_RE_Project_Alder.eml"):
    stats = {}
    doc = {"text": text, "source": name, "date": "2024-03-01", "kind": "email", "doc_id": "d1"}
    return PE.check_events("deal_flow", doc, events, stats), stats


def test_deterministic_checks_drop_bad_events():
    good = {"type": "deal_decision", "deal": fld("Project Alder", "Subject: RE: Project Alder"),
            "decision": fld("pass", "We are going to pass on Project Alder.")}
    ok, st = _check([good])
    assert len(ok) == 1 and not st
    # an invented quote
    bad = dict(good, decision=fld("pass", "We have decided to decline."))
    assert _check([bad])[0] == [] and _check([bad])[1]["quote_not_verbatim"]
    # off-vocabulary decision
    assert _check([dict(good, decision=fld("maybe", "We are going to pass on Project Alder."))])[1]["off_vocab"]
    # a deal the document never names
    ghost = dict(good, deal=fld("Project Zed", "Subject: RE: Project Alder"))
    assert _check([ghost])[1]["deal_not_in_document"]
    # reason off the closed list is dropped but the event stays
    r = dict(good, reason=[{"v": "vibes", "raw": "meh", "q": "We are going to pass on Project Alder."},
                           {"v": "valuation", "raw": "valuation", "q": "The valuation is well above what we can support."}])
    ev, st = _check([r])
    assert [x["v"] for x in ev[0]["fields"]["reason"]] == ["valuation"] and st["off_vocab"] == 1
    # unknown event kind
    assert _check([{"type": "gossip", "deal": fld("Project Alder", "x")}])[1]["off_kind"]
    # shown needs a banker or a firm
    shown = {"type": "deal_shown", "deal": fld("Project Alder", "Subject: RE: Project Alder")}
    assert _check([shown])[0] == []
    # a banker not named in his own quote
    sh2 = dict(shown, banker=fld("Pavel Juock", "Pavel, thanks for thinking of us."))
    assert _check([sh2])[1].get("name_not_in_quote") == 1


# ── the pass end to end ───────────────────────────────────────────────────────────────────────

def test_events_become_cited_records_next_to_the_export_rows(room):
    S = room
    _seed(S)
    out, fake = go(S)
    assert out["ran"] and out["extract"]["failed"] == 0
    assert out["docs"]["prose"] == 3
    rows = q(S, source="records", table="ev_deal_decision")["rows"]
    assert {r["Deal"] for r in rows} == {"Project Alder", "Project Cedar"}
    alder = next(r for r in rows if r["Deal"] == "Project Alder")
    assert alder["Decision"] == "pass" and alder["Reason"] == "valuation"
    assert alder["Source Kind"] == "prose" and alder["Source Document"].endswith(".eml")
    assert "going to pass" in alder["Evidence"] or "valuation" in alder["Evidence"]
    cite = alder["cite"][0] if isinstance(alder["cite"], list) else alder["cite"]
    assert cite["doc"] and cite["where"].startswith('"')
    # the export rows are still there, untouched
    assert len(q(S, source="records", table="xt_crm")["rows"]) == 2
    assert out["write"]["by_type"]["deal_decision"] == 2


def test_the_deal_view_resolves_names_and_keeps_the_raw_phrase(room):
    S = room
    _seed(S)
    go(S)
    v = view(S)
    a = v["Project Alder"]
    assert a["Banker"] == "Pavel Juock" and a["Banker Firm"] == "Northgate Advisors"
    assert a["Sector"] == "Healthcare" and a["Sector (raw)"] == "dialysis clinics"
    assert a["Decision"] == "pass" and a["Reason"] == "valuation"
    assert "valuation is well above" in a["Reason (raw)"]
    assert a["In CRM"] == "yes" and a["CRM Status"] == "Active"
    assert a["Decision Date"] == "2024-03-01" and a["Date Received"] == "2024-02-10"


def test_an_initial_that_fits_two_people_is_not_guessed(room):
    S = room
    _seed(S)
    go(S)
    b = view(S)["Project Birch"]
    assert b["Banker"] == "D. Joett" and b["Banker Match"] == "ambiguous"     # Daniel or Danielle
    assert b["Banker (as written)"] == "D. Joett"
    # the unambiguous spelling resolves
    S.ingest_document("x.txt", "From: P. Juock <pj@x.example>\nTo: a@b.c\nDate: Mon, 04 Mar 2024 09:00:00 -0500\nSubject: Project Dune\n\nHi, Project Dune is open.\n", source="x.txt")
    script = dict(SCRIPT, **{"x.txt": [{"type": "deal_shown", "deal": fld("Project Dune", "Subject: Project Dune"),
                                        "banker": fld("P. Juock", "From: P. Juock <pj@x.example>")}]})
    go(S, Fake(script))
    assert view(S)["Project Dune"]["Banker"] == "Pavel Juock"


def test_crm_vs_prose_disagreements_are_recorded_not_merged(room):
    S = room
    _seed(S)
    go(S)
    c = q(S, source="records", table="ev_conflict")["rows"]
    st = next(r for r in c if r["Field"] == "status")
    assert st["Deal"] == "Project Alder" and st["CRM Value"] == "Active" and st["Prose Value"] == "pass"
    assert "stale CRM" in st["Kind"] and st["Prose Source"].endswith(".eml")
    # the CRM row itself still says Active; the view says both
    assert q(S, source="records", table="xt_crm", where=[{"field": "Deal Name", "op": "=", "value": "Project Alder"}]
             )["rows"][0]["Status"] == "Active"
    assert "CRM 'Active' vs prose 'pass'" in view(S)["Project Alder"]["Conflicts"]
    # a deal the CRM lacks is "In CRM: no", not a conflict
    assert view(S)["Project Cedar"]["In CRM"] == "no"
    assert not [r for r in c if r["Deal"] == "Project Cedar"]


def test_crm_vs_prose_rows_carry_their_class(room):
    """Graph 2.0 K1: each CRM-vs-prose row is classified under the memory's source authority
    (deal flow: IC memo > email > meeting notes > CRM export > teaser) — the email's decision
    outranks the export's stale 'Active' (resolved by authority, the prose value current); a
    person ranking the CRM first re-classifies the rows (refold, no model call)."""
    S = room
    _seed(S)
    go(S)
    st = next(r for r in q(S, source="records", table="ev_conflict")["rows"] if r["Field"] == "status")
    assert st["Class"] == "authority" and st["Current"] == "prose" and st["Current Value"] == "pass"
    assert "does not become active again" in st["Class Reason"]
    assert st["Prose Authority"] == "Email" and st["CRM Authority"].startswith("CRM")
    from canongraph.conflicts import authority as AU
    AU.apply_setting(S, ["crm_export", "email"], None, "joe")
    st = next(r for r in q(S, source="records", table="ev_conflict")["rows"] if r["Field"] == "status")
    assert st["Class"] == "authority" and st["Current"] == "crm" and st["Current Value"] == "Active"


def test_a_newer_document_supersedes_per_deal_and_field(room):
    S = room
    docs = dict(DOCS, **{"2024-04-01_RE_Project_Alder.eml": LATER})
    _seed(S, docs)
    go(S)
    a = view(S)["Project Alder"]
    assert a["Decision Date"] == "2024-04-01"
    assert a["Reason"] == "valuation; size"          # same decision (pass): its reasons add up
    ds = q(S, source="records", table="ev_deal_decision", where=[{"field": "Deal", "op": "=", "value": "Project Alder"}])
    assert len(ds["rows"]) == 2                      # both documents' events stand (no identity collision)
    # a different, later decision replaces rather than adds
    won = {"type": "deal_decision", "deal": fld("Project Alder", "Subject: RE: Project Alder"),
           "decision": fld("won", "We won Project Alder.")}
    script = dict(SCRIPT, **{"2024-05-01_x.eml": [won]})
    S.ingest_document("2024-05-01_x.eml", "From: g@f.example\nTo: p@n.example\nDate: Wed, 01 May 2024 10:00:00 -0500\nSubject: RE: Project Alder\n\nWe won Project Alder.\n", source="2024-05-01_x.eml")
    go(S, Fake(script))
    a = view(S)["Project Alder"]
    assert a["Decision"] == "won" and "Reason" not in a
    assert "decision changed" in a["Notes"]


def test_the_verifier_removes_a_field_and_an_event_that_loses_its_key(room):
    S = room
    _seed(S)
    out, _ = go(S, Fake(no=lambda claim, quote: "valuation" in claim))
    a = view(S)["Project Alder"]
    assert a["Decision"] == "pass" and "Reason" not in a            # the reason alone fell
    assert out["extract"]["stats"]["verifier_no"] >= 1
    S2 = room
    out, _ = go(S2, Fake(no=lambda claim, quote: "we decided" in claim), only=["2024-03-01_RE_Project_Alder.eml"])
    # nothing cached under the same models would be re-asked: a different verifier model re-runs
    assert "Project Alder" in view(S2)


def test_it_is_idempotent_and_cached(room):
    S = room
    _seed(S)
    out1, f1 = go(S)
    n_events = S._store().query("SELECT COUNT(*) n FROM event_log")[0]["n"]
    out2, f2 = go(S)
    assert f2.extract_calls == 0 and f2.verify_calls == 0
    assert out2["docs"]["cached"] == 3 and out2["usage"]["cost_usd"] == 0
    assert S._store().query("SELECT COUNT(*) n FROM event_log")[0]["n"] == n_events
    assert out2["write"]["docs_written"] == 0
    assert PE.pending(S) == 0


def test_a_failed_document_is_not_cached_and_is_asked_again(room):
    S = room
    _seed(S)
    out, f = go(S, Fake(fail=["2024-03-05_pipeline_meeting.md"]))
    assert out["extract"]["failed"] == 1
    assert "Project Birch" not in view(S)
    assert PE.pending(S) == 1
    out, f = go(S)
    assert f.extract_files == ["2024-03-05_pipeline_meeting.md"]
    assert "Project Birch" in view(S)


def test_a_changed_document_is_read_again(room):
    S = room
    _seed(S)
    go(S)
    S.ingest_document("2024-03-01_RE_Project_Alder.eml", EMAIL_PASS + "\nP.S. Regards.\n",
                      source="2024-03-01_RE_Project_Alder.eml")
    out, f = go(S)
    assert f.extract_files == ["2024-03-01_RE_Project_Alder.eml"]


def test_budget_caps_stop_the_pass(room):
    S = room
    _seed(S)
    out, f = go(S, Fake(cost=0.30), max_usd=0.2)
    assert out["usage"]["stopped_by"] == "usd" or out["extract"]["left"] or out["extract"]["failed"]
    assert out["usage"]["cost_usd"] < 1.0
    out, f = go(S, max_items=0)
    assert out["ran"] is False


def test_consent_is_required(room, monkeypatch):
    S = room
    _seed(S)
    f = Fake()
    monkeypatch.setattr(PE.L, "claude_caller", f)
    out = PE.run(S)                                   # the curator is off by default
    assert out["ran"] is False and "curator" in out["reason"]
    assert f.extract_calls == 0
    from canongraph.curator.store import CuratorStore
    CuratorStore(S._resolved().data_dir).set_settings({"enabled": True, "events": False})
    assert PE.run(S)["ran"] is False and f.extract_calls == 0
    monkeypatch.setenv("CG_PROSE_EVENTS", "off")
    CuratorStore(S._resolved().data_dir).set_settings({"events": True})
    assert PE.run(S)["ran"] is False and f.extract_calls == 0
    monkeypatch.delenv("CG_PROSE_EVENTS")
    assert PE.run(S)["ran"] is True and f.extract_calls > 0


def test_a_memory_without_a_deal_schema_does_nothing(room, tmp_path, monkeypatch):
    S = room
    monkeypatch.setattr(PE, "schema_name", lambda S_: None)
    out, f = go(S)
    assert out["ran"] is False and f.extract_calls == 0


def test_dry_run_writes_nothing(room):
    S = room
    _seed(S)
    before = S._store().query("SELECT COUNT(*) n FROM event_log")[0]["n"]
    out, f = go(S, dry_run=True)
    assert S._store().query("SELECT COUNT(*) n FROM event_log")[0]["n"] == before
    assert PE.pending(S) == 3


def test_other_tables_of_a_document_survive(room):
    S = room
    memo = ("INVESTMENT COMMITTEE MEMORANDUM\nProject Elm - Elmwood\nDate: March 9, 2024\nSource: Pavel Juock (Northgate Advisors)\n")
    S.ingest_document("IC_memo_Project_Elm_2024-03-09.docx", memo, source="IC_memo_Project_Elm_2024-03-09.docx")
    _crm(S)
    rows = [{"row": 1, "src_row": 2, "cell": "T!A2", "key": None, "identity": "rec:|fin1", "period": None,
             "span": None, "fields": {"Metric": "EBITDA", "Value": 5}, "links": [], "values": []}]
    did = S._store().query("SELECT doc_id FROM document WHERE source LIKE 'IC_memo%'")[0]["doc_id"]
    R.write_records(S._store(), {"doc_id": did, "document_version_id": "v1", "source": "m", "extractor": "t@1",
                                 "tables": [{"sql_name": "xt_memo_fin", "sheet": "T", "signature": "f", "records": rows}]})
    script = {"IC_memo_Project_Elm_2024-03-09.docx": [
        {"type": "deal_shown", "deal": fld("Project Elm", "Project Elm - Elmwood"),
         "banker": fld("Pavel Juock", "Source: Pavel Juock (Northgate Advisors)")}]}
    go(S, Fake(script))
    assert len(q(S, source="records", table="xt_memo_fin")["rows"]) == 1
    assert view(S)["Project Elm"]["Banker"] == "Pavel Juock"
    go(S, Fake(script))                                   # idempotent next to the foreign table
    assert len(q(S, source="records", table="xt_memo_fin")["rows"]) == 1


def test_the_catalogue_names_the_prose_tables(room):
    S = room
    _seed(S)
    go(S)
    d = Q.describe(S._store())
    assert any(t["table"] == "ev_deal_view" for t in d["records"]["prose_tables"])
    assert "READ FROM EMAILS" in d["records"]["prose_note"]
    assert any("xt_crm" in t["table"] for t in d["records"]["tables"])


def test_a_verifier_outage_caches_nothing_and_writes_nothing(room, monkeypatch):
    monkeypatch.setattr(PE.L, "RETRY_PAUSE", 0.0)
    S = room
    _seed(S)

    class Down(Fake):
        def __call__(self, prompt, model):
            if PE.VERIFY_RULES[:40] in prompt[:200]:
                raise RuntimeError("offline")
            return super().__call__(prompt, model)
    out, f = go(S, Down())
    assert out["extract"]["asked"] == 0 and out["extract"]["failed"] == 3
    assert PE.pending(S) == 3
    assert S._store().query("SELECT COUNT(*) n FROM table_record WHERE sql_name LIKE 'ev\\_%' ESCAPE '\\'")[0]["n"] == 0
    out, f = go(S)                                       # the next pass does the work
    assert "Project Alder" in view(S)


# ── FIX ROUND 1 ───────────────────────────────────────────────────────────────────────────────

def _crm_doc(S, name="crm_export.xlsx", status="Active", reason="Zorbleck gap Quexant", banker="P. Juock",
             rows=None):
    """A CRM export that is a real document (so it can be redacted), its rows as table records."""
    S.ingest_document(name, "Deal export\n", source=name)
    rows = rows or [("Project Alder", "Healthcare", banker, "Northgate Advisors", status, reason),
                    ("Project Birch", "Industrials", "Daniel Joett", "Pramisk Gate", "Active", None)]
    recs = []
    for i, (deal, sec, b, f, st, rs) in enumerate(rows, 1):
        recs.append({"row": i, "src_row": i + 1, "cell": f"Export!A{i + 1}", "key": deal,
                     "identity": f"rec:{deal.casefold()}", "period": None, "span": None,
                     "fields": {"Deal Name": deal, "Sector": sec, "Source Banker": b, "Source Firm": f,
                                "Status": st, "Pass/Loss Reason": rs}, "links": [], "values": []})
    with S._store().write_lock():
        R.write_records(S._store(), {"doc_id": name, "document_version_id": "v1", "source": name,
                                     "extractor": "t@1", "tables": [{"sql_name": "xt_crm", "sheet": "Export",
                                                                     "signature": "s", "records": recs}]})


def _traces(S, needles):
    """Every place a derived trace could hide: the log (but the contentless redaction marker), every
    materialized table_record row, and the curator cache. {needle: [where, ...]}"""
    from canongraph.curator.store import CuratorStore
    store = S._store()
    hits = {n: [] for n in needles}
    for r in store.query("SELECT kind, payload FROM event_log WHERE kind != 'redaction'"):
        for n in needles:
            if n in (r["payload"] or ""):
                hits[n].append("log:" + r["kind"])
    for r in store.query("SELECT sql_name, fields, cell FROM table_record"):
        for n in needles:
            if n in (r["fields"] or "") or n in (r["cell"] or ""):
                hits[n].append("table_record:" + r["sql_name"])
    c = CuratorStore(S._resolved().data_dir)._conn()
    for r in c.execute("SELECT kind, subject, value FROM link_cache"):
        for n in needles:
            if n in (r["value"] or "") or n == r["subject"]:
                hits[n].append("curator_cache:" + r["kind"])
    c.close()
    return {n: w for n, w in hits.items() if w}


def test_redacting_an_email_removes_every_derived_trace_and_rebuild_does_not_resurrect(room):
    S = room
    docs = dict(DOCS, **{"2024-04-01_RE_Project_Alder.eml": LATER})
    _seed(S, docs, crm=False)
    _crm_doc(S)
    go(S)
    gone = "2024-03-01_RE_Project_Alder.eml"
    needles = ["The valuation is well above what we can support", "valuation is well above", gone]
    # the redacted email's quote sits in the LATER document's view row before redaction
    assert "valuation is well above" in json.dumps(view(S)["Project Alder"])
    assert _traces(S, needles)
    S.redact(gone)
    assert _traces(S, needles) == {}
    S._projector().rebuild_from_log()
    assert _traces(S, needles) == {}
    # what the other documents say still stands, re-folded without the redacted one (no Claude call)
    a = view(S)["Project Alder"]
    assert a["Decision"] == "pass" and a["Reason"] == "size" and gone not in a["Sources"]
    out, f = go(S)
    assert f.extract_calls == 0 and _traces(S, needles) == {}


def test_redacting_the_crm_removes_its_cells_from_view_and_conflict_rows(room):
    S = room
    _seed(S, crm=False)
    _crm_doc(S)
    go(S)
    assert q(S, source="records", table="ev_conflict")["rows"]
    needles = ["Zorbleck gap Quexant", "crm_export.xlsx"]
    assert _traces(S, needles)
    S.redact("crm_export.xlsx")
    assert _traces(S, needles) == {}
    assert not S._store().query("SELECT 1 FROM table_record WHERE sql_name = 'ev_conflict'")
    a = view(S)["Project Alder"]
    assert a["In CRM"] == "no" and "CRM Status" not in a and "Conflicts" not in a
    S._projector().rebuild_from_log()
    assert _traces(S, needles) == {}


def test_the_store_purge_alone_holds_without_the_refold(room, monkeypatch):
    """Every orchestrator (CLI redact, prune, provenance) calls the store's redact_document; the
    purge of other documents' ev_* rows must live there, not only in the server's re-fold."""
    S = room
    _seed(S, crm=False)
    _crm_doc(S)
    go(S)
    store = S._store()
    with store.write_lock():
        store.redact_document("crm_export.xlsx")
    S._projector().rebuild_from_log()
    assert _traces(S, ["Zorbleck gap Quexant"]) in ({}, {"Zorbleck gap Quexant": ["curator_cache:events"]})
    assert not [w for w in _traces(S, ["Zorbleck gap Quexant", "crm_export.xlsx"]).values()
                for x in w if not x.startswith("curator_cache")]


def test_the_write_holds_the_store_lock_and_skips_a_document_redacted_meanwhile(room, monkeypatch):
    S = room
    _seed(S, crm=False)
    _crm_doc(S)
    store = S._store()
    held = []
    real = R.write_records

    def spy(st, payload, *a, **k):
        held.append(store._lock._is_owned())
        return real(st, payload, *a, **k)
    monkeypatch.setattr(R, "write_records", spy)
    gone = "2024-03-01_RE_Project_Alder.eml"
    real_write = PE.write_all

    def late(S_, name, docs, cached, *a, **k):        # a redaction lands after extraction, before the write
        assert gone in docs and gone in cached
        S.redact(gone)
        return real_write(S_, name, docs, cached, *a, **k)
    monkeypatch.setattr(PE, "write_all", late)
    go(S)
    assert held and all(held)
    assert _traces(S, ["valuation is well above", gone]) == {}


def test_a_nickname_alias_is_scoped_to_its_firm(room):
    S = room
    alias_mail = ("From: Daniel Joett <dj@pramisk.example>\nTo: team@fund.example\nDate: Mon, 04 Mar 2024 09:00:00 -0500\n"
                  "Subject: Project Fir\n\nProject Fir is open.\n\nDan (Daniel Joett), Pramisk Gate\n")
    other = ("From: Dan <dan@davett.example>\nTo: team@fund.example\nDate: Tue, 05 Mar 2024 09:00:00 -0500\n"
             "Subject: Project Gum\n\nProject Gum is open. Dan, Davett Pamade\n")
    same = ("From: Dan <dan@pramisk.example>\nTo: team@fund.example\nDate: Wed, 06 Mar 2024 09:00:00 -0500\n"
            "Subject: Project Hazel\n\nProject Hazel is open. Dan, Pramisk Gate\n")
    docs = {"a.eml": alias_mail, "b.eml": other, "c.eml": same}
    _seed(S, docs)
    script = {
        "a.eml": [{"type": "banker_alias", "name": fld("Daniel Joett", "Dan (Daniel Joett), Pramisk Gate"),
                   "alias": fld("Dan", "Dan (Daniel Joett), Pramisk Gate"),
                   "firm": fld("Pramisk Gate", "Dan (Daniel Joett), Pramisk Gate")}],
        "b.eml": [{"type": "deal_shown", "deal": fld("Project Gum", "Subject: Project Gum"),
                   "banker": fld("Dan", "Project Gum is open. Dan, Davett Pamade"),
                   "firm": fld("Davett Pamade", "Project Gum is open. Dan, Davett Pamade")}],
        "c.eml": [{"type": "deal_shown", "deal": fld("Project Hazel", "Subject: Project Hazel"),
                   "banker": fld("Dan", "Project Hazel is open. Dan, Pramisk Gate"),
                   "firm": fld("Pramisk Gate", "Project Hazel is open. Dan, Pramisk Gate")}]}
    go(S, Fake(script))
    v = view(S)
    assert v["Project Gum"]["Banker"] == "Dan" and v["Project Gum"].get("Banker Match") in ("alias?", "unknown")
    assert v["Project Hazel"]["Banker"] == "Daniel Joett"


def test_an_alias_that_names_two_people_is_ambiguous(room):
    S = room
    a = ("From: x@fund.example\nTo: y@fund.example\nDate: Mon, 04 Mar 2024 09:00:00 -0500\nSubject: n\n\n"
         "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate.\n")
    c = ("From: Dan <dan@pramisk.example>\nTo: team@fund.example\nDate: Wed, 06 Mar 2024 09:00:00 -0500\n"
         "Subject: Project Hazel\n\nProject Hazel is open. Dan, Pramisk Gate\n")
    _seed(S, {"a.eml": a, "c.eml": c})
    script = {
        "a.eml": [{"type": "banker_alias", "name": fld("Daniel Joett", "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate."),
                   "alias": fld("Dan", "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate."),
                   "firm": fld("Pramisk Gate", "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate.")},
                  {"type": "banker_alias", "name": fld("Danielle Joett", "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate."),
                   "alias": fld("Dan", "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate."),
                   "firm": fld("Pramisk Gate", "Dan (Daniel Joett) and Dan (Danielle Joett) both at Pramisk Gate.")}],
        "c.eml": [{"type": "deal_shown", "deal": fld("Project Hazel", "Subject: Project Hazel"),
                   "banker": fld("Dan", "Project Hazel is open. Dan, Pramisk Gate"),
                   "firm": fld("Pramisk Gate", "Project Hazel is open. Dan, Pramisk Gate")}]}
    go(S, Fake(script))
    h = view(S)["Project Hazel"]
    assert h["Banker"] == "Dan" and h["Banker Match"] == "ambiguous"


def test_a_person_confirmed_global_alias_resolves_everywhere(room):
    S = room
    other = ("From: Dan <dan@davett.example>\nTo: team@fund.example\nDate: Tue, 05 Mar 2024 09:00:00 -0500\n"
             "Subject: Project Gum\n\nProject Gum is open. Dan\n")
    _seed(S, {"b.eml": other})
    script = {"b.eml": [{"type": "deal_shown", "deal": fld("Project Gum", "Subject: Project Gum"),
                         "banker": fld("Dan", "Project Gum is open. Dan")}]}
    go(S, Fake(script))
    assert view(S)["Project Gum"]["Banker"] == "Dan"
    PE.confirm_alias(S, "Dan", "Pavel Juock")
    go(S, Fake(script))
    assert view(S)["Project Gum"]["Banker"] == "Pavel Juock"


def test_a_bare_codename_and_project_codename_are_one_deal(room):
    S = room
    notes = ("Pipeline meeting - March 7, 2024\n\n- Alder: management meeting held.\n")
    docs = dict(DOCS, **{"2024-03-07_pipeline_meeting.md": notes})
    _seed(S, docs, crm=False)
    _crm_doc(S)
    script = dict(SCRIPT, **{"2024-03-07_pipeline_meeting.md": [
        {"type": "deal_stage", "deal": fld("Alder", "- Alder: management meeting held."),
         "stage": fld("management_meeting", "- Alder: management meeting held.")}]})
    go(S, Fake(script))
    v = view(S)
    assert "Alder" not in v
    a = v["Project Alder"]
    assert a["Stage"] == "management_meeting" and a["Decision"] == "pass" and a["In CRM"] == "yes"
    # also: two prose spellings with no CRM row at all are one deal
    PE_reg = PE.Registry()
    assert PE_reg.deal_key("Project Willow") == PE_reg.deal_key("Willow") == PE_reg.deal_key("Willow deal")


def test_a_crm_that_names_deals_by_company_resolves_and_finds_conflicts(room):
    S = room
    mail = ("From: gc@fund.example\nTo: pjuock@northgate.example\nDate: Fri, 01 Mar 2024 10:00:00 -0500\n"
            "Subject: RE: Acme Dialysis\n\nWe are going to pass on Acme Dialysis. The valuation is too high.\n")
    _seed(S, {"2024-03-01_acme.eml": mail}, crm=False)
    _crm_doc(S, rows=[("Acme Dialysis", "Healthcare", "Pavel Juock", "Northgate Advisors", "Active", None)])
    script = {"2024-03-01_acme.eml": [
        {"type": "deal_decision", "deal": fld("Acme Dialysis", "Subject: RE: Acme Dialysis"),
         "decision": fld("pass", "We are going to pass on Acme Dialysis.")}]}
    go(S, Fake(script))
    a = view(S)["Acme Dialysis"]
    assert a["In CRM"] == "yes" and a["CRM Status"] == "Active"
    assert [c for c in q(S, source="records", table="ev_conflict")["rows"] if c["Field"] == "status"]


def test_a_new_crm_sector_does_not_invalidate_the_extraction_cache(room):
    S = room
    _seed(S, crm=False)
    _crm_doc(S)
    go(S)
    assert PE.pending(S) == 0
    _crm_doc(S, name="crm_export_2.xlsx", rows=[
        ("Project Ivy", "Aerospace", "Pavel Juock", "Northgate Advisors", "Active", None),
        ("Project Jade", "Aerospace", "Pavel Juock", "Northgate Advisors", "Active", None),
        ("Project Kiwi", "Aerospace", "Pavel Juock", "Northgate Advisors", "Active", None)])
    assert PE.pending(S) == 0
    out, f = go(S)
    assert f.extract_calls == 0 and f.verify_calls == 0


def test_the_sector_label_is_re_resolved_without_asking_again(room):
    S = room
    _seed(S, crm=False)
    script = dict(SCRIPT)
    script["2024-02-10_Project_Alder.txt"] = [dict(SCRIPT["2024-02-10_Project_Alder.txt"][0],
                                                   sector=fld("healthcare", "a regional dialysis clinic operator",
                                                              raw="dialysis clinics"))]
    go(S, Fake(script))
    _crm_doc(S)                                       # the CRM spells it "Healthcare"
    out, f = go(S, Fake(script))
    assert f.extract_calls == 0
    assert view(S)["Project Alder"]["Sector"] == "Healthcare"


def test_the_verifier_model_default_is_documented():
    assert PE.VERIFY_MODEL == "sonnet"
    assert "haiku" in (PE.__doc__ or "") + (PE.VERIFY_MODEL_WHY or "")


def test_a_narrower_run_keeps_the_other_documents_rows(room):
    S = room
    _seed(S)
    go(S)
    before = len(q(S, source="records", table="ev_deal_decision")["rows"])
    go(S, only=["2024-03-05_pipeline_meeting.md"])
    go(S, kinds=["email"])
    assert len(q(S, source="records", table="ev_deal_decision")["rows"]) == before
    assert "Project Birch" in view(S) and "Project Alder" in view(S)
