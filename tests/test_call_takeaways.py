"""Call summaries lead with key takeaways and read as short bullets. Every name is invented; the writer is a
fake caller, so nothing is sent anywhere."""
import json

import pytest

from canongraph.calls import summary
from canongraph.calls.model import fmt_ts
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg279_summaries_on import (  # noqa: F401
    Fake, REPLY, agree, auto, client, fake, filed_call, invented_call, settle)
from tests.test_cg308_summary import FIG_LINES, pfake, written_long  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401

SECTIONS_BEFORE = ("action_items", "context", "topics", "positions", "open_questions")


def _t(text, ts):
    return {"text": text, "ts": ts}


def _validate(reply, **kw):
    return summary.validate(reply, FIG_LINES, "t", "management", **kw)


def test_takeaways_are_first_and_one_without_a_real_minute_is_dropped():
    reply = {"takeaways": [_t("Revenue was two and a half million.", "00:10"), _t("No such moment.", "59:00"),
                           {"text": "No minute at all."}, _t("Margin was eighteen percent.", "[01:00]")]}
    out, dropped = _validate(reply)
    assert [(t["text"], t["ts"]) for t in out["takeaways"]] == [
        ("Revenue was two and a half million.", "00:10"), ("Margin was eighteen percent.", "01:00")]
    assert out["takeaways"][0]["speaker"] == "Hazel Birchfield" and dropped == 2
    assert next(k for k in out if k in SECTIONS_BEFORE + ("takeaways", "figures")) == "takeaways"


def test_a_takeaway_naming_a_project_nobody_said_is_dropped():
    block = "Customers: Sorrelgate"
    reply = {"takeaways": [_t("Sorrelgate will buy the nursery.", "00:10"), _t("Margin was eighteen percent.", "01:00")]}
    out, dropped = _validate(reply, project_block=block)
    assert [t["ts"] for t in out["takeaways"]] == ["01:00"] and dropped == 1


def test_at_most_six_takeaways_even_for_a_call_in_parts():
    reply = {"takeaways": [_t(f"Point {i}.", "00:10") for i in range(9)]}
    assert len(_validate(reply)[0]["takeaways"]) == 6
    assert len(_validate(reply, scale=4)[0]["takeaways"]) == 6


def test_the_prompts_ask_for_takeaways_first_and_for_short_points():
    prompt, _cut = summary.build_prompt("t", FIG_LINES, [], "management")
    assert summary.SCHEMA.index('"takeaways"') < summary.SCHEMA.index('"action_items"')
    assert summary.SCHEMA_WHOLE.index('"takeaways"') < summary.SCHEMA_WHOLE.index('"action_items"')
    assert prompt.index("1. takeaways") < prompt.index("2. action_items")
    assert "at most 25 words" in summary.NOTES_RULES.split("5. topics", 1)[1].split("6. positions")[0]
    assert "full sentences" not in summary.NOTES_RULES
    assert summary.COMBINE_RULES.index("- takeaways") < summary.COMBINE_RULES.index("- action_items")


def test_the_combining_step_carries_takeaways_and_refuses_a_minute_no_part_carried():
    a = {"takeaways": [_t("Beds were agreed.", "00:10")]}
    assert summary._carried(a)["takeaways"] == [_t("Beds were agreed.", "00:10")]
    assert summary.minutes_carried([a]) == {"00:10"}
    got, gone = summary.only_carried({"takeaways": [_t("Kept.", "[00:10]"), _t("Invented.", "00:20")]}, {"00:10"})
    assert got["takeaways"] == [_t("Kept.", "00:10")] and gone == 1


def test_combining_in_code_takes_from_every_part_up_to_six_in_call_order():
    parts = [{"title": "T", "takeaways": [_t(f"Part {p} first.", fmt_ts(600 * p)), _t(f"Part {p} second.", fmt_ts(600 * p + 30))]}
             for p in range(4)]
    out = summary.combine_in_code(parts, 4)
    texts = [t["text"] for t in out["takeaways"]]
    assert len(texts) == 6 and all(f"Part {p} first." in texts for p in range(4))
    assert [t["ts"] for t in out["takeaways"]] == sorted((t["ts"] for t in out["takeaways"]), key=summary.parse_ts)
    many = [{"title": "T", "takeaways": [_t(f"Part {p}.", fmt_ts(600 * p))]} for p in range(12)]
    texts = [t["text"] for t in summary.combine_in_code(many, 4)["takeaways"]]
    assert len(texts) == 6 and texts[0] == "Part 0." and texts[-1] == "Part 11."   # the end of the call is heard too


def _with_takeaways(pfake):
    """The long-call writer, each part also giving one takeaway; the combining reply picks them when asked to."""
    class Writer:
        combine_gives = True

        def __call__(self, prompt, model, budget):
            reply, usage = pfake(prompt, model, budget)
            obj = json.loads(reply)
            if "<parts>" in prompt:
                if self.combine_gives:
                    parts = json.loads(prompt.split("<parts>\n", 1)[1].split("\n</parts>", 1)[0])
                    obj["takeaways"] = [p["notes"]["takeaways"][0] for p in parts]
            else:
                ts = prompt.split("<transcript>\n[", 1)[1].split("]", 1)[0]
                obj["takeaways"] = [_t(f"Takeaway from {ts}.", ts)]
            return json.dumps(obj), usage
    return Writer()


def test_a_long_call_in_parts_keeps_takeaways_and_their_minutes(Sx, pfake, monkeypatch):
    doc = written_long(Sx, pfake)
    writer = _with_takeaways(pfake)
    monkeypatch.setattr(summary, "CALLER", writer)
    out = summary.generate(Sx, doc)
    got = out["summary"]["takeaways"]
    assert out["parts"] == 3 and len(got) == 3 and got[0]["ts"] == "00:00"
    assert [t["text"] for t in got] == [f"Takeaway from {t['ts']}." for t in got]


def test_a_combining_reply_without_takeaways_does_not_lose_the_parts(Sx, pfake, monkeypatch):
    doc = written_long(Sx, pfake)
    writer = _with_takeaways(pfake)
    writer.combine_gives = False
    monkeypatch.setattr(summary, "CALLER", writer)
    out = summary.generate(Sx, doc)
    assert out["parts"] == 3 and len(out["summary"]["takeaways"]) == 3


OLD = {"action_items": [{"text": "Send the plan", "owner": "Rowan Fernley", "ts": "00:10"}],
       "context": [_t("The planting plan.", "00:10")], "open_questions": [_t("Who waters?", "01:00")]}


def test_an_older_stored_summary_renders_as_before():
    assert summary.render_notes(OLD) == ("Action items\n- Rowan Fernley: Send the plan [00:10]\n\nContext\n"
                                         "- The planting plan. [00:10]\n\nOpen questions\n- Who waters? [01:00]")
    email = summary.render_email(OLD, "Larch", None)
    assert "Key takeaways" not in email and email.index("Actions") < email.index("Open questions")


def test_notes_and_email_lead_with_key_takeaways():
    sm = dict(OLD, takeaways=[_t("**Beds** move to spring.", "00:10")])
    notes = summary.render_notes(sm)
    assert notes.startswith("Key takeaways\n- Beds move to spring. [00:10]\n\nAction items\n")
    email = summary.render_email(sm, "Larch", None)
    assert "Key takeaways\n- Beds move to spring.\n\nActions\n" in email


def test_the_page_view_carries_takeaways_and_the_built_in_summary_invents_none(Sx, fake):
    rec = {"engine": "claude", "created_at": 1, "summary": {"takeaways": [_t("Beds move.", "00:10")]}}
    v = summary.view_of("d", "t", rec, "claude", {}, [], FIG_LINES)
    assert v["takeaways"] == [{"text": "Beds move.", "minute": "00:10", "speaker": None}]
    assert summary.view_of("d", "t", None, None, {}, [], FIG_LINES)["takeaways"] == []
    doc = filed_call(Sx)
    built = summary.generate(Sx, doc, engine="rules")
    assert "takeaways" not in built["summary"] and "highlights" in built["summary"]


@pytest.mark.parametrize("text,said", [
    ("Price is €2.5m","two and a half million euros"),("Revenue was 1.5 million","one and a half million"),("A $1.2bn market","a one point two billion dollar market"),
 ("They need $1 million","a million dollars"),("50% of sites moved","half of the sites have moved"),("25% churned","a quarter of them left"),("$250k budget","two hundred and fifty grand"),
 ("$65k a year","sixty-five K a year"),("Meet at 15:30","at half past three"),("$250 a seat","two fifty a seat"),("24 sites","a couple dozen sites"),("30% weniger","dreissig prozent weniger"),
 ("ISO 27001 is needed","iso twenty seven oh oh one"),("ISO 27001 is needed","iso twenty-seven thousand and one"),("$500,000 saved","half a million saved"),("65% done","sixty five percent done")])
def test_a_true_number_said_the_everyday_way_is_kept(text, said):
    assert summary.numbers_not_said(text, said) == []


@pytest.mark.parametrize("text,said", [
    ("Revenue was $900 million","revenue was two point five million and half the sites"),("Margins fell 12%","margins fell a bit"),("Cost is $40k","it costs fourteen thousand"),("350 people","two fifty people"),("Saves $3.2m","saves two point three million")])
def test_a_number_nobody_said_is_caught(text, said):
    assert summary.numbers_not_said(text, said)


def test_a_loosely_said_number_at_the_cited_minute_is_not_thrown_away():
    assert summary.numbers_not_said("About 300 sites", "a few hundred sites", "a few hundred sites") == []
    assert summary.numbers_not_said("About 300 sites", "a few hundred sites. we have forty sites", "we have forty sites")
    for line in ("revenue was 2.5 million last quarter", "growth was twenty percent", "half of them, or two million"):
        assert summary.numbers_not_said("Revenue was $900 million", line, line) == ["$900 million"]
