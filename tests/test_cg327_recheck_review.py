"""cg327 - an independent review of cg323 (calls/recheck.py): the re-check must never move a real call,
must lose nothing the person made, and must survive an interruption. Every name is invented (plants and
trees, or the repository's own fictional call fixtures). No model is called, nothing leaves the Mac."""
import json
import os
from pathlib import Path

import pytest

from canongraph.calls import calllist, notcall, parsers as PA, recheck as RC, service, summary
from tests import calls_fixtures as F
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (two projects, a queue folder)
from tests._calm_memory import calm_memory  # noqa: F401  (memory pressure reads "ok")
from tests.test_cg323_call_recheck import _old_call, _is_call, _is_document, _state


@pytest.fixture(autouse=True)
def _fresh(S):
    calllist.reset()
    yield
    calllist.reset()


def _bump(monkeypatch):
    monkeypatch.setattr(PA, "READER_VERSION", PA.READER_VERSION + 1)


def _ingest(S, tmp_path, name, data, doc_id=None):
    p = tmp_path / name
    p.write_bytes(data)
    out = S.ingest_file(str(p), doc_id) if doc_id else S.ingest_file(str(p))
    assert out.get("extracted"), out
    return out["doc_id"]


_SHORT_VTT = (b"WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Rowan Ash>Morning, the alder beds are dry.\n\n"
              b"00:00:05.000 --> 00:00:08.000\n<v Hazel Birch>Then we water them at noon.\n\n"
              b"00:00:09.000 --> 00:00:12.000\n<v Rowan Ash>Agreed, noon it is.\n")
_TIMES_IN_SPEECH = ("Rowan Ash: Can we meet at 9:30 AM tomorrow about the larch seedlings?\n"
                    "Hazel Birch: 9:30 works, or 10:15 AM if the cedar delivery is late.\n"
                    "Rowan Ash: Let us say 9:30 then, and lunch at 12:00.\n"
                    "Hazel Birch: Fine. I will bring the spruce counts.\n").encode()
_INITIALS = ("RA: The maple tier needs a new price.\n"
             "HB: I think twelve per tray is fair.\n"
             "RA: Twelve it is, and the willow tier stays.\n"
             "HB: Agreed. I will update the list today.\n").encode()


def _real_calls():
    out = {name: fn() for name, fn in F.ALL.items()}
    out.update({"short.vtt": _SHORT_VTT, "times-said.txt": _TIMES_IN_SPEECH, "initials.txt": _INITIALS})
    return out


# -- check 1: it never moves a real call ---------------------------------------------------------------

def test_a_real_transcript_in_every_format_is_never_moved(S, tmp_path, monkeypatch):
    docs = []
    for name, data in sorted(_real_calls().items()):
        d = _ingest(S, tmp_path, name, data)
        if _is_call(S, d):                          # only what today's reader took for a call is a real call
            docs.append(d)
    assert len(docs) >= len(F.ALL)
    _bump(monkeypatch)
    out = RC.check_project(S)
    assert out["done"] is True and out["moved"] == 0, _state(S)["moved"]
    assert all(_is_call(S, d) for d in docs)


def test_a_real_transcript_stored_under_another_name_is_never_moved(S, tmp_path, monkeypatch):
    """The re-check reads the file under its document id; the import read it under the file's name."""
    docs = [_ingest(S, tmp_path, "zoom.vtt", F.zoom_vtt(), doc_id="Weekly alder sync"),
            _ingest(S, tmp_path, "otter.txt", F.otter_txt(), doc_id="larch/notes.md"),
            _ingest(S, tmp_path, "t.docx", F.teams_docx(), doc_id="cedar-call")]
    docs = [d for d in docs if _is_call(S, d)]
    assert docs
    _bump(monkeypatch)
    assert RC.check_project(S)["moved"] == 0
    assert all(_is_call(S, d) for d in docs)


def _asset_path(S, doc_id):
    vs = S._store().document_versions(doc_id)
    return S._asset_store().path_for(vs[-1]["asset_id"])


def test_a_call_whose_stored_original_is_truncated_is_never_moved(S, tmp_path, monkeypatch):
    """The asset store is content-addressed: bytes that no longer match their hash are not the original,
    and a verdict on them would replace the call's complete text with a fragment."""
    doc = _ingest(S, tmp_path, "zoom.vtt", F.zoom_vtt())
    assert _is_call(S, doc)
    p = _asset_path(S, doc)
    os.chmod(p, 0o600)
    data = Path(p).read_bytes()
    Path(p).write_bytes(data[:120])                  # a cut-off copy (a disk error, a half-restored backup)
    assert PA.detect(data[:120], "zoom.vtt") is None
    _bump(monkeypatch)
    assert RC.check_project(S)["moved"] == 0
    assert _is_call(S, doc)


# -- check 2 and 3: nothing the person made is lost, an interruption is safe ------------------------------

def _summary_file(S, doc):
    d = Path(S._resolved().data_dir) / "call-summaries"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{summary._key(doc)}.json"


def test_an_undo_that_fails_keeps_the_summary_for_the_next_try(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "rowan")
    f = _summary_file(S, doc)
    f.write_text(json.dumps({"engine": "rules", "summary": "A forum about rowan."}))
    RC.check_project(S)
    kept = Path(S._resolved().data_dir) / "call-recheck" / f"{RC._key(doc)}.json"
    assert kept.exists()
    real, calls = notcall._ingest, []

    def flaky(S_, name, doc_id, data):
        calls.append(name)
        if len(calls) == 1:
            return {"extracted": False, "reason": "the disk was busy"}
        return real(S_, name, doc_id, data)
    monkeypatch.setattr(notcall, "_ingest", flaky)
    assert RC.undo(S, doc)["code"] == "restore_failed"
    assert _is_document(S, doc)
    assert kept.exists()                                             # the summary is still kept
    monkeypatch.setattr(notcall, "_ingest", real)
    assert RC.undo(S, doc)["restored"] is True                       # and the next try brings it back
    assert json.loads(f.read_text())["summary"] == "A forum about rowan."


def test_a_crash_after_the_move_still_tells_the_person_and_offers_the_undo(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "sorrel")
    f = _summary_file(S, doc)
    f.write_text(json.dumps({"engine": "rules", "summary": "A forum about sorrel."}))
    real = RC._write_state
    n = []

    def dies(store, st):
        n.append(1)
        if any(not m.get("pending") for m in st.get("moved") or []):
            raise KeyboardInterrupt("the app was quit")             # the move is done, its record not yet
        return real(store, st)
    monkeypatch.setattr(RC, "_write_state", dies)
    with pytest.raises(KeyboardInterrupt):
        RC.check_project(S)
    monkeypatch.setattr(RC, "_write_state", real)
    assert _is_document(S, doc)
    RC.check_project(S)                                              # the next start
    rows = RC.notice(S)["moved"]
    assert [r["doc_id"] for r in rows] == [doc]
    assert RC.undo(S, doc)["restored"] is True and _is_call(S, doc)
    assert json.loads(f.read_text())["summary"] == "A forum about sorrel."


def test_a_crash_in_the_middle_of_the_move_loses_neither_the_document_nor_its_summary(S, tmp_path, monkeypatch):
    doc, _p = _old_call(S, tmp_path, monkeypatch, "thyme")
    f = _summary_file(S, doc)
    f.write_text(json.dumps({"engine": "rules", "summary": "A forum about thyme."}))
    real = notcall._ingest
    monkeypatch.setattr(notcall, "_ingest", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt("quit")))
    with pytest.raises(KeyboardInterrupt):
        RC.check_project(S)                                          # forgotten, not yet read again
    monkeypatch.setattr(notcall, "_ingest", real)
    assert not S._store().get_document(doc) or not _is_call(S, doc)
    RC.check_project(S)                                             # the next start finishes the move
    assert _is_document(S, doc)
    assert [r["doc_id"] for r in RC.notice(S)["moved"]] == [doc]
    assert RC.undo(S, doc)["restored"] is True and _is_call(S, doc)
    assert json.loads(f.read_text())["summary"] == "A forum about thyme."


# -- check 7: READER_VERSION cannot be forgotten ------------------------------------------------------

def _reader_rules_sha():
    """The reader's code (calls/parsers.py) as the interpreter sees it: comments, docstrings and the two
    pins themselves left out, so only a change to what it does changes the hash."""
    import ast
    import hashlib
    import inspect
    tree = ast.parse(inspect.getsource(PA))
    keep = []
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            names = [t.id for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
                     if isinstance(t, ast.Name)]
            if set(names) & {"READER_VERSION", "READER_RULES_PINS"}:
                continue
        keep.append(node)
    for node in ast.walk(ast.Module(body=keep, type_ignores=[])):
        body = getattr(node, "body", None)
        if (isinstance(body, list) and body and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str)):
            node.body = body[1:] or [ast.Pass()]
    return hashlib.sha256(ast.dump(ast.Module(body=keep, type_ignores=[])).encode()).hexdigest()


def test_a_change_to_the_reader_cannot_be_made_without_bumping_its_version():
    pins = getattr(PA, "READER_RULES_PINS", None)
    assert isinstance(pins, dict) and pins, "parsers.READER_RULES_PINS is missing"
    now = _reader_rules_sha()
    assert pins.get(PA.READER_VERSION) == now, (
        "calls/parsers.py changed. If what the reader takes for a call or refuses changed, BUMP "
        f"READER_VERSION (every stored call from a file is then checked again, calls/recheck.py) and "
        f"pin the new version: READER_RULES_PINS[{PA.READER_VERSION + 1}] = {now!r}. A change that "
        "cannot change any verdict still needs the bump: the pin of a version is never edited.")
    assert max(pins) == PA.READER_VERSION                            # a pin for every version, none ahead
    assert list(pins.values()).count(now) == 1                       # no going back to an older reader


# -- check 2: the kept copy and the undo records across redaction and forgetting -------------------------

def _moved_with_summary(S, tmp_path, monkeypatch, tag):
    doc, _p = _old_call(S, tmp_path, monkeypatch, tag)
    _summary_file(S, doc).write_text(json.dumps({"engine": "rules", "summary": f"A forum about {tag}."}))
    return doc


def test_redacting_another_document_keeps_the_undo_of_a_moved_one(S, tmp_path, monkeypatch):
    a = _moved_with_summary(S, tmp_path, monkeypatch, "aspen")
    b = _ingest(S, tmp_path, "poplar-notes.txt", b"The poplar grove needs thinning before spring.\n")
    RC.check_project(S)
    assert [r["doc_id"] for r in RC.notice(S)["moved"]] == [a]
    S.redact(b)
    assert [r["doc_id"] for r in RC.notice(S)["moved"]] == [a]
    assert RC.undo(S, a)["restored"] is True
    assert json.loads(_summary_file(S, a).read_text())["summary"] == "A forum about aspen."


def test_redacting_a_moved_document_removes_its_kept_copy_and_its_line(S, tmp_path, monkeypatch):
    a = _moved_with_summary(S, tmp_path, monkeypatch, "linden")
    RC.check_project(S)
    kept = Path(S._resolved().data_dir) / "call-recheck" / f"{RC._key(a)}.json"
    assert kept.exists()
    S.redact(a)
    assert not kept.exists()
    assert RC.notice(S)["moved"] == []                               # its name is not said again
    assert all(m["doc_id"] != a for m in _state(S)["moved"])


def test_a_redaction_by_another_process_keeps_the_undo_of_a_moved_document(S, tmp_path, monkeypatch):
    from canongraph import forgetting
    a = _moved_with_summary(S, tmp_path, monkeypatch, "hawthorn")
    RC.check_project(S)
    forgetting.forget_from_another_process(S._resolved().data_dir, ["some-other-document.txt"])
    assert [r["doc_id"] for r in RC.notice(S)["moved"]] == [a]
    assert RC.undo(S, a)["restored"] is True
    assert json.loads(_summary_file(S, a).read_text())["summary"] == "A forum about hawthorn."


# -- check 6: a credential pinned to one project sees and dismisses only that project's line ----------------

def test_a_caller_pinned_to_one_project_sees_and_dismisses_only_its_own(S, tmp_path, monkeypatch):
    from canongraph.curator import tokens as CT
    other = next(n for n in ("tidewater", "copperline") if n != S._active_name())
    d_open, _ = _old_call(S, tmp_path, monkeypatch, "openfir")
    d_other, _ = _old_call(S, tmp_path, monkeypatch, "otherfir", project=other)
    RC.run_once(S)
    RC.run_once(S)
    assert {r["doc_id"] for r in RC.notice_all(S)["moved"]} == {d_open, d_other}
    grant = CT.Grant(*[None] * len(CT.Grant._fields))._replace(profile=S._active_name())
    tok = CT.CURRENT.set(grant)
    try:
        assert [r["doc_id"] for r in RC.notice_all(S)["moved"]] == [d_open]
        RC.dismiss_all(S)
    finally:
        CT.CURRENT.reset(tok)
    assert [r["doc_id"] for r in RC.notice_all(S)["moved"]] == [d_other]   # the other project's line stays


# -- check 3: a pass that fails on one document -----------------------------------------------------------

def test_a_move_that_fails_on_one_document_does_not_stop_the_pass_or_repeat_for_ever(S, tmp_path, monkeypatch):
    bad, _ = _old_call(S, tmp_path, monkeypatch, "a-bad")
    good, _ = _old_call(S, tmp_path, monkeypatch, "b-good")
    real = notcall._not_a_call

    def fails(S_, doc_id, project=None):
        if doc_id == bad:
            raise RuntimeError("the store said no")
        return real(S_, doc_id, project)
    monkeypatch.setattr(notcall, "_not_a_call", fails)
    out = RC.check_project(S)
    assert out["done"] is True and out["moved"] == 1
    assert _is_call(S, bad) and _is_document(S, good)
    assert [r["doc_id"] for r in RC.notice(S)["moved"]] == [good]
    assert RC.check_project(S)["ran"] is False                     # skipped until the next version


# -- check 4: a project of 1,500 documents with 200 calls (invented) ----------------------------------------

def _vtt(i):
    return (f"WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Rowan Ash>Grove {i}: the alder beds are dry.\n\n"
            f"00:00:05.000 --> 00:00:08.000\n<v Hazel Birch>Then we water grove {i} at noon.\n\n"
            f"00:00:09.000 --> 00:00:12.000\n<v Rowan Ash>Agreed for grove {i}.\n").encode()


def test_a_pass_over_200_calls_among_1500_documents_is_bounded(S, tmp_path, monkeypatch):
    import time
    for i in range(200):
        _ingest(S, tmp_path, f"grove-{i:03d}.vtt", _vtt(i))
    for i in range(1300):
        _ingest(S, tmp_path, f"note-{i:04d}.txt", f"Note {i} about the willow nursery and its {i} trays.\n".encode())
    assert len(service.call_documents(S._store())) == 200
    _bump(monkeypatch)
    t0 = time.perf_counter()
    out = RC.check_project(S)
    took = time.perf_counter() - t0
    print(f"\ncg327 measure: one pass over 200 calls among 1,500 documents took {took:.2f} s")
    assert out["checked"] == 200 and out["moved"] == 0 and out["done"] is True
    assert took < 30


def test_a_new_version_imported_while_the_pass_looks_is_never_moved(S, tmp_path, monkeypatch):
    """Another process (an AI app's engine) imports a real transcript as the new version of the file between
    the verdict and the move: the move must not act on bytes it did not judge."""
    doc, _p = _old_call(S, tmp_path, monkeypatch, "juniper")
    real = RC.judge

    def judged_then_replaced(S_, d):
        v = real(S_, d)
        if v is not None and d["doc_id"] == doc:
            q = tmp_path / "juniper-new" / doc
            q.parent.mkdir()
            q.write_bytes(_SHORT_VTT)
            S_.ingest_file(str(q), doc)
            assert _is_call(S_, doc)
        return v
    monkeypatch.setattr(RC, "judge", judged_then_replaced)
    RC.check_project(S)
    assert _is_call(S, doc)
    assert RC.notice(S)["moved"] == []


def test_forgetting_a_call_removes_its_stored_follow_through_result(S, tmp_path, monkeypatch):
    """`call-summaries/<key>.since.json` quotes the call; a move, a redaction or a purge must not leave it."""
    doc, _p = _old_call(S, tmp_path, monkeypatch, "olive")
    side = _summary_file(S, doc).with_name(f"{summary._key(doc)}.since.json")
    side.write_text(json.dumps({"doc_id": doc, "sig": [1], "since_last": {"said": "the olive grove sale"}}))
    S.redact(doc)
    assert not side.exists()
