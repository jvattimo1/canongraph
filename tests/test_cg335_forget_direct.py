"""cg335 — forgetting a document takes an AI app's unedited direct save that cites it, words and all; the person's own,
approved and edited blocks keep today's behaviour (citation removed, gap marked, their words kept). Invented data only
(Sorrel, Brandt, Birchgrove, Elmstead)."""
import json
import os
import zipfile

import pytest

from canongraph.overview import direct as DR, personal as PS, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, fake  # noqa: F401
from tests.test_cg324_workspace import QUOTE, doc_id, page, para, propose, _memo  # noqa: F401
from tests.test_cg328_direct import checked, saved  # noqa: F401

WORD = "Birchgrove"          # a word only the AI app's block carries
TAB_WORD = "Elmstead"


def run_of(did):
    return {"text": QUOTE, "cite": {"doc_id": did, "quote": QUOTE}}


def block_of(did, title=WORD):
    return {"kind": "text", "title": title, "content": {"blocks": [para(run_of(did))]}}


def leaks(root, word):
    out = []
    for d, _dirs, files in os.walk(root):
        for f in files:
            try:
                with open(os.path.join(d, f), "rb") as fh:
                    if word.encode() in fh.read():
                        out.append(os.path.join(d, f))
            except OSError:
                pass
    return out


def everywhere(S, tmp_path, word):  # noqa: N803
    """Every place the words could be: the project's files, the page, the text an AI app reads, the kept pages."""
    from canongraph.overview import kept as KP
    ov = V.read(S, build=False)
    seen = json.dumps(ov) + json.dumps(KP.listing(S)) + json.dumps(S.pages()) + (V.text(S) if hasattr(V, "text") else "")
    return leaks(tmp_path, word), word in seen


def add_block(S, did, tab="glance", title=WORD):  # noqa: N803
    return saved(propose({"type": "add_block", "tab_id": tab, "block": block_of(did, title)}))


def on_page(S, bid_word):  # noqa: N803
    return [b for t in page(S) for b in t["blocks"] if bid_word in json.dumps(b.get("title") or "") + json.dumps(b.get("data"))]


def forget_by(how, S, did):  # noqa: N803
    if how == "redact":
        S.redact(did)
    elif how == "purge":
        prov = next((ev["payload"] or {}).get("_prov") or {} for ev in S._store().read_events()
                    if ev["kind"] == "document" and did in str(ev["payload"]))
        out = S.purge(**{k: v for k, v in prov.items() if k in ("actor", "source_doc_id", "schema_version")}, confirm=True)
        assert out.get("purged_events", 0) >= 1, out
    else:                                                  # a CLI process: the same forget, from another process
        from canongraph import forgetting
        forgetting.forget_from_another_process(S._resolved().data_dir, [did], store=S._store())


@pytest.mark.parametrize("how", ["redact", "purge", "cli"])
def test_forgetting_removes_the_unedited_direct_block_and_its_words_everywhere(checked, fake, tmp_path, how):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    add_block(S, did)
    assert on_page(S, WORD) and leaks(tmp_path, WORD)            # it is there, and on disk, before
    forget_by(how, S, did)
    disk, shown = everywhere(S, tmp_path, WORD)
    assert disk == [] and not shown and not on_page(S, WORD)
    row = V.read(S, build=False)["recent_changes"][0]
    assert WORD not in json.dumps(row) and row["text"].startswith("A section added by ") and "was forgotten." in row["text"]


def test_the_direct_save_record_stays_with_app_date_and_the_reason_but_no_words(checked, fake):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    pid = add_block(S, did)
    S.redact(did)
    from canongraph.overview import factsheet as F
    rec = next(p for p in F.payloads(S._store(), "direct_save") if p["pid"] == pid)
    assert rec["by"] and rec["at"] and rec["removed"] is True and rec["removed_for"] == ["a document"] and "Sorrel" not in json.dumps(rec)
    assert rec["ops"] == [] and rec["summary"] == "" and rec["what"] == "" and rec["why"] == []
    assert WORD not in json.dumps(rec) and QUOTE not in json.dumps(rec)
    row = V.read(S, build=False)["recent_changes"][0]
    assert row["id"] == pid and row["undone"] is True and row["undo"] is False
    assert row["text"] == f"A section added by {rec['by']} was removed because {rec['removed_for'][0]} was forgotten."


def test_the_record_names_the_document_when_the_engine_redacts_it(checked, fake):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    add_block(S, did)
    S.redact(did)
    assert "because a document was forgotten" in V.read(S, build=False)["recent_changes"][0]["text"]


def test_a_direct_block_the_person_edited_keeps_todays_behaviour(checked, fake, tmp_path):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    add_block(S, did)
    bid = on_page(S, WORD)[0]["id"]
    mine = {"blocks": [para({"text": "Birchgrove in my own words. ", "cite": {"doc_id": did, "quote": QUOTE}})]}
    from canongraph.overview import workspace as W
    PS.add_op(S, W.seal_op(S, {"op": "block_edit", "block": bid, "content": mine}))
    S.redact(did)
    b = next(b for t in page(S) for b in t["blocks"] if b["id"] == bid)
    runs = b["data"]["content"]["blocks"][0]["runs"]
    assert "cite" not in runs[0] and runs[0]["gap"] is True and "my own words" in runs[0]["text"]
    assert b["data"]["forgotten"] == 1


def test_the_persons_own_and_an_approved_block_stay(checked, fake, monkeypatch):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    from canongraph.overview import agent as AG
    from tests.test_cg324_workspace import _ok
    from canongraph.overview import workspace as W  # noqa: F401
    _memo(S, did)                                                           # the person's own
    monkeypatch.setenv("CG_OVERVIEW_DIRECT", "ask")                          # one the person approves
    pid = _ok(propose({"type": "add_block", "tab_id": "glance", "block": block_of(did, "Approved " + TAB_WORD)}))
    PS.answer_proposal(S, pid, True)
    S.redact(did)
    t1 = next(t for t in page(S) if t["id"] == "t1")
    assert "This is my own view." in json.dumps(t1) and "Brandt is 18%." in json.dumps(t1)
    approved = [b for t in page(S) for b in t["blocks"] if b.get("title") == "Approved " + TAB_WORD]
    assert len(approved) == 1 and approved[0]["data"]["forgotten"] == 1
    assert QUOTE in json.dumps(approved[0]["data"]["content"])               # their words stay (the citation goes)


def test_a_tab_the_direct_save_added_goes_when_it_is_left_empty(checked, fake):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    saved(propose({"type": "add_tab", "title": TAB_WORD + " view", "blocks": [block_of(did)]}))
    assert any(t["title"] == TAB_WORD + " view" for t in page(S))
    S.redact(did)
    assert not any(TAB_WORD in t["title"] for t in page(S))


def test_a_tab_stays_when_the_person_put_something_on_it_and_glance_never_goes(checked, fake):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    saved(propose({"type": "add_tab", "title": TAB_WORD + " view", "blocks": [block_of(did)]}))
    tid = next(t["id"] for t in page(S) if t["title"] == TAB_WORD + " view")
    PS.add_op(S, {"op": "block_add", "tab": tid, "block": {"id": "mine1", "kind": "note", "text": "my own note"}})
    add_block(S, did, "glance", WORD + " annex")
    S.redact(did)
    tabs = page(S)
    assert any(t["id"] == "glance" for t in tabs)
    t = next(t for t in tabs if t["id"] == tid)
    assert [b["id"] for b in t["blocks"]] == ["mine1"]
    assert not on_page(S, WORD)


def test_undo_of_an_already_removed_save_is_a_plain_no_op(checked, fake):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    pid = add_block(S, did)
    S.redact(did)
    before = len(S._store().read_events())
    out = DR.undo(S, pid)
    assert out["removed"] == 0 and out["kept"] == 0 and "already removed" in out["note"] and "forgotten" in out["note"]
    assert len(S._store().read_events()) == before


def test_a_waiting_proposal_citing_the_forgotten_document_leaves_no_words_on_disk(checked, fake, tmp_path, monkeypatch):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    monkeypatch.setenv("CG_OVERVIEW_DIRECT", "ask")
    from tests.test_cg324_workspace import _ok
    _ok(propose({"type": "add_block", "tab_id": "glance", "block": block_of(did, "Waiting " + WORD)}))
    assert leaks(tmp_path, WORD)
    S.redact(did)
    assert PS.proposals(S._store()) == [] and leaks(tmp_path, WORD) == []


def test_an_archive_after_the_forget_carries_no_words_of_it(checked, fake, tmp_path):
    S = checked  # noqa: N806
    _built(S, fake)
    did = doc_id(S)
    add_block(S, did)
    S.redact(did)
    from canongraph import portable
    out = tmp_path / "out"
    out.mkdir()
    path = portable.export_archive("larch", str(out))["path"]
    with zipfile.ZipFile(path) as z:
        assert all(WORD.encode() not in z.read(n) for n in z.namelist())
