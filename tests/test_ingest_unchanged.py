"""Re-dropping a file whose text has not changed is a no-op, not a new version.

Every drop used to append a full new `document_version` + chunk set — a complete copy of the text
into the append-only log — and re-run extraction over it. Dragging the same folder in twice doubled
the log and re-queued findings for no new information.
"""
import pytest

from canongraph import server as S


@pytest.fixture()
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("same", topology_src="topologies/personal.yaml")
    P.set_active_profile("same")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_an_unchanged_redrop_appends_nothing(memory, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): removing the unchanged short-circuit in
    `ingest_file` produces a second version and fails the version count."""
    f = tmp_path / "memo.md"
    f.write_text("# Memo\n\nRidgeline Analytics signed the SOW.\n")
    first = memory.ingest_file(str(f))
    events_before = memory._store().query("SELECT count(*) AS n FROM event_log")[0]["n"]
    second = memory.ingest_file(str(f))
    assert second.get("unchanged") is True
    assert len(memory._store().document_versions(first["doc_id"])) == 1
    assert memory._store().query("SELECT count(*) AS n FROM event_log")[0]["n"] == events_before


def test_a_changed_file_is_still_a_new_version(memory, tmp_path):
    f = tmp_path / "memo.md"
    f.write_text("# Memo\n\nRidgeline Analytics signed the SOW.\n")
    memory.ingest_file(str(f))
    f.write_text("# Memo\n\nRidgeline Analytics cancelled the SOW.\n")
    out = memory.ingest_file(str(f))
    assert not out.get("unchanged")
    assert len(memory._store().document_versions(out["doc_id"])) == 2
