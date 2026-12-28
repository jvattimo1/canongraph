"""The person's own numbers: counted here, and never more than the log can support."""
import time

from canongraph import answer_cache as AC
from canongraph import question_log as QL
from canongraph import usage as U
from tests.test_cg80_review_fixes import mem  # noqa: F401


def test_an_empty_memory_claims_nothing(mem):  # noqa: F811
    out = U.summary(mem)
    assert out["questions"] == 0 and out["tokens_saved"] == 0 and out["response_ms"] is None
    assert len(out["trend"]) == 30


def test_questions_time_and_tokens_are_counted(mem):  # noqa: F811
    for ms, chars in ((100, 4000), (200, 4000), (300, 8000)):
        QL.record("search", "q", chars, ms)
    QL.record("read", "doc", 999, 5)
    out = U.summary(mem)
    assert out["questions"] == 3 and out["tokens_sent"] == 4000
    assert out["response_ms"]["typical"] == 200
    assert out["tools"] == {"search": 3, "read": 1}
    assert out["trend"][-1]["questions"] == 3


def test_old_questions_fall_out_of_the_window(mem):  # noqa: F811
    QL.record("search", "q", 400, 10)
    assert U.summary(mem, 30, now=time.time() + 40 * 86400)["questions"] == 0


def test_tokens_saved_come_only_from_cache_hits(mem):  # noqa: F811
    """Break: count any search as a saving, or estimate against reading the documents."""
    mem.ingest_document("a.md", "Harbor Analytics revenue was $12.4 million in FY24.", source="a.md")
    q = "What was Harbor Analytics revenue in FY24?"
    QL.record("search", q, 4000, 100)
    assert U.summary(mem)["tokens_saved"] == 0
    AC.save_agent(q, "Revenue was $12.4 million.", ["a.md"])
    AC.lookup(q)
    out = U.summary(mem)
    assert out["repeats_answered"] == 1 and out["tokens_saved"] == 1000
    assert out["coverage"]["documents"] == 1


def test_a_note_is_not_coverage(mem):  # noqa: F811
    from canongraph import slim
    mem.ingest_document("a.md", "Text.", source="a.md")
    slim.remember("A decision.", "decision")
    assert U.summary(mem)["coverage"] == {"documents": 1, "notes": 1}


def test_the_trend_has_one_row_per_calendar_day_across_a_clock_change(mem, monkeypatch):  # noqa: F811
    """Late on a day shortly after the clocks go back, steps of 24 hours repeat one date."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        late = time.mktime((2026, 11, 18, 23, 30, 0, 0, 0, -1))
        days = [r["day"] for r in U.summary(mem, now=late)["trend"]]
        assert len(days) == 30 and len(set(days)) == 30 and days[-1] == "2026-11-18"
    finally:
        monkeypatch.undo()
        time.tzset()
