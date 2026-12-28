"""cg33 — compact cell provenance answers EXACTLY what the per-cell table answered.

The per-cell `cell_provenance` table held one row per cell (8.7 M rows, 3.2 GB in one real memory);
the compact form stores per TABLE the source rows/columns and per ROW only what cannot be derived
(canongraph/tabular/project.py). These tests build a memory from the fictional diligence data room
plus generated edge cases (CSV with formatted numbers, merged cells, derived columns, Word and
PowerPoint tables, blank cells with raw text), then check:

  * the stored cells equal the pre-cg33 algorithm re-run over the log (tests/eval/provenance_equiv);
  * every public answer (tables read / aggregate / sql citations and ranges, the mapper's spans,
    source rows and columns, full provenance) is identical in three states of the SAME memory:
    compact as written, rewritten into the old per-cell form (what a pre-cg33 memory holds), and
    converted back by the migration (`compact.run`);
  * the migration drops the per-cell table, reclaims the space, and a replay writes the compact form.
"""
import io
import os

import pytest

from canongraph import server as S
from canongraph.tabular import compact as C
from canongraph.tabular import project as P
from tests.eval import provenance_equiv as E


def _edge_files(d):
    import openpyxl
    (d / "arr.csv").write_text("Customer,Segment,ARR,Churn %\n"
                               "Acme,Enterprise,\"$1,200,000\",2.5%\n"
                               "Beta, SMB ,300000,\n"
                               "Gamma,Mid,n/a,4%\n"
                               "Delta,Mid,  ,1%\n")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Plan"
    ws.append(["Phase", "Initiative", "Saving", "FY26", "FY27"])
    ws.append(["Phase 1", "Vendor consolidation", 1200.0, 100, 200.5])
    ws.append([None, "Cloud rightsizing", 3500, 50, None])
    ws.append([None, "Licence audit", "N/A", 25, 75])
    ws.append(["Phase 2", "Shared services", 900, None, 450])
    ws.merge_cells("A2:A4")
    ws.append(["Total", None, 5600, 175, 725.5])
    ws2 = wb.create_sheet("Pivot")
    ws2.append(["Product", "Jan-26", "Feb-26", "Mar-26"])
    for i in range(30):
        ws2.append([f"Product {i}", i * 1.5, i * 2, i * 3 if i % 4 else None])
    b = io.BytesIO()
    wb.save(b)
    (d / "plan.xlsx").write_bytes(b.getvalue())
    import docx
    doc = docx.Document()
    doc.add_paragraph("Vendor summary")
    tb = doc.add_table(rows=3, cols=3)
    for r, vals in enumerate([["Vendor", "Service", "Annual cost"],
                              ["Northwind", "Hosting", "$120,000"],
                              ["Contoso", "Support", "$45,500"]]):
        for c, v in enumerate(vals):
            tb.cell(r, c).text = v
    b = io.BytesIO()
    doc.save(b)
    (d / "vendors.docx").write_bytes(b.getvalue())


@pytest.fixture
def room(tmp_path, monkeypatch):
    from tests.eval import dataroom
    d = tmp_path / "room"
    truth = dataroom.build(str(d))
    _edge_files(d)
    for k, v in {"CANONGRAPH_HOME": str(tmp_path / "home"), "CG_INGEST_ROOTS": str(tmp_path),
                 "CG_SPOTTER": "off"}.items():
        monkeypatch.setenv(k, v)
    for k in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_EXTRACTION_MODE", "CG_TOPOLOGY",
              "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    S._reset_backend()
    for f in sorted(os.listdir(d)):
        out = S.ingest_file(str(d / f))
        assert out.get("extracted"), (f, out.get("reason"))
    yield S, truth
    S._reset_backend()


def test_the_compact_form_holds_exactly_the_old_per_cell_rows(room):
    """Deliberate break: in `_write_prov`, store the raw override only when `raw_s` is not None
    (`if raw_s is not None and raw_s != …`) -> blank cells with typed values lose their NULL raw
    and the comparison fails; likewise dropping a span (`if s_ and j % 2`)."""
    S_, _ = room
    conn = S_._store()._conn
    ref = E.reference_rows(conn)
    assert len(ref) > 1000
    assert P.dump_cells(conn) == ref
    assert not P._legacy(conn)
    # the compact form is small: one header per table, a row entry only where needed
    n_cellx = conn.execute("SELECT COUNT(*) FROM table_cellx").fetchone()[0]
    n_prov = conn.execute("SELECT COUNT(*) FROM table_prov").fetchone()[0]
    assert n_prov == conn.execute("SELECT COUNT(*) FROM table_catalog").fetchone()[0]
    assert n_cellx < len(ref) / 4


def test_every_answer_is_identical_compact_legacy_and_migrated(room):
    """Deliberate break: `source_rows` returning rows WITHOUT cells too (drop the
    `if ri in m.nocell_rows: continue`) changes the `cells` ranges of a sparse table -> fails."""
    S_, _ = room
    store = S_._store()
    conn = store._conn
    from tests.eval.sheets_eval import QUESTIONS
    qs = [q["q"] for q in QUESTIONS][:8]
    compact_answers = E.answers(S_, conn, queries=qs)
    assert any(v.get("table_hits") for k, v in compact_answers.items() if k.startswith("_search"))
    with store._lock:
        n = E.to_legacy(conn)
    assert n > 1000 and P._legacy(conn)
    assert C.needed(store)
    legacy_answers = E.answers(S_, conn, queries=qs)
    assert legacy_answers == compact_answers
    progress = []
    rep = C.run(store, progress=progress.append)
    assert rep["state"] == "done" and rep["converted"] == rep["tables"] and not rep["kept_per_cell"]
    assert progress and progress[-1]["state"] == "done"
    assert not P._legacy(conn) and not C.needed(store)
    assert E.answers(S_, conn, queries=qs) == compact_answers
    assert P.dump_cells(conn) == E.reference_rows(conn)


def test_the_migration_reclaims_the_space(room):
    S_, _ = room
    store = S_._store()
    conn = store._conn
    with store._lock:
        # make the per-cell table weigh what it weighs on a real memory (many copies of each)
        E.to_legacy(conn)
        rows = P.dump_cells(conn)
        conn.execute("BEGIN")
        for k in range(30):
            conn.executemany("INSERT INTO cell_provenance VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                             [(f"zz_{k}_{r[0]}",) + r[1:] for r in rows])
        conn.execute("COMMIT")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    rep = C.run(store)
    assert rep["state"] == "done", rep
    assert rep["bytes_after"] < rep["bytes_before"] / 3, rep


def test_a_replay_writes_the_compact_form_and_drops_the_per_cell_table(room):
    S_, _ = room
    store = S_._store()
    conn = store._conn
    before = P.dump_cells(conn)
    with store._lock:
        E.to_legacy(conn)
    S_._projector().rebuild_from_log()
    assert not P._legacy(conn)
    assert P.dump_cells(conn) == before


def test_a_table_whose_compact_form_would_differ_is_left_per_cell(room):
    """The converter CHECKS itself: a per-cell row that the compact form cannot reproduce (here a
    cell whose document id differs from its table's) keeps the table per cell — read as before."""
    S_, _ = room
    store = S_._store()
    conn = store._conn
    with store._lock:
        E.to_legacy(conn)
        name = conn.execute("SELECT sql_name FROM cell_provenance LIMIT 1").fetchone()[0]
        conn.execute("UPDATE cell_provenance SET doc_id='elsewhere' WHERE sql_name=? AND "
                     "row_idx=1", (name,))
        want = P.provenance(conn, name, range(1, 50))
    rep = C.run(store)
    assert rep["state"] == "partial" and rep["kept_per_cell"] == [name]
    assert P._legacy(conn)
    assert P.provenance(conn, name, range(1, 50)) == want


# ── the fold itself, on hand-made events (every corner the extractors may not produce) ──────

def _payload():
    return {"doc_id": "d.xlsx", "document_version_id": "docver:d.xlsx:v1", "source": "d.xlsx",
            "tables": [{
                "table_id": "t1", "sql_name": "xt_d_sheet_abc123", "title": "d › S",
                "sheet": "S", "page": None, "header_row": 1,
                "columns": [{"name": "label", "label": "Label", "type": "TEXT", "unit": None},
                            {"name": "amount", "label": "Amount", "type": "REAL", "unit": "$"},
                            {"name": "n", "label": "N", "type": "INTEGER", "unit": None},
                            {"name": "calc", "label": "Calc", "type": "REAL", "unit": None},
                            {"name": "flag", "label": "Flag", "type": "TEXT", "unit": None}],
                "rows": [["North", 1200.0, 3, 9.5, None],
                         [None, None, None, 1.0, None],          # only a DERIVED value: no cell
                         ["South", 3500.0, None, 2.0, "y"],
                         [None, None, 7, 3.0, None],
                         ["East", None, None, 4.0, "x"]],
                "raw": [["North", "$1,200", 3, 9.5, None],
                        None,
                        ["South ", 3500, None, 2.0, "y"],        # an int raw in a REAL column
                        [None, "n/a", 7, 3.0, None],             # raw text, no typed value
                        ["East", None, None, 4.0, None]],        # typed 'x' with a NULL raw
                "src_rows": [3, 4, 5, 6],                        # shorter than the rows
                "src_cols": ["B", "C", "D"],                     # shorter than the columns
                "spans": [[[0, 5], [6, 12], None, [20, 23]], None, [[30, 35]], None,
                          [[40, 44], None, None, None, [50, 51]]],
                "row_count": 5, "truncated": False, "derived": [3]}]}


def test_the_fold_matches_the_old_rows_on_every_corner():
    """Deliberate breaks (each applied, seen to fail, reverted): store a raw override only when
    it is not None (`if raw_s is not None and raw_s != …`); drop the `nocell_rows` skip in
    `source_rows`; read a missing `src_rows` entry as 0 instead of None."""
    import sqlite3
    conn = sqlite3.connect(":memory:")
    p = _payload()
    P.apply(conn, p)
    ref = [r for _n, rows in E._old_cells(p) for r in sorted(rows, key=lambda r: (r[1], r[2]))]
    assert P.dump_cells(conn) == ref
    name = "xt_d_sheet_abc123"
    # what the old SQL readers returned, computed from the reference rows
    assert P.source_rows(conn, name) == {r[1]: r[7] for r in ref if r[7] is not None}
    assert P.source_cols(conn, name) == {r[2]: r[8] for r in ref}
    assert P.text_spans(conn, name) == {(r[1], r[2]): (r[9], r[10]) for r in ref
                                        if r[9] is not None and r[10] is not None}
    got = P.provenance(conn, name, [5, 3, 1, 2], ["flag", "amount"], limit=3)
    keys = ("table", "row", "column", "doc_id", "document_version_id", "sheet", "page",
            "src_row", "src_col", "char_start", "char_end", "raw")
    want = [dict(zip(keys, r)) for r in ref if r[1] in (1, 2, 3, 5)
            and r[2] in ("flag", "amount")][:3]
    assert got == want
    # the legacy form, read through the old SQL, answers the same
    E.to_legacy(conn)
    assert P.dump_cells(conn) == ref
    assert P.provenance(conn, name, [5, 3, 1, 2], ["flag", "amount"], limit=3) == want
    assert P.convert_legacy_table(conn, name)
    conn.execute("DROP TABLE cell_provenance")
    P._META_CACHE.clear()
    assert P.dump_cells(conn) == ref


def test_the_converter_refuses_a_cell_set_it_cannot_reproduce():
    """Deliberate break: skip the existence check in `convert_legacy_table` (`if False: return
    False`) -> the table converts and silently GAINS a cell the per-cell table did not have."""
    import sqlite3
    conn = sqlite3.connect(":memory:")
    P.apply(conn, _payload())
    E.to_legacy(conn)
    conn.execute("DELETE FROM cell_provenance WHERE row_idx=1 AND col_name='n'")
    assert not P.convert_legacy_table(conn, "xt_d_sheet_abc123")


def test_the_desktop_engine_hands_the_migration_to_its_worker(room, monkeypatch):
    """Opening a pre-cg33 memory in the desktop engine queues `compact_provenance` for the
    extract WORKER process (never run in the process that answers the app); the worker converts,
    drops the per-cell table, VACUUMs and reports in the control table."""
    import sqlite3
    import time as _t
    from canongraph import bgworker
    S_, _ = room
    store = S_._store()
    with store._lock:
        E.to_legacy(store._conn)
    want = P.dump_cells(store._conn)
    db = store.db_path
    S_._reset_backend()
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setenv("CG_WORKER_IDLE_EXIT", "30")
    monkeypatch.setenv("PYTHONPATH", repo + os.pathsep + os.environ.get("PYTHONPATH", ""))
    try:
        S_._store()                                   # open: recovery queues the task
        js = S_._job_store()
        deadline = _t.monotonic() + 120
        while _t.monotonic() < deadline:
            rep = js.get_control(C.TASK) or {}
            if rep.get("state") in ("done", "partial"):
                break
            _t.sleep(0.3)
        assert rep.get("state") == "done", rep
        assert rep["converted"] == rep["tables"] and rep["dropped_per_cell_table"]
        c = sqlite3.connect(db)
        assert not P._legacy(c)
        assert P.dump_cells(c) == want
        c.close()
    finally:
        bgworker.stop(None, timeout=15)
