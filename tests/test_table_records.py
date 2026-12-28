"""Graph 2.0 B3 — table records: the event, the projection, the reads. Every name is invented.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `_drop_doc` not called in `apply` -> test_a_newer_event_replaces_the_documents_records fails.
  * `reset` not clearing the three tables -> test_replay_equals_incremental fails.
  * the redaction DELETE for kind 'table_records' removed -> test_redaction_removes_the_records fails.
  * `_live_ids` never retiring anything -> test_a_newer_family_member_supersedes fails.
"""
from types import SimpleNamespace

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.tabular import records as R


@pytest.fixture()
def log(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"])
    s.init_schema()
    yield s
    s.close()


def _rec(row, key, partner, sector, stage, reason, arr, period="2026-03"):
    return {"row": row, "src_row": row + 2, "cell": f"Deals!A{row + 2}", "key": key,
            "identity": f"rec:{key.casefold()}", "period": period, "span": [row * 10, row * 10 + 9],
            "fields": {"Opportunity": key, "Sector": sector, "Stage": stage,
                       "Loss Reason": reason, "ARR": arr},
            "links": [{"role": "partner", "rel": None, "type": "organization", "name": partner,
                       "column": "Partner"},
                      {"role": "stage", "rel": None, "type": "category", "name": stage,
                       "column": "Stage"},
                      {"role": "loss_reason", "rel": None, "type": "category", "name": reason,
                       "column": "Loss Reason"}] if reason else
                     [{"role": "partner", "rel": None, "type": "organization", "name": partner,
                       "column": "Partner"}],
            "values": [{"column": "ARR", "measure": "arr", "value": arr, "unit": "USD",
                        "scale": None}]}


def _payload(doc="d1", recs=None, dvid="v1"):
    recs = recs if recs is not None else [
        _rec(1, "Harbor expansion", "Northwind Resale", "Energy", "Closed Lost", "Price", 100),
        _rec(2, "Harbor renewal", "Northwind Resale", "Energy", "Closed Won", None, 250),
        _rec(3, "Quay pilot", "Northwind Resale", "Retail", "Closed Lost", "No budget", 40),
        _rec(4, "Dock upgrade", "Birchfield Resale", "Energy", "Closed Lost", "Competitor", 70)]
    return {"doc_id": doc, "document_version_id": dvid, "source": "x.xlsx", "extractor": "t@1",
            "tables": [{"sql_name": "xt_deals", "sheet": "Deals", "signature": "s1",
                        "records": recs}]}


def _write(log, payload):
    R.write_records(log, payload)


def test_filter_by_partner_and_sector_returns_the_loss_reasons(log):
    _write(log, _payload())
    got = R.find_records(log, [{"role": "partner", "name": "northwind resale"},
                               {"field": "Sector", "equals": "Energy"}])
    assert got["count"] == 2
    reasons = sorted(ln["name"] for r in got["records"] for ln in r["links"]
                     if ln["role"] == "loss_reason")
    assert reasons == ["Price"]                      # the won deal has no loss reason
    lost = R.find_records(log, [{"role": "loss_reason", "name": ["Price", "Competitor"]}])
    assert {r["key"] for r in lost["records"]} == {"Harbor expansion", "Dock upgrade"}
    # every record carries its citation
    assert all(r["source"]["cell"].startswith("Deals!") for r in got["records"])


def test_aggregate_is_an_exact_sum_by_a_link_role(log):
    _write(log, _payload())
    agg = R.aggregate_records(log, [{"field": "Sector", "equals": "Energy"}], measure="arr",
                              group_by="partner")
    by = {g["group"]: g for g in agg["groups"]}
    assert by["Northwind Resale"]["sum"] == 350 and by["Northwind Resale"]["count"] == 2
    assert by["Birchfield Resale"]["sum"] == 70
    agg2 = R.aggregate_records(log, [], measure="arr", group_by="field:Stage")
    assert {g["group"]: g["sum"] for g in agg2["groups"]}["Closed Lost"] == 210


def test_a_newer_event_replaces_the_documents_records(log):
    _write(log, _payload())
    _write(log, _payload(recs=[_rec(1, "Harbor expansion", "Northwind Resale", "Energy",
                                    "Closed Won", None, 120)], dvid="v2"))
    got = R.find_records(log, [])
    assert got["count"] == 1 and got["records"][0]["values"][0]["value"] == 120


def test_an_identical_rerun_appends_nothing(log):
    assert R.write_records(log, _payload()) is not None
    n = log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='table_records'")[0]["n"]
    assert R.write_records(log, _payload()) is None
    assert log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='table_records'")[0]["n"] == n


def test_replay_equals_incremental(log):
    _write(log, _payload("d1"))
    _write(log, _payload("d2", recs=[_rec(1, "Reef bid", "Birchfield Resale", "Retail",
                                          "Closed Lost", "Price", 9)]))
    _write(log, _payload("d1", recs=[_rec(1, "Harbor expansion", "Northwind Resale", "Energy",
                                          "Closed Lost", "Price", 100)], dvid="v2"))

    def dump():
        return ([tuple(r) for r in log._conn.execute(
            "SELECT record_id, doc_id, identity, rkey, fields FROM table_record ORDER BY record_id")],
                [tuple(r) for r in log._conn.execute(
                    "SELECT * FROM table_record_link ORDER BY record_id, ord")],
                [tuple(r) for r in log._conn.execute(
                    "SELECT * FROM table_record_value ORDER BY record_id, ord")])
    before = dump()
    log.replay()
    assert dump() == before
    assert len(before[0]) == 2


def test_redaction_removes_the_records(log):
    _write(log, _payload("d1"))
    _write(log, _payload("d2", recs=[_rec(1, "Reef bid", "Birchfield Resale", "Retail",
                                          "Closed Lost", "Price", 9)]))
    log.redact_document("d1")
    log.replay()
    assert {r["source"]["doc_id"] for r in R.find_records(log, [])["records"]} == {"d2"}
    assert log.query("SELECT COUNT(*) AS n FROM event_log WHERE kind='table_records' AND "
                     "json_extract(payload,'$.doc_id')='d1'")[0]["n"] == 0


def test_a_newer_family_member_supersedes(log):
    # the NEWER member is filed first: only the family order (not file order) can pick it
    _write(log, _payload("v2doc", recs=[_rec(1, "Harbor expansion", "Northwind Resale", "Energy",
                                             "Closed Won", None, 100)]))
    _write(log, _payload("v1doc", recs=[_rec(1, "Harbor expansion", "Northwind Resale", "Energy",
                                             "Closed Lost", "Price", 100)]))
    log._obs_resolver = SimpleNamespace(
        family=lambda d: {"v1doc": ("f", 1), "v2doc": ("f", 2)}.get(d), version=lambda d, v: None)
    got = R.find_records(log, [])
    assert got["count"] == 1 and got["records"][0]["source"]["doc_id"] == "v2doc"
    assert got["records"][0]["fields"]["Stage"] == "Closed Won"
    both = R.find_records(log, [], include_superseded=True, collapse=False)
    assert both["count"] == 2


def test_unrelated_documents_with_one_identity_collapse_to_the_latest_reading(log):
    _write(log, _payload("a", recs=[_rec(1, "Harbor expansion", "Northwind Resale", "Energy",
                                         "Closed Lost", "Price", 100)]))
    _write(log, _payload("b", recs=[_rec(1, "Harbor expansion", "Northwind Resale", "Energy",
                                         "Closed Lost", "Price", 100)]))
    log._obs_resolver = SimpleNamespace(family=lambda d: None, version=lambda d, v: None)
    assert R.find_records(log, [])["count"] == 1
    assert R.find_records(log, [], collapse=False)["count"] == 2


def test_the_event_is_validated(log):
    with pytest.raises(ValueError):
        log.append_events([{"kind": "table_records", "payload": {"doc_id": "d", "tables": [
            {"sql_name": "t", "records": [{"row": 1, "identity": "x",
                                           "values": [{"value": float("nan")}]}]}]}}])
    with pytest.raises(ValueError):
        log.append_events([{"kind": "table_records", "payload": {"doc_id": "d", "tables": [
            {"sql_name": "t", "records": [{"row": 0, "identity": "x"}]}]}}])
