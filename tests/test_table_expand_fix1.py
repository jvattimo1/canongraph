"""Graph 2.0 B3, review fix round 1 — record identity, exact aggregation, the mapping gate,
subject figures, supersession of a document's table output, admission by recurrence.
Synthetic workbooks only; every name is invented.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted) are listed in B3-report.md
("FIX ROUND 1 RESULTS").
"""
import time
from types import SimpleNamespace

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.tabular import expand as X
from canongraph.tabular import mapspec as MS
from canongraph.tabular import profile as P
from canongraph.tabular import records as R
from canongraph.topology import load_topology
from tests.test_table_expand import PIPE_HEAD, _expand, _pipe, _tables


@pytest.fixture(scope="module")
def topo():
    return load_topology("topologies/diligence.yaml")


@pytest.fixture()
def log(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"),
                       resolution={"organization": ["name"], "business_unit": ["name"]},
                       entity_types=["organization", "business_unit"])
    s.init_schema()
    yield s
    s.close()


def _store_records(log, t, out, doc="d1"):
    R.write_records(log, {"doc_id": doc, "document_version_id": "v1", "source": "x.xlsx",
                          "extractor": "t", "tables": [{"sql_name": t["sql_name"], "sheet": t["sheet"],
                                                        "signature": "s", "records": out["records"]}]})


# ── C1: record identity / exact aggregation ──────────────────────────────────────────────────

def _invoices(n=40):
    rows = [["Supplier", "Invoice Date", "Amount ($)", "Category"]]
    for i in range(n):
        rows.append([f"Supplier {chr(65 + i % 5)} Holdings", "2026-03-15", 100 + i, "Parts"])
    return rows


def test_keyless_rows_of_one_supplier_and_date_stay_distinct_records(topo, log):
    (t,) = _tables({"Invoices": _invoices()})
    out, spec, _ = _expand(t, topo)
    assert spec.get("record_column") is None
    ids = [r["identity"] for r in out["records"]]
    assert len(ids) == 40 and len(set(ids)) == 40
    _store_records(log, t, out)
    meas = out["records"][0]["values"][0]["measure"]
    agg = R.aggregate_records(log, measure=meas)
    assert agg["records"] == 40
    assert agg["groups"][0]["count"] == 40 and agg["groups"][0]["sum"] == sum(100 + i for i in range(40))
    assert R.find_records(log, [], limit=1000)["count"] == 40


def test_two_deals_of_one_account_in_one_quarter_are_two_records(topo):
    rows = [["Account", "Quarter", "ARR ($)"]] + [
        [f"Account {chr(65 + i % 3)} Holdings", "Q1 2026", 10 * (i + 1)] for i in range(12)]
    (t,) = _tables({"Deals": rows})
    out, _, _ = _expand(t, topo)
    ids = [r["identity"] for r in out["records"]]
    assert len(ids) == 12 and len(set(ids)) == 12


def test_keyless_identity_is_stable_when_another_row_is_inserted(topo):
    """A re-export with a new row elsewhere keeps the other rows' identities (supersession across
    family members matches them), and a unique (supplier, date) row keeps its plain identity."""
    rows = _invoices(10)
    rows.append(["Lone Supplier Holdings", "2026-04-01", 77, "Parts"])
    (a,) = _tables({"Invoices": rows}, "v1.xlsx")
    rows2 = [rows[0], ["Newcomer Supplier Holdings", "2026-02-01", 5, "Parts"]] + rows[1:]
    (b,) = _tables({"Invoices": rows2}, "v2.xlsx")
    oa, _, _ = _expand(a, topo)
    ob, _, _ = _expand(b, topo)
    assert {r["identity"] for r in oa["records"]} <= {r["identity"] for r in ob["records"]}
    lone = [r["identity"] for r in oa["records"] if r["fields"].get("Supplier") == "Lone Supplier Holdings"]
    assert lone and "#" not in lone[0]


def _rec(row, ident, value, doc_note="x"):
    return {"row": row, "identity": ident, "fields": {"n": doc_note, "row": row},
            "links": [{"role": "vendor", "type": "organization", "name": "Acme Holdings"}],
            "values": [{"column": "Amt", "measure": "amount", "value": value}]}


def test_collapse_never_folds_records_of_one_document(log):
    R.write_records(log, {"doc_id": "d1", "tables": [
        {"sql_name": "a", "records": [_rec(1, "rec:x", 5), _rec(2, "rec:x", 7)]},
        {"sql_name": "b", "records": [_rec(1, "rec:x", 11)]}]})
    log._obs_resolver = SimpleNamespace(family=lambda d: None, version=lambda d, v: None)
    assert R.find_records(log, [])["count"] == 3
    assert R.aggregate_records(log, measure="amount")["groups"][0]["sum"] == 23


def test_collapse_folds_one_identity_across_documents_to_the_latest_document(log):
    R.write_records(log, {"doc_id": "old", "tables": [{"sql_name": "a", "records": [
        _rec(1, "rec:x", 5), _rec(2, "rec:x", 7)]}]})
    R.write_records(log, {"doc_id": "new", "tables": [{"sql_name": "a", "records": [
        _rec(1, "rec:x", 50)]}]})
    log._obs_resolver = SimpleNamespace(family=lambda d: None, version=lambda d, v: None)
    got = R.find_records(log, [])
    assert got["count"] == 1 and got["records"][0]["source"]["doc_id"] == "new"
    assert R.aggregate_records(log, measure="amount")["groups"][0]["sum"] == 50


# ── I3: supersession and reads are linear ────────────────────────────────────────────────────

def test_supersession_is_linear_in_the_size_of_an_identity_group():
    # Growth, not a wall-clock limit (a loaded machine fails any fixed number of seconds): eight
    # times the rows may take up to 24 times as long; the quadratic version took 64 times.
    res = SimpleNamespace(family=lambda d: ("fam", int(d[1:])))

    def best(n):
        rows = [{"record_id": f"r{i}", "identity": "rec:same", "doc_id": f"d{i}"} for i in range(n)]
        took = []
        for _ in range(3):
            t0 = time.perf_counter()
            live = R._live_ids(None, rows, resolver=res)
            took.append(time.perf_counter() - t0)
            assert live == {f"r{n - 1}"}
        return min(took)

    small, big = best(3000), best(24000)
    assert big < 24 * max(small, 0.002)


def test_aggregate_reads_values_in_batches_not_per_record(log):
    recs = [_rec(i + 1, f"rec:{i}", 1) for i in range(3000)]
    R.write_records(log, {"doc_id": "d1", "tables": [{"sql_name": "a", "records": recs}]})
    log._obs_resolver = SimpleNamespace(family=lambda d: None, version=lambda d, v: None)
    calls = []
    log._conn.set_trace_callback(calls.append)
    try:
        agg = R.aggregate_records(log, measure="amount", group_by="vendor", conn=log._conn)
    finally:
        log._conn.set_trace_callback(None)
    assert agg["groups"][0]["sum"] == 3000 and agg["groups"][0]["count"] == 3000
    assert len(calls) < 40, len(calls)


# ── C2: the mapping gate checks units, scale, measure and period against the table ───────────

def _gate(t, topo, **change):
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    bad = dict(det, source="model")
    if "measure" in change or "scale" in change or "unit" in change:
        bad["measures"] = [dict(m, **{k: v for k, v in change.items() if k in ("measure", "scale", "unit")})
                           for m in det["measures"]]
    if "period" in change:
        bad["period"] = change["period"]
    spec, why = X.choose_spec(det, {det["signature"]: {"spec": bad, "source": "model"}}, t, prof)
    return det, bad, spec, why, X.verify_spec(bad, t, prof, det=det)


def test_the_reviewers_wrong_mapping_falls_back_to_the_deterministic_spec(topo):
    (t,) = _tables({"Deals": _pipe()})
    det, bad, spec, why, probs = _gate(t, topo, scale=1e6, unit="EUR", measure="ebitda",
                                       period={"axis": "sheet", "period": "FY2019"})
    assert spec is det and why
    assert any("scale" in p for p in probs) and any("currency" in p for p in probs)
    assert any("measure" in p for p in probs) and any("period" in p for p in probs)
    out = X.expand_table(t, spec, P.profile_table(t), X._Ctx())
    v = out["records"][0]["values"][0]
    assert (v["measure"], v["unit"], v["scale"]) == ("arr", "USD", None)
    assert out["records"][0]["period"].startswith("2026-")


@pytest.mark.parametrize("change,word", [
    ({"scale": 1e6}, "scale"),
    ({"unit": "EUR"}, "currency"),
    ({"unit": "%"}, "currency"),
    ({"measure": "ebitda"}, "measure"),
    ({"period": {"axis": "sheet", "period": "FY2019"}}, "period"),
    ({"period": {"axis": "document"}}, "period"),
])
def test_each_wrong_part_of_a_mapping_is_refused_on_its_own(topo, change, word):
    (t,) = _tables({"Deals": _pipe()})
    det, bad, spec, why, probs = _gate(t, topo, **change)
    assert spec is det and word in why, (why, probs)


@pytest.mark.parametrize("change", [{"measure": "annual_recurring_revenue"}, {"unit": "currency"},
                                    {"unit": "usd"}, {"measure": "closed_won_arr"}])
def test_a_right_mapping_in_other_words_is_used(topo, change):
    (t,) = _tables({"Deals": _pipe()})
    det, bad, spec, why, probs = _gate(t, topo, **change)
    assert probs == [] and spec["source"] == "model"


def test_a_scale_the_heading_states_must_be_the_mappings_scale(topo):
    rows = [["Customer", "Revenue ($000s)", "Region"]] + [
        [f"Client {chr(65 + i)} Holdings", 100 + i, ["North", "South"][i % 2]] for i in range(8)]
    (t,) = _tables({"Customers": rows})
    det, bad, spec, why, probs = _gate(t, topo, scale=1)
    assert any("scale" in p for p in probs)
    det2, bad2, spec2, why2, probs2 = _gate(t, topo, scale=1000)
    assert probs2 == [] and spec2["source"] == "model"


def test_a_sheet_period_that_contradicts_the_sheets_own_period_is_refused(topo):
    rows = [["Customer", "Revenue ($)"]] + [[f"Client {chr(65 + i)} Holdings", 100 + i] for i in range(6)]
    (t,) = _tables({"Revenue FY2024": rows})
    det, bad, spec, why, probs = _gate(t, topo, period={"axis": "sheet", "period": "FY2019"})
    assert any("period" in p for p in probs), probs
    det2, bad2, spec2, why2, probs2 = _gate(t, topo, period={"axis": "sheet", "period": "FY2024"})
    assert probs2 == [], probs2


def test_totals_are_judged_on_the_mappings_own_measure_columns(topo):
    rows = [["Segment", "Won ARR ($)", "Open ARR ($)", "Rank", "Score"],
            ["North Unit", 100, 10, 1, 7], ["South Unit", 200, 20, 2, 8], ["Total", 300, 30, 9, 99]]
    (t,) = _tables({"Summary": rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    model = dict(det, source="model", measures=[m for m in det["measures"] if "ARR" in m["column"]])
    assert X.verify_spec(model, t, prof, det=det) == []
    model2 = dict(det, source="model", measures=[m for m in det["measures"] if m["column"] in ("Rank", "Score")])
    assert any("reconcile" in p for p in X.verify_spec(model2, t, prof, det=det))


# ── I6: a person's mapping is never refused by the gate ──────────────────────────────────────

def test_a_persons_mapping_that_fails_the_gate_is_used_with_a_warning(topo):
    (t,) = _tables({"Deals": _pipe()})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    mine = dict(det, measures=[dict(m, scale=1000) for m in det["measures"]])
    spec, why = X.choose_spec(det, {det["signature"]: {"spec": mine, "source": "person"}}, t, prof)
    assert spec["source"] == "person" and spec["measures"][0]["scale"] == 1000
    assert why and "scale" in why
    plan = X.plan_document("d1", "", [], [t], topo,
                           cache={det["signature"]: {"spec": mine, "source": "person"}})
    chk = plan["mapping_checks"][0]
    assert chk.get("warning") and not chk.get("refused")


# ── I2: only a grand total is the subject's figure ───────────────────────────────────────────

_SEG_ROWS = [["Northwind Software", 100, 120], ["Birch Analytics", 50, 60], ["Subtotal Software", 150, 180],
             ["Quay Services", 30, 40], ["Total", 180, 220], ["Average", 60, 73]]


def _subject_figs(out):
    return sorted((o["label"], o["measure"], o["period"], o["value"]) for o in out["observations"]
                  if o["subject"] == "@SUBJECT")


@pytest.mark.parametrize("head", [["Revenue ($000s)", "FY2023", "FY2024"],
                                  ["Segment", "Won ARR ($)", "Open ARR ($)"],
                                  ["Segment", "Jan-25", "Feb-25", "Mar-25"]])
def test_subtotal_and_average_rows_are_not_the_subjects_figures(topo, head):
    rows = [head] + [r + ([r[-1]] if len(head) == 4 else []) for r in _SEG_ROWS]
    (t,) = _tables({"Revenue by segment": rows})
    out, spec, _ = _expand(t, topo)
    labels = {o["row"] for o in out["observations"] if o["subject"] == "@SUBJECT"}
    assert not labels & {3, 6}, _subject_figs(out)          # the subtotal and the average rows


def test_a_bare_total_row_is_the_subjects_revenue_per_fiscal_year(topo):
    """A plain "Revenue ($000s) | FY2023 | FY2024" table: the two FY columns are periods and the
    heading of the label column names the measure and its scale."""
    (t,) = _tables({"Revenue by segment": [["Revenue ($000s)", "FY2023", "FY2024"]] + _SEG_ROWS})
    out, spec, _ = _expand(t, topo)
    got = {(o["measure"], o["period"], o["value"], o["scale"]) for o in out["observations"]
           if o["subject"] == "@SUBJECT"}
    assert got == {("revenue", "FY23", 180, "thousand"), ("revenue", "FY24", 220, "thousand")}, got


def test_with_several_group_totals_and_no_grand_total_none_is_the_subjects(topo):
    rows = [["Revenue ($)", "FY2023", "FY2024"], ["Alpha Line", 1, 2], ["Beta Line", 3, 4],
            ["Total Software", 4, 6], ["Gamma Line", 5, 6], ["Total Services", 5, 6]]
    (t,) = _tables({"Revenue": rows})
    out, _, _ = _expand(t, topo)
    assert _subject_figs(out) == []


def test_a_total_of_a_named_measure_is_that_measure(topo):
    rows = [["Line item", "FY2023", "FY2024"], ["Product sales", 10, 12], ["Services", 5, 6],
            ["Total revenue", 15, 18]]
    (t,) = _tables({"P&L": rows})
    out, _, _ = _expand(t, topo)
    got = {(o["measure"], o["value"]) for o in out["observations"] if o["subject"] == "@SUBJECT"}
    assert got >= {("revenue", 15), ("revenue", 18)}, got


# ── metric recall ─────────────────────────────────────────────────────────────────────────────

def test_a_key_figure_row_named_by_a_measure_is_read_before_the_junk_filter(topo):
    rows = [["ARR ($)", "FY2023", "FY2024"], ["Opening ARR", 100, 120], ["Churn", -5, -7],
            ["Net revenue", 90, 110]]
    (t,) = _tables({"Bridge": rows})
    out, _, _ = _expand(t, topo)
    meas = {o["measure"] for o in out["observations"] if o["subject"] == "@SUBJECT"}
    assert "churn" in meas and "revenue" in meas, meas


def test_an_entity_once_per_period_in_a_record_table_has_a_figure_per_period(topo):
    rows = [["Customer", "Fiscal Year", "Revenue ($)"]]
    for y in ("2023", "2024"):
        for i in range(4):
            rows.append([f"Client {chr(65 + i)} Holdings", y, 100 * (i + 1) + (10 if y == "2024" else 0)])
    (t,) = _tables({"Customer revenue": rows})
    out, spec, _ = _expand(t, topo)
    figs = {(o["subject"][1], o["period"], o["value"]) for o in out["observations"]
            if isinstance(o["subject"], tuple)}
    assert ("Client A Holdings", "2023", 100) in figs and ("Client A Holdings", "2024", 110) in figs, \
        (spec.get("period"), sorted(figs)[:6])


# ── I1 / I7: a document's table figures and records are replaced, not appended ────────────────

from canongraph.tabular import figures as F  # noqa: E402
from tests.test_table_expand import _doc, _ent  # noqa: E402


def _fig(subject, measure, value, cell="S!B2", period="2026-03", scale=None):
    return {"subject": subject, "measure": measure, "period": period, "basis": "actual",
            "value": value, "unit": "USD", "scale": scale, "cell": cell, "span": None, "label": measure}


def _live(log, doc="d1"):
    from canongraph.observations import store as OT
    OT.ensure_schema(log._conn)
    return sorted((r[0], r[1], r[2]) for r in log._conn.execute(
        "SELECT measure_raw, period_raw, value FROM observation WHERE doc_id=? AND superseded_by IS NULL",
        (doc,)))


def test_a_changed_mapping_retires_the_old_mappings_figures(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    old = [_fig("@SUBJECT", "ebitda", 300, scale="million"), _fig("@SUBJECT", "ebitda", 310, "S!B3", "2026-04")]
    new = [_fig("@SUBJECT", "arr", 300), _fig("@SUBJECT", "arr", 310, "S!B3", "2026-04")]
    F.write_observations(log, "d1", "v1", old, subject_id=sid)
    F.write_observations(log, "d1", "v1", new, subject_id=sid)
    assert _live(log) == [("arr", "2026-03", 300), ("arr", "2026-04", 310)]
    before = _live(log)
    log.replay()
    assert _live(log) == before
    # and back again: the first mapping's figures return
    F.write_observations(log, "d1", "v1", old, subject_id=sid)
    assert {m for m, _p, _v in _live(log)} == {"ebitda"}
    log.replay()
    assert {m for m, _p, _v in _live(log)} == {"ebitda"}


def test_a_figure_whose_subject_is_not_resolved_this_time_is_not_retired(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    figs = [_fig("@SUBJECT", "arr", 300), _fig(("organization", "Acme Holdings"), "arr", 5, "S!C9", "2025-12")]
    F.write_observations(log, "d1", "v1", figs, subject_id=sid)
    F.write_observations(log, "d1", "v1", figs, subject_id=None)       # the ingest-time write
    assert len(_live(log)) == 2


def test_another_extractors_figures_of_the_document_are_left_alone(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    from canongraph.observations import events as E
    log.append_events([{"kind": E.KIND, "payload": {
        "subject_id": sid, "measure": "headcount", "period": "2026-03", "basis": "actual", "value": 40,
        "source": {"doc_id": "d1", "char_start": 0, "char_end": 1, "quote": "x"}, "extractor": "prose@1"}}])
    log.apply_incremental()
    F.write_observations(log, "d1", "v1", [_fig("@SUBJECT", "arr", 1)], subject_id=sid)
    F.write_observations(log, "d1", "v1", [_fig("@SUBJECT", "arr", 2, "S!B9")], subject_id=sid)
    assert _live(log) == [("arr", "2026-03", 2), ("headcount", "2026-03", 40)]


def test_a_version_without_tables_retires_the_old_versions_records_and_figures(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    recs = [{"row": 1, "identity": "rec:a", "fields": {"x": 1},
             "values": [{"column": "Amt", "measure": "amount", "value": 9}]}]
    F.write_figures(log, "d1", "v1", "x.xlsx", {"records": {"doc_id": "d1", "tables": [
        {"sql_name": "t", "records": recs}]}, "observations": [_fig("@SUBJECT", "arr", 1)]}, subject_id=sid)
    assert R.find_records(log, [])["count"] == 1 and len(_live(log)) == 1
    F.write_figures(log, "d1", "v2", "x.pdf", {"records": None, "observations": []}, subject_id=sid)
    assert R.find_records(log, [])["count"] == 0 and _live(log) == []
    log.replay()
    assert R.find_records(log, [])["count"] == 0 and _live(log) == []


def test_redaction_removes_the_figure_set_events(log):
    _doc(log)
    sid = _ent(log, "organization", "Acme Holdings")
    F.write_observations(log, "d1", "v1", [_fig("@SUBJECT", "arr", 1)], subject_id=sid)
    F.write_observations(log, "d1", "v1", [_fig("@SUBJECT", "arr", 2, "S!B9")], subject_id=sid)
    assert log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind=?", (F.SET_KIND,))[0]["n"] >= 1
    log.redact_document("d1")
    assert log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind=?", (F.SET_KIND,))[0]["n"] == 0


# ── I5: spine admission by recurrence or figures, not by being on a short list ───────────────

def _vendors(rows):
    (t,) = _tables({"Suppliers": [["Supplier", "Category"]] + rows})
    return t


def _admitted(out):
    return {e["name"] for e in out["entities"].values() if e["admitted"]}


def test_a_single_mention_on_a_short_list_without_a_figure_is_a_link_not_a_node(topo):
    t = _vendors([["Alder Parts Holdings", "Parts"], ["Birch Parts Holdings", "Parts"],
                  ["Birch Parts Holdings", "Tools"], ["Cedar Parts Holdings", "Tools"]])
    out, spec, _ = _expand(t, topo)
    assert _admitted(out) == {"Birch Parts Holdings"}, (spec.get("admission"), _admitted(out))
    assert {ln["name"] for r in out["records"] for ln in r["links"]} >= {"Alder Parts Holdings",
                                                                          "Cedar Parts Holdings"}


def test_a_single_mention_that_carries_a_figure_is_admitted(topo):
    (t,) = _tables({"Suppliers": [["Supplier", "Annual Spend ($)"], ["Alder Parts Holdings", 500],
                                  ["Birch Parts Holdings", 300], ["Cedar Parts Holdings", 100]]})
    out, _, _ = _expand(t, topo)
    assert _admitted(out) == {"Alder Parts Holdings", "Birch Parts Holdings", "Cedar Parts Holdings"}


def test_a_name_another_documents_tables_name_is_admitted_whichever_was_read_first(topo):
    t = _vendors([["Alder Parts Holdings", "Parts"], ["Birch Parts Holdings", "Parts"],
                  ["Cedar Parts Holdings", "Tools"]])
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    rels = {r.key: (r.from_, r.to) for r in topo.relationships}
    ctx = X._Ctx(others=lambda ty, n: 1 if n == "Cedar Parts Holdings" else 0, rels=rels)
    out = X.expand_table(t, det, prof, ctx)
    assert _admitted(out) == {"Cedar Parts Holdings"}
    why = {e["name"]: e["why"] for e in out["entities"].values()}
    assert why["Cedar Parts Holdings"] == "recurs"


def test_admission_asks_the_memory_only_about_names_it_has_not_already_admitted(topo):
    rows = [["Customer", "Stage Category", "ARR ($)"]]
    for i in range(120):
        rows.append((f"Customer {i:03d} Holdings", "Closed Won", 100 + i))
    (t,) = _tables({"Won": rows})
    asked = []
    out, _, _ = _expand(t, topo, known=lambda ty, n: asked.append(n) or False)
    adm = _admitted(out)
    assert adm and not set(asked) & adm


# ── I4: planning cost follows what changed ───────────────────────────────────────────────────

from tests.test_table_expand_e2e import _export, dd  # noqa: E402,F401


def test_the_subject_pass_reuses_a_plan_whose_inputs_have_not_changed(dd, monkeypatch):
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p, doc_id="pipeline")
    S_.wait_for_extraction(300)
    s = S_._store()
    calls = []
    real = X.plan_document
    monkeypatch.setattr(X, "plan_document", lambda *a, **k: calls.append(1) or real(*a, **k))
    S_._expanded_table_plan("pipeline", s, [], None)
    S_._expanded_table_plan("pipeline", s, [], None)
    S_._subject_pass_safe()
    assert len(calls) <= 1, len(calls)
    # a name the admission asked about becomes a node: the plan is computed again
    asked = [(t, n) for (q, t, n), a in s._cg_table_plans["pipeline"][1].items() if q == "k" and not a]
    assert asked, s._cg_table_plans["pipeline"][1]
    t0, n0_ = asked[0]
    s.append_event("entity", {"properties": {"name": n0_}}, entity_type=t0, entity_key=n0_)
    s.apply_incremental()
    n0 = len(calls)
    S_._expanded_table_plan("pipeline", s, [], None)
    assert len(calls) == n0 + 1


def test_a_name_index_answers_unknown_names_without_a_query(log):
    sid = _ent(log, "organization", "Acme Holdings")
    idx = F.name_index(log)
    calls = []
    log._conn.set_trace_callback(calls.append)
    try:
        assert F.find_entity_id(log, "organization", "acme holdings", idx) == sid
        assert all(F.find_entity_id(log, "organization", f"Nobody {i} Ltd", idx) is None for i in range(200))
    finally:
        log._conn.set_trace_callback(None)
    assert calls == []
    assert F.name_index(log) is idx                       # cached until the projection moves
    _ent(log, "organization", "Later Co")
    assert F.name_index(log) is not idx


# ── keyless identity across exports (found on the deal-flow build) ───────────────────────────

def test_keyless_rows_that_share_a_group_are_told_apart_by_their_content_not_their_order(topo):
    """A coverage list keyed by nothing (bankers under a firm): two exports list a firm's bankers in
    a different order — each banker keeps one identity, so collapsing across documents never pairs
    one banker's row with another's."""
    head = [["Banker", "Title", "Firm", "Coverage"]]
    a = [["Joan Pell", "Director", "Arden Advisory Group", "Software"],
         ["Rafe Tolle", "Associate", "Arden Advisory Group", "Retail"],
         ["Mia Sorn", "Director", "Birch Advisory Holdings", "Energy"]]
    (ta,) = _tables({"Export": head + a}, "c1.xlsx")
    (tb,) = _tables({"Export": head + [a[1], a[0], a[2]]}, "c2.xlsx")
    oa, _, _ = _expand(ta, topo)
    ob, _, _ = _expand(tb, topo)
    ida = {r["fields"].get("Banker"): r["identity"] for r in oa["records"]}
    idb = {r["fields"].get("Banker"): r["identity"] for r in ob["records"]}
    assert ida == idb and len(set(ida.values())) == 3


def test_a_newer_family_member_retires_all_keyless_records_of_the_same_layout(log):
    def rec(row, ident, v):
        return {"row": row, "identity": ident, "fields": {"n": row},
                "values": [{"column": "Amt", "measure": "amount", "value": v}]}
    R.write_records(log, {"doc_id": "old", "tables": [{"sql_name": "a", "signature": "sig1", "records": [
        rec(1, "rec:|vendor=a|2026#x1", 5), rec(2, "rec:|vendor=a|2026#x2", 7), rec(3, "rec:k1", 9)]}]})
    R.write_records(log, {"doc_id": "new", "tables": [{"sql_name": "a", "signature": "sig1", "records": [
        rec(1, "rec:|vendor=a|2026#x9", 50)]}]})
    log._obs_resolver = SimpleNamespace(family=lambda d: {"old": ("f", 1), "new": ("f", 2)}.get(d),
                                        version=lambda d, v: None)
    got = R.find_records(log, [])
    # the keyed record of the old export stands (the new one does not list it); its keyless rows
    # are replaced by the new export's
    assert sorted(r["values"][0]["value"] for r in got["records"]) == [9, 50]


@pytest.mark.parametrize("measure,want", [("enterprise_value:m", "enterprise_value"), ("revenue:000", "revenue"),
                                          ("arr:usd_k", "arr"), ("ebitda:eur_m", "ebitda"),
                                          ("revenue:software", "revenue:software"), ("arr", "arr"), (None, None)])
def test_a_qualifier_that_only_restates_the_unit_is_not_part_of_the_measure(measure, want):
    assert MS.unit_free(measure) == want


def test_a_units_heading_does_not_split_the_measure(topo):
    rows = [["Company", "EV Guidance ($M)", "EBITDA ($M)"]] + [
        [f"Target {chr(65 + i)} Holdings", 100 + i, 10 + i] for i in range(5)]
    (t,) = _tables({"Export": rows})
    out, spec, _ = _expand(t, topo)
    assert {m["measure"] for m in spec["measures"]} == {"enterprise_value", "ebitda"}
    assert all(":" not in o["measure"] for o in out["observations"])
    assert {o["scale"] for o in out["observations"]} == {"million"}


# ── fix round 2 ──────────────────────────────────────────────────────────────────────────────

def _srec(row, ident, stage, v):
    return {"row": row, "identity": ident, "fields": {"Stage": stage},
            "values": [{"column": "Amt", "measure": "amount", "value": v}]}


def _won_then_lost(log):
    R.write_records(log, {"doc_id": "old", "tables": [{"sql_name": "a", "signature": "s", "records": [
        _srec(1, "rec:d1", "Won", 100)]}]})
    R.write_records(log, {"doc_id": "new", "tables": [{"sql_name": "a", "signature": "s", "records": [
        _srec(1, "rec:d1", "Lost", 100)]}]})
    R.write_records(log, {"doc_id": "old2", "tables": [{"sql_name": "b", "signature": "s2", "records": [
        _srec(1, "rec:|a=x|2026", "Won", 7)]}]})
    R.write_records(log, {"doc_id": "new2", "tables": [{"sql_name": "b", "signature": "s2", "records": [
        _srec(1, "rec:|a=x|2026", "Lost", 7)]}]})
    fam = {"old": ("f", 1), "new": ("f", 2), "old2": ("g", 1), "new2": ("g", 2)}
    log._obs_resolver = SimpleNamespace(family=lambda x: fam.get(x), version=lambda a, b: None)


def test_a_filter_on_a_field_a_newer_export_changed_does_not_bring_back_the_old_reading(log):
    _won_then_lost(log)
    won = [{"field": "Stage", "equals": "Won"}]
    assert R.find_records(log, won)["count"] == 0
    agg = R.aggregate_records(log, won, measure="amount")
    assert agg["records"] == 0 and agg["groups"] == []
    lost = R.find_records(log, [{"field": "Stage", "equals": "Lost"}])
    assert sorted(r["source"]["doc_id"] for r in lost["records"]) == ["new", "new2"]


def test_a_filter_does_not_change_which_unrelated_document_an_identity_is_read_from(log):
    R.write_records(log, {"doc_id": "a", "tables": [{"sql_name": "t", "records": [_srec(1, "rec:d1", "Won", 1)]}]})
    R.write_records(log, {"doc_id": "b", "tables": [{"sql_name": "t", "records": [_srec(1, "rec:d1", "Lost", 1)]}]})
    log._obs_resolver = SimpleNamespace(family=lambda x: None, version=lambda a, b: None)
    assert R.find_records(log, [])["records"][0]["fields"]["Stage"] == "Lost"
    assert R.find_records(log, [{"field": "Stage", "equals": "Won"}])["count"] == 0


def _gate_probe(topo, sheet, rows, fix):
    (t,) = _tables({sheet: rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    good = dict(det, source="model", measures=[fix(dict(m)) for m in det["measures"]])
    return X.verify_spec(good, t, prof, det=det)


def test_a_sheet_scale_applies_to_money_columns_not_to_counts(topo):
    rows = [["Customer", "Revenue", "Headcount"]] + [[f"Client {chr(65 + i)} Holdings", 10 + i, 50 + i]
                                                     for i in range(8)]

    def right(m):
        m.update(scale=1_000_000, unit="USD") if m["column"] == "Revenue" else m.update(scale=1, unit=None)
        return m
    assert _gate_probe(topo, "Customers ($m)", rows, right) == []

    def wrong(m):
        m.update(scale=1, unit="USD") if m["column"] == "Revenue" else m.update(scale=1, unit=None)
        return m
    assert any("scale" in p for p in _gate_probe(topo, "Customers ($m)", rows, wrong))


def test_a_number_in_a_title_is_not_a_thousands_marker(topo):
    rows = [["Customer", "Revenue ($)"]] + [[f"Client {chr(65 + i)} Holdings", 100 + i] for i in range(8)]
    assert _gate_probe(topo, "Top 1000 accounts", rows, lambda m: dict(m, scale=1, unit="USD")) == []
    assert _gate_probe(topo, "Top 1000 accounts", rows, lambda m: dict(m, scale=1000, unit="USD"))


@pytest.mark.parametrize("sheet,want", [("Revenue ($000s)", 1000), ("In thousands", 1000), ("EUR '000", 1000),
                                        ("Sales (k)", 1000), ("Summary ($m)", 1_000_000), ("in millions", 1_000_000),
                                        ("Totals (mn)", 1_000_000), ("Valuation ($bn)", 1_000_000_000),
                                        ("Top 1000 accounts", 1), ("FY2000 review", 1), ("2,000 stores", 1)])
def test_scale_markers(sheet, want):
    assert X.stated_scale(sheet) == want


def test_the_cached_plan_is_not_changed_by_what_its_consumers_do(dd):
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p, doc_id="pipeline")
    S_.wait_for_extraction(300)
    s = S_._store()
    a = S_._expanded_table_plan("pipeline", s, [], None)
    assert a["entities"] and all(k.get("_extractor") == "table" for k in a["entities"])
    for k in a["entities"]:                       # what _gate / _identity_pass do to their input
        k.pop("_extractor", None)
        k.pop("_table", None)
        k["change"]["entity_key"] = "mutated"
    b = S_._expanded_table_plan("pipeline", s, [], None)
    assert all(k.get("_extractor") == "table" and k.get("_table") for k in b["entities"])
    assert not any(k["change"]["entity_key"] == "mutated" for k in b["entities"])


def test_rerunning_a_documents_extraction_keeps_its_table_findings_table_findings(dd):
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p, doc_id="pipeline")
    S_.wait_for_extraction(300)
    s = S_._store()
    seen = []
    real = S_._table_item
    S_._table_item = lambda k: seen.append(k.get("_extractor")) or real(k)
    try:
        r1 = S_._spotter_pass("pipeline")
        r2 = S_._spotter_pass("pipeline")
    finally:
        S_._table_item = real
    plan = S_._expanded_table_plan("pipeline", S_._store(), [], None)
    assert all(k.get("_extractor") == "table" and k.get("_table") for k in plan["entities"])


def test_redaction_drops_the_documents_cached_plan(log):
    log._cg_table_plans = {"d1": ("k", {}, {"entities": []}), "d2": ("k", {}, {})}
    _doc(log)
    log.redact_document("d1")
    assert set(log._cg_table_plans) == {"d2"}
