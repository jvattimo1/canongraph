"""cg194 — a zip of a whole data room is read ONE FILE AT A TIME, its row says how far it is, and
the Overview never says "no documents" while documents are arriving. Invented names only (a
"Larch data room.zip" of small generated text files); nothing here is large: the limits are
proved with small constants patched in.

What would fail without the change:
  * one-at-a-time: the reader built every child's bytes before the first was imported;
  * limits: 300 children / 1 GB cut a 1,500-file data room silently;
  * progress: the whole zip was ONE row that counted nothing until its last file;
  * Overview: a saved "empty" base (or a list read that failed mid-import) said "no documents".
"""
import email.message
import io
import time
import zipfile

import pytest

N = 40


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
    P.create_profile("alder")
    P.set_active_profile("larch")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _zip(entries) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    return b.getvalue()


def _room(n=N):
    return [(f"folder {i % 4}/note {i:03d}.txt", f"Larch note number {i}. The Antwerp lease "
             f"clause {i} was approved." .encode()) for i in range(n)]


def _drop(tmp_path, entries, name="Larch data room.zip"):
    p = tmp_path / name
    p.write_bytes(_zip(entries))
    return str(p)


def _ids(S, memory=None):
    with S._bind_profile(memory):
        return sorted(d["doc_id"] for d in S._store().current_documents())


# ── 1. one child at a time ───────────────────────────────────────────────────────────────────

class _Tracked(bytes):
    """A child's bytes that know when they are let go."""
    alive = 0
    peak = 0

    def __new__(cls, data):
        o = super().__new__(cls, data)
        cls.alive += 1
        cls.peak = max(cls.peak, cls.alive)
        return o

    def __del__(self):
        type(self).alive -= 1


def test_a_zip_by_path_holds_at_most_one_childs_bytes_at_a_time(S, tmp_path, monkeypatch):
    from canongraph.extract import archive
    _Tracked.alive = _Tracked.peak = 0
    real = archive._read_entry
    monkeypatch.setattr(archive, "_read_entry", lambda zf, info, b: _Tracked(real(zf, info, b)))
    res = S.ingest_file(_drop(tmp_path, _room()))
    assert res["children_summary"]["imported"] == N, res["children_summary"]
    assert _Tracked.peak == 1, f"{_Tracked.peak} children's bytes were alive at once"
    assert _Tracked.alive == 0


def test_the_zip_itself_is_not_read_whole_when_it_comes_by_path(S, tmp_path, monkeypatch):
    """The path import hands the zip to the vault by streaming; `bytes` of it never exist."""
    path = _drop(tmp_path, _room(5))
    from canongraph.vault.assets import AssetStore
    seen = {"put_bytes_big": 0}
    real_bytes = AssetStore.put_bytes

    def put_bytes(self, data, name):
        if name == "Larch data room.zip":
            seen["put_bytes_big"] += 1
        return real_bytes(self, data, name)
    monkeypatch.setattr(AssetStore, "put_bytes", put_bytes)
    res = S.ingest_file(path)
    assert res["extracted"] and res["stored"] and res["byte_size"] == len(open(path, "rb").read())
    assert seen == {"put_bytes_big": 0}       # cg200: staged by streaming, renamed under the lock
    # the stored copy is the very file ("open the original")
    with open(S._asset_store().path_for(res["asset_id"]), "rb") as fh:
        assert fh.read() == open(path, "rb").read()


def test_child_ids_equal_those_of_the_in_memory_path(S, tmp_path):
    entries = _room()
    path = _drop(tmp_path, entries)
    S.ingest_file(path)
    by_path = _ids(S, "larch")
    with S._bind_profile("alder"):                       # the same zip as BYTES (no path mode)
        S._ingest_file_bytes(open(path, "rb").read(), "Larch data room.zip", "Larch data room.zip",
                             source="Larch data room.zip", depth=0, budget={"children": 0})
    assert by_path == _ids(S, "alder") and len(by_path) == N + 1
    assert "Larch data room.zip/folder 1/note 001.txt" in by_path


def test_an_unchanged_reimport_reads_no_child(S, tmp_path, monkeypatch):
    import canongraph.extract as X
    path = _drop(tmp_path, _room())
    S.ingest_file(path)
    real = X.from_bytes
    parsed = []
    monkeypatch.setattr(X, "from_bytes", lambda d, n: parsed.append(n) or real(d, n))
    again = S.ingest_file(path)
    assert parsed == [], "a child was read again"
    assert again["children_summary"]["unchanged"] == N and again["children_summary"]["imported"] == 0


# ── 2. limits that fit a data room, still safe against a bomb ────────────────────────────────

def test_the_limits_fit_a_data_room():
    from canongraph.extract import archive
    import canongraph.server as srv
    assert archive.MAX_CHILDREN == 5000 and srv.MAX_CHILDREN_PER_IMPORT == 5000
    assert archive.MAX_ENTRIES == 20000
    assert archive.MAX_TOTAL_BYTES == 20 * 1024 ** 3 and archive.MAX_ENTRY_BYTES == 1024 ** 3


def test_children_past_the_limit_are_reported_with_a_reason_never_read(S, tmp_path, monkeypatch):
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "MAX_CHILDREN", 6)
    read = []
    real = archive._read_entry
    monkeypatch.setattr(archive, "_read_entry", lambda zf, i, b: read.append(i.filename)
                        or real(zf, i, b))
    res = S.ingest_file(_drop(tmp_path, _room(10)))
    cs = res["children_summary"]
    assert cs["imported"] == 6 and cs["not_added"] == 4 and cs["by_reason"] == {"archive_limit": 4}
    assert len(read) == 6, "an entry past the limit was decompressed"
    over = [c for c in res["children"] if c.get("reason_code") == "archive_limit"]
    assert len(over) == 4 and all("at most" in c["reason"] or "past that" in c["reason"]
                                  for c in over)
    assert "only the first 6 files" in S.get_document("Larch data room.zip")["text"]


def test_the_entries_listed_are_bounded(S, tmp_path, monkeypatch):
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "MAX_ENTRIES", 5)
    doc = archive.extract_zip(_zip(_room(9)), "x.zip")
    assert "4 more entries are not listed or read" in doc.text and len(doc.children) == 5


def test_an_entry_over_the_entry_limit_is_refused_unread(monkeypatch):
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 1000)
    read = []
    real = archive._read_entry
    monkeypatch.setattr(archive, "_read_entry", lambda zf, i, b: read.append(i.filename)
                        or real(zf, i, b))
    doc = archive.extract_zip(_zip([("big.txt", b"b" * 2000), ("ok.txt", b"fine")]), "x.zip")
    by = {c.name: c for c in doc.children}
    assert by["big.txt"].reason_code == "archive_limit" and by["ok.txt"].data == b"fine"
    assert read == ["ok.txt"]


def test_the_total_limit_is_enforced_while_reading(monkeypatch):
    from canongraph.extract import archive
    monkeypatch.setattr(archive, "MAX_ENTRY_BYTES", 1000)
    monkeypatch.setattr(archive, "MAX_TOTAL_BYTES", 1500)
    doc = archive.extract_zip(_zip([("a.txt", b"a" * 900), ("b.txt", b"b" * 900)]), "x.zip")
    by = {c.name: c for c in doc.children}
    assert by["a.txt"].data and by["b.txt"].reason_code == "archive_limit"


def test_the_bomb_rules_still_hold_while_reading_lazily(tmp_path):
    from canongraph.extract import archive
    sparse = b"\0" * (archive.RATIO_FLOOR * 3)               # 3 MB of zeros: ratio far above 200
    path = tmp_path / "x.zip"
    path.write_bytes(_zip([("../evil.txt", b"x"), ("__MACOSX/a", b"x"), (".hidden-file", b"x"),
                           ("bomb.bin", sparse), ("ok.txt", b"fine")]))
    doc = archive.extract_zip_path(str(path), "x.zip")
    by = {c.name: c for c in doc.children}
    assert by["evil.txt"].reason_code == "unsafe_path"
    assert by["bomb.bin"].reason_code == "archive_limit" and by["bomb.bin"].data is None
    assert by["ok.txt"].data == b"fine"
    assert not any("hidden-file" in n or "MACOSX" in n for n in by)


# ── 3. the row says how far it is ────────────────────────────────────────────────────────────

def _claimed(S, path):
    js = S._job_store()
    js.add_imports([path])
    return js, js.claim_import("test:1")


def test_inside_done_and_total_move_during_the_read_and_are_in_the_snapshot(S, tmp_path,
                                                                            monkeypatch):
    from canongraph import import_queue as Q
    import canongraph.extract as X
    monkeypatch.setattr(Q, "PROGRESS_EVERY_S", 0)
    js, item = _claimed(S, _drop(tmp_path, _room(12)))
    real = X.from_bytes
    seen = []

    def spy(d, n):
        row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
        seen.append((row["state"], row.get("inside")))
        return real(d, n)
    monkeypatch.setattr(X, "from_bytes", spy)
    Q._run_item(S, js, item)
    dones = [i["done"] for st, i in seen]
    assert all(st == "reading" for st, _ in seen) and all(i["total"] == 12 for _, i in seen)
    assert dones == sorted(dones) and dones[0] == 0 and dones[-1] == 11, dones
    assert len(set(dones)) > 5                               # it MOVES, child by child


def test_progress_is_written_at_most_once_a_second(S, tmp_path):
    from canongraph import import_queue as Q
    js, item = _claimed(S, _drop(tmp_path, _room()))
    writes = []
    real = js.set_import_progress
    js.set_import_progress = lambda *a: writes.append(a) or real(*a)
    Q._run_item(S, js, item)
    assert 2 <= len(writes) <= 4, f"{len(writes)} progress writes for {N} children"
    assert writes[0][1:] == (N, 0) or writes[0][1] == 0       # the first says: 0 of N
    assert writes[-1][1:3] == (N, N) or writes[-1][:3][1:] == (N, N)


def test_the_finished_row_keeps_counts_by_outcome_and_reason(S, tmp_path):
    from canongraph import import_queue as Q
    entries = _room(5) + [("secret.bin", b"\x00\x01"), ("../out.txt", b"x"),
                          ("deck.xyz", b"unknown type")]
    js, item = _claimed(S, _drop(tmp_path, entries))
    Q._run_item(S, js, item)
    row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
    ins = row["inside"]
    assert row["state"] in ("searchable", "done", "extracting")
    assert (ins["total"], ins["imported"], ins["not_added"]) == (8, 5, 3)
    assert ins["by_reason"] == {"unsafe_path": 1, "unsupported_type": 2}, ins["by_reason"]
    assert {n["name"] for n in ins["not_opened"]} == {"secret.bin", "out.txt", "deck.xyz"}
    assert all(n["reason"] for n in ins["not_opened"])


def test_a_long_list_keeps_the_first_not_added_and_counts_the_rest(S, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "MAX_CHILD_RESULTS", 3)
    entries = _room(4) + [(f"junk {i}.xyz", b"unknown") for i in range(7)]
    res = S.ingest_file(_drop(tmp_path, entries))
    cs = res["children_summary"]
    assert (cs["total"], cs["imported"], cs["not_added"]) == (11, 4, 7)
    assert cs["by_reason"] == {"unsupported_type": 7}
    assert len(res["children"]) == 3 and all(not c["extracted"] for c in res["children"])


def test_a_short_list_keeps_every_child(S, tmp_path):
    res = S.ingest_file(_drop(tmp_path, _room(5) + [("a.xyz", b"unknown")]))
    assert len(res["children"]) == 6


def test_a_zip_inside_a_zip(S, tmp_path):
    inner = _zip([("deep note.txt", b"The inner zip says Larch owns the Graz plant.")])
    res = S.ingest_file(_drop(tmp_path, [("top.txt", b"The outer note."), ("inner.zip", inner)],
                              "Nested room.zip"))
    ids = _ids(S)
    assert "Nested room.zip/inner.zip/deep note.txt" in ids and "Nested room.zip/top.txt" in ids
    assert res["children_summary"]["imported"] == 2


def test_a_mail_container_still_works(S, tmp_path):
    m = email.message.EmailMessage()
    m["Subject"] = "Larch lease"
    m["From"] = "a@larch.example"
    m["To"] = "b@alder.example"
    m.set_content("See the attached note.")
    m.add_attachment(b"The Antwerp lease was approved.", maintype="text", subtype="plain",
                     filename="lease note.txt")
    p = tmp_path / "thread.eml"
    p.write_bytes(m.as_bytes())
    res = S.ingest_file(str(p))
    assert res["children_summary"]["imported"] == 1
    assert "thread.eml/lease note.txt" in _ids(S)


# ── 6. resume ────────────────────────────────────────────────────────────────────────────────

def test_a_resumed_row_skips_what_was_already_imported(S, tmp_path, monkeypatch):
    from canongraph import import_queue as Q
    import canongraph.extract as X
    js, item = _claimed(S, _drop(tmp_path, _room(12)))
    real = X.from_bytes
    count = {"n": 0}

    def quit_midway(d, n):                      # the app quits while the 6th file is being read
        count["n"] += 1
        if count["n"] == 6:
            raise KeyboardInterrupt()
        return real(d, n)
    monkeypatch.setattr(X, "from_bytes", quit_midway)
    with pytest.raises(KeyboardInterrupt):
        Q._run_item(S, js, item)
    assert len(_ids(S)) == 1 + 5                # the listing and the five before the quit
    # next start: the dead owner's row is claimed again
    js._exec("UPDATE import_item SET owner='nowhere-host:1' WHERE import_id=?",
             (item["import_id"],))
    js._exec("UPDATE import_item SET owner='%s:999999' WHERE import_id=?"
             % __import__("socket").gethostname(), (item["import_id"],))
    assert js.recover_imports() == 1
    again = js.claim_import("test:2")
    assert again["import_id"] == item["import_id"]
    parsed = []
    monkeypatch.setattr(X, "from_bytes", lambda d, n: parsed.append(n) or real(d, n))
    Q._run_item(S, js, again)
    assert len(parsed) == 7, f"the 5 done were read again: {len(parsed)} reads"
    assert len(_ids(S)) == 13
    row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
    assert row["inside"]["unchanged"] == 5 and row["inside"]["imported"] == 7


# ── 5. the Overview ──────────────────────────────────────────────────────────────────────────

def _read(S):
    from canongraph.overview import view as V
    return V.read(S)


def test_the_overview_says_building_with_a_count_while_files_wait(S, tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("The Larch plant is in Graz.")
    S._job_store().add_imports([str(f)])                    # an upload is waiting, nothing read yet
    out = _read(S)
    assert out["header"]["state"] == "building" and out["header"]["importing"] is True
    assert out["header"]["documents"] == 0


def test_the_overview_is_empty_only_with_no_documents_and_no_upload(S):
    out = _read(S)
    assert out["header"]["state"] == "empty"


def test_a_saved_empty_base_does_not_hide_documents_that_arrived(S, monkeypatch):
    from canongraph.overview import build as B, view as V
    for i in range(3):
        S.ingest_document(f"note {i}", f"The Larch plant number {i} makes fasteners in Graz.")
    base = B.pending_base(S, "empty")
    base["n_docs"] = None                                   # saved before these arrived
    monkeypatch.setattr(V, "saved", lambda _S: base)
    out = _read(S)
    assert out["header"]["state"] == "building" and out["header"]["documents"] == 3
    base["n_docs"] = 3                                      # idle and judged: no key document
    out = _read(S)
    assert out["header"]["state"] == "empty" and out["header"]["documents"] == 3


def test_a_stale_empty_list_during_an_import_is_not_no_documents(S, tmp_path, monkeypatch):
    from canongraph.briefing import view as BV
    for i in range(3):
        S.ingest_document(f"note {i}", f"The Larch plant number {i} makes fasteners in Graz.")
    monkeypatch.setattr(BV, "last_live", lambda s, v: {})   # the list read came back empty
    out = _read(S)
    assert out["header"]["state"] == "building" and out["header"]["documents"] == 3


def test_a_poll_makes_no_list_query(S, tmp_path):
    from canongraph.briefing import view as BV
    f = tmp_path / "a.txt"
    f.write_text("The Larch plant is in Graz.")
    S._job_store().add_imports([str(f)])
    _read(S)                                                # the first read may list once
    s = S._store()
    sql = []
    real = s.query
    s.query = lambda q, *a, **k: sql.append(q) or real(q, *a, **k)
    try:
        for _ in range(4):
            _read(S)
    finally:
        del s.query
    assert not [q for q in sql if "doc_id" in q and "COUNT" not in q.upper()], sql
    assert len([q for q in sql if "COUNT" in q.upper()]) <= 1, "the count is cached, not asked per poll"
    assert BV is not None
