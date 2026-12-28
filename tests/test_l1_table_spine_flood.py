"""Graph 2.0 L1 fix: tables must not flood the spine.

On the real data room the table-links backfill admitted ~3,700 organizations through the records
door (two RECORDS link to it) with almost no edges: in a 222k-row workbook every cell value recurs.
The table door is now: an entity enters the spine from tables only when it carries a figure, when
a typed spine relation drawn from its records joins it to an admitted node (an edge, with the cell
cited), or when the tables of at least two DOCUMENTS (families) name it — and a column naming more
than `records.LINK_COLUMN_MAX` distinct things (an analytics dump, a whitespace grid, a customer
master) is a dataset: its links stay queryable records and admit nothing. Synthetic, invented names.

DELIBERATE-BREAK (each applied, seen to fail, reverted):
  * `records.LINK_COLUMN_MAX` unbounded -> test_a_huge_table_admits_almost_nothing fails.
  * the table door counting any 2 (not document families) -> the one-document, two-document and
    pipeline tests fail.
  * the table door admitting persons -> test_a_person_listed_in_every_export_is_not_a_node_by_records fails.
  * `_admit` filing `recurs` (or `known` for a thing that is not yet a node) from a dataset column
    -> test_the_expansion_files_no_recurrence_from_a_huge_column fails (and so does
    test_table_expand.py::test_a_known_entity_is_admitted_whatever_its_rank when `known` ignores
    `node`).
"""
import pytest

from canongraph import spine
from canongraph import server as S_
from canongraph import spotter as SP
from canongraph.tabular import records as R
from tests.autonomy_fixtures import FakeModel


@pytest.fixture()
def dili(tmp_path, monkeypatch):
    stage = tmp_path / "docs"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTONOMY", "CG_SPOTTER_ACCEPT_MIN", "CG_CONDUCTOR",
              "CG_SPINE_ADMISSION", "CG_FAMILIES", "CG_TABLE_EXPAND", "CG_TABLE_BACKFILL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(stage))
    SP._reset_for_tests()
    FakeModel.conf, FakeModel.rels = 0.99, []
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    P.create_profile("dd", topology_src="topologies/diligence.yaml")
    P.set_active_profile("dd")
    S_._reset_backend()
    yield S_, stage
    S_._reset_backend()
    SP._reset_for_tests()


def _cust(i):
    w = ["Alder", "Birch", "Cedar", "Dunmore", "Elmwood", "Fairhaven", "Granite", "Harlow"]
    return f"{w[i % 8]} {w[(i // 8) % 8]} Shipping {i // 64:03d}"


def _dump(doc, n_rows, n_cust, start=0, extra=()):
    """A revenue dump: one record per (customer, month, product) — `n_cust` distinct customers."""
    recs = [{"row": i + 1, "identity": f"rec:{doc}:{i}",
             "fields": {"Customer": _cust(start + i % n_cust), "Amount": i},
             "links": [{"role": "customer", "rel": "customer_of", "type": "organization",
                        "name": _cust(start + i % n_cust), "column": "Customer"}]}
            for i in range(n_rows)]
    for j, (name, role, etype) in enumerate(extra):
        recs.append({"row": n_rows + j + 1, "identity": f"rec:{doc}:x{j}", "fields": {"N": name},
                     "links": [{"role": role, "type": etype, "name": name, "column": role.title()}]})
    return {"doc_id": doc, "extractor": "table", "tables": [{"sql_name": "xt_dump", "records": recs}]}


def _small(doc, names, role="partner", etype="organization", column="Partner"):
    return {"doc_id": doc, "extractor": "table", "tables": [{"sql_name": "xt_list", "records": [
        {"row": i + 1, "identity": f"rec:{doc}:{i}", "fields": {column: n},
         "links": [{"role": role, "type": etype, "name": n, "column": column}]}
        for i, n in enumerate(names)]}]}


def _entities(S, names, etype="organization"):
    S.ingest([{"kind": "entity", "entity_type": etype, "entity_key": n,
               "payload": {"properties": {"name": n}}} for n in names])


def _eid(S, name, etype="organization"):
    return S._store().find_endpoint_id(etype, name)


def _same(S):
    a, b = spine.admission(S._store()), spine.compute(S._store())
    assert a.doors == b.doors


def test_a_huge_table_admits_almost_nothing(dili, monkeypatch):
    """A 50,000-row dump across two documents (1,000 customers each, overlapping) names every
    customer dozens of times in two documents; the memory already holds 300 of them as entities.
    None of them is a node by the table door: the column is a dataset."""
    S, _stage = dili
    S.ingest_document("dump_a.md", "Revenue dump, part A.", source="dump_a.md")
    S.ingest_document("dump_b.md", "Revenue dump, part B.", source="dump_b.md")
    _entities(S, [_cust(i) for i in range(0, 1500, 5)])
    st = S._store()
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: set())
    assert R.supported(st)
    with st.write_lock():
        R.write_records(st, _dump("dump_a.md", 25000, 1000))
        R.write_records(st, _dump("dump_b.md", 25000, 1000, start=500))
    spine.reset(st)
    a = spine.admission(st)
    by_records = [e for e, d in a.doors.items() if d == "records"]
    assert len(by_records) <= 5, len(by_records)
    assert a.stats["nodes"] <= 10, a.stats
    # the records stay queryable
    got = R.find_records(st, [{"role": "customer", "name": _cust(600)}], limit=200)
    assert got["count"] > 0
    _same(S)


def test_a_short_list_in_two_documents_admits_by_the_records_door(dili, monkeypatch):
    S, _stage = dili
    for d in ("a.md", "b.md"):
        S.ingest_document(d, f"Partner list {d}.", source=d)
    _entities(S, ["Cortland Freight", "Meridian Freight"])
    st = S._store()
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: set())
    with st.write_lock():
        R.write_records(st, _small("a.md", ["Cortland Freight", "Meridian Freight"]))
        R.write_records(st, _small("b.md", ["Cortland Freight"]))
    spine.reset(st)
    a = spine.admission(st)
    assert a.door(_eid(S, "Cortland Freight")) == "records"
    assert not a.is_node(_eid(S, "Meridian Freight"))
    _same(S)


def test_one_document_listing_a_name_twice_is_a_mention(dili, monkeypatch):
    S, _stage = dili
    S.ingest_document("a.md", "Partner list.", source="a.md")
    _entities(S, ["Cortland Freight"])
    st = S._store()
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: set())
    with st.write_lock():
        R.write_records(st, _small("a.md", ["Cortland Freight"] * 6))
    spine.reset(st)
    assert not spine.admission(st).is_node(_eid(S, "Cortland Freight"))
    _same(S)


def test_a_person_listed_in_every_export_is_not_a_node_by_records(dili, monkeypatch):
    S, _stage = dili
    for d in ("a.md", "b.md", "c.md"):
        S.ingest_document(d, f"Export {d}.", source=d)
    _entities(S, ["Dana Reyes"], etype="person")
    st = S._store()
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: set())
    with st.write_lock():
        for d in ("a.md", "b.md", "c.md"):
            R.write_records(st, _small(d, ["Dana Reyes"] * 3, role="owner", etype="person",
                                       column="Owner"))
    spine.reset(st)
    assert not spine.admission(st).is_node(_eid(S, "Dana Reyes", "person"))


def test_the_expansion_files_no_recurrence_from_a_huge_column():
    """The expansion's own candidate filing: a dump's customer column names 2,000 customers that
    another document's tables also name; it files the top of the list by size, not all of them."""
    from canongraph.tabular import expand as X, mapspec as MS, profile as P
    from canongraph.topology import load_topology
    from tests.test_table_expand import _tables
    topo = load_topology("topologies/diligence.yaml")
    rows = [["Invoice", "Customer", "Product", "Month", "Amount ($)"]]
    for i in range(50000):
        rows.append([f"INV-{i:06d}", _cust(i % 2000), ["Atlas", "Beacon", "Compass"][i % 3],
                     f"2026-{1 + i % 12:02d}", 100 + (i * 37) % 900])
    (t,) = _tables({"Revenue": rows})
    prof = P.profile_table(t)
    det = MS.build_spec(prof, t["rows"], topo)
    spec, _why = X.choose_spec(det, {}, t, prof)
    rels = {r.key: (r.from_, r.to) for r in topo.relationships}
    ctx = X._Ctx(others=lambda ty, n: 1, rels=rels)
    out = X.expand_table(t, spec, prof, ctx)
    assert len(out["records"]) == 50000                     # every row is a queryable record
    admitted = [e for e in out["entities"].values() if e.get("admitted")]
    assert len(admitted) <= X.TOP_N_DEFAULT + 5, len(admitted)
    assert not [e for e in admitted if e["why"] == "recurs"]
    # nor because the memory already holds them: a finding filed from a dump is a SIGHTING of the
    # memory's own finding in another document, and two documents admit by recurrence (on the
    # real room: 820 existing organizations became nodes that way)
    ctx = X._Ctx(known=lambda ty, n: True, rels=rels)
    out = X.expand_table(t, spec, prof, ctx)
    admitted = [e for e in out["entities"].values() if e.get("admitted")]
    assert len(admitted) <= X.TOP_N_DEFAULT + 5, len(admitted)
    assert not [e for e in admitted if e["why"] == "known"]
    # ... unless it is ALREADY a node: its rows join a node and nothing enters the spine
    ctx = X._Ctx(known=lambda ty, n: True, node=lambda ty, n: n == _cust(1234), rels=rels)
    out = X.expand_table(t, spec, prof, ctx)
    known = {e["name"] for e in out["entities"].values() if e.get("admitted") and e["why"] == "known"}
    assert known == {_cust(1234)}, known


def test_a_pipeline_admits_won_customers_with_edges(dili):
    """A pipeline export with a confirmed subject: the accounts that WON are nodes with a cited
    customer_of edge to the subject — no won account is a lone node; the lost ones stay links."""
    from canongraph import subject_links as SL
    from tests.test_table_expand_e2e import _export, _acct
    S, stage = dili
    S.ingest_document("about.md", "Quay Analytics sells vessel tracking to freight companies.",
                      source="about.md")
    _entities(S, ["Quay Analytics"])
    p = str(stage / "Quay Analytics pipeline.xlsx")
    _export(p)
    S.ingest_file(p)
    S.wait_for_extraction(300)
    SL.confirm(S, "Quay Analytics", [], "joe")
    S._subject_refresh()                        # the subject pass (the backfill runs it too)
    st = S._store()
    a = spine.admission(st)
    subj = _eid(S, "Quay Analytics")
    won = {_acct(i) for i in range(36) if i % 4 == 0}
    lost_only = {_acct(i) for i in range(36)} - won
    nodes = {n for n in won if a.is_node(_eid(S, n))}
    assert len(nodes) >= 2, nodes
    for n in nodes:
        eid = _eid(S, n)
        rels = st.query("SELECT rel_key, to_entity_id FROM relationship WHERE from_entity_id = %s "
                        "AND demoted = 0", (eid,))
        assert any(r["rel_key"] == "customer_of" and r["to_entity_id"] == subj for r in rels), (n, rels)
    assert not [n for n in lost_only if _eid(S, n) and a.is_node(_eid(S, n))]
    # the resellers (one document, no figure) are nodes through their cited partner_of edges
    for n in ("Northwind Resale", "Birchfield Resale", "Cedar Channel"):
        eid = _eid(S, n)
        assert a.is_node(eid) and a.door(eid) != "records", (n, a.door(eid))
        assert any(a.edge_ok(r["rel_key"], eid, r["to_entity_id"]) for r in st.query(
            "SELECT rel_key, to_entity_id FROM relationship WHERE from_entity_id = %s", (eid,)))
