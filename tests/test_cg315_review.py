"""cg315 - the independent review of cg312 (the call-summary writer is given the project's names and facts).
Each test fails on the branch as the author left it. Invented data only (plants and trees); fake callers only."""
import pytest

from canongraph import consent, providers  # noqa: F401
from canongraph.calls import summary
from canongraph.calls import summary_context as SC
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg279_summaries_on import (  # noqa: F401
    Fake, REPLY, agree, auto, client, fake, filed_call, invented_call, settle)
from tests.test_cg308_summary import PartsFake, pfake, long_call, _transcript_rows  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg312_summary_context import seeded, reading_on, EXPECTED_BODY  # noqa: F401


# ── R1 (check 1): a project switch between reading the call and building the block ───────────

def test_a_project_switch_after_the_call_was_read_sends_no_block(Sx, fake, seeded, monkeypatch):
    """The call is read from project A; the person opens project B before the block is built: B's names
    must not go with A's transcript (the block is read from whatever project is open)."""
    agree()
    reading_on(Sx)
    doc = filed_call(Sx)
    real = summary._call_text
    n = [0]

    def read_then_switch(S, d):
        out = real(S, d)
        n[0] += 1
        name = f"birch-project-{n[0]}"
        monkeypatch.setattr(Sx, "_active_name", lambda: name)     # the person opens another project
        return out
    monkeypatch.setattr(summary, "_call_text", read_then_switch)
    out = summary.generate(Sx, doc)
    assert fake.prompts and all("<project>" not in p for p in fake.prompts)
    assert out.get("project_context") is False


def test_for_send_refuses_when_the_open_project_is_not_the_calls(Sx, fake, seeded):
    agree()
    reading_on(Sx)
    doc = filed_call(Sx)
    assert SC.for_send(Sx, doc, "claude-code", project=Sx._active_name())[0] == EXPECTED_BODY
    body, why = SC.for_send(Sx, doc, "claude-code", project="birch-project")
    assert body is None and "switched" in why


# ── R2 (check 2): invisible characters from a document cannot ride in a name ────────────────

def test_invisible_and_control_characters_in_a_name_are_removed(seeded):
    seeded["base"]["sec"]["people"][0]["name"] = "Hazel​ Birch‮field⁦\x1b[2J­"
    seeded["base"]["sec"]["customers"][0]["name"] = "Oak﻿ Holdings\u0000"
    body = SC.build(None)
    for ch in ("​", "‮", "⁦", "\x1b", "­", "﻿", "\x00"):
        assert ch not in body, repr(ch)
    assert "Hazel Birchfield[2J" in body and "Oak Holdings" in body


# ── R3 (checks 2 and 5): the block is the page as the person sees it, with the page's labels ───

def _page_base(Sx):
    from canongraph.overview import build as B
    base = B.pending_base(Sx, "ready")
    base.update(state="ready", on=True, name="Larch Enrollment Systems",
                subject={"name": "Larch Enrollment Systems", "by": "documents", "names": ["LES"]})
    rev = {"id": "f1", "slot": "revenue", "value": "2.4", "unit": "million EUR", "period": "FY2025",
           "source": {"document": "Larch CIM.pdf", "doc_id": "d1"}}
    base["sec"].update(
        tiles=[{"key": "revenue", "label": "Revenue", "pending": False, "fact": rev}],
        people=[{"id": "p0", "name": "Hazel Birchfield", "role": "Chief Executive"}],
        key_measures={"rows": [{"id": "km:gm", "label": "Gross margin", "unit": "%",
                                "cells": {"FY2024": {"id": "km:gm:FY2024", "slot": "km|gm|FY2024", "value": "41",
                                                     "unit": "%", "period": "FY2024",
                                                     "source": {"document": "Larch model.xlsx", "doc_id": "d3"}}}}]},
        customers=[{"id": "c1", "name": "Oak Holdings",
                    "share": {"id": "f2", "slot": "t_customers|oak holdings|share", "value": "31", "unit": "%",
                              "source": {"document": "Old customer list.xlsx", "doc_id": "d-gone"}}}])
    from canongraph.overview import page as PG
    base["cells"] = PG.cell_index(base["sec"])
    return base


@pytest.fixture()
def paged(Sx, monkeypatch):
    from canongraph.overview import view
    reading_on(Sx)
    box = {"base": _page_base(Sx)}
    monkeypatch.setattr(view, "saved", lambda S: box["base"])
    monkeypatch.setattr(view, "_live_docs", lambda s: {"d1": "Larch CIM.pdf", "d3": "Larch model.xlsx"})
    return box


def test_the_block_carries_the_persons_correction_and_not_a_withdrawn_one(Sx, paged):
    from canongraph.overview import personal
    assert "- Revenue: 2.4 million EUR (FY2025) | Larch CIM.pdf" in SC.build(Sx)
    idx = {"f1": dict(paged["base"]["cells"]["f1"], doc_id=None)}     # the invented document is not in the store
    assert personal.correct(Sx, "f1", "2.7", index=idx)["kept"]
    body = SC.build(Sx)
    assert "- Revenue: 2.7 million EUR (FY2025) | Larch CIM.pdf" in body and "2.4" not in body
    personal.undo_correction(Sx, "f1", index=idx)
    body = SC.build(Sx)
    assert "- Revenue: 2.4 million EUR (FY2025) | Larch CIM.pdf" in body and "2.7" not in body


def test_fact_lines_carry_the_labels_the_page_shows_not_slot_words(Sx, paged):
    body = SC.build(Sx)
    assert "- Gross margin: 41 % (FY2024) | Larch model.xlsx" in body
    assert "km " not in body and "km|" not in body and "t_" not in body


def test_a_fact_whose_document_has_gone_is_not_sent(Sx, paged):
    body = SC.build(Sx)
    assert "Old customer list.xlsx" not in body and "Oak Holdings" in body      # the name stays, the fact goes


def test_a_key_measure_the_person_hid_is_not_sent(Sx, paged):
    from canongraph.overview import personal
    personal.measure_hide(Sx, "km:gm", "Gross margin", [], True)
    assert "Gross margin" not in SC.build(Sx)


# ── R4 (check 5): documents_say needs the line's OWN document, not a piece of another name ───────

from tests.test_cg312_summary_context import docs24, FIG_LINES, _fig  # noqa: E402,F401


@pytest.mark.parametrize("doc", ["CIM", "Larch", "pdf", "l", "Larch CIM.pdf | x"])
def test_documents_say_with_a_piece_of_a_document_name_is_dropped(docs24, doc):
    block = SC.build(None)
    reply = {"figures": [_fig("Revenue", "2.5 million", "00:10", {"value": "2.4 million", "document": doc})]}
    out, _ = summary.validate(reply, FIG_LINES, "t", "management", project_block=block)
    assert "documents_say" not in out["figures"][0]


def test_documents_say_cannot_take_its_number_from_a_names_line(docs24):
    docs24["base"]["sec"]["people"][0]["role"] = "Chief Executive, 7.5 million options"
    block = SC.build(None)
    reply = {"figures": [_fig("Revenue", "2.5 million", "00:10", {"value": "7.5 million", "document": "Hazel Birchfield"})]}
    out, _ = summary.validate(reply, FIG_LINES, "t", "management", project_block=block)
    assert "documents_say" not in out["figures"][0]


def test_documents_say_matches_the_document_whatever_its_case(docs24):
    block = SC.build(None)
    reply = {"figures": [_fig("Revenue", "2.5 million", "00:10", {"value": "2.4 million", "document": "larch cim.pdf"})]}
    out, _ = summary.validate(reply, FIG_LINES, "t", "management", project_block=block)
    assert out["figures"][0]["documents_say"]["document"] == "Larch CIM.pdf"      # the block's own spelling


def test_documents_say_cannot_take_its_number_from_the_period(docs24):
    block = SC.build(None)
    reply = {"figures": [_fig("Revenue", "2.5 million", "00:10", {"value": "2025", "document": "Larch CIM.pdf"})]}
    out, _ = summary.validate(reply, FIG_LINES, "t", "management", project_block=block)
    assert "documents_say" not in out["figures"][0]


# ── R5 (check 5): a name from the block that nothing said on the call is near cannot come in ────

from tests.test_cg312_summary_context import _lines  # noqa: E402

HEARD = _lines([
    (10, "Hazel Birchfield", "ALS signed the nursery contract last week."),
    (60, "Rowan Fernley", "We moved the plant records into Maple Leger in March, revenue was two point five million."),
])


def _reply(text, heading="Nursery contract", title="Nursery call"):
    return {"title": title, "context": [{"text": text, "ts": "00:10"}],
            "topics": [{"heading": heading, "points": [{"text": "The records moved.", "ts": "01:00"}]}],
            "figures": [{"measure": "Revenue", "value": "2.5 million", "period": None, "ts": "01:00"}]}


@pytest.mark.parametrize("text", [
    "Willow Parks signed the nursery contract.",          # a customer of the block, never said
    "Oak Holdings is the customer behind the contract.",  # another, with a generic word only half-said
    "The contract runs on Seedling Planner.",             # a product of the block, never said
])
def test_an_item_with_a_block_name_that_was_not_said_is_dropped(seeded, text):
    block = SC.build(None)
    out, dropped = summary.validate(_reply(text), HEARD, "t", "management", project_block=block)
    assert out["context"] == [] and dropped >= 1


@pytest.mark.parametrize("text", [
    "LES signed the nursery contract.",                         # "ALS" misheard: the documents' spelling
    "Larch Enrollment Systems (LES) signed the nursery contract.",
    "The plant records moved into Maple Ledger.",              # "Maple Leger" said
    "Hazel Birchfield said the contract is signed.",           # a speaker
])
def test_an_item_with_a_block_name_that_was_said_or_misheard_is_kept(seeded, text):
    block = SC.build(None)
    out, dropped = summary.validate(_reply(text), HEARD, "t", "management", project_block=block)
    assert [c["text"] for c in out["context"]] == [text] and dropped == 0


def test_a_heading_a_title_and_a_figure_with_an_unsaid_name_do_not_stand(seeded):
    block = SC.build(None)
    reply = _reply("LES signed.", heading="Willow Parks renewal", title="Call with Elm Cloud Hosting")
    reply["figures"][0]["measure"] = "Revenue from Willow Parks"
    out, dropped = summary.validate(reply, HEARD, "Nursery call", "management", project_block=block)
    assert out["topics"] == [] and out["title"] == "Nursery call" and out["figures"] == []
    assert dropped == 2 and out["figures_dropped"] == 1


def test_without_a_block_nothing_is_checked_for_names(seeded):
    out, dropped = summary.validate(_reply("Willow Parks signed the nursery contract."), HEARD, "t", "management")
    assert len(out["context"]) == 1 and dropped == 0


# ── R6 (check 6): the block does not move how a long call is split (nor the per-part counter keys) ──

def _parts_of(Sx, pfake, doc):
    for f in summary._auto_dir().glob("*"):
        f.unlink()
    summary._PART_DONE.clear()
    summary._DAY.clear()
    pfake.prompts.clear()
    out = summary.generate(Sx, doc)
    parts = [p for p in pfake.prompts if "<transcript>" in p]
    return out, parts, [tuple(_transcript_rows(p)) for p in parts]


@pytest.mark.parametrize("max_chars", [7000, 8000, 9000, 10000, 11000, 12000])
def test_a_block_never_changes_the_split_of_a_long_call(Sx, pfake, seeded, monkeypatch, max_chars):
    """A provider whose own limit sets the room (Codex, the model on this Mac, a command): adding the block
    used to shrink the room, so the call was split elsewhere and each part had a NEW counter key (fresh
    sends). The split is now the one without a block; the block goes when it fits each part."""
    from canongraph import reading
    doc = long_call(Sx)
    agree()
    monkeypatch.setattr(summary, "MAX_PROMPT_CHARS", 10 ** 6)
    prov = providers.get("claude-code")
    monkeypatch.setattr(prov, "max_chars", lambda: max_chars)
    reading.save_settings(Sx, engine="off")
    out0, p0, rows0 = _parts_of(Sx, pfake, doc)
    assert out0["engine"] == "claude" and out0["project_context"] is False and len(p0) > 1
    reading_on(Sx)
    out1, p1, rows1 = _parts_of(Sx, pfake, doc)
    assert out1["engine"] == "claude"
    assert rows1 == rows0                                        # the same parts, so the same counter keys
    assert all(len(p) <= max_chars for p in p1)
    assert out1["project_context"] == all("<project>" in p for p in p1)
    if max_chars >= 9000:
        assert out1["project_context"] is True                  # a shortened block still goes


# ── R7 (check 3): the wording says what the block now is (the Overview as shown, corrections included) ──

@pytest.mark.parametrize("pid", ["claude-code", "codex", "command"])
def test_the_new_wording_says_the_facts_are_the_overviews_with_the_persons_corrections(pid):
    txt = consent.disclosure_text_for("call_summary_app", pid)
    assert "names and key facts shown on that project's Overview" in txt
    assert "with your corrections" in txt and "as its documents state them" not in txt
    assert txt.endswith("Nothing else is sent. The audio never leaves this Mac.")
