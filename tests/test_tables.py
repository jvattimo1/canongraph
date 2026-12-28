"""Tables that stay tables (CG 2.1 Track B1) — canongraph/tabular.

CSV/TSV/XLSX -> a `table_extracted` event -> `xt_<name>` SQL tables + `cell_provenance` +
`table_catalog` in the log DB; a SAFE read-only SQL path with per-row cell citations; a
deterministic question -> SQL mapper feeding `search` / `answer`; a `dataset` node per table.
"""
import io
import json
import os
import sqlite3

import pytest

from canongraph.extract import from_bytes
from canongraph.tabular.project import dump_cells, provenance


# ── fixtures ──────────────────────────────────────────────────────────────────────────────────

ARR_CSV = ("Customer,Segment,ARR,Region\n"
           "Acme Corp,Enterprise,\"$1,200,000\",EMEA\n"
           "Beta LLC,SMB,85000,NA\n"
           "Gamma Inc,Enterprise,900000,NA\n"
           "Delta Co,Mid-market,300000,EMEA\n")


def _churn_xlsx() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Churn"
    ws.append(["Monthly churn report"])          # a title row: one cell, NOT a header
    ws.append([])
    ws.append(["Month", "Churn %", "New logos"])
    for m, c, n in [("2026-01", 2.1, 4), ("2026-02", 3.4, 6), ("2026-03", 1.2, 3)]:
        ws.append([m, c, n])
    ws2 = wb.create_sheet("Notes")
    ws2["A1"] = "free text only"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    (tmp_path / "arr.csv").write_text(ARR_CSV)
    (tmp_path / "churn.xlsx").write_bytes(_churn_xlsx())
    yield S, tmp_path
    S._reset_backend()


def _xt(S, sql):
    return [tuple(r) for r in S._store()._conn.execute(sql).fetchall()]


def _snapshot(S):
    conn = S._store()._conn
    names = sorted(r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'xt\\_%' ESCAPE '\\'"))
    return {
        "tables": {n: [tuple(r) for r in conn.execute(f'SELECT * FROM "{n}" ORDER BY _row')]
                   for n in names},
        # cg33: provenance is stored compactly; dump_cells yields the per-cell rows it encodes
        "prov": dump_cells(conn),
        "catalog": [tuple(r) for r in conn.execute("SELECT * FROM table_catalog ORDER BY sql_name")],
    }


# ── extraction ────────────────────────────────────────────────────────────────────────────────

def test_csv_table_cells_cite_their_exact_characters_in_the_text():
    doc = from_bytes(ARR_CSV.encode(), "arr.csv")
    assert len(doc.tables) == 1
    t = doc.tables[0]
    assert t["header"] == ["Customer", "Segment", "ARR", "Region"]
    assert t["src_rows"] == [2, 3, 4, 5]
    for row, spans in zip(t["rows"], t["spans"]):
        for v, sp in zip(row, spans):
            assert sp is not None and doc.text[sp[0]:sp[1]] == v


def test_csv_text_rendering_is_unchanged_by_the_table_copy():
    doc = from_bytes(b"name,role\nAda,eng\nGrace,eng\n", "t.csv")
    assert doc.text == "name | role\nname: Ada | role: eng\nname: Grace | role: eng\n".rstrip("\n") \
        or doc.text.startswith("name | role\nname: Ada | role: eng")


def test_xlsx_keeps_its_text_and_adds_a_real_table_per_sheet():
    doc = from_bytes(_churn_xlsx(), "churn.xlsx")
    assert "Monthly churn report" in doc.text and "free text only" in doc.text   # search text kept
    assert len(doc.tables) == 1                          # "Notes" has no header row -> no table
    t = doc.tables[0]
    assert t["sheet"] == "Churn" and t["header"] == ["Month", "Churn %", "New logos"]
    assert t["header_row"] == 3 and t["src_rows"] == [4, 5, 6] and t["src_cols"] == ["A", "B", "C"]
    for row, spans in zip(t["rows"], t["spans"]):
        for v, sp in zip(row, spans):
            assert doc.text[sp[0]:sp[1]] == str(v)


def test_parse_cell_reads_numbers_the_way_reports_write_them():
    from canongraph.tabular.model import parse_cell
    assert parse_cell("$1,200,000")[:2] == (1200000, "int")
    assert parse_cell("(300)")[:2] == (-300, "int")
    assert parse_cell("12.5%") == (12.5, "real", "%")
    assert parse_cell("$4.2M")[:2] == (4200000.0, "real")
    assert parse_cell("12m")[1] == "text"               # no currency: could be months
    assert parse_cell("2026-03")[1] == "date"
    assert parse_cell("n/a")[1] == "empty"


def test_one_stray_word_keeps_a_column_text_rather_than_nulling_a_visible_cell():
    from canongraph.tabular.model import infer_columns
    cols, rows = infer_columns(["a"], [["1"], ["2"], ["TBD"]])
    assert cols[0]["type"] == "TEXT" and rows[2] == ["TBD"]


# ── ingest -> projection ──────────────────────────────────────────────────────────────────────

def test_ingest_file_projects_typed_sql_tables_with_cell_provenance(mem):
    S, d = mem
    out = S.ingest_file(str(d / "arr.csv"))
    created = out["tables"]["created"]
    assert len(created) == 1 and created[0]["rows"] == 4
    name = created[0]["sql_name"]
    assert name.startswith("xt_arr_")
    assert _xt(S, f'SELECT SUM(arr) FROM "{name}"') == [(2485000,)]
    cat = S._store()._conn.execute("SELECT columns FROM table_catalog WHERE sql_name=?",
                                   (name,)).fetchone()
    types = {c["name"]: c["type"] for c in json.loads(cat[0])}
    assert types == {"customer": "TEXT", "segment": "TEXT", "arr": "INTEGER", "region": "TEXT"}
    p = provenance(S._store()._conn, name, [1], ["arr"])[0]
    prov = (p["char_start"], p["char_end"], p["raw"], p["src_row"])
    text = S.get_document("arr.csv")["text"]
    assert text[prov[0]:prov[1]] == "$1,200,000" == prov[2] and prov[3] == 2


def test_replay_rebuilds_the_tables_byte_identically(mem):
    """DELIBERATE-BREAK (applied, failed, restored): removing the `_reset_tables(self._conn)` call
    from SqliteLogStore.replay left a hand-inserted junk `xt_` table standing after replay, and this
    test's equality check failed on the extra table."""
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    S.ingest_file(str(d / "churn.xlsx"))
    before = _snapshot(S)
    assert len(before["tables"]) == 2
    S._store()._conn.execute('CREATE TABLE "xt_junk_000000" (_row INTEGER)')
    S._store().replay()
    assert _snapshot(S) == before


def test_redaction_purges_the_tables_their_cells_and_the_event(mem):
    """DELIBERATE-BREAK (applied, failed, restored): dropping 'table_extracted' from the kinds
    `redact_document` deletes kept the event in the log, the forced replay re-created the table,
    and the "no xt table survives" assertion failed."""
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    S.ingest_file(str(d / "churn.xlsx"))
    S.redact("arr.csv")
    snap = _snapshot(S)
    assert not any(n.startswith("xt_arr_") for n in snap["tables"])
    assert all(r[3] != "arr.csv" for r in snap["prov"])
    assert all(r[2] != "arr.csv" for r in snap["catalog"])
    assert S._store()._conn.execute(
        "SELECT COUNT(*) FROM event_log WHERE kind='table_extracted' "
        "AND json_extract(payload,'$.doc_id')='arr.csv'").fetchone()[0] == 0
    S._store().replay()
    assert not any(n.startswith("xt_arr_") for n in _snapshot(S)["tables"])
    assert any(n.startswith("xt_churn_") for n in _snapshot(S)["tables"])   # the other one stays


def test_a_reingest_replaces_the_table_and_a_version_without_one_drops_it(mem):
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    (d / "arr.csv").write_text(ARR_CSV + "Epsilon,SMB,15000,APAC\n")
    S.ingest_file(str(d / "arr.csv"))
    names = [n for n in _snapshot(S)["tables"] if n.startswith("xt_arr_")]
    assert len(names) == 1                                  # replaced, not accumulated
    assert _xt(S, f'SELECT COUNT(*) FROM "{names[0]}"') == [(5,)]
    (d / "arr.csv").write_text("just one column\nhello\n")
    S.ingest_file(str(d / "arr.csv"))
    assert not any(n.startswith("xt_arr_") for n in _snapshot(S)["tables"])


# ── the safe SQL path ─────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sql", [
    "DELETE FROM event_log",
    "SELECT * FROM event_log",
    "SELECT * FROM table_catalog",
    "SELECT * FROM cell_provenance",
    "SELECT name FROM sqlite_master",
    "SELECT (SELECT COUNT(*) FROM event_log)",
    "SELECT 1; DROP TABLE x",
    "PRAGMA table_info(x)",
    "ATTACH 'x.db' AS y",
    "SELECT load_extension('x')",
    "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT x FROM c",
    "CREATE TABLE xt_evil (a)",
    "INSERT INTO xt_evil VALUES (1)",
    "",
])
def test_only_select_over_xt_tables_is_allowed(mem, sql):
    """DELIBERATE-BREAK (applied, failed, restored): making `_Guard` return SQLITE_OK for every
    SQLITE_READ let `SELECT * FROM event_log` and the sqlite_master / subquery cases through."""
    from canongraph.tabular import service
    from canongraph.tabular.sql import TableQueryError
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    with pytest.raises(TableQueryError):
        service.query(S._store(), sql)


def test_an_expensive_query_is_stopped_by_the_step_budget(mem, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): with the progress handler removed the cross
    join ran to completion and no TableQueryError was raised."""
    from canongraph.tabular import service
    from canongraph.tabular.sql import TableQueryError
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    name = _snapshot(S)["tables"] and next(iter(_snapshot(S)["tables"]))
    monkeypatch.setenv("CG_TABLE_QUERY_MAX_STEPS", "10")
    joins = ", ".join(f'"{name}" t{i}' for i in range(8))
    with pytest.raises(TableQueryError) as e:
        service.query(S._store(), f"SELECT COUNT(*) FROM {joins}")
    assert e.value.code == "too_expensive"


def test_rows_are_capped(mem):
    from canongraph.tabular import service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    name = next(iter(_snapshot(S)["tables"]))
    r = service.query(S._store(), f'SELECT * FROM "{name}"', limit=2)
    assert r["row_count"] == 2 and r["truncated"] is True


def test_an_aggregate_row_cites_exactly_the_cells_it_was_computed_from(mem):
    from canongraph.tabular import service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    name = next(iter(_snapshot(S)["tables"]))
    r = service.query(S._store(), f'SELECT segment, SUM(arr) AS total FROM "{name}" '
                                  f"WHERE region = 'NA' GROUP BY segment ORDER BY total DESC")
    assert r["lineage"] == "exact"
    ent = r["rows"][0]
    assert ent["values"] == ["Enterprise", 900000]
    cited_rows = {c["row"] for c in ent["citations"]}
    assert cited_rows == {3}                  # only Gamma (NA, Enterprise) — not Acme (EMEA)
    cells = {(c["column"], c["raw"]) for c in ent["citations"]}
    assert ("arr", "900000") in cells and ("region", "NA") in cells


def test_a_join_falls_back_to_value_matching_and_says_so(mem):
    from canongraph.tabular import service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    name = next(iter(_snapshot(S)["tables"]))
    r = service.query(S._store(), f'SELECT a.customer FROM "{name}" a JOIN "{name}" b '
                                  f"ON a._row = b._row WHERE a.arr > 1000000")
    assert r["lineage"] == "value_match"
    assert r["rows"][0]["values"] == ["Acme Corp"]
    assert any(c["raw"] == "Acme Corp" for c in r["rows"][0]["citations"])


# ── question -> SQL, search, answer ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("q,expect", [
    ("total ARR by segment", "Enterprise: 2,100,000"),
    ("which month had the highest churn", "2026-02 (3.4%)"),
    ("which month had the lowest churn", "2026-03 (1.2%)"),
    ("average ARR for Enterprise", "1,050,000"),
    ("how many customers are in EMEA", "Row count where region = EMEA: 2"),
    ("total new logos", "13"),
])
def test_questions_map_to_sql_and_sqlite_computes_the_answer(mem, q, expect):
    from canongraph.tabular import service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    S.ingest_file(str(d / "churn.xlsx"))
    r = service.answer_question(S._store(), q, allow_model=False)
    assert r is not None and expect in r["answer"], (r and r["answer"], r and r["sql"])
    assert r["rows"][0]["citations"], "every table answer cites its cells"


def test_a_non_numeric_question_gets_no_table_result(mem):
    from canongraph.tabular import service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    assert service.answer_question(S._store(), "who is the CEO of Acme", allow_model=False) is None


def test_search_and_answer_carry_the_table_result(mem):
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    res = S.search("total ARR by segment")
    assert "Enterprise: 2,100,000" in res["table_result"]["answer"]
    ans = S.answer("total ARR by segment")        # no local model in the suite
    assert ans["answer"] is None and "Enterprise: 2,100,000" in ans["table_result"]["answer"]


def test_rest_tables_routes(mem, monkeypatch):
    from starlette.testclient import TestClient
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("CG_READ_ONLY", "1")            # reads keep working under read-only
    c = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer secret"}
    listing = c.get("/api/v1/tables", headers=h).json()["tables"]
    name = listing[0]["sql_name"]
    assert listing[0]["preview"]
    r = c.post("/api/v1/tables/query", headers=h,
               json={"sql": f'SELECT MAX(arr) AS top FROM "{name}"'}).json()
    assert r["rows"][0]["values"] == [1200000]
    assert r["rows"][0]["citations"][0]["raw"] == "$1,200,000"
    bad = c.post("/api/v1/tables/query", headers=h, json={"sql": "SELECT * FROM event_log"})
    assert bad.status_code == 400 and bad.json()["reason"] == "not_allowed"
    ask = c.post("/api/v1/tables/ask", headers=h, json={"question": "total ARR by segment"}).json()
    assert "2,100,000" in ask["result"]["answer"]


# ── the dataset node ─────────────────────────────────────────────────────────────────────────

def test_each_table_becomes_a_dataset_node_linked_to_known_entities(mem):
    S, d = mem
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Acme Corp",
               "payload": {"properties": {"name": "Acme Corp"}}}])
    out = S.ingest_file(str(d / "arr.csv"))
    assert out["tables"]["graph"] == {"nodes": 1, "edges": 1}
    rels = S._store().query("SELECT rel_key FROM relationship")
    assert [r["rel_key"] for r in rels] == ["mentions"]
    ent = [e for e in S._store().current_entities() if e["entity_type"] == "dataset"]
    props = ent[0]["properties"]
    props = json.loads(props) if isinstance(props, str) else props
    assert props["sql_table"].startswith("xt_arr_") and props["row_count"] == "4"


def test_a_memory_without_a_dataset_type_still_gets_queryable_tables(mem, monkeypatch):
    S, d = mem
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/tech-diligence.yaml")
    S._reset_backend()
    out = S.ingest_file(str(d / "arr.csv"))
    assert out["tables"]["created"] and "skipped" in out["tables"]["graph"]


# ── PDF tables (best effort, only when clean) ────────────────────────────────────────────────

def _pdf(rows, xs=(72, 260, 380), prose=True):
    from tests._pdf_synth import make_pdf
    lines = [("Fleet utilization", 14, True, 72, 720)]
    if prose:
        lines.append(("Volume by vessel; figures are twenty-foot equivalent units.", 10, False, 72, 700))
    y = 670
    for r in rows:
        for x, c in zip(xs, r):
            lines.append((c, 10, False, x, y))
        y -= 16
    lines.append(("Utilization improved in Q2 for MV Aurora Star.", 10, False, 72, y - 10))
    return make_pdf([lines])


FLEET = [("Vessel", "Q1 TEU", "Q2 TEU"), ("MV Aurora Star", "12,400", "13,100"),
         ("MV Coral Bay", "9,800", "10,250"), ("MV Baltic Dawn", "11,050", "9,900")]


def test_a_clean_ruled_pdf_table_becomes_a_table_with_page_and_char_spans():
    doc = from_bytes(_pdf(FLEET), "fleet.pdf")
    (t,) = doc.tables
    assert t["page"] == 1 and t["header"] == ["Vessel", "Q1 TEU", "Q2 TEU"]
    assert [r[0] for r in t["rows"]] == ["MV Aurora Star", "MV Coral Bay", "MV Baltic Dawn"]
    for row, spans in zip(t["rows"], t["spans"]):
        for v, sp in zip(row, spans):
            assert doc.text[sp[0]:sp[1]] == v
    assert "Utilization improved" in doc.text             # the text is still all there


def test_a_ragged_or_all_text_pdf_grid_is_left_as_text():
    """DELIBERATE-BREAK (applied, failed, restored): dropping the `len(rc) != len(hc)` check in
    pdf_tables.detect accepted the ragged grid below as a 3-column table."""
    ragged = [FLEET[0], FLEET[1], ("MV Coral Bay", "9,800"), FLEET[3]]
    assert from_bytes(_pdf(ragged), "r.pdf").tables == []
    words = [("Name", "Role", "Team"), ("Ada", "Engineer", "Core"), ("Grace", "Admiral", "Navy")]
    assert from_bytes(_pdf(words), "w.pdf").tables == []            # no numeric column


def test_pdf_tables_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("CG_PDF_TABLES", "off")
    assert from_bytes(_pdf(FLEET), "fleet.pdf").tables == []


# ── cg184: one table is looked up by its key, not by reading the whole catalog ─────────────────

def test_a_table_is_looked_up_by_its_name_without_reading_the_whole_catalog(mem, monkeypatch):
    """`get_table` read and decoded every catalog row on every call; a caller that totals each
    number column of each table (reading's table text) paid that once per column."""
    from canongraph.tabular import project, service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    S.ingest_file(str(d / "churn.xlsx"))
    s = S._store()
    tabs = service.list_tables(s)
    assert len(tabs) >= 2
    name = next(t["sql_name"] for t in tabs if t["sql_name"].startswith("xt_arr_"))
    whole: list = []
    real = project.catalog_rows

    def spy(conn, doc_id=None, sql_name=None):
        if sql_name is None:
            whole.append(doc_id)
        return real(conn, doc_id, sql_name)
    monkeypatch.setattr(project, "catalog_rows", spy)
    assert service.get_table(s, name) == next(t for t in tabs if t["sql_name"] == name)
    a = service.aggregate(s, name, metrics=["sum:arr"], cite=False)
    assert a["rows"][0]["values"][0] == 2485000
    assert service.read_rows(s, name, limit=2, cite=False)["rows"]
    assert whole == [], "a lookup by sql name read the whole catalog"


def test_a_table_is_still_found_by_its_title_and_an_unknown_name_is_refused(mem):
    from canongraph.tabular import service
    S, d = mem
    S.ingest_file(str(d / "arr.csv"))
    s = S._store()
    t = service.list_tables(s)[0]
    assert t.get("title")
    assert service.get_table(s, t["title"].upper())["sql_name"] == t["sql_name"]
    assert service.get_table(s, f"  {t['sql_name']}  ")["sql_name"] == t["sql_name"]
    with pytest.raises(service.TableToolError):
        service.get_table(s, "xt_no_such_table")
