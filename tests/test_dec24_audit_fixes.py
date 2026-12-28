"""24 Dec 2026 audit of the 22-23 Dec work: one test for each finding fixed here. Invented names only."""
import io
import os
import threading
import time
import zipfile

import pytest

from canongraph import bgpriority as bgp, lastgood, session_log as SL, slim, sources
from canongraph.calls import notcall, recheck as RC
from canongraph.extract import archive, from_bytes
from canongraph.extract.base import NotReadable
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg327_recheck_review import _bump, _ingest
from tests.test_office_zip_limits import _office


# -- 1 and 4: a plain picture in an Office file -----------------------------------------------------

@pytest.mark.parametrize("base", ["docx", "pptx", "xlsx"])
def test_an_office_file_with_a_plain_bitmap_is_read(base):
    data = _office(b"BM" + b"\xff" * (1200 * 800 * 3), "media/image1.bmp", base)
    assert from_bytes(data, f"invented.{base}").parser


def test_a_real_bomb_is_still_refused(monkeypatch):
    monkeypatch.setattr(archive, "OFFICE_RATIO_FLOOR", 5_000_000)     # the same rule at a size a test can make
    with pytest.raises(NotReadable):
        from_bytes(_office(b"\0" * 6_000_000, "media/x.bmp", "docx"), "invented.docx")


def _word_call(S, tmp_path):
    import docx
    d = docx.Document()
    for i, (who, what) in enumerate([("Rowan Ash", "The alder beds are dry this week."),
                                     ("Hazel Birch", "Then we water them at noon."),
                                     ("Rowan Ash", "Agreed, noon it is."),
                                     ("Hazel Birch", "I will bring the spruce counts.")]):
        d.add_paragraph(f"{who}   0:{i * 7 + 3:02d}")
        d.add_paragraph(what)
    p = tmp_path / "beds.docx"
    d.save(p)
    out = S.ingest_file(str(p))
    assert out.get("extracted") and isinstance(out.get("call"), dict), out
    return out["doc_id"]


def _over_the_limits(monkeypatch):
    monkeypatch.setattr(archive, "MAX_OFFICE_TOTAL_BYTES", 10)


def test_a_call_too_big_to_open_is_left_alone_by_the_recheck(S, tmp_path, monkeypatch):
    doc_id = _word_call(S, tmp_path)
    before = S._store().get_document(doc_id)["text"]
    _bump(monkeypatch)
    _over_the_limits(monkeypatch)
    RC.check_project(S)
    assert S._store().get_document(doc_id)["text"] == before
    out = notcall._not_a_call(S, doc_id)                              # nor by the person's own click
    assert out["code"] == "not_readable" and S._store().get_document(doc_id)["text"] == before


def test_a_move_that_can_neither_read_nor_put_back_keeps_the_only_copy(S, tmp_path, monkeypatch):
    doc_id = _word_call(S, tmp_path)
    store = S._store()
    doc = next(d for d in store.current_documents() if d["doc_id"] == doc_id)
    data = RC._original(S, doc_id)
    import hashlib
    verdict = {"data": data, "name": "beds.docx", "hash": hashlib.sha256(data).hexdigest(), "can_undo": False}
    st = RC._read_state(store)
    with monkeypatch.context() as m:
        m.setattr(notcall, "_ingest", lambda *a, **k: {"extracted": False, "reason": "invented failure"})
        assert RC.move(S, doc, verdict, st=st) is None
    op = RC._orig_path(S._resolved().data_dir, doc_id)
    assert op.read_bytes() == data
    assert [m["doc_id"] for m in RC._read_state(store)["moved"] if m.get("pending")] == [doc_id]
    st = RC._read_state(store)
    RC._reconcile(S, st)                                              # the next pass brings it back
    assert S._store().get_document(doc_id) is not None
    assert not op.exists()


# -- 5: making way for a call that waits for this very work ------------------------------------------

class _Store:
    _lock = None

    def log_signature(self):
        return (1, 1, 0)


@pytest.mark.parametrize("via", ["flight", "serve"])
def test_a_job_does_not_make_way_for_a_call_that_waits_for_it(via):
    store, inside = _Store(), threading.Event()

    def work():
        inside.set()
        for _ in range(3):
            time.sleep(0.05)
            bgp.stand_aside_for_tool()
        return 42

    def ask():
        if via == "flight":
            return lastgood.flight(store, "dates", work)
        return lastgood.serve(store, "dates", 1, work, stale_ok=True)[0]
    job = threading.Thread(target=ask, name="canongraph-model-warmup")
    job.start()
    assert inside.wait(5)
    bgp.tool_enter()
    try:
        t = time.monotonic()
        assert ask() == 42
        assert time.monotonic() - t < 2.0                   # it stood aside for up to 8 s before
    finally:
        bgp.tool_leave()
    job.join(10)


def test_the_limit_is_time_that_passed(monkeypatch):
    monkeypatch.setattr(bgp, "_MAX_TOOL_ASIDE", 0.3)
    real = time.sleep
    monkeypatch.setattr(bgp.time, "sleep", lambda s: real(s * 10))   # a slowed background thread
    bgp.tool_enter()
    try:
        out = {}

        def run():
            t = time.monotonic()
            bgp.stand_aside_for_tool()
            out["s"] = time.monotonic() - t
        th = threading.Thread(target=run, name="table-row-index")
        th.start()
        th.join(10)
    finally:
        bgp.tool_leave()
    assert out["s"] < 1.0


# -- 6: replacing a document's text -------------------------------------------------------------------

def test_replacing_a_document_asks_and_adding_one_does_not(S, monkeypatch):
    S.ingest_document("leases/harbor.md", "The rent is 410 a month.")
    S.ingest_document("notes/rent-1", "A note.")
    S.ingest_document("session-abc", "What was said.", source="session:abc")
    ask = lambda act, **kw: slim.needs_person(act, kw)  # noqa: E731
    ev = lambda d: [{"kind": "document", "payload": {"doc_id": d, "text": "x"}}]  # noqa: E731
    assert ask("ingest_document", doc_id="leases/harbor.md", text="The rent is 999 a month.")
    assert ask("ingest", events=ev("leases/harbor.md"))
    for new in ("leases/new.md", "notes/rent-1", "session-abc"):
        assert not ask("ingest_document", doc_id=new, text="x")
        assert not ask("ingest", events=ev(new))
    assert not ask("ingest", events=[{"kind": "entity", "entity_type": "company", "entity_key": "Larch"}])
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    out = slim.manage("ingest_document", {"doc_id": "leases/harbor.md", "text": "The rent is 999 a month."})
    assert "Nothing was changed" in out
    assert "410" in S._store().get_document("leases/harbor.md")["text"]


# -- 8 and 9: what earlier sessions concluded ---------------------------------------------------------

def _sessions(monkeypatch, *written):
    data = {f"s{i}": {"app": "claude-code", "start": 1_900_000_000 - i, "entries": [
        {"query": q, "tool": "search", "returned": [], "written": [("note", n) for n in notes]}]}
        for i, (q, notes) in enumerate(written)}
    monkeypatch.setattr(SL, "list_sessions", lambda root, n: [{"id": k, "app": v["app"]} for k, v in data.items()])
    monkeypatch.setattr(SL, "entries", lambda root, sid: data[sid])


def test_the_conclusions_line_keeps_its_instruction_and_whole_ids(monkeypatch):
    ids = [f"notes/{c * 70}-20301201-1200" for c in "abcd"]
    _sessions(monkeypatch, ("rent?", ids))
    line = next(ln for ln in SL.last_time_lines("x", {i: i for i in ids}, app="claude-code") if "conclusions" in ln)
    assert 'read(doc="<id>")' in line and len(line) <= 300
    shown = line.split("again): ")[1].split(" (+")[0].split("; ")
    assert shown and all(i in ids for i in shown) and line.endswith(f"(+{4 - len(shown)} more)")


def test_a_later_question_does_not_hide_the_conclusions(monkeypatch):
    _sessions(monkeypatch, ("one more thing?", []), ("rent?", ["notes/rent-1", "notes/removed-1"]))
    text = "\n".join(SL.last_time_lines("x", {"notes/rent-1": "Rent"}, app="claude-code"))
    assert "one more thing?" in text and "notes/rent-1" in text
    assert "notes/removed-1" not in text                             # forgotten since: a dead id is not offered


# -- 10: figures swapped between two versions ----------------------------------------------------------

BODY = "The operator expects depots to earn {} in year one and {} in year two after the conversion of the largest city sites."


@pytest.mark.parametrize("a,b", [(("410", "560"), ("560", "410")), (("410", "560"), ("(410)", "560")),
                                 (("410", "560"), ("-410", "560")), (("41", "56"), ("41%", "56"))])
def test_versions_that_say_different_things_are_two_hits(a, b):
    p = [{"chunk_id": f"{d}:v1:3:{d * 9}", "doc_id": d, "page": 4, "text": BODY.format(*f)} for d, f in (("m", a), ("n", b))]
    assert len(slim._one_per_text(p)[0]) == 2
    p[1]["text"] = p[0]["text"] + " "
    assert len(slim._one_per_text(p)[0]) == 1


# -- 12: one file from a broad folder --------------------------------------------------------------------

def test_one_file_opens_its_own_folder_only(tmp_path, monkeypatch):
    import sqlite3
    home = tmp_path / "home"
    (home / "Downloads").mkdir(parents=True)
    (home / "deal" / "sub").mkdir(parents=True)
    (home / "watched" / "sub").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    db = tmp_path / "s.sqlite"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE document_source (path TEXT, root TEXT, state TEXT)")
    c.executemany("INSERT INTO document_source VALUES (?,?,'present')",
                  [(str(home / "Downloads" / "a.pdf"), None), (str(home / "b.pdf"), None),
                   (str(home / "deal" / "c.pdf"), None), (str(home / "watched" / "d.pdf"), str(home / "watched"))])
    c.commit()
    monkeypatch.setattr(sources, "_db_path", lambda d: str(db))
    known = lambda *p: sources.in_known_folder("x", os.path.realpath(home.joinpath(*p)))  # noqa: E731
    assert known("deal", "x.pdf") and known("watched", "sub", "x.pdf")
    for p in (("Downloads", "x.pdf"), ("x.pdf",), ("deal", "sub", "x.pdf"), ("taxes", "x.pdf")):
        assert not known(*p), p


# -- 13: the save reminder ---------------------------------------------------------------------------------

def test_the_reminder_is_per_project_and_a_saved_answer_counts(monkeypatch):
    from types import SimpleNamespace
    now = {"d": "/larch"}
    monkeypatch.setattr(slim, "_S", lambda: SimpleNamespace(_resolved=lambda: SimpleNamespace(data_dir=now["d"], name="n")))
    monkeypatch.setattr(slim, "_SAVE_STATE", {"calls": 0, "saved": False, "project": None})
    monkeypatch.setattr(slim, "SAVE_REMINDER_ON", [True])
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    said = lambda n: sum(slim._save_reminder("r") != "r" for _ in range(n))  # noqa: E731
    assert "kept otherwise" not in slim.SAVE_REMINDER
    assert said(3) == 1
    slim._note_manage("save_answer", "write", {}, {"id": 3})
    assert said(20) == 0
    now["d"] = "/alder"
    assert said(20) == 2


# -- what changed: disagreements do not crowd out the rest ----------------------------------------------------

@pytest.mark.parametrize("conflicts,others,want", [(20, 20, (6, 6)), (20, 2, (10, 2)), (20, 0, (12, 0)), (3, 20, (3, 9)), (2, 3, (2, 3))])
def test_an_imports_short_list_keeps_room_for_what_is_new(conflicts, others, want):
    from canongraph.changes import _cut
    got = _cut([{"kind": "conflict"}] * conflicts + [{"kind": "new_figure"}] * others, 12)
    kinds = [g["kind"] for g in got]
    assert (kinds.count("conflict"), kinds.count("new_figure")) == want
