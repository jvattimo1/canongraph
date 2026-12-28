"""cg291 item 2 - an imported call's day is the day where the person is: the stamp's own offset when it
has one, else the Mac's time zone. The tests set the time zone themselves and put it back."""
import os
import time

import pytest

from canongraph.calls import calllist, importer as IM, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (two projects, a queue folder)
from tests.test_cg211_call_list import Sx, _call  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)


@pytest.fixture()
def tz():
    old = os.environ.get("TZ")

    def set_tz(name):
        os.environ["TZ"] = name
        time.tzset()
    yield set_tz
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def _day(started):
    tr, _i, _m = IM.build({"title": "Alder sync", "started": started, "source": {"platform": "Notion"},
                           "segments": [{"speaker": "Mara Lind", "start_s": 1, "text": "The alder order is in."},
                                        {"speaker": "Pat Okoro", "start_s": 9, "text": "Good, then we ship on Friday."}]})
    return tr.started_at


@pytest.mark.parametrize("stamp,zone,day", [
    ("2026-11-03T00:30:00Z", "America/New_York", "2026-11-02"),      # just after midnight UTC: still yesterday there
    ("2026-11-02T23:30:00Z", "America/New_York", "2026-11-02"),      # just before midnight UTC: same day there
    ("2026-11-02T23:30:00Z", "Pacific/Auckland", "2026-11-03"),      # east of UTC: the next day
    ("2026-11-03T00:30:00+00:00", "America/Los_Angeles", "2026-11-02"),
])
def test_a_utc_stamp_gives_the_day_in_the_macs_zone(tz, stamp, zone, day):
    tz(zone)
    assert _day(stamp)[:10] == day


@pytest.mark.parametrize("stamp,zone,day", [
    ("2026-11-03T00:30:00-07:00", "Pacific/Auckland", "2026-11-03"),  # its own offset wins over the Mac's
    ("2026-11-02T23:30:00-07:00", "Pacific/Auckland", "2026-11-02"),
    ("2026-11-03T23:30:00+09:00", "America/New_York", "2026-11-03"),
    ("2026-11-04T00:30:00+09:00", "America/New_York", "2026-11-04"),
])
def test_a_stamp_with_its_own_offset_keeps_that_day(tz, stamp, zone, day):
    tz(zone)
    assert _day(stamp)[:10] == day


@pytest.mark.parametrize("stamp,zone", [("2026-11-03T00:30:00", "America/New_York"),
                                        ("2026-11-02T23:30:00", "Pacific/Auckland"),
                                        ("2026-11-03 00:30", "America/Los_Angeles")])
def test_a_stamp_with_no_offset_is_the_macs_own_wall_clock(tz, stamp, zone):
    tz(zone)
    assert _day(stamp)[:10] == stamp[:10]


def test_a_date_alone_is_left_as_it_is(tz):
    tz("Pacific/Auckland")
    assert _day("2026-11-03") == "2026-11-03"


def test_the_stamp_shown_carries_the_offset_so_the_instant_is_not_lost(tz):
    tz("America/New_York")
    assert _day("2026-11-03T00:30:00Z") == "2026-11-02T19:30:00-05:00"


def test_by_tuesday_counts_from_the_day_where_the_person_was(Sx, tz):
    tz("America/New_York")
    out = _call("Alder sync", "2026-11-03T00:30:00Z")          # Monday 2 Nov evening in New York (a Tuesday in UTC)
    day = calllist.get_unfiled(Sx, out["id"])["date_day"]                # the unfiled call
    assert day == "2026-11-02"
    from canongraph.calls import service, sorting
    res = sorting.file(Sx, out["id"], ["copperline"])                    # and filed: the day the resolver reads
    filed = next(r for r in service.list_calls(Sx)["calls"] if r["doc_id"] == res["results"][0]["doc_id"])
    assert filed["date_day"] == "2026-11-02"
    assert str(summary.resolve_due("by Tuesday", day)) == "2026-11-03"   # not 10 Nov, as from a UTC Tuesday


def test_the_order_follows_the_local_time_not_the_text_of_the_stamp(Sx, tz):
    tz("America/New_York")
    a = _call("Alder sync", "2026-11-03T01:00:00Z")            # 20:00 on 2 Nov in New York
    b = _call("Birch sync", "2026-11-02T22:00:00-05:00")       # 22:00 on 2 Nov there: later than A
    titles = [c["title"] for c in calllist.list_all(Sx)["calls"]]
    assert titles.index("Birch sync") < titles.index("Alder sync"), titles    # newest first
    assert a["id"] != b["id"]


# ── cg292 review: a dropped transcript file whose own header carries a UTC stamp ──────────────

def test_a_dropped_json_transcript_with_a_utc_stamp_gets_the_day_where_the_person_is(tz):
    import json
    from canongraph.calls import parsers as PA
    tz("America/New_York")
    lines = [("Mara Lind", "The alder order is in."), ("Pat Okoro", "Good, then we ship on Friday."),
             ("Mara Lind", "The maple samples go with it."), ("Pat Okoro", "And the larch quote next week.")]
    body = {"title": "Alder sync", "started_at": "2026-11-03T00:30:00Z",
            "segments": [{"speaker": sp, "start": 10 * i, "text": tx} for i, (sp, tx) in enumerate(lines)]}
    tr = PA.detect(json.dumps(body).encode(), "alder-sync.json")
    assert tr is not None and tr.started_at[:10] == "2026-11-02"          # 19:30 on 2 Nov in New York
    body["started_at"] = "2026-11-03"                                       # a date alone stays that date
    assert PA.detect(json.dumps(body).encode(), "alder-sync.json").started_at == "2026-11-03"
