"""2.1 Track B — the engine's half of watched folders (`canongraph/sources.py`).

The desktop watcher ingests through the ordinary `/v1/ingest_file` route and then records where
the document lives. These tests drive the REAL REST app (TestClient over build_http_app), because
the contract the Rust watcher depends on is the HTTP one: which doc_id a file resolves to, that a
move keeps its document, that a deleted file is ARCHIVED (facts kept) rather than forgotten, and
that the new write is gated like every other.
"""
import hashlib
import os

import pytest
from starlette.testclient import TestClient

TOKEN = "t"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work")
    P.create_profile("other")
    P.set_active_profile("work")
    S._reset_backend()
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, S, tmp_path
    S._reset_backend()


def _sha(p) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def _watch_ingest(client, path, root, profile=None, rel=None, was_root=None, watch_id=None):
    """Exactly what the Rust watcher does: resolve -> ingest_file -> record."""
    params = {"sha256": _sha(path), "path": str(path), "rel": rel or os.path.relpath(path, root)}
    if was_root:
        params["was_root"] = list(was_root)
        params["root"] = str(root)
    if watch_id:
        params["watch_id"] = watch_id
    if profile:
        params["profile"] = profile
    r = client.get("/api/v1/sources/resolve", params=params)
    assert r.status_code == 200, r.text
    res = r.json()
    body = {"path": str(path), "doc_id": res["doc_id"]}
    if profile:
        body["profile"] = profile
    ing = client.post("/api/v1/ingest_file", json=body)
    assert ing.status_code == 200, ing.text
    rec = {"doc_id": res["doc_id"], "path": str(path), "state": "present", "root": str(root),
           "sha256": params["sha256"]}
    if watch_id:
        rec["watch_id"] = watch_id
    if profile:
        rec["profile"] = profile
    if res["why"] != "duplicate":
        assert client.post("/api/v1/sources/record", json=rec).status_code == 200
    return res, ing.json()


def _sources(client, profile=None):
    params = {"profile": profile} if profile else {}
    return client.get("/api/v1/sources", params=params).json()["sources"]


def test_a_watched_file_is_recorded_with_its_path(api):
    client, S, tmp = api
    root = tmp / "Projects"
    root.mkdir()
    f = root / "plan.md"
    f.write_text("# Plan\nAcme will ship the harbour crane in May.\n")
    res, ing = _watch_ingest(client, f, root)
    assert res == {"doc_id": "plan.md", "why": "new"}
    assert ing["extracted"] is True
    src = _sources(client)["plan.md"]
    assert src["path"] == str(f) and src["root"] == str(root) and src["state"] == "present"


def test_an_edit_is_a_new_version_of_the_same_document(api):
    client, S, tmp = api
    f = tmp / "notes.md"
    f.write_text("first draft about Acme\n")
    _watch_ingest(client, f, tmp)
    f.write_text("second draft about Acme and Beta\n")
    res, ing = _watch_ingest(client, f, tmp)
    assert res["why"] == "same_path" and res["doc_id"] == "notes.md"
    assert len(S._store().document_versions("notes.md")) == 2


def test_a_rename_is_a_move_not_a_new_document(api):
    """The same bytes at a new name keep their document (and its facts); only the path moves.

    DELIBERATE-BREAK (applied, failed, restored): deleting the `moved` branch in
    `sources.resolve` — the renamed file resolves as `new`, becomes a second document named
    `renamed.md`, and the doc-count assertion fails."""
    client, S, tmp = api
    a = tmp / "draft.md"
    a.write_text("Board minutes: Maria Jensen appointed CFO.\n")
    _watch_ingest(client, a, tmp)
    b = tmp / "renamed.md"
    os.rename(a, b)
    # The watcher sees the old path vanish first and archives it...
    assert client.post("/api/v1/sources/record", json={
        "doc_id": "draft.md", "path": str(a), "state": "missing"}).status_code == 200
    # ...then the new path appears with the same bytes.
    res, ing = _watch_ingest(client, b, tmp)
    assert res["why"] == "moved" and res["doc_id"] == "draft.md"
    assert ing.get("unchanged") is True, "a move must not append a new version"
    docs = [d["doc_id"] for d in S._store().current_documents()]
    assert docs == ["draft.md"]
    src = _sources(client)["draft.md"]
    assert src["path"] == str(b) and src["state"] == "present"


def test_a_move_is_recognised_even_before_the_old_path_is_reported_missing(api):
    """FSEvents gives no ordering guarantee between the two halves of a rename."""
    client, S, tmp = api
    a = tmp / "one.md"
    a.write_text("Pieter de Vries leads the terminal project.\n")
    _watch_ingest(client, a, tmp)
    b = tmp / "two.md"
    os.rename(a, b)
    res, _ = _watch_ingest(client, b, tmp)
    assert res["why"] == "moved" and res["doc_id"] == "one.md"


def test_a_deleted_file_is_archived_not_forgotten(api):
    client, S, tmp = api
    f = tmp / "keep.md"
    f.write_text("Acme's CFO is Maria Jensen.\n")
    _watch_ingest(client, f, tmp)
    os.unlink(f)
    r = client.post("/api/v1/sources/record",
                    json={"doc_id": "keep.md", "path": str(f), "state": "missing"})
    assert r.status_code == 200 and r.json()["state"] == "missing"
    # The document is still there, searchable, with its text.
    assert [d["doc_id"] for d in S._store().current_documents()] == ["keep.md"]
    assert S._store().document_versions("keep.md")


def test_two_files_with_one_name_in_different_folders_stay_two_documents(api):
    client, S, tmp = api
    (tmp / "a").mkdir()
    (tmp / "b").mkdir()
    fa, fb = tmp / "a" / "README.md", tmp / "b" / "README.md"
    fa.write_text("Alpha project readme.\n")
    fb.write_text("Beta project readme, different words.\n")
    _watch_ingest(client, fa, tmp)
    res, _ = _watch_ingest(client, fb, tmp)
    assert res["why"] == "name_taken" and res["doc_id"] == "b/README.md"
    assert sorted(d["doc_id"] for d in S._store().current_documents()) == \
        ["README.md", "b/README.md"]


def test_a_file_already_dropped_by_hand_is_adopted_not_twinned(api):
    client, S, tmp = api
    f = tmp / "memo.md"
    f.write_text("The Antwerp lease was approved.\n")
    assert client.post("/api/v1/ingest_file", json={"path": str(f)}).status_code == 200
    copy = tmp / "memo copy.md"
    copy.write_bytes(f.read_bytes())
    res, _ = _watch_ingest(client, copy, tmp)
    assert res == {"doc_id": "memo.md", "why": "same_content"}
    assert [d["doc_id"] for d in S._store().current_documents()] == ["memo.md"]


def test_a_watch_can_feed_a_memory_that_is_not_the_active_one(api):
    client, S, tmp = api
    f = tmp / "side.md"
    f.write_text("Northwind Traders invoice 2231.\n")
    res, ing = _watch_ingest(client, f, tmp, profile="other")
    assert ing["extracted"] is True
    assert "side.md" in _sources(client, "other")
    assert "side.md" not in _sources(client)            # the active memory is untouched
    assert S._store().current_documents() == []


def test_an_unknown_memory_is_a_404_the_watcher_can_act_on(api):
    client, S, tmp = api
    f = tmp / "x.md"
    f.write_text("x\n")
    r = client.post("/api/v1/ingest_file", json={"path": str(f), "profile": "nope"})
    assert r.status_code == 404 and r.json()["reason"] == "unknown_memory"
    r = client.get("/api/v1/sources", params={"profile": "nope"})
    assert r.status_code == 404 and r.json()["reason"] == "unknown_memory"


def test_recording_an_unknown_document_is_refused(api):
    client, S, tmp = api
    r = client.post("/api/v1/sources/record",
                    json={"doc_id": "ghost.md", "path": str(tmp / "ghost.md"), "state": "present"})
    assert r.status_code == 404 and r.json()["reason"] == "unknown_document"
    r = client.post("/api/v1/sources/record",
                    json={"doc_id": "ghost.md", "path": "relative.md", "state": "present"})
    assert r.status_code in (400, 404)


def test_resolve_validates_its_inputs(api):
    client, S, tmp = api
    assert client.get("/api/v1/sources/resolve",
                      params={"sha256": "zz", "path": "/x"}).status_code == 400
    assert client.get("/api/v1/sources/resolve",
                      params={"sha256": "a" * 64, "path": "rel"}).status_code == 400


def test_record_is_gated_inside_the_verb_too(api, monkeypatch):
    client, S, tmp = api
    from canongraph import sources
    f = tmp / "g.md"
    f.write_text("gate\n")
    S.ingest_file(str(f))
    monkeypatch.setenv("CG_READ_ONLY", "1")
    with pytest.raises(PermissionError):
        sources.record(S, "g.md", str(f), "missing")


def test_formats_lists_what_the_engine_reads(api):
    client, S, tmp = api
    out = client.get("/api/v1/sources/formats").json()
    assert ".pdf" in out["extensions"] and ".md" in out["extensions"]
    assert ".png" in out["extensions"]
    assert "available" in out["ocr"]


# ── cg360: a watched folder that moved and was reconnected ────────────────────────────────────


def _reconnect_tree(tmp, old="Larch-Shared", new="Larch"):
    """The same shape under a renamed top folder: returns (old_root, new_root)."""
    return tmp / old / "Rowan", tmp / new / "Rowan"


def _move_tree(old_root, new_root):
    new_root.parent.mkdir(parents=True, exist_ok=True)
    os.rename(old_root, new_root)


def test_was_with_unchanged_bytes_is_a_move_of_the_same_document(api):
    client, S, tmp = api
    old, new = _reconnect_tree(tmp)
    old.mkdir(parents=True)
    f = old / "plan.md"
    f.write_text("Alder site plan: phase one opens in March.\n")
    _watch_ingest(client, f, old)
    _move_tree(old, new)
    nf = new / "plan.md"
    res, ing = _watch_ingest(client, nf, new, was_root=[str(old)])
    assert res == {"doc_id": "plan.md", "why": "moved", "previous_path": str(f)}
    assert ing.get("unchanged") is True
    assert [d["doc_id"] for d in S._store().current_documents()] == ["plan.md"]
    assert _sources(client)["plan.md"]["path"] == str(nf)


def test_was_with_changed_bytes_is_still_the_same_document(api):
    """DELIBERATE-BREAK: removing the `was` branch makes this `new` (a second document)."""
    client, S, tmp = api
    old, new = _reconnect_tree(tmp)
    old.mkdir(parents=True)
    f = old / "plan.md"
    f.write_text("Alder site plan: phase one opens in March.\n")
    _watch_ingest(client, f, old)
    _move_tree(old, new)
    nf = new / "plan.md"
    nf.write_text("Alder site plan: phase one opens in May, after the survey.\n")
    res, ing = _watch_ingest(client, nf, new, was_root=[str(old)])
    assert res["why"] == "moved" and res["doc_id"] == "plan.md"
    assert [d["doc_id"] for d in S._store().current_documents()] == ["plan.md"]
    assert len(S._store().document_versions("plan.md")) == 2
    # resolve writes nothing: a second ask without `was` still sees the same_path record of the new file
    assert _sources(client)["plan.md"]["path"] == str(nf)


def test_two_same_named_files_each_come_back_to_their_own_document(api):
    client, S, tmp = api
    old, new = _reconnect_tree(tmp)
    (old / "a").mkdir(parents=True)
    (old / "b").mkdir(parents=True)
    fa, fb = old / "a" / "README.md", old / "b" / "README.md"
    fa.write_text("Alpha readme, first words.\n")
    fb.write_text("Beta readme, other words.\n")
    _watch_ingest(client, fa, old)
    res, _ = _watch_ingest(client, fb, old)
    assert res["doc_id"] == "b/README.md"
    _move_tree(old, new)
    na, nb = new / "a" / "README.md", new / "b" / "README.md"
    na.write_text("Alpha readme, first words, edited.\n")
    nb.write_text("Beta readme, other words, edited.\n")
    # the second one first: no `was` match order should matter
    rb, _ = _watch_ingest(client, nb, new, was_root=[str(old)])
    ra, _ = _watch_ingest(client, na, new, was_root=[str(old)])
    assert (ra["doc_id"], ra["why"]) == ("README.md", "moved")
    assert (rb["doc_id"], rb["why"]) == ("b/README.md", "moved")
    assert sorted(d["doc_id"] for d in S._store().current_documents()) == ["README.md", "b/README.md"]


def test_was_that_still_exists_or_is_relative_is_ignored(api):
    client, S, tmp = api
    f = tmp / "plan.md"
    f.write_text("Alder site plan: phase one opens in March.\n")
    _watch_ingest(client, f, tmp)
    other = tmp / "copy" / "plan.md"
    other.parent.mkdir()
    other.write_text("Sorrel notes, unrelated words entirely.\n")
    # `was` is still on disk: not a move, the old behaviour (a same-named file is a stranger)
    res, _ = _watch_ingest(client, other, tmp, rel="plan.md", was_root=[str(tmp)])
    assert res["why"] == "name_taken"
    # a relative `was` is ignored the same way
    other2 = tmp / "copy2" / "plan.md"
    other2.parent.mkdir()
    other2.write_text("Birch notes, also unrelated words.\n")
    res2, _ = _watch_ingest(client, other2, tmp, rel="plan.md", was_root=["relative/dir"])
    assert res2["why"] == "name_taken"


def _two_readmes(client, old):
    (old / "a").mkdir(parents=True)
    fa = old / "a" / "README.md"
    fa.write_text("Alpha readme, first words.\n")
    _watch_ingest(client, fa, old)
    return fa


def test_a_new_same_named_file_resolved_first_gets_its_own_document(api):
    """DELIBERATE-BREAK: dropping the liveness rule lets sub2/README.md become a version of a/'s."""
    client, S, tmp = api
    old, new = _reconnect_tree(tmp)
    _two_readmes(client, old)
    _move_tree(old, new)
    (new / "sub2").mkdir()
    n2 = new / "sub2" / "README.md"
    n2.write_text("Sorrel readme, wholly different words.\n")
    r2, _ = _watch_ingest(client, n2, new, was_root=[str(old)], watch_id="w1")
    assert (r2["doc_id"], r2["why"]) == ("sub2/README.md", "name_taken")
    na = new / "a" / "README.md"
    ra, _ = _watch_ingest(client, na, new, was_root=[str(old)], watch_id="w1")
    assert (ra["doc_id"], ra["why"]) == ("README.md", "moved")
    assert sorted(d["doc_id"] for d in S._store().current_documents()) == ["README.md", "sub2/README.md"]
    assert len(S._store().document_versions("README.md")) == 1


def test_an_edited_byte_copy_gets_its_own_document_and_the_original_keeps_its_own(api):
    client, S, tmp = api
    old, new = _reconnect_tree(tmp)
    (old / "a").mkdir(parents=True)
    (old / "b").mkdir(parents=True)
    fa, fb = old / "a" / "x.md", old / "b" / "x.md"
    fa.write_text("Birch notes shared by two copies.\n")
    _watch_ingest(client, fa, old)
    fb.write_text("Birch notes shared by two copies.\n")
    r, _ = _watch_ingest(client, fb, old)  # a byte copy: a duplicate, never recorded
    assert r["why"] == "duplicate"
    _move_tree(old, new)
    nb = new / "b" / "x.md"
    nb.write_text("Birch notes shared by two copies, then edited.\n")
    rb, _ = _watch_ingest(client, nb, new, was_root=[str(old)], watch_id="w1")
    assert (rb["doc_id"], rb["why"]) == ("b/x.md", "name_taken")
    na = new / "a" / "x.md"
    ra, _ = _watch_ingest(client, na, new, was_root=[str(old)], watch_id="w1")
    assert (ra["doc_id"], ra["why"]) == ("x.md", "moved")
    assert sorted(d["doc_id"] for d in S._store().current_documents()) == ["b/x.md", "x.md"]


def test_two_previous_roots_rows_still_at_the_oldest_are_found(api):
    client, S, tmp = api
    oldest = tmp / "Larch-Old" / "Rowan"
    mid = tmp / "Larch-Mid" / "Rowan"
    new = tmp / "Larch" / "Rowan"
    oldest.mkdir(parents=True)
    f = oldest / "plan.md"
    f.write_text("Alder site plan: phase one opens in March.\n")
    _watch_ingest(client, f, oldest)
    _move_tree(oldest, new)  # moved twice before the engine heard: rows still say `oldest`
    nf = new / "plan.md"
    nf.write_text("Alder site plan: phase one opens in June.\n")
    res, _ = _watch_ingest(client, nf, new, was_root=[str(mid), str(oldest)])  # newest first
    assert res == {"doc_id": "plan.md", "why": "moved", "previous_path": str(f)}


def test_a_row_of_another_watch_at_the_was_path_is_not_matched(api):
    client, S, tmp = api
    old, new = _reconnect_tree(tmp)
    old.mkdir(parents=True)
    f = old / "plan.md"
    f.write_text("Alder site plan: phase one opens in March.\n")
    _watch_ingest(client, f, old, watch_id="w-other")
    _move_tree(old, new)
    nf = new / "plan.md"
    nf.write_text("Alder site plan: phase one opens in May.\n")
    res, _ = _watch_ingest(client, nf, new, was_root=[str(old)], watch_id="w-mine")
    assert res["why"] == "new"  # a different doc id would be needed; the name is `plan.md` so new
    # the same row seen by its own watch is found
    res2, _ = _watch_ingest(client, nf, new, was_root=[str(old)], watch_id="w-other")
    assert res2["why"] in ("moved", "same_path")


def test_without_was_root_the_answers_are_main_behaviour(api):
    client, S, tmp = api
    f = tmp / "plan.md"
    f.write_text("Alder site plan: phase one opens in March.\n")
    _watch_ingest(client, f, tmp)
    g = tmp / "copy" / "plan.md"
    g.parent.mkdir()
    g.write_text("Sorrel notes, unrelated words entirely.\n")
    r, _ = _watch_ingest(client, g, tmp)
    assert r["why"] == "name_taken" and r["doc_id"] == "copy/plan.md"
    r2, _ = _watch_ingest(client, f, tmp)
    assert r2["why"] == "same_path"


def _indexed(client, S, tmp, name, text):
    f = tmp / name
    f.write_text(text)
    S.ingest_file(str(f))
    return f


def test_record_with_expect_paths_only_moves_a_row_from_an_expected_place(api):
    client, S, tmp = api
    from canongraph import sources
    f = _indexed(client, S, tmp, "alder.md", "Alder notes.\n")
    old, new = str(tmp / "old" / "alder.md"), str(tmp / "new" / "alder.md")
    other = str(tmp / "elsewhere" / "alder.md")
    sources.record(S, "alder.md", old, "present")
    # matching: moved
    out = sources.record(S, "alder.md", new, "present", expect_paths=[other, old])
    assert out["path"] == new
    # idempotent: row already at path
    assert sources.record(S, "alder.md", new, "present", expect_paths=[old])["path"] == new
    # another place: refused, row unchanged
    with pytest.raises(sources.SourceElsewhere):
        sources.record(S, "alder.md", other, "present", expect_paths=[old])
    assert sources.list_sources(S, "alder.md")["alder.md"]["path"] == new
    # no expect_paths: behaves as before
    assert sources.record(S, "alder.md", other, "present")["path"] == other


def test_record_with_expect_paths_and_no_row_is_refused(api):
    client, S, tmp = api
    from canongraph import sources
    _indexed(client, S, tmp, "sorrel.md", "Sorrel notes.\n")
    with pytest.raises(sources.SourceElsewhere):
        sources.record(S, "sorrel.md", str(tmp / "new" / "sorrel.md"), "present",
                       expect_paths=[str(tmp / "old" / "sorrel.md")])
    assert sources.list_sources(S, "sorrel.md") == {}


def test_record_route_answers_409_source_elsewhere_and_validates_expect_paths(api):
    client, S, tmp = api
    _indexed(client, S, tmp, "rowan.md", "Rowan notes.\n")
    base = {"doc_id": "rowan.md", "path": str(tmp / "n" / "rowan.md"), "state": "present"}
    r = client.post("/api/v1/sources/record", json={**base, "expect_paths": [str(tmp / "o" / "rowan.md")]})
    assert r.status_code == 409 and r.json()["reason"] == "source_elsewhere"
    for bad in ("x", ["rel.md"], [3]):
        assert client.post("/api/v1/sources/record",
                           json={**base, "expect_paths": bad}).status_code == 400
    assert client.post("/api/v1/sources/record", json=base).status_code == 200
    ok = client.post("/api/v1/sources/record",
                     json={**base, "path": str(tmp / "m" / "rowan.md"),
                           "expect_paths": [base["path"]]})
    assert ok.status_code == 200
