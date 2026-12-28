"""cg169 item 3 - "Rebuild graph" never sets aside facts from a file it did not read in full.
Invented data only (Northwind, Bluewater)."""
import sys

from tests.test_graph_quality_pipeline import uni, _graph  # noqa: F401
from canongraph import server as S


def _live():
    return {p.get("name") for _t, p, d in _graph()[0].values() if not d}


def _stop_finding_orgs(monkeypatch):
    mod = sys.modules["tests.test_graph_quality_pipeline"]
    monkeypatch.setattr(mod, "ORGS", [])


def _setup(monkeypatch):
    monkeypatch.setenv("CG_TABLE_GRAPH", "off")
    monkeypatch.setenv("CG_REL_PATTERNS", "off")
    monkeypatch.setenv("CG_ADMISSION", "off")
    S.ingest_document("n.md", "Northwind Analytics hired Bluewater Labs staff.", source="n.md")
    assert {"Northwind Analytics", "Bluewater Labs"} <= _live()
    _stop_finding_orgs(monkeypatch)


def test_a_file_closed_as_read_in_part_keeps_its_facts_through_a_rebuild(uni, monkeypatch):
    from canongraph.extraction_jobs import JobStore
    _setup(monkeypatch)
    monkeypatch.setattr(JobStore, "partial_doc_ids", lambda self: ["n.md"])
    res = S.rebuild_graph()
    assert res["report"]["set_aside_entities"] == 0
    assert res["report"]["kept_unread"] >= 1
    assert {"Northwind Analytics", "Bluewater Labs"} <= _live()


def test_a_fully_read_file_still_loses_what_is_no_longer_found(uni, monkeypatch):
    _setup(monkeypatch)
    res = S.rebuild_graph()
    assert res["report"]["set_aside_entities"] == 2 and res["report"]["kept_unread"] == 0
    assert "Bluewater Labs" not in _live()


def test_unread_doc_ids_lists_partial_failed_and_skipped_jobs(uni):
    js = S._job_store()
    from canongraph import extraction_jobs as X
    c = js._conn if hasattr(js, "_conn") else None
    assert c is not None
    cols = [r[1] for r in c.execute("PRAGMA table_info(extraction_job)")]
    base = {k: None for k in cols}
    rows = [("a", X.DONE, '{"read_in_part": {"read": 1}}'), ("b", X.DONE, "{}"),
            ("c", X.FAILED, None), ("d", X.SKIPPED, None), ("e", X.QUEUED, None)]
    for d, st, rep in rows:
        v = dict(base, doc_id=d, state=st, report=rep, requested_at="2026-01-01")
        v = {k: x for k, x in v.items() if x is not None or k in ("report",)}
        c.execute(f"INSERT INTO extraction_job ({','.join(v)}) VALUES ({','.join('?' * len(v))})",
                  list(v.values()))
    c.commit()
    assert js.unread_doc_ids() == ["a", "c", "d"]
