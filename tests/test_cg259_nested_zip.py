"""cg259 — a zip INSIDE a zip shows progress while it is read: the tray gets the inner archive's own
done of total, and the outer total grows as inner members are discovered. Depth limit kept
(MAX_CHILD_DEPTH = 2: the dropped zip is level 0, a zip in it level 1, a zip in that level 2; a zip
one level deeper is not opened and says so). Invented names; small generated files only."""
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


def _zip(entries) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    return b.getvalue()


def _notes(prefix, n):
    return [(f"{prefix}{i:02d}.txt", f"Larch note {prefix}{i}. The Antwerp lease clause {i}.".encode())
            for i in range(n)]


def _drop(tmp_path, entries, name="Larch data room.zip"):
    p = tmp_path / name
    p.write_bytes(_zip(entries))
    return str(p)


def _run(S, path, monkeypatch):
    from canongraph import import_queue as Q
    monkeypatch.setattr(Q, "PROGRESS_EVERY_S", 0)
    js = S._job_store()
    js.add_imports([path])
    item = js.claim_import("t:1")
    return js, item, Q


def test_inner_zip_files_are_reported_as_they_are_read_and_the_outer_total_grows(S, tmp_path, monkeypatch):
    inner = _zip(_notes("in", 6))
    path = _drop(tmp_path, _notes("out", 3) + [("Inner Room.zip", inner)])
    js, item, Q = _run(S, path, monkeypatch)
    writes = []
    real = js.set_import_progress
    js.set_import_progress = lambda *a: writes.append(a) or real(*a)
    Q._run_item(S, js, item)
    totals = [w[2] for w in writes]
    assert totals[0] == 4 and max(totals) == 4 + 6          # the outer total grew by the inner members
    inners = [w[5] for w in writes if len(w) > 5 and w[5]]
    assert inners and all(i["name"] == "Inner Room.zip" and i["total"] == 6 for i in inners)
    assert [i["done"] for i in inners][0] == 0 and max(i["done"] for i in inners) == 6
    assert inners == sorted(inners, key=lambda i: i["done"])
    assert writes[-1][5] is None                              # the inner line is gone at the end
    done = [w[1] for w in writes]
    assert done == sorted(done) and done[-1] == totals[-1] == 10


def test_row_view_carries_the_inner_line_while_reading_and_counts_all_levels_when_done(S, tmp_path, monkeypatch):
    path = _drop(tmp_path, _notes("out", 2) + [("Inner Room.zip", _zip(_notes("in", 5)))])
    js, item, Q = _run(S, path, monkeypatch)
    import canongraph.extract as X
    seen = []
    real = X.from_bytes

    def spy(d, n):
        row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
        seen.append(row.get("inside"))
        return real(d, n)
    monkeypatch.setattr(X, "from_bytes", spy)
    Q._run_item(S, js, item)
    assert any(i and i.get("inner", {}).get("name") == "Inner Room.zip" and i["inner"]["total"] == 5
               for i in seen)
    row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]]
    ins = row[0]["inside"]
    assert ins["finished"] and ins["total"] == 3 + 5            # 2 notes + the inner zip + its 5 members
    assert ins["imported"] == 8 and ins["not_added"] == 0
    assert "inner" not in ins


def test_inner_documents_are_all_imported_with_full_paths(S, tmp_path, monkeypatch):
    path = _drop(tmp_path, [("Inner Room.zip", _zip(_notes("in", 3)))])
    js, item, Q = _run(S, path, monkeypatch)
    Q._run_item(S, js, item)
    with S._bind_profile(None):
        ids = sorted(d["doc_id"] for d in S._store().current_documents())
    assert any(i.endswith("Inner Room.zip/in02.txt") for i in ids), ids


def test_depth_limit_is_kept_and_the_refusal_is_one_line_with_the_reason(S, tmp_path, monkeypatch):
    assert S.MAX_CHILD_DEPTH == 2
    lvl3 = _zip(_notes("deep", 2))
    lvl2 = _zip([("level three.zip", lvl3)] + _notes("two", 1))
    lvl1 = _zip([("level two.zip", lvl2)] + _notes("one", 1))
    path = _drop(tmp_path, [("level one.zip", lvl1)])
    js, item, Q = _run(S, path, monkeypatch)
    Q._run_item(S, js, item)
    row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
    refused = {n["name"]: n for n in row["inside"]["not_opened"] if n["reason_code"] == "archive_limit"}
    # dropped zip = level 0; the zip in it = 1; the zip in that = 2, which is read as a listing only:
    # its members (a note, and a zip) are one line each with the reason and the limit
    assert set(refused) == {"level one.zip/level two.zip/level three.zip",
                            "level one.zip/level two.zip/two00.txt"}
    assert all("2 levels" in n["reason"] for n in refused.values())
    assert row["state"] != "failed"                           # the rest of the import went on
    with S._bind_profile(None):
        ids = [d["doc_id"] for d in S._store().current_documents()]
    assert any(i.endswith("level one.zip/one00.txt") for i in ids)


def test_an_encrypted_or_damaged_inner_zip_is_one_line_and_the_rest_goes_on(S, tmp_path, monkeypatch):
    bad = b"PK\x03\x04 this is not really a zip"
    path = _drop(tmp_path, _notes("ok", 3) + [("broken.zip", bad)])
    js, item, Q = _run(S, path, monkeypatch)
    Q._run_item(S, js, item)
    row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
    ins = row["inside"]
    assert ins["imported"] >= 3 and ins["not_added"] == 1
    assert [n["name"] for n in ins["not_opened"]] == ["broken.zip"] and ins["not_opened"][0]["reason"]


def test_inner_not_opened_members_roll_up_to_the_dropped_file(S, tmp_path, monkeypatch):
    inner = _zip(_notes("in", 2) + [("../escape.txt", b"x")])
    path = _drop(tmp_path, [("Inner Room.zip", inner)])
    js, item, Q = _run(S, path, monkeypatch)
    Q._run_item(S, js, item)
    row = [r for r in Q.snapshot(S)["items"] if r["id"] == item["import_id"]][0]
    ins = row["inside"]
    assert ins["by_reason"].get("unsafe_path") == 1
    assert any(n["reason_code"] == "unsafe_path" and "Inner Room.zip" in n["name"] for n in ins["not_opened"])


class _Tracked(bytes):
    alive = 0
    peak = 0

    def __new__(cls, data):
        o = super().__new__(cls, data)
        cls.alive += 1
        cls.peak = max(cls.peak, cls.alive)
        return o

    def __del__(self):
        type(self).alive -= 1


def test_inner_zip_members_are_produced_one_at_a_time(S, tmp_path, monkeypatch):
    """The members of the inner zip are decompressed when reached and let go before the next: never
    all of them in memory (only the inner zip itself, compressed, is held while it is read)."""
    path = _drop(tmp_path, [("Inner Room.zip", _zip(_notes("in", 30)))])
    import canongraph.extract.archive as AR
    real = AR._read_entry
    monkeypatch.setattr(AR, "_read_entry", lambda zf, info, budget: _Tracked(real(zf, info, budget)))
    _Tracked.alive = _Tracked.peak = 0
    js, item, Q = _run(S, path, monkeypatch)
    Q._run_item(S, js, item)
    assert _Tracked.peak <= 3, _Tracked.peak
    with S._bind_profile(None):
        assert len(S._store().current_documents()) == 32   # the two listings and 30 notes
