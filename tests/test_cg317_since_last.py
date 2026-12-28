"""cg317 part A - "Since the last call": the previous related call, and what became of its action items,
decided in code from the summaries and transcripts already stored. Every name is invented (plants and
trees); nothing calls a model and nothing leaves the machine."""
import json

import pytest

from canongraph.calls import calllist, followup, importer, service, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg279_summaries_on import client  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401

HB, RF, LO, IM = "Hazel Birchfield", "Rowan Fernley", "Linden Oakhurst", "Ivy Mossgrove"


def call(Sx, title, day, who, lines, project="copperline", people=True):
    """An invented call imported into `project` (None: unfiled); lines [(speaker, start_s, text)]."""
    args = {"title": title, "started": f"{day}T10:00:00Z", "source": {"platform": "Larch Meet"},
            "participants": [{"name": n} for n in who] if people else [],
            "segments": [{"speaker": s, "start_s": t, "text": x} for s, t, x in lines]}
    if project:
        args["project"] = project
    out = importer.import_call(Sx, args)
    assert out.get("added") or out.get("already_imported"), out
    return out["doc_id"] if project else out["id"]


def write(Sx, doc, items=(), **extra):
    """A stored written summary of `doc` with these action items [(text, owner, ts, due_date)]."""
    sm = {"title": "t", "action_items": [{"text": t, "owner": o, "ts": ts, "due": dd, "due_date": dd}
                                        for t, o, ts, dd in items]}
    sm.update(extra)
    summary._store(Sx, {"doc_id": doc, "engine": "claude", "model": "m", "created_at": 1, "summary": sm})


ITEMS = [
    ("Send the marked-up agreement to Fernley Mill", HB, "00:05", None),
    ("Check the notice period with finance", RF, "00:20", None),
    ("Draft the liability cap wording", LO, "00:30", "2026-03-03"),
    ("Collect the insurer letter", None, "00:40", None),
    ("Book the review meeting room", HB, "00:50", None),
]
FILLER = [(HB, 1, "Good morning, let us begin.")]
CALL2 = [
    (HB, 1, "Good morning, let us begin."),
    (RF, 40, "Fine."),
    (HB, 100, "I sent the marked-up agreement to Fernley Mill on Friday."),
    (RF, 200, "The notice period with finance is still being checked."),
    (RF, 300, "We will draft the liability cap wording tomorrow."),
]


@pytest.fixture()
def two(Sx):
    c1 = call(Sx, "Agreement markup", "2026-03-02", [HB, RF], FILLER + [(RF, 20, "Fine.")])
    write(Sx, c1, ITEMS)
    c2 = call(Sx, "Agreement follow-up", "2026-03-09", [HB, RF], CALL2)
    write(Sx, c2, [("Review the term sheet", RF, "01:10", None)])
    return Sx, c1, c2


def by_text(block):
    return {i["text"]: i for i in block["items"]}


# ── the previous call ────────────────────────────────────────────────────────────────────────

def _item(Sx, doc, who=None):
    write(Sx, doc, [("Order the seedling trays", who, "00:05", None)])
    return doc


def test_the_previous_call_is_the_latest_earlier_one_that_shares_a_person(Sx):
    a = _item(Sx, call(Sx, "A", "2026-03-02", [HB, RF], FILLER), HB)
    b = _item(Sx, call(Sx, "B", "2026-03-05", [LO, IM], [(LO, 1, "Hello there everyone.")]), LO)
    c = _item(Sx, call(Sx, "C", "2026-03-09", [RF, IM], [(RF, 1, "Hello there everyone.")]), RF)
    d = call(Sx, "D", "2026-03-12", [HB, "Alder Quince"], FILLER)
    prev = lambda x: (followup.previous_call(Sx, x) or {}).get("doc_id")  # noqa: E731
    assert prev(a) is None                      # nothing earlier
    assert prev(b) == a                         # nobody in common: the most recent earlier call with items
    assert prev(c) == b                         # Ivy, and B is the most recent of those sharing
    assert prev(d) == a                         # Hazel was on A: a shared person beats the more recent C


def test_an_earlier_call_with_nothing_to_follow_up_is_passed_over(Sx):
    a = _item(Sx, call(Sx, "A", "2026-03-02", [HB, RF], FILLER), HB)
    call(Sx, "Agenda", "2026-03-04", [HB], FILLER)                # filed as a call, no action items
    b = call(Sx, "B", "2026-03-09", [], [("Speaker 1", 1, "We carry on.")], people=False)
    assert followup.previous_call(Sx, b)["doc_id"] == a           # B names nobody; A is the last with items


def test_a_call_in_another_project_or_in_none_is_never_the_previous_one(Sx):
    a = _item(Sx, call(Sx, "A", "2026-03-02", [HB, RF], FILLER), HB)
    call(Sx, "Other project", "2026-03-04", [HB, RF], FILLER, project="tidewater")
    call(Sx, "Unfiled", "2026-03-05", [HB, RF], FILLER, project=None)
    b = call(Sx, "B", "2026-03-09", [HB], FILLER)
    assert followup.previous_call(Sx, b)["doc_id"] == a


def test_calls_that_carry_no_names_follow_the_most_recent_earlier_call(Sx):
    one = _item(Sx, call(Sx, "One", "2026-03-02", [], [("Speaker 1", 1, "We start now.")], people=False))
    two_ = _item(Sx, call(Sx, "Two", "2026-03-04", [], [("Speaker 1", 1, "We carry on.")], people=False))
    three = _item(Sx, call(Sx, "Three", "2026-03-09", [], [("Speaker 1", 1, "Again.")], people=False))
    assert followup.previous_call(Sx, three)["doc_id"] == two_
    assert followup.previous_call(Sx, two_)["doc_id"] == one
    named = call(Sx, "Named", "2026-03-11", [HB], FILLER)
    assert followup.previous_call(Sx, named)["doc_id"] == three   # no shared person: the most recent with items


# ── how an item is decided ───────────────────────────────────────────────────────────────────

def test_each_status_with_its_cited_minute(two):
    Sx, c1, c2 = two
    blk = followup.view_block(Sx, c2)
    assert blk["call"] == {"id": c1, "title": "Agreement markup", "date": "2026-03-02"}
    it = by_text(blk)
    sent = it["Send the marked-up agreement to Fernley Mill"]
    assert sent["status"] == "done" and sent["ts"] == "01:40" and sent["shown"] == "done"
    chk = it["Check the notice period with finance"]
    assert chk["status"] == "mentioned" and chk["ts"] == "03:20" and chk["shown"] == "open"
    draft = it["Draft the liability cap wording"]
    assert draft["status"] == "mentioned" and draft["ts"] == "05:00" and draft["overdue"] is True
    lost = it["Collect the insurer letter"]
    assert lost["status"] == "not mentioned" and "ts" not in lost and lost["shown"] == "not_mentioned"
    assert lost["overdue"] is False and lost["due_date"] is None            # an undated item is never overdue
    assert blk["counts"] == {"done": 1, "open": 2, "not_mentioned": 2, "dropped": 0}


def test_a_not_mentioned_item_past_its_date_is_overdue_too(Sx):
    a = call(Sx, "A", "2026-03-02", [HB, RF], FILLER)
    write(Sx, a, [("Order the seedling trays", HB, "00:05", "2026-03-04")])
    b = call(Sx, "B", "2026-03-09", [HB], FILLER)
    it = followup.view_block(Sx, b)["items"][0]
    assert it["status"] == "not mentioned" and it["overdue"] is True
    c = call(Sx, "C", "2026-03-03", [HB], FILLER)                          # a call BEFORE the due date
    assert followup.view_block(Sx, c)["items"][0]["overdue"] is False


@pytest.mark.parametrize("line", [
    "I will send the marked-up agreement to Fernley Mill by Friday.",
    "Hazel has not sent the marked-up agreement to Fernley Mill.",
    "Did Hazel send the marked-up agreement to Fernley Mill?",
    "The marked-up agreement to Fernley Mill is not done yet.",
    "Once Hazel has sent the marked-up agreement to Fernley Mill we can move.",
    "We are going to send the marked-up agreement to Fernley Mill next week.",
    "Nobody has sent the marked-up agreement to Fernley Mill, we still need to.",
])
def test_a_negated_future_or_questioned_line_is_never_done(line):
    item = {"text": "Send the marked-up agreement to Fernley Mill", "owner": HB}
    status, ts = followup.judge(item, [{"text": line, "ts": "03:00", "speaker": RF, "kind": "transcript"}])
    assert status == "mentioned" and ts == "03:00"


@pytest.mark.parametrize("line", [
    "I sent the marked-up agreement to Fernley Mill.",
    "The marked-up agreement went out to Fernley Mill, done.",
    "Hazel shared the marked-up agreement with Fernley Mill yesterday.",
])
def test_a_plain_completion_line_is_done(line):
    item = {"text": "Send the marked-up agreement to Fernley Mill", "owner": HB}
    status, ts = followup.judge(item, [{"text": line, "ts": "03:00", "speaker": HB, "kind": "transcript"}])
    assert status == "done" and ts == "03:00"


def test_too_few_shared_words_is_not_a_mention():
    item = {"text": "Send the marked-up agreement to Fernley Mill", "owner": HB}
    unit = {"text": "The agreement was lovely.", "ts": "01:00", "speaker": RF, "kind": "transcript"}
    assert followup.judge(item, [unit]) == ("not mentioned", None)
    unit = {"text": "Fernley Mill sent the agreement.", "ts": "01:00", "speaker": RF, "kind": "transcript"}
    assert followup.judge(item, [unit])[0] == "done"           # three key words (agreement, fernley, mill)


def test_an_item_can_be_finished_in_the_summary_alone(Sx):
    a = call(Sx, "A", "2026-03-02", [HB, RF], FILLER)
    write(Sx, a, [("Upload the nursery invoice to the portal", RF, "00:05", None)])
    b = call(Sx, "B", "2026-03-09", [HB, RF], FILLER)
    write(Sx, b, [], context=[{"text": "The nursery invoice was uploaded to the portal.", "ts": "04:30"}])
    it = followup.view_block(Sx, b)["items"][0]
    assert it["status"] == "done" and it["ts"] == "04:30"


def test_a_repeated_action_item_is_open_not_done(Sx):
    a = call(Sx, "A", "2026-03-02", [HB, RF], FILLER)
    write(Sx, a, [("Upload the nursery invoice to the portal", RF, "00:05", None)])
    b = call(Sx, "B", "2026-03-09", [HB, RF], FILLER)
    write(Sx, b, [("Upload the nursery invoice to the portal", RF, "02:00", None)])
    it = followup.view_block(Sx, b)["items"][0]
    assert it["status"] == "mentioned" and it["ts"] == "02:00"


# ── the person's own status ──────────────────────────────────────────────────────────────────

def test_the_persons_status_wins_and_survives_a_rewrite_of_either_summary(two):
    Sx, c1, c2 = two
    iid = summary.item_id("Collect the insurer letter")
    followup.mark(Sx, c1, iid, "dropped")
    sent = summary.item_id("Send the marked-up agreement to Fernley Mill")
    followup.mark(Sx, c1, sent, "open")                      # the code said done: the person says open
    blk = followup.view_block(Sx, c2)
    it = by_text(blk)
    assert it["Collect the insurer letter"]["shown"] == "dropped" and it["Collect the insurer letter"]["mark"] == "dropped"
    assert it["Send the marked-up agreement to Fernley Mill"]["shown"] == "open"
    assert it["Send the marked-up agreement to Fernley Mill"]["status"] == "done"      # the code's own is kept beside
    # either summary is written again
    write(Sx, c2, [("Review the term sheet", RF, "01:10", None), ("Water the ferns", HB, "01:20", None)])
    write(Sx, c1, ITEMS + [("Prune the hedge", RF, "01:00", None)])
    again = by_text(followup.view_block(Sx, c2))
    assert again["Collect the insurer letter"]["shown"] == "dropped"
    assert again["Send the marked-up agreement to Fernley Mill"]["shown"] == "open"
    assert "Prune the hedge" in again                         # recomputed: the new item is judged too
    followup.mark(Sx, c1, iid, None)                         # clear
    assert by_text(followup.view_block(Sx, c2))["Collect the insurer letter"]["shown"] == "not_mentioned"


def test_a_tick_on_the_action_item_counts_as_done(two):
    Sx, c1, c2 = two
    summary.tick(Sx, c1, summary.item_id("Collect the insurer letter"), True)
    it = by_text(followup.view_block(Sx, c2))["Collect the insurer letter"]
    assert it["shown"] == "done" and it["ticked"] is True


def test_a_mark_for_an_unknown_item_or_status_is_refused(two):
    Sx, c1, _c2 = two
    with pytest.raises(ValueError):
        followup.mark(Sx, c1, "nosuchitem", "done")
    with pytest.raises(ValueError):
        followup.mark(Sx, c1, summary.item_id("Collect the insurer letter"), "finished")
    with pytest.raises(LookupError):
        followup.mark(Sx, "no-such-call", "x", "done")


def test_the_result_is_stored_and_made_again_when_either_summary_changes(two):
    Sx, c1, c2 = two
    side = followup._sidecar(followup._dir(Sx), c2)
    assert side.exists()                                     # stored beside the call's summary
    first = json.loads(side.read_text())
    write(Sx, c1, ITEMS[:2])
    followup.since_last(Sx, c2)                              # the next read of the later call makes it again
    second = json.loads(side.read_text())
    assert second["sig"] != first["sig"] and len(second["since_last"]["items"]) == 2
    assert followup.since_last(Sx, c2, write=False) == second["since_last"]


def test_a_first_call_has_no_block(Sx):
    a = call(Sx, "A", "2026-03-02", [HB], FILLER)
    write(Sx, a, ITEMS)
    assert followup.view_block(Sx, a) is None
    assert summary.view(Sx, a)["since_last"] is None


# ── what is served ───────────────────────────────────────────────────────────────────────────

def test_the_served_summary_carries_the_block_and_the_notes_text_says_it(two):
    Sx, c1, c2 = two
    view = summary.view(Sx, c2)
    assert view["since_last"]["call"]["id"] == c1
    notes = service.get_call(Sx, c2, None, 5, False)["summary"]["notes"]
    assert "Since the last call (2026-03-02, Agreement markup)" in notes
    assert "Done\n- Hazel Birchfield: Send the marked-up agreement to Fernley Mill [01:40]" in notes
    assert "Still open" in notes and "Not mentioned" in notes
    assert "- Linden Oakhurst: Draft the liability cap wording (due 2026-03-03, overdue, mentioned, no sign it is finished) [05:00]" in notes
    assert notes.index("Since the last call") > notes.index("Review the term sheet")      # after the call's own notes


def test_the_route_marks_an_item_and_needs_the_token(two, client):
    Sx, c1, c2 = two
    iid = summary.item_id("Collect the insurer letter")
    body = {"id": c1, "item": iid, "status": "done"}
    assert client.post("/api/v1/calls/summary/since", json=body, headers={"Authorization": "Bearer wrong"}).status_code in (401, 403)
    r = client.post("/api/v1/calls/summary/since", json=body)
    assert r.status_code == 200 and r.json()["status"] == "done"
    page = client.get("/api/v1/calls/summary", params={"id": c2}).json()
    item = next(i for i in page["view"]["since_last"]["items"] if i["id"] == iid)
    assert item["shown"] == "done" and item["mark"] == "done"
    assert client.post("/api/v1/calls/summary/since", json={"id": c1, "item": iid, "status": "bogus"}).status_code == 400
    assert client.post("/api/v1/calls/summary/since", json={"id": "@abc", "item": iid, "status": "done"}).status_code == 400
    assert client.post("/api/v1/calls/summary/since", json=dict(body, project="no-such-project")).status_code == 404


def test_a_built_in_summary_is_never_followed_up(Sx):
    a = call(Sx, "A", "2026-03-02", [HB, RF], FILLER)
    summary._store(Sx, {"doc_id": a, "engine": "rules", "model": None, "created_at": 1,
                        "summary": {"title": "t", "action_items": [{"text": "And then we will gather all of it.", "ts": "00:05"}]}})
    b = call(Sx, "B", "2026-03-09", [HB], FILLER)
    assert followup.items_of(Sx, {"doc_id": a, "title": "A", "day": "2026-03-02"}) == []
    assert followup.view_block(Sx, b) is None
