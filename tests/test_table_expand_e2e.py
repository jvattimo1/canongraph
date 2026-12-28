"""Graph 2.0 B3 end to end: a pipeline export dropped into a diligence memory becomes queryable
records with typed links and a few spine nodes — no opportunity nodes. Synthetic, invented names.

DELIBERATE-BREAK: `_write_table_figures` not called from the spotter pass ->
test_the_pipeline_export_is_queryable_by_partner_and_sector fails (no records)."""
import io
import os

import pytest

from canongraph import server as S
from canongraph import spotter as SP
from canongraph.tabular import records as R
from tests.autonomy_fixtures import FakeModel

RESELLERS = ["Northwind Resale", "Birchfield Resale", "Cedar Channel"]
SECTORS = ["Energy", "Retail", "Maritime"]
REASONS = ["Price", "No budget", "Competitor", "Timing"]
WORDS = ["Alder", "Birch", "Cedar", "Dunmore", "Elmwood", "Fairhaven", "Granite", "Harlow",
         "Ironbridge", "Juniper", "Kingsley", "Larkspur"]


def _acct(i):
    return f"{WORDS[i % 12]} Freight Holdings"


@pytest.fixture()
def dd(tmp_path, monkeypatch):
    stage = tmp_path / "docs"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_CONDUCTOR", "CG_TABLE_EXPAND"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(stage))
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    P.create_profile("dd", topology_src="topologies/diligence.yaml")
    P.set_active_profile("dd")
    S._reset_backend()
    yield S, stage
    S._reset_backend()
    SP._reset_for_tests()


def _export(path, n=36, bump=0):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Pipeline"
    ws.append(["Opportunity Name", "Partner", "Account", "Sector", "Stage Category", "Loss Reason",
               "ARR ($)", "Close Date", "Owner"])
    for i in range(n):
        won = i % 4 == 0
        ws.append([f"Opp {i:03d}", RESELLERS[i % 3], _acct(i),
                   SECTORS[i % 3 if i % 2 else (i + 1) % 3], "Closed Won" if won else "Closed Lost",
                   "" if won else REASONS[i % 4], 1000 * (i + 1) + bump,
                   f"2026-0{1 + i % 6}-1{i % 9}", ["Dana Reyes", "Marcus Hale"][i % 2]])
    wb.save(path)


def test_the_pipeline_export_is_queryable_by_partner_and_sector(dd):
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    res = S_.ingest_file(p)
    S_.wait_for_extraction(300)
    s = S_._store()
    # records, not nodes
    types = {r["entity_type"] for r in s.query("SELECT entity_type FROM entity")}
    assert "opportunity" not in types
    names = {r["n"] for r in s.query("SELECT json_extract(properties,'$.name') AS n FROM entity")}
    assert not any(n.startswith("Opp ") for n in names)
    assert "Dana Reyes" not in names and "Marcus Hale" not in names     # owners are links
    got = R.find_records(s, [{"role": "partner", "name": "Northwind Resale"},
                             {"field": "Sector", "equals": "Energy"}], limit=500)
    assert got["count"] > 0
    expect = {(i, REASONS[i % 4]) for i in range(36) if RESELLERS[i % 3] == "Northwind Resale"
              and SECTORS[i % 3 if i % 2 else (i + 1) % 3] == "Energy" and i % 4 != 0}
    reasons = sorted(ln["name"] for r in got["records"] for ln in r["links"]
                     if ln["role"] == "loss_reason")
    assert reasons == sorted(r for _i, r in expect)
    assert all(r["source"]["cell"].startswith("Pipeline!") for r in got["records"])
    agg = R.aggregate_records(s, [{"role": "partner", "name": "Cedar Channel"}], measure="arr",
                              group_by="field:Stage Category")
    want = sum(1000 * (i + 1) for i in range(36) if RESELLERS[i % 3] == "Cedar Channel")
    assert sum(g["sum"] for g in agg["groups"]) == want
    # a spine: the dataset, the resellers, and the accounts that WON
    assert {"Northwind Resale", "Birchfield Resale", "Cedar Channel"} <= names
    won = {_acct(i) for i in range(36) if i % 4 == 0}
    lost_only = {_acct(i) for i in range(36)} - won
    assert len(won & names) >= 2 and not lost_only & names     # the policy may hold one for review


def test_a_second_export_of_the_same_pipeline_is_the_same_records(dd):
    S_, stage = dd
    a, b = str(stage / "pipeline.xlsx"), str(stage / "pipeline_v2.xlsx")
    _export(a)
    S_.ingest_file(a)
    S_.wait_for_extraction(300)
    _export(b, bump=7)
    S_.ingest_file(b)
    S_.wait_for_extraction(300)
    s = S_._store()
    got = R.find_records(s, [], limit=1000)
    assert got["count"] == 36                       # one per identity, not 72
    both = R.find_records(s, [], limit=1000, collapse=False, include_superseded=True)
    assert both["count"] == 72


def test_one_invalid_fact_does_not_hold_the_rest_of_a_sweep_in_review(dd):
    """A segment filed without its owner is refused by the log; the tentative acceptances beside it
    in the same slice must still land (they used to stay pending: the one-at-a-time fallback cannot
    record a tentative acceptance)."""
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p)
    S_.wait_for_extraction(300)
    chunk = S_._store().query("SELECT chunk_id, doc_id FROM document_chunk LIMIT 1")[0]
    ev = [{"chunk_id": chunk["chunk_id"], "doc_id": chunk["doc_id"]}]

    def item(etype, key, props):
        return {"change": {"kind": "entity", "entity_type": etype, "entity_key": key,
                           "properties": props},
                "evidence": ev, "rationale": "t", "confidence": None, "score": None,
                "extra": {"signals": {"extractor": "table", "basis": "extracted",
                                      "ambiguous": False, "far": False, "name_like": True,
                                      "cell_cited": True,
                                      "table": {"table": "x", "cell": "A1"}}}}
    from canongraph.autonomy import activity as _act, engine as _auto
    with _act.scope(_act.extraction_group("t", S_._store().head_event_id())):
        S_._propose_batch("document_extraction", [item("business_unit", "North Unit",
                                                       {"name": "North Unit"}),
                                                  item("organization", "Quay Logistics Holdings",
                                                       {"name": "Quay Logistics Holdings"})])
        _auto.sweep_all(S_)
    names = {r["n"] for r in S_._store().query(
        "SELECT json_extract(properties,'$.name') AS n FROM entity")}
    assert "Quay Logistics Holdings" in names and "North Unit" not in names


def test_a_segment_is_a_node_with_its_owner_and_a_unit_of_edge(dd):
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p)
    S_.wait_for_extraction(300)
    chunk = S_._store().query("SELECT chunk_id, doc_id FROM document_chunk LIMIT 1")[0]
    plan = {"deferred_entities": [{
        "type": "business_unit", "name": "North Unit", "rel_keys": ["unit_of"], "cell_cited": True,
        "evidence": [{"chunk_id": chunk["chunk_id"], "doc_id": chunk["doc_id"]}],
        "table": {"table": "x", "title": "Pipeline", "cell": "A1"}}]}
    edges = []
    items = S_._deferred_entity_items(plan, "Northwind Resale", edges)
    from canongraph.autonomy import activity as _act, engine as _auto
    with _act.scope(_act.extraction_group("t", S_._store().head_event_id())):
        S_._propose_batch("document_extraction", items)
        _auto.sweep_all(S_)
    assert S_._write_segment_edges(edges) == 1
    assert S_._write_segment_edges(edges) == 0                      # idempotent
    s = S_._store()
    rows = s.query("SELECT r.rel_key, a.entity_type, json_extract(a.properties,'$.name') AS n, "
                   "json_extract(a.properties,'$.owner') AS o, json_extract(b.properties,'$.name') AS bn "
                   "FROM relationship r JOIN entity a ON a.entity_id=r.from_entity_id "
                   "JOIN entity b ON b.entity_id=r.to_entity_id WHERE r.rel_key='unit_of'")
    assert [(r["n"], r["o"], r["bn"]) for r in rows] == [("North Unit", "Northwind Resale",
                                                         "Northwind Resale")]


def test_a_persons_mapping_edit_changes_the_records_and_figures_on_refresh(dd):
    """The mapping in force drives the expansion: after a person edits it, a refresh reads the
    document's tables again under it (here: the ARR column is a different measure)."""
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    res = S_.ingest_file(p)
    S_.wait_for_extraction(300)
    s = S_._store()
    before = R.find_records(s, [], limit=5)["records"][0]["values"][0]["measure"]
    assert before == "arr"

    def table_measures():
        return {r["m"] for r in S_._store().query(
            "SELECT measure_raw AS m FROM observation WHERE extractor LIKE 'table@expand%'")}
    had = table_measures()
    from canongraph.tabular import expand as X, mapspec as MS, model_map as MM, profile as P
    doc_id = s.query("SELECT doc_id FROM document LIMIT 1")[0]["doc_id"]
    (t,) = X.load_payload_tables(s, doc_id)
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], S_._topo())
    spec = dict(det)
    spec["measures"] = [dict(m, measure="bookings") for m in det["measures"]]
    with s.write_lock():
        MM.record_person_edit(s, det["signature"], spec, doc_ids=[doc_id])
    S_._refresh_table_figures(doc_id)
    s = S_._store()
    after = R.find_records(s, [], limit=5)["records"][0]["values"][0]["measure"]
    assert after == "bookings"
    # fix round 1 (I1): the old mapping's figures do not stay live beside the new ones
    if "arr" in had:
        assert "arr" not in table_measures() and "bookings" in table_measures()


def test_a_new_version_without_tables_retires_the_old_versions_records(dd):
    """Graph 2.0 B3 fix round 1 (I7): the export re-saved as a document the reader cannot read
    tables from leaves no records of the old version standing under its doc_id."""
    S_, stage = dd
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p, doc_id="pipeline")
    S_.wait_for_extraction(300)
    assert R.find_records(S_._store(), [], limit=1000)["count"] == 36
    q = stage / "pipeline.txt"
    q.write_text("Pipeline review\n\nThe pipeline was reviewed with the sales team in March.\n")
    S_.ingest_file(str(q), doc_id="pipeline")
    S_.wait_for_extraction(300)
    s = S_._store()
    assert len(s.document_versions("pipeline")) >= 2
    assert R.find_records(s, [], limit=1000)["count"] == 0
    assert not s.query("SELECT 1 FROM observation WHERE doc_id='pipeline' AND extractor LIKE 'table@expand%'")


@pytest.fixture()
def dealflow(tmp_path, monkeypatch):
    """A deal-flow memory: the universal schema WITH the sales pack (an `opportunity` row type),
    and no CG_TABLE_EXPAND in the environment."""
    import yaml
    from canongraph import packs
    from canongraph.topology import Topology, load_topology
    stage = tmp_path / "docs"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_CONDUCTOR", "CG_TABLE_EXPAND"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(stage))
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    spec, _a, _b = packs.enabled_spec(load_topology("topologies/universal.yaml"), "sales")
    (tmp_path / "deals.yaml").write_text(yaml.safe_dump(spec))
    from canongraph import profile as P
    P.create_profile("df", topology_src=str(tmp_path / "deals.yaml"))
    P.set_active_profile("df")
    S._reset_backend()
    yield S, stage
    S._reset_backend()
    SP._reset_for_tests()


def test_a_deal_flow_schema_files_export_rows_as_records_without_the_env(dealflow):
    S_, stage = dealflow
    assert "opportunity" in {e.key for e in S_._topo().entities}
    assert S_._table_expansion_on() is True
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S_.ingest_file(p)
    S_.wait_for_extraction(300)
    s = S_._store()
    types = {r["entity_type"] for r in s.query("SELECT entity_type FROM entity")}
    assert "opportunity" not in types                       # rows are records, not nodes
    assert R.find_records(s, [], limit=1000)["count"] == 36
    from canongraph import querytool as Q
    out = Q.run(s, {"source": "records", "where": [{"field": "Partner", "op": "=", "value": "Cedar Channel"}],
                    "group_by": ["Stage Category"], "agg": ["count", "sum:ARR ($)"]})
    want = sum(1000 * (i + 1) for i in range(36) if RESELLERS[i % 3] == "Cedar Channel")
    assert sum(r["sum_arr"] for r in out["rows"]) == want and sum(r["count"] for r in out["rows"]) == 12
    assert Q.describe(s, expansion_on=True)["records"]["tables"][0]["rows"] == 36
