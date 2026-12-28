"""G1: the table-admission cap is per type, set by the topology (`spine.admit_cap`).

A TSA schedule lists 100+ services; with the global cap of 60 a `tsa_service` column is a "dataset"
and admits nothing. A topology can raise the cap for that one type, and no other type changes.
Synthetic names only.
"""
from canongraph import spine
from canongraph.tabular import expand as X
from canongraph.tabular import mapspec as MS
from canongraph.tabular import records as R
from canongraph.topology import Topology

TOPO = {
    "vertical": "carve_test",
    "spine": {"types": ["organization", "tsa_service"], "admit_cap": {"tsa_service": 200}},
    "entities": [{"key": "organization", "label": "Organization", "description": "x",
                  "properties": ["name"], "resolution_keys": ["name"]},
                 {"key": "tsa_service", "label": "TsaService", "description": "x",
                  "properties": ["name"], "resolution_keys": ["name"]}],
    "relationships": [],
}


def _cands(n):
    return {f"svc {i}": {"name": f"Service {i}", "rows": [i, i + 1000], "sum": 0.0, "figs": []}
            for i in range(n)}


def _admit(etype, n, caps):
    ctx = X._Ctx(caps=caps)
    tab = type("T", (), {"spec": {"admission": {"all": True}}})()
    out = {"entities": {}}
    return X._admit(tab, ctx, etype, _cands(n), out, 0)


def test_default_cap_is_the_global_one():
    assert spine.admit_cap(None, "organization") == MS.ADMISSION_ALL_MAX == R.LINK_COLUMN_MAX


def test_topology_declares_a_per_type_cap():
    topo = Topology.model_validate(TOPO)
    assert spine.admit_cap(topo, "tsa_service") == 200
    assert spine.admit_cap(topo, "organization") == 60
    assert spine.spec_for(topo).cap("tsa_service") == 200


def test_expansion_admits_a_long_schedule_only_for_the_capped_type():
    assert len(_admit("tsa_service", 100, {})) == 0
    assert len(_admit("tsa_service", 100, {"tsa_service": 200})) == 100
    assert len(_admit("tsa_service", 250, {"tsa_service": 200})) == 0      # past the cap
    # another type is not raised by it
    assert len(_admit("organization", 100, {"tsa_service": 200})) == 0


def test_linked_names_honours_the_cap(tmp_path):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    st = SqliteLogStore(str(tmp_path / "g.sqlite"), resolution={"tsa_service": ["name"]},
                        entity_types=["tsa_service"])
    st.init_schema()
    recs = [{"row": i + 1, "identity": f"rec:s:{i}", "fields": {"Service": f"Service {i}"},
             "links": [{"role": "service", "type": "tsa_service", "name": f"Service {i}",
                        "column": "Service"}]} for i in range(100)]
    with st.write_lock():
        R.write_records(st, {"doc_id": "a.md", "extractor": "table",
                             "tables": [{"sql_name": "xt_s", "records": recs}]})
    assert ("tsa_service", "service 5") not in R.linked_names(st)
    got = R.linked_names(st, caps={"tsa_service": 200})
    assert ("tsa_service", "service 5") in got
