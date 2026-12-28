"""cg46 rowobs — a table's figures become cited observations on the row's node, even when two lines
of the table name the same thing (a TSA schedule listing one service twice): each line keeps its own
observation and citation, the lines are SIBLING parts (never superseding or conflicting with each
other), and a sum over observations counts each line once. Fictional names and figures only.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted — see rowobs-report.md):
  * drop the `siblings` rule in observations/store._dominates
        -> test_parts_of_one_source_are_siblings_not_rereadings
  * restore the old "names must be unique" guard in expand._row_figures
        -> test_a_schedule_naming_a_service_twice_keeps_both_lines
  * drop the readings filter in conflicts/records.conflicting_rows
        -> test_parts_are_one_reading_and_never_a_conflict_among_themselves
"""
import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.conflicts import records as CR
from canongraph.observations import service as OS
from canongraph.observations import store as OT
from canongraph.tabular import expand as X
from canongraph.tabular import mapspec as MS
from canongraph.tabular import profile as P
from canongraph.topology import load_topology
from tests.test_table_expand import _tables

HEAD = ["Service ID", "Service Name", "Function", "Provider", "Duration (months)",
        "Monthly Fee (k$)", "One-time (k$)"]
# (name, function, duration, fee, one-time) — "Ledger Hosting" and "Payroll Run" have two lines
LINES = [
    ("Ledger Hosting", "Finance", 12, 10.5, 2.0),
    ("Ledger Hosting", "Finance", 6, 4.25, 0.0),
    ("Payroll Run", "HR", 9, 7.0, 1.5),
    ("Payroll Run", "HR", 9, 3.0, 0.5),
    ("Service Desk Cover", "IT", 18, 20.0, 5.0),
    ("Network Operations", "IT", 12, 8.75, 0.0),
    ("Procurement Desk", "Procurement", 6, 2.5, 1.0),
    ("Warehouse Scheduling", "Supply", 3, 1.25, 0.25),
]


@pytest.fixture(scope="module")
def co():
    return load_topology("topologies/carve_out.yaml")


def _schedule(lines=LINES, extra=()):
    rows = [HEAD] + [[f"TSA-{i:03d}", n, f, "Parent Group", d, fee, one]
                     for i, (n, f, d, fee, one) in enumerate(lines, 1)]
    rows += [list(r) for r in extra]
    (t,) = _tables({"TSA Schedule": rows})
    return t


def _expand(t, topo):
    prof = P.profile_table(t)
    spec = MS.build_spec(prof, t["rows"], topo)
    from canongraph.spine import admit_caps
    ctx = X._Ctx(caps=admit_caps(topo))
    return spec, X.expand_table(t, spec, prof, ctx)


# ── the expansion ────────────────────────────────────────────────────────────────────────────

def test_a_schedule_naming_a_service_twice_keeps_both_lines(co):
    spec, ex = _expand(_schedule(), co)
    assert X.own_column(X.Tab(_schedule(), spec, P.profile_table(_schedule()))) == 1
    fees = [o for o in ex["observations"] if o["measure"] == "tsa_monthly_fee"]
    assert len(fees) == len(LINES)                              # one per LINE, not per node
    assert sum(o["value"] for o in fees) == pytest.approx(sum(x[3] for x in LINES))
    assert {o["scale"] for o in fees} == {"thousand"}
    by = {}
    for o in fees:
        by.setdefault(o["subject"][1], []).append(o)
    assert sorted(o["value"] for o in by["Ledger Hosting"]) == [4.25, 10.5]
    # the repeated service's lines are PARTS, each citing its own row; a single line is whole
    assert all(o.get("part") for o in by["Ledger Hosting"] + by["Payroll Run"])
    assert len({o["cell"] for o in by["Ledger Hosting"]}) == 2
    assert len({o["part"] for o in by["Ledger Hosting"]}) == 2
    assert not by["Service Desk Cover"][0].get("part")
    dur = [o for o in ex["observations"] if o["measure"] == "tsa_duration_months"]
    one = [o for o in ex["observations"] if o["measure"] == "one_time_separation_cost"]
    assert len(dur) == len(one) == len(LINES)


def test_a_repeating_link_column_is_still_the_records_own_figures(co):
    """An account on several deals is not a line OF the account: no figures for it (unchanged)."""
    head = ["Deal", "Account", "ARR ($)"]
    rows = [head] + [[f"Deal {i}", ["Alder Freight", "Birch Mills"][i % 2], 100 + i]
                     for i in range(10)]
    (t,) = _tables({"Pipeline": rows})
    topo = load_topology("topologies/diligence.yaml")
    _spec, ex = _expand(t, topo)
    assert not [o for o in ex["observations"] if o["subject"][1] in ("Alder Freight", "Birch Mills")]


@pytest.mark.parametrize("cell,want", [
    ("Ledger Hosting", "Ledger Hosting"),
    ("Ledger Reconciliation, Master Data, and Inventory Controls Knowledge Transfer Support",
     "Ledger Reconciliation, Master Data, and Inventory Controls Knowledge Transfer Support"),
    ("Billing, Rebates & Harbour Ledger Services Support harbour rebates, deduction "
     "management, financial controls and other related commercial processes across regions.",
     "Billing, Rebates & Harbour Ledger Services Support"),
    ("support for the ledger", None),
    ("Total", None),
])
def test_a_record_columns_own_names(cell, want):
    assert X.record_name(cell, "tsa_service") == want


def test_long_and_run_on_service_names_are_still_nodes_with_figures(co):
    long_ = "Ledger Reconciliation, Master Data, and Inventory Controls Knowledge Transfer Support"
    runon = ("Billing, Rebates & Harbour Ledger Services Support harbour rebates, deduction "
             "management, financial controls and other related commercial processes across regions.")
    extra = [["TSA-901", long_, "Finance", "Parent Group", 6, 1.5, 0],
             ["TSA-902", runon, "Finance", "Parent Group", 6, 12.5, 0]]
    _spec, ex = _expand(_schedule(extra=extra), co)
    fees = [o for o in ex["observations"] if o["measure"] == "tsa_monthly_fee"]
    assert len(fees) == len(LINES) + 2
    names = {o["subject"][1] for o in fees}
    assert long_ in names and "Billing, Rebates & Harbour Ledger Services Support" in names


# ── the store: parts are siblings ────────────────────────────────────────────────────────────

@pytest.fixture()
def log(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"tsa_service": ["name"]},
                       entity_types=["tsa_service"])
    s.init_schema()
    yield s
    s.close()


def _svc(log, name):
    log.append_event("entity", {"properties": {"name": name}}, entity_type="tsa_service",
                     entity_key=name)
    log.apply_incremental()
    return log.query("SELECT entity_id FROM entity WHERE json_extract(properties, '$.name')=?",
                     (name,))[0]["entity_id"]


def _fee(log, sid, value, cell, part=None, doc="sched.xlsx", vid="v1", measure="TSA monthly fee",
         extractor="table@expand1"):
    src = {"doc_id": doc, "cell": cell, "document_version_id": vid}
    kw = {"part": part} if part else {}
    return OS.record_observation(log, sid, measure, "2026-09", "actual", value, source=src,
                                 unit="USD", scale="thousand", extractor=extractor, **kw)


def _live(log, sid, **kw):
    return sorted(o["value"] for o in OS.observations(log, sid, **kw)["observations"])


def test_parts_of_one_source_are_siblings_not_rereadings(log):
    sid = _svc(log, "Ledger Hosting")
    _fee(log, sid, 10.5, "S!F2", part="t|S!B2")
    _fee(log, sid, 4.25, "S!F3", part="t|S!B3")
    assert _live(log, sid) == [4.25, 10.5]                      # both lines stand
    # without parts, two values from one reading: the later replaces the earlier (unchanged)
    other = _svc(log, "Payroll Run")
    _fee(log, other, 7.0, "S!F4")
    _fee(log, other, 3.0, "S!F5")
    assert _live(log, other) == [3.0]


def test_parts_are_one_reading_and_never_a_conflict_among_themselves(log):
    sid = _svc(log, "Ledger Hosting")
    _fee(log, sid, 10.5, "S!F2", part="t|S!B2")
    _fee(log, sid, 4.25, "S!F3", part="t|S!B3")
    assert CR.conflicting_rows(log) == {}
    slot = OS.observation_at(log, sid, "tsa_monthly_fee", "2026-09")["slots"][0]
    assert not slot["conflict"] and slot["value"] == pytest.approx(14.75) and slot["parts"] == 2
    # a duration is not additive: two different lines give no single value, and no conflict
    _fee(log, sid, 12, "S!E2", part="t|S!B2", measure="TSA duration")
    _fee(log, sid, 6, "S!E3", part="t|S!B3", measure="TSA duration")
    d = OS.observation_at(log, sid, "tsa_duration_months", "2026-09")["slots"][0]
    assert not d["conflict"] and "value" not in d
    assert CR.conflicting_rows(log) == {}


def test_another_source_disagreeing_with_the_lines_total_is_a_conflict(log):
    sid = _svc(log, "Ledger Hosting")
    _fee(log, sid, 10.5, "S!F2", part="t|S!B2")
    _fee(log, sid, 4.25, "S!F3", part="t|S!B3")
    _fee(log, sid, 14.75, "S!F9", doc="memo.xlsx")             # agrees with the lines' total
    assert CR.conflicting_rows(log) == {}
    _fee(log, sid, 20.0, "S!F9", doc="deck.xlsx")              # disagrees
    got = CR.conflicting_rows(log)
    assert len(got) == 1 and len(next(iter(got.values()))) == 4


def test_a_newer_version_retires_every_line_of_the_older_one(log):
    log._obs_resolver = type("R", (), {"family": staticmethod(lambda d: None),
                                       "version": staticmethod(lambda d, v: {"v1": 1, "v2": 2}[v])})()
    sid = _svc(log, "Ledger Hosting")
    _fee(log, sid, 10.5, "S!F2", part="t|S!B2", vid="v1")
    _fee(log, sid, 4.25, "S!F3", part="t|S!B3", vid="v1")
    _fee(log, sid, 11.0, "S!F2", part="t|S!B2", vid="v2")
    _fee(log, sid, 4.0, "S!F3", part="t|S!B3", vid="v2")
    assert _live(log, sid) == [4.0, 11.0]
    assert _live(log, sid, include_history=True) == [4.0, 4.25, 10.5, 11.0]


def test_parts_replay_equals_incremental_and_rerun_is_idempotent(log):
    sid = _svc(log, "Ledger Hosting")
    _fee(log, sid, 10.5, "S!F2", part="t|S!B2")
    _fee(log, sid, 4.25, "S!F3", part="t|S!B3")
    _fee(log, sid, 4.25, "S!F3", part="t|S!B3")               # the same line again: one row
    inc = OT.dump(log._conn)
    assert len(inc) == 2
    log.replay()
    assert OT.dump(log._conn) == inc


def test_ids_without_a_part_are_unchanged():
    p = {"subject_id": "s", "measure": "m", "period": "FY25", "basis": "actual", "value": 1.0,
         "source": {"doc_id": "d", "cell": "S!A1"}}
    assert OT.obs_id(p) == OT.obs_id(dict(p, part=None))
    assert OT.obs_id(p) != OT.obs_id(dict(p, part="t|S!A1"))


def test_the_query_tool_sums_every_line_once(log):
    from canongraph import querytool as Q
    a, b = _svc(log, "Ledger Hosting"), _svc(log, "Service Desk Cover")
    _fee(log, a, 10.5, "S!F2", part="t|S!B2")
    _fee(log, a, 4.25, "S!F3", part="t|S!B3")
    _fee(log, b, 20.0, "S!F4")
    res = Q.run(log, {"source": "observations", "where": [{"field": "measure", "op": "=",
                                                           "value": "tsa_monthly_fee"}],
                      "agg": ["count", {"fn": "sum", "field": "value", "as": "total"}]})
    row = res["rows"][0]
    assert row["count"] == 3 and row["total"] == pytest.approx(34.75)
    rows = Q.run(log, {"source": "observations", "select": ["subject", "value", "conflict", "part"],
                       "limit": 10})["rows"]
    assert not any(r["conflict"] for r in rows)
