"""cg48 fix round, M11 — a staged plaintext copy of a dropped file goes with its redaction.

A promised drop (an Outlook attachment, a browser download) is written by the app into an import
area (`CG_IMPORT_STAGING`) and imported from there. That copy is plaintext outside the memory: the
app removes it once the import is done (`cg_unstage_import`, tested in Rust and vitest), sweeps
anything older than a day, and — this file — a redaction of the document scrubs it, matched by
content hash. Fictional data only.

Deliberate breaks (applied, seen to fail, reverted):
  * `_collect_asset_garbage` without the `import_staging.scrub` call ->
    test_redacting_a_document_removes_its_staged_copy fails.
"""
import hashlib
import os

import pytest

from canongraph import import_staging
from canongraph.vault import documents as vault_docs

SECRET = b"Fictional board memo: Project Heron closes at 41.5 million."
OTHER = b"Fictional lunch menu for the Lisbon offsite."


def _aid(data):
    return "asset:sha256:" + hashlib.sha256(data).hexdigest()


@pytest.fixture()
def area(tmp_path, monkeypatch):
    root = tmp_path / "import-staging"
    (root / "00000000000000aa").mkdir(parents=True)
    (root / "00000000000000bb").mkdir(parents=True)
    (root / "00000000000000aa" / "Heron memo.txt").write_bytes(SECRET)
    (root / "00000000000000bb" / "menu.txt").write_bytes(OTHER)
    monkeypatch.setenv(import_staging.ENV, str(root))
    return root


def test_scrub_removes_only_copies_of_the_named_bytes(area, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_bytes(SECRET)
    os.symlink(outside, area / "00000000000000bb" / "link.txt")
    assert import_staging.scrub([_aid(SECRET), "asset:sha256:../../x", "garbage"]) == 1
    assert not (area / "00000000000000aa").exists(), "the emptied batch folder stays"
    assert (area / "00000000000000bb" / "menu.txt").read_bytes() == OTHER
    assert outside.read_bytes() == SECRET, "a symlink's target outside the area was touched"


def test_scrub_without_an_area_does_nothing(monkeypatch, tmp_path):
    monkeypatch.delenv(import_staging.ENV, raising=False)
    assert import_staging.scrub([_aid(SECRET)]) == 0
    monkeypatch.setenv(import_staging.ENV, str(tmp_path / "missing"))
    assert import_staging.scrub([_aid(SECRET)]) == 0


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("staged")
    P.set_active_profile("staged")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_redacting_a_document_removes_its_staged_copy(S, area):
    store = S._store()
    with store.write_lock():
        rec = S._asset_store().put_bytes(SECRET, "Heron memo.txt")
        evs, _chunks = vault_docs.version_events(
            "d_heron", SECRET.decode(), vault_docs.next_ordinal(store, "d_heron"),
            asset_id=rec["asset_id"], source="file")
        store.append_events([{"kind": "document", "source": "file",
                              "payload": {"doc_id": "d_heron", "text": SECRET.decode(),
                                          "source": "file", "links": []}}] + evs)
        S._projector().rebuild_from_log()
    assert rec["asset_id"] == _aid(SECRET)
    S._redact_document("d_heron")
    left = [p.read_bytes() for p in area.rglob("*") if p.is_file()]
    assert SECRET not in left, "the staged plaintext copy survived the redaction"
    assert OTHER in left
