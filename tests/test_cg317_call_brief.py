"""cg317 part B - "Before this call": one page about the people you are about to speak to, from stored material
only. Every name is invented (plants and trees); nothing calls a model and nothing leaves the machine."""
import json

import pytest

from canongraph import slim
from canongraph.calls import callbrief, digest, followup, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg279_summaries_on import client  # noqa: F401
from tests.test_cg317_since_last import CALL2, FILLER, HB, ITEMS, LO, RF, call, write
from tests._calm_memory import calm_memory  # noqa: F401

AQ = "Alder Quince"


@pytest.fixture()
def three(Sx):
    c1 = call(Sx, "Agreement markup", "2026-03-02", [HB, RF], FILLER + [(RF, 20, "Fine.")])
    write(Sx, c1, ITEMS, open_questions=[{"text": "Is the cap acceptable to the insurer?", "ts": "02:00"}])
    c2 = call(Sx, "Agreement follow-up", "2026-03-09", [HB, RF], CALL2)
    write(Sx, c2, [("Review the term sheet", RF, "01:10", None)], figures=[
        {"measure": "revenue", "value": "2.5 million", "period": "FY2025", "speaker": HB, "ts": "03:00",
         "documents_say": {"value": "2.1 million", "document": "Larch CIM.pdf"}},
        {"measure": "headcount", "value": "40", "speaker": LO, "ts": "03:30",
         "documents_say": {"value": "38", "document": "Larch CIM.pdf"}}])
    c3 = call(Sx, "Planting plan", "2026-03-16", [HB, LO], FILLER)
    write(Sx, c3, [("Water the ferns", HB, "00:30", None)])
    # the same people in another project, and on an unfiled call: neither may show
    other = call(Sx, "Other project call", "2026-03-10", [HB, RF], FILLER, project="tidewater")
    call(Sx, "Unfiled call", "2026-03-11", [HB, RF], FILLER, project=None)
    return Sx, c1, c2, c3, other


def every_line(page):
    for k in ("open_items", "waiting_on_us", "questions", "contradicted"):
        for x in page[k]:
            assert x["call"]["id"] and x["cite"] and x["ts"], (k, x)
            assert x["call"]["title"] in x["cite"] and x["ts"] in x["cite"]
            assert x["cite"] in page["text"], (k, x)           # and the copied text carries it


def texts(page, k):
    return {x["text"]: x for x in page[k]}


# ── the brief's contents ─────────────────────────────────────────────────────────────────────

def test_the_brief_of_a_seeded_project_of_three_calls(three):
    Sx, c1, c2, c3, _other = three
    page = callbrief.brief(Sx, [HB, RF])
    assert page["last_call"] == {"id": c3, "title": "Planting plan", "date": "2026-03-16"}
    assert [(p["name"], p["calls"]) for p in page["people"]] == [(HB, 3), (RF, 2)]
    openi = texts(page, "open_items")
    assert set(openi) == {"Check the notice period with finance", "Collect the insurer letter",
                          "Review the term sheet", "Water the ferns", "Book the review meeting room"}
    assert "Send the marked-up agreement to Fernley Mill" not in openi              # the later call says it was sent
    assert openi["Check the notice period with finance"]["status"] == "mentioned"   # still being checked on the later call
    assert openi["Check the notice period with finance"]["side"] == "theirs"
    assert openi["Check the notice period with finance"]["cite"] == "Agreement markup (2026-03-02) 00:20"
    assert openi["Collect the insurer letter"]["side"] == "unassigned"
    assert openi["Water the ferns"]["status"] == "new"                              # nothing later to read it against
    assert set(texts(page, "waiting_on_us")) == {"Draft the liability cap wording"}  # owned by someone who is not them
    assert page["waiting_on_us"][0]["call"]["id"] == c1 and page["waiting_on_us"][0]["side"] == "ours"
    q = page["questions"]
    assert any(x["text"] == "Is the cap acceptable to the insurer?" and x["ts"] == "02:00" and x["call"]["id"] == c1 for x in q)
    assert [(x["what"], x["said"], x["documents_say"], x["document"], x["ts"]) for x in page["contradicted"]] == [
        ("revenue", "2.5 million", "2.1 million", "Larch CIM.pdf", "03:00")]        # Linden's figure is not theirs
    every_line(page)
    assert page["text"].startswith("Before this call: Hazel Birchfield, Rowan Fernley\nLast call: 2026-03-16, Planting plan")
    assert "They are waiting on us" in page["text"] and "Figures they stated that the documents contradict" in page["text"]


def test_a_person_with_one_earlier_call_gets_only_that_call(three):
    Sx, c1, c2, *_ = three
    page = callbrief.brief(Sx, [RF])
    assert page["last_call"]["id"] == c2 and page["people"][0]["calls"] == 2
    assert "Water the ferns" not in texts(page, "open_items")                       # that call was not with Rowan
    assert "Review the term sheet" in texts(page, "open_items")                     # the last call with him: nothing later
    every_line(page)


def test_a_person_with_no_earlier_call_is_said_so_in_one_line(three):
    Sx, *_ = three
    page = callbrief.brief(Sx, [AQ])
    assert page["people"] == [{"name": AQ, "calls": 0, "last_call": None}]
    assert page["last_call"] is None and page["lines"] == 0
    assert page["text"] == f"Before this call: {AQ}\nNo earlier call with {AQ} in this project."
    both = callbrief.brief(Sx, [AQ, RF])
    assert "No earlier call with Alder Quince in this project." in both["text"] and both["last_call"]["title"] == "Agreement follow-up"


def test_the_persons_marks_and_ticks_decide_what_is_open(three):
    Sx, c1, *_ = three
    followup.mark(Sx, c1, summary.item_id("Collect the insurer letter"), "dropped")
    followup.mark(Sx, c1, summary.item_id("Send the marked-up agreement to Fernley Mill"), "open")
    summary.tick(Sx, c1, summary.item_id("Draft the liability cap wording"), True)
    page = callbrief.brief(Sx, [HB, RF])
    openi = texts(page, "open_items")
    assert "Collect the insurer letter" not in openi                                 # dropped by hand
    assert "Send the marked-up agreement to Fernley Mill" in openi                   # the code said done; the person says open
    assert page["waiting_on_us"] == []                                               # ticked
    every_line(page)


def test_an_item_said_again_on_a_later_call_is_shown_once_from_the_later_call(three):
    Sx, c1, c2, *_ = three
    write(Sx, c2, [("Check the notice period with finance", RF, "04:00", None)])
    page = callbrief.brief(Sx, [HB, RF])
    rows = [x for x in page["open_items"] if x["text"] == "Check the notice period with finance"]
    assert len(rows) == 1 and rows[0]["call"]["id"] == c2 and rows[0]["ts"] == "04:00"


def test_an_item_without_a_minute_is_left_out(three):
    Sx, c1, *_ = three
    write(Sx, c1, ITEMS + [("Order the seedling trays", HB, None, None)])
    assert "Order the seedling trays" not in texts(callbrief.brief(Sx, [HB]), "open_items")


def test_the_builtin_digests_differences_are_not_used_when_no_written_check_exists(Sx, monkeypatch):
    """cg321 (2979f562, the owner's list): on a real project ten of ten of the built-in digest's differences were
    false alarms, so a call with no written summary gives no contradicted figure. (Was: they were used.)"""
    a = call(Sx, "Nursery call", "2026-03-02", [HB, RF], [(HB, 30, "Our revenue was two point five million.")])
    seen = []

    def fake(S_, doc_id, text, row=None, with_documents=True):
        seen.append(doc_id)
        return {"differences": [{"label": "revenue", "call": {"text": "2.5 million", "speaker": HB, "ts": "00:30", "period": "FY2025"},
                                 "document": {"document": "Larch CIM.pdf", "text": "2.1 million", "period": "FY2025"}},
                                {"label": "headcount", "call": {"text": "40", "speaker": LO, "ts": "00:40"},
                                 "document": {"document": "Larch CIM.pdf", "text": "38"}}],
                "action_items": [], "figures": [], "decisions": [], "unverified": [], "different_period": []}
    monkeypatch.setattr(digest, "call_digest", fake)
    page = callbrief.brief(Sx, [HB])
    assert page["contradicted"] == [] and a


def test_a_reread_question_is_shown_only_when_it_cites_one_of_those_calls(three, monkeypatch):
    Sx, c1, c2, c3, other = three
    from canongraph import rereading
    qs = {"q1": {"id": "q1", "text": "Who signs for the nursery?", "open": True, "doc": c2, "where": "05:00"},
          "q2": {"id": "q2", "text": "Unrelated question", "open": True},
          "q3": {"id": "q3", "text": "Closed one", "open": False, "doc": c2}}
    monkeypatch.setattr(rereading, "load", lambda S_: {"questions": qs})
    page = callbrief.brief(Sx, [HB])
    got = [x for x in page["questions"] if x["source"] == "reading"]
    assert [(x["text"], x["call"]["id"], x["ts"]) for x in got] == [("Who signs for the nursery?", c2, "05:00")]


def test_nothing_from_another_project_or_an_unfiled_call_is_on_the_page(three):
    Sx, *_ = three
    page = callbrief.brief(Sx, [HB])
    assert all(x["call"]["title"] not in ("Other project call", "Unfiled call")
               for k in ("open_items", "waiting_on_us", "questions", "contradicted") for x in page[k])
    assert page["last_call"]["title"] == "Planting plan"


def test_the_known_people_to_pick_from_most_calls_first(three):
    Sx, *_ = three
    got = callbrief.known_people(Sx)
    assert [(p["name"], p["calls"]) for p in got][:3] == [(HB, 3), (RF, 2), (LO, 1)]
    assert {p["name"] for p in got} >= {HB, RF, LO}


def test_names_are_cleaned_and_capped():
    assert callbrief.split_names(" Hazel  Birchfield,, rowan fernley ;Hazel Birchfield") == ["Hazel Birchfield", "rowan fernley"]
    assert len(callbrief.split_names(",".join(f"P{i}" for i in range(30)))) == callbrief.MAX_NAMES
    assert callbrief.split_names(None) == [] and callbrief.split_names(["A", "a"]) == ["A"]


# ── the route and the action ─────────────────────────────────────────────────────────────────

def test_the_route_needs_the_token_and_the_names_and_a_known_project(three, client):
    Sx, c1, c2, c3, other = three
    assert client.get("/api/v1/calls/brief", params={"with": HB}, headers={"Authorization": "Bearer wrong"}).status_code in (401, 403)
    assert client.get("/api/v1/calls/brief").status_code == 400
    assert client.get("/api/v1/calls/brief", params={"with": HB, "project": "no-such-project"}).status_code == 404
    r = client.get("/api/v1/calls/brief", params={"with": f"{HB}, {RF}"})
    assert r.status_code == 200 and r.json()["last_call"]["id"] == c3
    every_line(r.json())
    ppl = client.get("/api/v1/calls/brief/people").json()["people"]
    assert ppl[0]["name"] == HB and ppl[0]["calls"] == 3


def test_the_route_is_scoped_to_the_project_asked_for(three, client):
    Sx, *_ = three
    r = client.get("/api/v1/calls/brief", params={"with": HB, "project": "tidewater"})
    assert r.status_code == 200
    page = r.json()
    assert page["last_call"]["title"] == "Other project call" and page["people"][0]["calls"] == 1
    assert "Water the ferns" not in page["text"]
    back = client.get("/api/v1/calls/brief", params={"with": HB}).json()                # the open project again
    assert back["last_call"]["title"] == "Planting plan"


def test_the_manage_action_is_listed_in_help_and_answers(three):
    Sx, c1, c2, c3, _ = three
    helptxt = slim.manage("help")
    assert "call_brief" in helptxt
    assert "people" in slim.manage("help", topic="call_brief")
    out = json.loads(slim.manage("call_brief", {"people": f"{HB}, {RF}"}))
    assert out["last_call"]["id"] == c3 and "Before this call" in out["text"]
    every_line(out)
    assert "error" in slim.manage("call_brief", {})                                      # people is required
    refused = slim.manage("call_brief", {"people": HB, "project": "tidewater"})          # not one the owner lets a question look into
    assert "no such project" in refused
