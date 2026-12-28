"""cg200 — independent review of cg194 (a zip is read one file at a time). Each test here pins a
defect the review confirmed in the cg194 code and fails without its fix. Invented names only;
nothing large is written: the limits are patched small.
"""
import io
import zipfile

import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_STRICT_PROPERTIES", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_OCR_HELPER", "off")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("larch")
    P.set_active_profile("larch")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _zip(entries, method=zipfile.ZIP_DEFLATED) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", method) as z:
        for name, data in entries:
            z.writestr(name, data)
    return b.getvalue()


def _ids(S):
    return sorted(d["doc_id"] for d in S._store().current_documents())


def _count_reads(monkeypatch):
    from canongraph.extract import archive
    reads = []
    real = archive._read_entry

    def spy(zf, info, budget):
        reads.append(info.filename)
        return real(zf, info, budget)
    monkeypatch.setattr(archive, "_read_entry", spy)
    return reads


def _note(tag: str, n: int = 900) -> bytes:
    return (f"Larch {tag} note: the Graz lease clause was approved. " * 40).encode()[:n]


# ── 1. one byte budget for one dropped file, across every level of nesting ───────────────────

def test_a_zip_inside_a_zip_shares_the_dropped_files_decompressed_budget(S, tmp_path,
                                                                           monkeypatch):
    """cg194 gave every nested zip a FRESH `MAX_TOTAL_BYTES` (20 GB): a zip of 5,000 zips could
    make one dropped file decompress 5,000 x 20 GB. The budget is one per dropped file now."""
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 1000)
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 1500)
    inner = _zip([("deep note.txt", _note("alder"))])
    assert len(inner) < 400
    path = tmp_path / "Nested room.zip"
    path.write_bytes(_zip([("top note.txt", _note("outer")), ("inner.zip", inner)]))
    res = S.ingest_file(str(path))
    ids = _ids(S)
    assert "Nested room.zip/top note.txt" in ids
    # 900 (top note) + the inner zip (an entry, < 400) + 900 (its note) is past 1,500 for the
    # dropped file: the inner zip's note is not decompressed and is reported with the limit
    inner_row = next(c for c in res["children"] if c["doc_id"] == "Nested room.zip/inner.zip")
    assert "Nested room.zip/inner.zip/deep note.txt" not in ids, inner_row
    assert inner_row["children_summary"]["by_reason"] == {"archive_limit": 1}


def test_entries_of_a_zip_nested_too_deep_are_refused_without_being_decompressed(S, tmp_path,
                                                                                  monkeypatch):
    """cg194 decompressed every entry of a zip at the deepest level (up to its own 20 GB) only to
    refuse each one as "nested too deep". A refused entry is not read at all now."""
    reads = _count_reads(monkeypatch)
    l3 = _zip([("deepest note.txt", _note("deepest"))])
    l2 = _zip([("level two.zip", l3)])
    l1 = _zip([("level one.zip", l2)])
    path = tmp_path / "Deep room.zip"
    path.write_bytes(l1)
    res = S.ingest_file(str(path))
    assert "deepest note.txt" not in reads, reads
    deep = res["children"][0]["children_summary"]
    assert deep["not_added"] == 0                              # level two.zip itself is added
    ids = _ids(S)
    assert "Deep room.zip/level one.zip/level two.zip" in ids
    assert not any(i.endswith("deepest note.txt") for i in ids)


def test_entries_past_the_per_import_document_limit_are_not_decompressed(S, tmp_path,
                                                                         monkeypatch):
    """Past `MAX_CHILDREN_PER_IMPORT` every entry was still decompressed, then refused."""
    monkeypatch.setattr(S, "MAX_CHILDREN_PER_IMPORT", 2)
    reads = _count_reads(monkeypatch)
    path = tmp_path / "Larch data room.zip"
    path.write_bytes(_zip([(f"note {i}.txt", _note(str(i))) for i in range(6)]))
    res = S.ingest_file(str(path))
    assert reads == ["note 0.txt", "note 1.txt"], reads
    cs = res["children_summary"]
    assert (cs["imported"], cs["not_added"], cs["total"]) == (2, 4, 6)
    assert cs["by_reason"] == {"archive_limit": 4}


# ── 2. the zip's copy into the vault is made outside the write lock; children come from it ──

def _room(n=6):
    return [(f"folder {i % 2}/note {i:02d}.txt",
             f"Larch note {i}: the Graz lease clause {i} was approved.".encode()) for i in range(n)]


def test_the_dropped_zip_is_not_read_while_the_write_lock_is_held(S, tmp_path, monkeypatch):
    """cg194 hashed AND copied the whole dropped zip (several GB for a data room) inside
    `write_lock()` (`AssetStore.put_path`), so every other write of the project waited for it.
    Only a rename happens under the lock now."""
    import builtins
    import contextlib
    path = tmp_path / "Larch data room.zip"
    path.write_bytes(_zip(_room()))
    store_cls = type(S._store())
    real_lock = store_cls.write_lock
    depth = {"n": 0}
    under_lock = []

    @contextlib.contextmanager
    def lock(self, *a, **k):
        with real_lock(self, *a, **k):
            depth["n"] += 1
            try:
                yield
            finally:
                depth["n"] -= 1
    real_open = builtins.open

    def spy_open(file, mode="r", *a, **k):
        if depth["n"] and "r" in mode and str(file).endswith((".zip", ".tmp")):
            under_lock.append(str(file))
        return real_open(file, mode, *a, **k)
    monkeypatch.setattr(store_cls, "write_lock", lock)
    monkeypatch.setattr(builtins, "open", spy_open)
    res = S.ingest_file(str(path))
    monkeypatch.undo()
    assert res["extracted"] and res["children_summary"]["imported"] == 6
    assert under_lock == [], under_lock
    with open(S._asset_store().path_for(res["asset_id"]), "rb") as fh:
        assert fh.read() == path.read_bytes()                 # the vault keeps the very file
    assert res["byte_size"] == path.stat().st_size
    leftovers = [p.name for p in (tmp_path / "cg").rglob("*.tmp")]
    assert leftovers == [], leftovers


def _after_container_ingest(S, monkeypatch, container_id, action):
    real = S._ingest_document_impl

    def wrapped(*a, **k):
        out = real(*a, **k)
        if k.get("doc_id") == container_id:
            action()
        return out
    monkeypatch.setattr(S, "_ingest_document_impl", wrapped)


def test_a_zip_replaced_while_its_files_are_read_gives_the_children_of_the_stored_zip(
        S, tmp_path, monkeypatch):
    """cg194 reopened the DROPPED PATH to read the children after the listing and the vault copy
    were made: a zip replaced in between (a download finishing, a re-export) gave children from
    other bytes than those stored, under names of the old listing (or an IndexError that failed
    the row). The children are read from the vault's copy now."""
    path = tmp_path / "Larch data room.zip"
    path.write_bytes(_zip(_room(6)))
    other = _zip([("other.txt", b"Alder replacement file, nothing to do with Larch.")])
    _after_container_ingest(S, monkeypatch, "Larch data room.zip",
                            lambda: path.write_bytes(other))
    res = S.ingest_file(str(path))
    assert res["children_summary"]["imported"] == 6, res["children_summary"]
    ids = _ids(S)
    assert "Larch data room.zip/folder 0/note 00.txt" in ids
    assert "Larch data room.zip/other.txt" not in ids
    doc = S._store().get_document("Larch data room.zip/folder 1/note 05.txt")
    assert "clause 5 was approved" in doc["text"]


def test_a_zip_deleted_while_its_files_are_read_still_imports_every_file(S, tmp_path,
                                                                           monkeypatch):
    """cg194: the path gone after the listing -> every child "could not be reopened", all named
    "entry", "entry (2)", ... (ids nobody can recognise)."""
    path = tmp_path / "Larch data room.zip"
    path.write_bytes(_zip(_room(4)))
    _after_container_ingest(S, monkeypatch, "Larch data room.zip", path.unlink)
    res = S.ingest_file(str(path))
    assert res["children_summary"]["imported"] == 4, res["children"]
    assert not any("/entry" in c["doc_id"] for c in res["children"])


# ── 7. the header's "documents added so far" does not count files that were already there ────

def test_a_zip_being_read_says_how_many_documents_are_new_not_just_done(S, tmp_path,
                                                                         monkeypatch):
    """cg194's row carried only done / not_added, so the page's "N documents added so far" was
    `done - not_added`: re-dropping a data room with 3 new files said thousands were added. The
    row now carries `added` (new documents) while it is read."""
    from canongraph import import_queue as Q
    import canongraph.extract as X
    monkeypatch.setattr(Q, "PROGRESS_EVERY_S", 0)
    first = tmp_path / "first" / "Larch data room.zip"
    first.parent.mkdir()
    first.write_bytes(_zip(_room(4)))
    S.ingest_file(str(first), "Larch data room.zip")
    again = tmp_path / "Larch data room.zip"
    again.write_bytes(_zip(_room(6)))                      # the same 4 files and 2 new ones
    js = S._job_store()
    js.add_imports([str(again)], req_doc_id="Larch data room.zip")
    item = js.claim_import("test:1")
    real = X.from_bytes
    seen = []

    def spy(d, n):
        row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
        seen.append(row.get("inside"))
        return real(d, n)
    monkeypatch.setattr(X, "from_bytes", spy)
    Q._run_item(S, js, item)
    last = seen[-1]                     # read while the last new file is about to be parsed
    assert last["done"] == 5 and last["not_added"] == 0, last
    assert last.get("added") == 1, last                   # not 5: four were already there


# ── 5. the stall: a backend reset while another thread is opening the backend ────────────────

def test_a_reset_during_the_backend_open_does_not_deadlock_the_opener(S, monkeypatch):
    """The cg189 test that hung (`test_two_projects_are_read_side_by_side_by_their_own_readers`,
    faulthandler: a `_view_base_refresh` thread blocked in `_backend` -> `reindex.maybe_start` ->
    `_store` -> `_backend`, and the import request blocked behind it). `_reset_backend` set
    `_BACKEND = None` WITHOUT `_BACKEND_INIT_LOCK` while another thread was inside the open; that
    thread's own follow-up calls (`maybe_start`, `_catch_up_projection`, ...) then found no
    backend and tried to take the non-reentrant lock it already held: hung for ever, and every
    later first caller with it. In the app, a project switch while a background thread opens the
    project can do the same. A reset now waits for an open in progress."""
    import threading
    from canongraph import reindex
    S._reset_backend()
    real = reindex.maybe_start
    hooked = {"n": 0}

    def maybe_start(mod):
        if hooked["n"] == 0:
            hooked["n"] += 1
            t = threading.Thread(target=S._reset_backend, daemon=True)   # a concurrent reset
            t.start()
            t.join(0.5)
        return real(mod)
    monkeypatch.setattr(reindex, "maybe_start", maybe_start)
    done = threading.Event()

    def opener():
        S._store()
        done.set()
    th = threading.Thread(target=opener, daemon=True)
    th.start()
    assert done.wait(15), "the thread opening the backend deadlocked on its own lock"
    monkeypatch.setattr(reindex, "maybe_start", real)
    S._store()                                         # and the project still opens afterwards
