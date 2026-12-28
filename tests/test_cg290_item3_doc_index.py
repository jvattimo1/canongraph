"""cg290 item 3: the event log finds a document's events without reading every payload of their kind.
Invented data only."""
import json
import multiprocessing
import os
import sqlite3

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore

LOOKUPS = [
    ("SELECT payload FROM event_log WHERE kind='document' AND json_extract(payload, '$.doc_id') = ?", 1),
    ("SELECT MAX(event_id) FROM event_log WHERE kind='table_extracted' "
     "AND json_extract(payload, '$.doc_id') = ?", 1),
    ("SELECT payload FROM event_log WHERE kind='table_records' AND json_extract(payload, '$.doc_id') = ? "
     "ORDER BY event_id DESC LIMIT 1", 1),
    ("SELECT event_id FROM event_log WHERE kind IN ('document_version_created','chunk_set_created',"
     "'table_extracted','document_dated','document_typed') AND json_extract(payload, '$.doc_id') = ?", 1),
    ("SELECT payload, ts FROM event_log WHERE kind='document' AND json_extract(payload, '$.doc_id') "
     "IN (?,?) ORDER BY event_id", 2),
]


def _open(path):
    s = SqliteLogStore(str(path))
    s.init_schema()
    return s


def _fill(s, n=40):
    for i in range(n):
        d = f"notes/alder-{i}.md"
        s.append_event("document", {"doc_id": d, "text": f"Alder bark note {i}. " * 20,
                                    "source": f"alder-{i}.md"})
    return n


def _plans(path):
    c = sqlite3.connect(str(path))
    try:
        out = []
        for sql, n in LOOKUPS:
            out.append(" ".join(r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql, ("notes/alder-3.md",) * n)))
        return out
    finally:
        c.close()


def test_a_document_lookup_uses_the_index(tmp_path):
    s = _open(tmp_path / "log.sqlite")
    _fill(s)
    for plan in _plans(tmp_path / "log.sqlite"):
        assert "event_log_kind_doc_idx" in plan, plan


def test_a_store_made_before_the_index_gets_it_on_open_and_its_log_is_not_rewritten(tmp_path):
    p = tmp_path / "log.sqlite"
    s = _open(p)
    _fill(s)
    s._conn.execute("DROP INDEX event_log_kind_doc_idx")          # a store an older app made
    s._conn.close()
    c = sqlite3.connect(str(p))
    before = c.execute("SELECT event_id, ts, kind, payload FROM event_log ORDER BY event_id").fetchall()
    assert "event_log_kind_doc_idx" not in " ".join(_plans(p))
    c.close()
    s2 = _open(p)
    assert all("event_log_kind_doc_idx" in x for x in _plans(p))
    c = sqlite3.connect(str(p))
    assert c.execute("SELECT event_id, ts, kind, payload FROM event_log ORDER BY event_id").fetchall() == before
    c.close()
    s2._conn.close()


def test_an_append_is_found_through_the_index_at_once(tmp_path):
    s = _open(tmp_path / "log.sqlite")
    _fill(s, 5)
    s.append_event("document", {"doc_id": "notes/new-oak.md", "text": "Oak gall note.", "source": "new-oak.md"})
    rows = s.query("SELECT payload FROM event_log WHERE kind='document' AND json_extract(payload, '$.doc_id') = ?",
                   ("notes/new-oak.md",))
    assert len(rows) == 1 and json.loads(rows[0]["payload"])["text"] == "Oak gall note."


def _open_in_child(path, q):
    try:
        s = _open(path)
        q.put(("ok", "event_log_kind_doc_idx" in {r[0] for r in s._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}))
    except Exception as e:  # noqa: BLE001
        q.put(("error", repr(e)))


def test_two_engines_opening_one_store_at_once_build_it_once(tmp_path):
    p = tmp_path / "log.sqlite"
    s = _open(p)
    _fill(s, 200)
    s._conn.execute("DROP INDEX event_log_kind_doc_idx")
    s._conn.close()
    ctx = multiprocessing.get_context("spawn")
    q = ctx.Queue()
    procs = [ctx.Process(target=_open_in_child, args=(str(p), q)) for _ in range(2)]
    for pr in procs:
        pr.start()
    got = [q.get(timeout=120) for _ in procs]
    for pr in procs:
        pr.join(30)
    assert got == [("ok", True), ("ok", True)], got
    c = sqlite3.connect(str(p))
    assert c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='event_log_kind_doc_idx'").fetchone()[0] == 1
    c.close()
