"""The same file under another name is noticed (and still imported).

Two files with identical bytes and different names stay two documents (a person may want both
names), but the second one's import result says it has the same content as the first, and the
import queue's public row carries that. Nothing is merged, hidden or deleted. Invented file names.
"""
import pytest

from canongraph import import_queue as Q
from canongraph import server as S

BODY = "# Harbor plan\n\nNorthwind Freight signed the lease for the Harbor depot.\n"


@pytest.fixture()
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("samec", topology_src="topologies/personal.yaml")
    P.set_active_profile("samec")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_the_same_bytes_under_another_name_is_marked_and_both_are_kept(memory, tmp_path):
    a = tmp_path / "Harbor plan v2 FINAL.md"
    b = tmp_path / "Harbor plan.md"
    a.write_text(BODY)
    b.write_text(BODY)
    first = memory.ingest_file(str(a))
    second = memory.ingest_file(str(b))
    assert "same_content_as" not in first
    assert second["same_content_as"] == first["doc_id"]
    assert second["extracted"] is True and not second.get("unchanged")
    # nothing merged or hidden: two documents, each with its own version
    assert len(memory._store().document_versions(first["doc_id"])) == 1
    assert len(memory._store().document_versions(second["doc_id"])) == 1
    assert first["doc_id"] != second["doc_id"]


def test_different_bytes_are_not_marked(memory, tmp_path):
    a = tmp_path / "one.md"
    b = tmp_path / "two.md"
    a.write_text(BODY)
    b.write_text(BODY + "\nA second paragraph that only this file has.\n")
    memory.ingest_file(str(a))
    assert "same_content_as" not in memory.ingest_file(str(b))


def test_a_file_that_changed_since_is_not_what_the_copy_matches(memory, tmp_path):
    a = tmp_path / "a.md"
    b = tmp_path / "b.md"
    a.write_text(BODY)
    memory.ingest_file(str(a))
    a.write_text(BODY + "\nNow edited.\n")
    memory.ingest_file(str(a))            # a's current bytes are no longer BODY
    b.write_text(BODY)
    assert "same_content_as" not in memory.ingest_file(str(b))


def test_a_redrop_of_the_same_file_is_unchanged_not_a_duplicate(memory, tmp_path):
    a = tmp_path / "a.md"
    a.write_text(BODY)
    memory.ingest_file(str(a))
    again = memory.ingest_file(str(a))
    assert again.get("unchanged") is True
    assert "same_content_as" not in again


def test_the_import_queue_row_carries_the_mark():
    row = {"import_id": 3, "path": "/x/b.md", "name": "b.md", "doc_id": "b.md", "state": "searchable",
           "result": {"extracted": True, "doc_id": "b.md", "same_content_as": "a.md"}}
    assert Q.item_view(row, {}, False)["same_content_as"] == "a.md"
    plain = dict(row, result={"extracted": True, "doc_id": "b.md"})
    assert "same_content_as" not in Q.item_view(plain, {}, False)


def test_the_mark_names_the_file_imported_first_not_the_first_alphabetically(memory, tmp_path):
    for name in ("Zeta original.md", "Alpha copy.md", "Mid copy.md"):
        (tmp_path / name).write_text(BODY)
    memory.ingest_file(str(tmp_path / "Zeta original.md"))
    memory.ingest_file(str(tmp_path / "Alpha copy.md"))
    third = memory.ingest_file(str(tmp_path / "Mid copy.md"))
    assert third["same_content_as"] == "Zeta original.md"


def test_the_lookup_uses_an_index_and_does_not_read_document_text(memory, tmp_path):
    a = tmp_path / "a.md"
    a.write_text(BODY)
    memory.ingest_file(str(a))
    plan = memory._store().query(
        "EXPLAIN QUERY PLAN SELECT doc_id, MIN(rowid) AS r FROM document_version "
        "WHERE asset_id=? AND doc_id<>? GROUP BY doc_id ORDER BY r", ("x", "y"))
    assert any("document_version_asset_idx" in str(list(r.values())) for r in plan), plan
    import inspect
    src = inspect.getsource(type(memory._store()).documents_with_content)
    assert "get_document" not in src


def _failed_row(**kw):
    row = {"import_id": 9, "path": "/x/a.pdf", "name": "a.pdf", "doc_id": None, "state": "failed",
           "reason": "the file is busy", "failure": "transient", "fail_count": 1,
           "next_attempt_at": 1e12, "result": {"reason_code": "file_busy", "failure": "transient"}}
    row.update(kw)
    return row


def test_a_failure_the_engine_will_retry_says_so():
    assert Q.item_view(_failed_row(), {}, False)["retrying"] is True
    # out of attempts, or a permanent verdict: a real failure
    assert "retrying" not in Q.item_view(_failed_row(fail_count=5), {}, False)
    assert "retrying" not in Q.item_view(_failed_row(failure="permanent", next_attempt_at=None), {}, False)
    assert "retrying" not in Q.item_view(_failed_row(next_attempt_at=None), {}, False)


def test_the_index_is_a_read_index_not_a_schema_version(memory):
    from canongraph.backends.log_base import SCHEMA_VERSION
    st = memory._store()
    assert SCHEMA_VERSION == 18 and st.schema_version() == 18
    names = {r["name"] for r in st.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "document_version_asset_idx" in names
