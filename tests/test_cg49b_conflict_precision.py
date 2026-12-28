"""cg49b — the wider cg49 net, made precise again (fictional fixtures).

Measured on two large memories after cg49: open genuine disagreements doubled, and about one new
item in twenty-five was real. The false-positive patterns, each tested here:
  1. event dates — a deal "due to close in Q1" compared with every unrelated contract's
     completion date (and one sentence fanning out against many documents);
  2. one measure across periods — a figure for one month vs a figure for the document's quarter,
     a delta ("$3m up on prior year") vs a level, progress so far ("> $2m already achieved"),
     a forecast for one period made at two dates, a period that is a comparison's base;
  3. multi-subject documents — a pipeline note's one line per deal, all filed on the firm named
     first; a sub-portfolio ("a portfolio of 12 clients was acquired") vs the whole;
  4. one document's two statements of different things under a phrase the miner derived.
A real disagreement (one deck stating one run-rate two ways, two documents disagreeing on the year
a company was founded) is still found.
"""
import pytest

from canongraph.conflicts import classify as K, claims as C, detect as D, normalize as N, \
    service


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("pr", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("pr")
    Srv._reset_backend()
    Srv.ingest([_ent("organization", "Harbor Peak Capital"),
                _ent("organization", "Northwind Foods"),
                *[_ent("project", f"Project {n}") for n in ("Trimble", "Ostrava", "Wexley")]])
    yield Srv
    Srv._reset_backend()


def _ent(t, name):
    return {"kind": "entity", "entity_type": t, "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _confirm(S):
    from canongraph import subject_links as SL
    SL.confirm(S, "Northwind Foods", ["Northwind"], actor="joe")


def _open(S, aspect=None):
    return [c for c in service.index(S)["conflicts"] if c["verdict"] == "conflict"
            and c["status"] == "open" and (aspect is None or c["aspect"] == aspect)]


def _num(text, **kw):
    v = N.parse_number(text)
    return {"vtype": "number", "kind": "stock", "source_kind": "text", "aspect": "arr",
            "entity_id": "organization:x", "entity_basis": "document_subject", "value": v,
            "value_text": text, "scope": {}, "doc_id": "a.md", "doc_date": (24300, 24300),
            "char_start": 0, **kw}


def _klass(a, b):
    v = D.judge(a, b)
    if v["verdict"] != "conflict":
        return v["verdict"], None
    info = {a["doc_id"]: {"doc_id": a["doc_id"]}, b["doc_id"]: {"doc_id": b["doc_id"]}}
    k = K.classify_pair(a, b, v, info, {"order": []})
    return k["klass"], k.get("klass_code")


# ── 1. event dates ──────────────────────────────────────────────────────────────────────────

BOARD = ("Northwind board pack - Q3 2026\n\n"
         "The port authority renewal (Due to Close in Q1 2027).\n\n"
         "Northwind was established in 2011 and is based in Hull.")
CONTRACT = ("Northwind - contractor performance report 2018\n\n"
            "Contract period: 2017-2018. Estimated Completion Date: 05/31/2019.\n\n"
            "Northwind was founded in 2006.")


def test_a_deal_closing_is_not_a_contract_completion_and_founding_still_conflicts(S):
    """DELIBERATE-BREAK (applied, failed, restored): without the "due to close" cues AND the
    unnamed-event rule (either alone separates them) — the board pack's closing quarter vs the
    report's completion date was an open genuine conflict."""
    S.ingest_document("board.md", BOARD, source="board.md")
    S.ingest_document("cpr.md", CONTRACT, source="cpr.md")
    _confirm(S)
    dates = [c for c in service.index(S)["conflicts"]
             if c["verdict"] == "conflict" and "clos" in c["aspect"]]
    assert dates and all(c["status"] == "auto" for c in dates), dates
    assert {c["klass_code"] for c in dates} <= {"date_field", "unnamed_event"}
    founded = _open(S, "founded")
    assert len(founded) == 1, _open(S)             # a once-only date stays a person's call


def test_two_closing_dates_neither_naming_the_deal_are_two_events():
    a = {"vtype": "date", "kind": "state", "source_kind": "text", "aspect": "close_date",
         "entity_id": "organization:x", "entity_basis": "document_subject",
         "value_text": "2026-Q1", "scope": {}, "doc_id": "a.md", "char_start": 0,
         "quote": "Three renewals could close in Q1 2026", "doc_date": (24300, 24300)}
    b = {**a, "doc_id": "b.md", "value_text": "2024-Q3",
         "quote": "In view A (close date) it appears in Q3 2024"}
    assert "pipeline" in K.date_fields({"quote": "(Due to Close in Q1)"}, {})
    assert "pipeline" in K.date_fields({"quote": "Four renewals could close Q3"}, {})
    assert K.date_fields({"quote": "Estimated Completion Date: 05/31/2019"}, {}) == {"completion"}
    assert _klass(a, b) == ("different_basis", "unnamed_event")
    named = {**b, "entity_basis": "named"}
    assert _klass(a, named)[0] == "genuine"
    founded = {**a, "aspect": "founded", "quote": "founded in 2011", "value_text": "2011"}
    assert _klass(founded, {**founded, "doc_id": "b.md", "value_text": "2003"})[0] == "genuine"


def test_one_sentence_against_many_documents_is_capped():
    """DELIBERATE-BREAK (applied, failed, restored): FAN_OUT_CAP = 99 — all four stayed open."""
    a = _num("$10M", doc_id="hub.md", char_start=5)
    out, judged = [], []
    for i in range(4):
        b = _num(f"${20 + i}M", doc_id=f"d{i}.md")
        out.append({"id": f"cf:{i}", "verdict": "conflict", "klass": "genuine",
                    "klass_code": "genuine", "materiality": 0.5 + i / 10})
        judged.append((a, b, {"verdict": "conflict"}))
    D._cap_fan_out(out, judged)
    still = [f["id"] for f in out if f["klass"] == "genuine"]
    assert still == ["cf:2", "cf:3"]                # the two most material
    assert all(f["auto"] and f["klass_code"] == "fan_out" for f in out if f["id"] not in still)


# ── 2. one measure across periods ───────────────────────────────────────────────────────────

def test_a_stated_month_vs_the_documents_quarter_is_not_the_same_period():
    """"14% in Sept 2025" vs a board pack's "22%" (its period taken from the document)."""
    a = _num("14%", aspect="rule_of_40", quote="Rule of 40 increased from 14% in Sept 2025",
             scope={"period": "2025-09", "period_first": 24308, "period_last": 24308})
    b = _num("22%", aspect="rule_of_40", doc_id="b.md", quote="Rule of 40: 22%",
             scope={"period": "FY26-Q1", "period_first": 24306, "period_last": 24308,
                    "period_basis": "document"})
    assert _klass(a, b) == ("different_period", "one_period")
    q = _num("93%", aspect="grr", quote="Gross retention at 93% in Q4 2025",
             scope={"period": "2025-Q4", "period_first": 24309, "period_last": 24311})
    m = _num("85%", aspect="grr", doc_id="b.md", quote="Gross retention at 85% for October 2025",
             scope={"period": "2025-10", "period_first": 24309, "period_last": 24309})
    assert _klass(q, m) == ("different_period", "period_mismatch")


def test_a_delta_progress_so_far_and_a_comparison_base_are_not_levels():
    up = _num("$3m", aspect="operating_cash_flow",
              quote="H1 operating cash flow is $3m up on H1 prior year")
    above = _num("$5m", aspect="operating_cash_flow", doc_id="b.md",
                 quote="FY25 operating cash flow is $5m above FY24")
    assert _klass(up, above) == ("different_basis", "change_not_level")
    so_far = _num("$2.1m", aspect="bookings", scope={"period": "2025-Q2", "period_first": 24305,
                                                    "period_last": 24307},
                  quote="Q2 has seen an upturn with >$2.1m bookings already achieved")
    final = _num("$2.6m", aspect="bookings", doc_id="b.md", quote="Q2 bookings (actual) = $2.6m",
                 scope={"period": "2025-Q2", "period_first": 24305, "period_last": 24307})
    assert _klass(so_far, final) == ("different_basis", "progress")
    base = _num("$31m", aspect="carr",
                quote="Contracted ARR of $31m represents 9% growth on January 2025",
                scope={"period": "2025-01", "period_first": 24300, "period_last": 24300})
    jan = _num("$27m", aspect="carr", doc_id="b.md", quote="January 2025 contracted ARR = $27m",
               scope={"period": "2025-01", "period_first": 24300, "period_last": 24300})
    assert _klass(base, jan) == ("different_period", "one_period")


def test_a_forecast_for_one_period_made_twice_is_a_revision():
    sc = {"period": "2026-03", "period_first": 24314, "period_last": 24314,
          "definition": ["forecast"]}
    old = _num("$36m", aspect="carr", quote="March 2026 forecast contracted ARR = $36m",
               scope=sc, doc_date=(24311, 24311))
    new = _num("$35m", aspect="carr", doc_id="b.md", scope=sc, doc_date=(24314, 24314),
               quote="March 2026 forecast contracted ARR = $35m")
    v = D.judge(old, new)
    info = {"a.md": {"doc_id": "a.md"}, "b.md": {"doc_id": "b.md"}}
    k = K.classify_pair(old, new, {**v, "verdict": "conflict"}, info, {"order": []})
    assert (k["klass"], k["klass_code"], k["current"]) == ("superseded", "forecast_revised", 1)


def test_the_same_stated_period_twice_is_still_genuine():
    sc = {"period": "2025-Q2", "period_first": 24305, "period_last": 24307}
    a = _num("$24m", quote="Q2 2025 ARR = $24m", scope=sc)
    b = _num("$21m", doc_id="b.md", quote="ARR for Q2 2025 was $21m", scope=sc)
    assert _klass(a, b) == ("genuine", "genuine")


# ── 3. multi-subject documents ──────────────────────────────────────────────────────────────

PIPELINE = ("Harbor Peak Capital - pipeline meeting - November 2025\n\n"
            "New deals\n\n"
            "- Project Trimble: a tutoring services company. EBITDA $21.2M. Lead: SN.\n"
            "- Project Ostrava: a maker of garden tools. EBITDA $20.4M. Lead: AB.\n"
            "- Project Wexley: a payroll software vendor. EBITDA $21.9M. Lead: CD.\n")


def test_a_pipeline_notes_rows_are_not_its_first_named_firms(S):
    """DELIBERATE-BREAK (applied, failed, restored): mine_text without line_names_other — three
    deals' EBITDA filed on the firm, three open conflicts."""
    S.ingest_document("pipe.md", PIPELINE, source="pipe.md")
    firm = [c for c in C.all_claims(S) if c["aspect"] == "ebitda"
            and c.get("entity") == "Harbor Peak Capital"]
    assert firm == [], firm
    assert _open(S, "ebitda") == []


def test_an_acquired_sub_portfolio_and_a_cash_flow_are_different_scope():
    whole = _num("52", aspect="customers", quote="(52 customers")
    part = _num("20", aspect="customers", doc_id="b.md",
                quote="With the purchase, a portfolio of 12 clients was acquired.")
    assert D.judge(whole, part)["verdict"] == "different_scope"
    held = _num("£90k", aspect="cash", quote="Cash and cash equivalents (£90k).")
    flow = _num("£85k", aspect="cash", doc_id="b.md",
                quote="The group generated £85k cash from operating activities")
    assert D.judge(held, flow)["verdict"] == "different_scope"
    assert D.judge(whole, _num("44", aspect="customers", doc_id="b.md",
                               quote="We serve 44 customers"))["verdict"] == "conflict"


def test_a_parenthetical_breakdown_is_not_the_measures_figure(S):
    """"~80 associates (~30 production)": 30 is a part of the 80, never the site's headcount.

    DELIBERATE-BREAK (applied, failed, restored): mine_text without _breakdown_of_previous — 30
    was the site's headcount (and an open conflict with a team's)."""
    S.ingest_document("site.md", "Northwind site profile\n\nHeadcount: ~80 associates "
                                 "(~30 production)\n", source="site.md")
    _confirm(S)
    vals = [c["value_text"] for c in C.all_claims(S) if c["aspect"] == "headcount"]
    assert "30" not in vals, vals


# ── 4. one document, two different things ───────────────────────────────────────────────────

def test_same_document_pairs_need_a_dictionary_measure_and_levels():
    base = {"source_kind": "text", "vtype": "number", "scope": {}, "aspect": "it_run_rate_cost",
            "value": {"value": 6.1e6, "currency": "USD", "unit": "currency", "text": "$6.1M"},
            "value_text": "$6.1M", "char_start": 1, "quote": "the $6.1M standalone run-rate"}
    other = {**base, "char_start": 50, "value_text": "$6.2M", "quote": "the $6.2M run-rate",
             "value": {"value": 6.2e6, "currency": "USD", "unit": "currency", "text": "$6.2M"}}
    assert D.same_document_pair(base, other)                 # the real one stays
    derived = {**base, "aspect": "includes_remuneration"}
    assert not D.same_document_pair(derived, {**other, "aspect": "includes_remuneration"})
    delta = {**other, "aspect": "revenue", "quote": "Revenue decreased by $6.2M in the year"}
    assert not D.same_document_pair({**base, "aspect": "revenue"}, delta)
