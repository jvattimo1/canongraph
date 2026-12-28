"""24 Dec 2026 review: the smaller findings (a held copy during "Not a call", the componentize cards,
a renamed main part in an Office file, a merge into something merged away)."""
import io
import os
import zipfile

import pytest

from canongraph import slim
from tests import calls_fixtures as F
from canongraph.extract import archive
from canongraph.extract.archive import NotReadable
from tests.test_cg154_calls_to_sort import S  # noqa: F401


def _zip(name, data):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, data)
    return buf.getvalue()


@pytest.mark.parametrize("head", [b"<?xml version='1.0'?><a>", b"\xef\xbb\xbf  <a>", b"\xff\xfe<\x00a\x00>\x00", b" " * 5000])
def test_a_document_part_named_like_a_picture_keeps_the_strict_limit(head):
    with pytest.raises(NotReadable):
        archive.check_zip_limits(_zip("word/document.bmp", head + b" " * 5_000_000))


def test_a_real_picture_keeps_the_wide_one():
    archive.check_zip_limits(_zip("word/media/plain.bmp", b"BM" + b"\x00" * 5_000_000))


def test_the_same_text_again_or_a_component_card_asks_nobody(S):
    S.ingest_document("lease.md", "The invented lease ends in 2031.", source="lease.md")
    S.ingest_document("component-card--a--b", "A card.", source="componentize:b")
    ask = slim.needs_person
    assert not ask("ingest_document", {"doc_id": "lease.md", "text": "The invented lease ends in 2031.", "source": "lease.md"})
    assert ask("ingest_document", {"doc_id": "lease.md", "text": "The invented lease ends in 2041."})
    assert ask("ingest_document", {"doc_id": "lease.md"})
    assert not ask("ingest_document", {"doc_id": "component-card--a--b", "text": "A newer card."})

    def doc(text):
        return {"kind": "document", "payload": {"doc_id": "lease.md", "text": text, "source": "lease.md"}}
    same = doc("The invented lease ends in 2031.")
    assert not ask("ingest", {"events": [same]})
    assert ask("ingest", {"events": [same, doc("Other.")]}) and ask("ingest", {"events": [doc("Other."), same]})


def _call(S, tmp_path):
    from canongraph.calls import service
    p = tmp_path / "harbor.vtt"
    p.write_bytes(F.zoom_vtt() if isinstance(F.zoom_vtt(), bytes) else F.zoom_vtt().encode())
    assert S.ingest_file(str(p))["extracted"]
    d = next(d for d in S._store().current_documents() if d["doc_id"] == "harbor.vtt")
    assert service.is_call(d)
    return p.read_bytes()


def _held(S):
    d = os.path.join(S._resolved().data_dir, "call-recheck")
    return [os.path.join(d, f) for f in (os.listdir(d) if os.path.isdir(d) else []) if f.endswith(".held")]


def test_not_a_call_that_fails_twice_keeps_the_file_and_undo_can_be_tried_again(S, tmp_path, monkeypatch):
    from canongraph.calls import notcall
    data = _call(S, tmp_path)
    real = notcall._ingest
    monkeypatch.setattr(notcall, "_ingest", lambda *a, **k: {"extracted": False, "reason": "disk full"})
    out = notcall._not_a_call(S, "harbor.vtt")
    assert out["code"] == "not_restored" and out["undo"] is True
    [kept] = _held(S)
    assert open(kept, "rb").read() == data and kept in out["error"]
    assert notcall._undo(S, "harbor.vtt")["code"] == "restore_failed"      # still full
    monkeypatch.setattr(notcall, "_ingest", real)
    assert notcall._undo(S, "harbor.vtt")["restored"] is True
    assert _held(S) == [] and S._store().get_document("harbor.vtt")


def test_an_ordinary_not_a_call_and_undo_leave_no_copy(S, tmp_path):
    from canongraph.calls import notcall
    _call(S, tmp_path)
    assert notcall._not_a_call(S, "harbor.vtt").get("is_call") is False
    assert _held(S) == []
    assert notcall._undo(S, "harbor.vtt")["restored"] is True
    assert _held(S) == [] and notcall._undo(S, "harbor.vtt")["code"] == "no_undo"


def test_a_merge_into_a_name_already_merged_away_equals_a_rebuild(S):
    def ent(n):
        return {"kind": "entity", "entity_type": "organization", "entity_key": n, "payload": {"properties": {"name": n}}}

    def merge(a, b):
        return {"kind": "merge", "entity_type": "organization", "payload": {
            "entity_type": "organization", "loser_key": a, "winner_key": b}}
    S.ingest([ent(n) for n in ("Xeno Ltd", "Yarrow Ltd", "Zephyr Ltd")])
    S.ingest([{"kind": "document", "payload": {"doc_id": "d.md", "text": "Xeno Ltd and others.", "source": "d.md",
                                              "links": [{"entity_type": "organization", "entity_key": "Xeno Ltd"}]}}])
    st = S._store()
    for a, b in (("Yarrow Ltd", "Zephyr Ltd"), ("Xeno Ltd", "Yarrow Ltd")):
        S.merge("organization", b, a)
    links = st.query("SELECT links FROM document WHERE doc_id='d.md'")[0]["links"]
    with st.write_lock():
        st.replay()
    assert st.query("SELECT links FROM document WHERE doc_id='d.md'")[0]["links"] == links


# -- second round ----------------------------------------------------------------------------------------------

def test_the_same_text_under_another_source_is_not_the_same_again(S):
    S.ingest_document("lease.md", "The invented lease ends in 2031.", source="lease.md")
    ask, same = slim.needs_person, "The invented lease ends in 2031."
    assert not ask("ingest_document", {"doc_id": "lease.md", "text": same, "source": "lease.md"})
    for src in ("componentize:x", "session:zz", "other.md"):
        assert ask("ingest_document", {"doc_id": "lease.md", "text": same, "source": src})
        assert ask("ingest", {"events": [{"kind": "document", "source": src, "payload": {"doc_id": "lease.md", "text": same}}]})
        assert ask("ingest", {"events": [{"kind": "document", "payload": {"doc_id": "lease.md", "text": same, "source": src}}]})


def _full_disk(monkeypatch, notcall):
    def no(*a, **k):
        raise OSError("No space left on device")
    monkeypatch.setattr(notcall, "write_private", no)


def test_nothing_is_forgotten_when_a_copy_cannot_be_kept(S, tmp_path, monkeypatch):
    from canongraph.calls import notcall
    _call(S, tmp_path)
    _full_disk(monkeypatch, notcall)
    assert notcall._not_a_call(S, "harbor.vtt")["code"] == "not_kept"
    assert S._store().get_document("harbor.vtt")


def test_a_reader_that_raises_is_put_back_like_one_that_says_no(S, tmp_path, monkeypatch):
    from canongraph.calls import notcall
    _call(S, tmp_path)
    real, n = notcall._ingest, []

    def once(*a, **k):
        n.append(1)
        if len(n) == 1:
            raise RuntimeError("reader fell over")
        return real(*a, **k)
    monkeypatch.setattr(notcall, "_ingest", once)
    assert notcall._not_a_call(S, "harbor.vtt")["code"] == "not_readable"
    assert S._store().get_document("harbor.vtt") and _held(S) == []


def test_a_permanent_forgetting_takes_a_copy_left_by_a_failed_move(S, tmp_path, monkeypatch):
    from canongraph.calls import notcall
    _call(S, tmp_path)
    real = notcall._ingest
    monkeypatch.setattr(notcall, "_ingest", lambda *a, **k: {"extracted": False})
    notcall._not_a_call(S, "harbor.vtt")
    assert len(_held(S)) == 1
    monkeypatch.setattr(notcall, "_ingest", real)
    notcall._UNDO.clear()                                # the app was closed
    assert S.ingest_file(str(tmp_path / "harbor.vtt"))["extracted"]
    S.forget_document("harbor.vtt", cascade=True)
    assert _held(S) == []


def test_a_takeaway_with_a_number_nobody_said_is_dropped():
    from canongraph.calls import summary as SM
    said = "revenue was two point five million last year and we have 40 sites. let us meet next friday at 3"
    bad = SM.numbers_not_said
    assert bad("Revenue was $900 million, Priya Shah confirmed", said) == ["$900 million"]
    assert bad("Revenue was 2.5 million across 40 sites", said) == []
    assert bad("They meet on 2 January 2026 to agree the plan", said) == []
    assert bad("The Q3 plan and the SOC2 report are open", said) == []
    assert bad("Margins fell 12%", said) == ["12%"]
    assert bad("They compared 3 vendors", said) == []


def test_the_same_text_without_its_source_is_asked_about(S):
    S.ingest_document("lease.md", "The invented lease ends in 2031.", source="lease.md")
    assert slim.needs_person("ingest_document", {"doc_id": "lease.md", "text": "The invented lease ends in 2031."})


def test_a_document_the_person_forgot_is_not_brought_back_by_undo(S, tmp_path):
    from canongraph.calls import notcall
    _call(S, tmp_path)
    notcall._not_a_call(S, "harbor.vtt")
    assert notcall._key(S, "harbor.vtt") in notcall._UNDO
    S.forget_document("harbor.vtt", cascade=True)
    assert notcall._key(S, "harbor.vtt") not in notcall._UNDO
