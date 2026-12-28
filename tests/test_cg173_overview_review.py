"""cg173 — defects found by the independent review of the Overview engine, each with the test that
shows it. Invented names only (Larch, Alder, Sorrel)."""
import json

from canongraph.overview import ask as AK, build as BD, factsheet as F
from canongraph.overview.events import KIND
from tests.test_cg167_overview import S, Fake, _deal, _on  # noqa: F401
from tests.test_cg170_overview_page import GOODQ, IMD, Q1, Smart


def _sent(store):
    from canongraph import consent
    out = []
    for r in store.query("SELECT payload FROM event_log WHERE kind = ?", (consent.SENT,)):
        p = json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"]
        out.append(p)
    return out


# ── a project switch while a person's own question is with Claude ─────────────────────────

def test_ask_records_what_it_sent_in_the_project_it_came_from_when_the_project_switches(S):
    _on(S)
    _deal(S)
    start = S._store()

    class Other:                      # a project that is not this one: nothing may be written here
        pass
    other, orig = Other(), S._store
    base = Smart(qscript=GOODQ)

    def caller(prompt, model, budget):
        S._store = lambda: other
        return base(prompt, model, budget)
    try:
        r = AK.ask(S, Q1, "value", block_id="q:x", caller=caller)
    finally:
        S._store = orig
    assert r["calls"] == 1 and r["answer"]["state"] != "answered"
    assert not F.payloads(start, "answer")
    runs = F.payloads(start, "run")
    assert runs and runs[-1]["calls"] == 1                 # counted against the old project's day
    assert _sent(start) and _sent(start)[-1]["calls"] == 1  # and in its record of what was sent


# ── the check: a model's own words are not an answer ──────────────────────────────────────

def test_a_judgment_with_a_real_quote_is_not_an_answer():
    from canongraph.overview import questions as Q
    full = "# Alder rollout plan\n\nThe rollout started in March 2026 at two sites.\n"
    qs = Q.by_id("general")
    reply = json.dumps({"answers": [
        {"id": "status", "value": "On track and within budget",
         "quote": "The rollout started in March 2026 at two sites."},            # words not there
        {"id": "project_what", "value": "rollout at two sites",
         "quote": "The rollout started in March 2026 at two sites."}]})           # words there
    kept, drops = F.check(reply, qs, full)
    assert [a["id"] for a in kept] == ["project_what"]
    assert drops["value_not_in_quote"] == 1


def test_your_question_answered_in_the_models_own_words_is_dropped():
    full = "Alder Industrie AG is selling Larch Fasteners in a carve-out."
    reply = json.dumps({"items": [{"value": "The answer is yes, the sale is going well",
                                   "quote": "Alder Industrie AG is selling Larch Fasteners"}]})
    got, drops = AK.check(reply, "value", full)
    assert got["items"] == [] and drops["value_not_in_quote"] == 1
    ok = json.dumps({"items": [{"value": "Alder Industrie AG",
                                "quote": "Alder Industrie AG is selling Larch Fasteners"}]})
    assert AK.check(ok, "value", full)[0]["items"][0]["value"] == "Alder Industrie AG"


# ── the check: the year a number is filed under ──────────────────────────────────────────

def test_a_figure_filed_under_another_year_is_dropped():
    from canongraph.overview import questions as Q
    full = ("Revenue was EUR 41.2m in FY2025, up from EUR 38.0m in FY2024.\n"
            "Management expects revenue of EUR 45.0m in FY2026.\n")
    reply = json.dumps({"answers": [
        {"id": "revenue", "value": "EUR 41.2m", "period": "FY2026", "basis": "actual",
         "quote": "Revenue was EUR 41.2m in FY2025"},                         # FY2025 sold as FY2026
        {"id": "revenue", "value": "EUR 38.0m", "period": "FY2024", "basis": "actual",
         "quote": "up from EUR 38.0m in FY2024"}]})
    kept, drops = F.check(reply, Q.by_id("deal"), full)
    assert [(a["value"], a["period"]) for a in kept] == [("EUR 38.0m", "FY2024")]
    assert drops["year_not_found"] == 1


def test_a_financial_row_in_the_wrong_year_column_or_a_header_row_is_dropped():
    from tests.test_cg170_overview_tables import TB
    q = "Revenue (EUR m) 30.1 34.5 38.2"

    def row(**f):
        return {"id": "t_financials", "fields": {"metric": "Revenue", "unit": "EUR m", **f}, "quote": q}
    reply = json.dumps({"answers": [
        row(period="FY2025", value="38.2"),                                     # right column
        row(period="FY2024", value="30.1"),                                     # FY2023's column
        {"id": "t_financials", "fields": {"metric": "Revenue", "period": "FY2025", "value": "2025"},
         "quote": "| Metric | FY2023 | FY2024 | FY2025 |"}]})                  # the header row
    kept, drops = F.check(reply, {}, TB)
    assert [(a["fields"]["period"], a["fields"]["value"]) for a in kept] == [("FY2025", "38.2")]
    assert drops["wrong_column"] == 1 and drops["header_row"] == 1


# ── the check: forecast vs actual, percentage vs amount ──────────────────────────────────

def test_a_forecast_labelled_actual_is_not_the_latest_actual():
    keys = [{"doc_id": "a", "name": "A", "priority": 0}]
    recs = {"a": {"answers": [
        {"id": "revenue", "value": "EUR 41.2m", "period": "FY2025", "basis": "actual",
         "quote": "Revenue was EUR 41.2m in FY2025", "start": 0},
        {"id": "revenue", "value": "EUR 45.0m", "period": "FY2026", "basis": "actual",
         "quote": "Management expects revenue of EUR 45.0m in FY2026", "start": 40},
        {"id": "revenue", "value": "EUR 47.0m", "period": "2027E", "basis": "actual",
         "quote": "Revenue 2027E EUR 47.0m", "start": 90}]}}
    f = F.merge("deal", keys, recs)["revenue"]
    assert (f["value"], f["period"]) == ("EUR 41.2m", "FY2025")


def test_a_percentage_and_an_amount_are_not_the_same_number():
    assert not F.number_ok("18%", "Brandt Motors bought goods worth EUR 18m")
    assert not F.number_ok("EUR 18m", "Brandt Motors accounts for 18% of revenue")
    assert F.number_ok("18%", "Brandt Motors accounts for 18% of revenue")
    assert F.number_ok("18", "Brandt Motors accounts for 18% of revenue")     # unit kept apart
    assert F.number_ok("EUR 41.2m", "Revenue was EUR 41.2m, up 8% on FY2024")


# ── forgetting: nothing that names a removed document's words survives it ──────────────────

def _rows(S):
    return [r["payload"] for r in S._store().query("SELECT payload FROM event_log WHERE kind = ?", (KIND,))]


def test_an_undone_correction_goes_with_its_document(S):
    from canongraph.overview import personal as PS
    from tests.test_cg170_overview_tables import _build
    _build(S)
    idx = BD.fact_index(S)
    fid = next(i for i, f in idx.items() if "brandt motors" in f["slot"])
    PS.correct(S, fid, "Brandt Motors (renamed)")
    PS.undo_correction(S, fid)
    S.forget_document("Sorrel information memorandum.md")
    assert not any("brandt" in p.casefold() for p in _rows(S))


def test_the_analysis_and_its_edit_go_with_any_document_whose_facts_were_sent(S):
    from canongraph.overview import opportunities as OP
    _on(S)
    _deal(S)
    BD.build(S, caller=Fake())
    lines = OP.fact_lines(S)
    mp = next(x["id"] for x in lines if "management" in (x.get("doc_id") or ""))
    fake = Smart(points=lambda ids: [{"kind": "risk", "title": "Larch Fasteners GmbH depends on one ERP",
                                      "why": "One system.", "fact_ids": [mp]}])
    OP.opportunities(S, caller=fake)
    p = OP.current(S._store())["points"][0]
    OP.edit(S, [{**p, "title": "Mine about Larch Fasteners GmbH", "fact_ids": []}])
    S.forget_document(IMD)                     # its company name was sent; the point quotes it
    assert OP.current(S._store()) is None
    assert not any("Larch Fasteners GmbH" in p for p in _rows(S))


# ── the record of what was sent ──────────────────────────────────────────────────────────

def test_text_sent_counts_every_character_of_every_prompt(S):
    _on(S)
    _deal(S)
    fake = Smart(qscript=GOODQ)
    BD.build(S, caller=fake)
    AK.ask(S, Q1, "value", caller=fake)
    sent = [p for p in _sent(S._store()) if p.get("feature") == "reading"]
    assert sum(p["calls"] for p in sent) == fake.calls
    assert sum(p["characters"] for p in sent) == sum(len(p) for p in fake.prompts)


# ── the page model: a person's block or tab never takes an app id ─────────────────────────

APP_LATER = [{"id": "glance", "title": "At a glance", "blocks": [
    {"id": "b:tiles", "kind": "builtin", "key": "tiles", "title": "T", "width": "full", "data": [1],
     "mark": "documents"}]},
    {"id": "financials", "title": "Financials", "blocks": [
        {"id": "b:financials", "kind": "builtin", "key": "financials", "title": "F", "width": "full",
         "data": [1], "mark": "documents"}]}]


def test_what_a_person_added_does_not_change_when_the_app_later_adds_a_block_of_that_id():
    from canongraph.overview import layout as L
    empty = [{"id": "glance", "title": "At a glance", "blocks": []}]
    ev = [{"ops": [{"op": "tab_add", "tab": {"id": "financials", "title": "My numbers"}},
                   {"op": "tab_add", "tab": {"id": "mine", "title": "Mine"}},
                   {"op": "block_add", "tab": "mine", "block": {"id": "n2", "kind": "note", "text": "b"}},
                   {"op": "block_add", "tab": "glance", "block": {"id": "b:tiles", "kind": "note", "text": "a"}}]}]

    def mine(tabs):
        return sorted((t["id"], t.get("custom", False), b["id"], b["kind"]) for t in tabs for b in t["blocks"]
                      if b["kind"] != "builtin")
    before, after = L.apply_layout(empty, ev), L.apply_layout(APP_LATER, ev)
    assert mine(before) == mine(after)                   # the note did not vanish, nothing merged
    assert all(not b["id"].startswith("b:") for t in before for b in t["blocks"])
    assert not any(t.get("custom") and t["id"] == "financials" for t in before)


# ── a key document that changes while it is with Claude ──────────────────────────────────

def test_answers_read_from_a_document_that_changed_mid_call_are_not_stored(S):
    from tests.test_cg167_overview import IM
    _on(S)
    _deal(S)
    old = F.document(S, IMD)["hash"]
    base = Fake()

    def caller(prompt, model, budget):
        if IMD in prompt and "<document-" in prompt and F.document(S, IMD)["hash"] == old:
            S.ingest_document(IMD, IM.replace("EUR 41.2m", "EUR 41.9m"), source=IMD)   # a new version lands
        return base(prompt, model, budget)
    BD.build(S, caller=caller, max_calls=2)
    assert F.document(S, IMD)["hash"] != old
    assert not [p for p in F.payloads(S._store(), "answers") if p["doc_id"] == IMD
                and p["version"] == F.evidence_version(old, "deal")]
