"""cg174 — one daily account for Reading, the Briefing judge and the Overview, and the status question."""
import json
from datetime import datetime, timezone

import pytest

from canongraph import dailyspend, reading
from canongraph.overview import factsheet as F, questions as Q
from canongraph.overview.events import KIND
from tests.test_cg167_overview import S  # noqa: F401


class _Store:
    """The three record sources, as the account reads them."""


def _at():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def test_the_three_are_summed_and_each_sees_the_others(monkeypatch):
    S = object()
    monkeypatch.setattr(reading, "_spent_today", lambda S: 0.4)
    from canongraph.briefing import judge
    monkeypatch.setattr(judge, "spent_today", lambda S: 0.3)
    monkeypatch.setattr(dailyspend, "_overview", lambda S: 0.2)
    monkeypatch.setattr(reading, "settings", lambda S: {"daily_usd": 1.0})
    sp = dailyspend.spent_today(S)
    assert sp["total"] == pytest.approx(0.9)
    assert dailyspend.headroom(S) == pytest.approx(0.1)
    # the judge's and the Overview's check read the same number
    assert judge._headroom(S) == pytest.approx(0.1)
    monkeypatch.setattr(F, "enabled", lambda S: True)
    assert F.headroom(S) == pytest.approx(0.1)


def test_two_features_near_the_limit_leave_the_third_nothing(monkeypatch):
    S = object()
    monkeypatch.setattr(reading, "settings", lambda S: {"daily_usd": 1.0, "budget_usd": 1.0})
    monkeypatch.setattr(reading, "_spent_today", lambda S: 0.55)
    from canongraph.briefing import judge
    monkeypatch.setattr(judge, "spent_today", lambda S: 0.0)
    monkeypatch.setattr(dailyspend, "_overview", lambda S: 0.46)
    assert dailyspend.headroom(S) < 0          # Reading and the Overview alone passed the limit
    assert judge._headroom(S) < 0              # the judge stops: it used to see only Reading's
    monkeypatch.setattr(judge, "spent_today", lambda S: 0.46)
    monkeypatch.setattr(dailyspend, "_overview", lambda S: 0.0)
    assert dailyspend.headroom(S) < 0          # Reading and the judge alone: the Overview sees both


def test_reading_run_stops_on_the_shared_account(monkeypatch):
    class Doc:
        pass
    docs = [{"doc_id": "a", "hash": "1", "tokens": 5}, {"doc_id": "b", "hash": "2", "tokens": 5}]
    monkeypatch.setattr(reading, "documents", lambda S: docs)
    monkeypatch.setattr(reading, "_covered", lambda S: {})
    monkeypatch.setattr(reading, "_mapped", lambda S: {})
    monkeypatch.setattr(reading, "_spent_today", lambda S: 0.0)
    from canongraph.briefing import judge
    monkeypatch.setattr(judge, "spent_today", lambda S: 0.7)
    monkeypatch.setattr(dailyspend, "_overview", lambda S: 0.3)
    out = reading._run(object(), {"daily_usd": 1.0, "budget_usd": 1.0}, True)
    assert out["ran"] is False and "limit" in out["reason"]


def test_status_wants_its_date():
    qs = {q["id"]: q for q in Q.questions("general")}
    assert qs["status"]["dated"] and qs["status"]["label"].startswith("Stated phase")
    full = "Weekly note. The build is in the design phase as of 3 March 2026. Nothing else."
    ok = json.dumps({"answers": [{"id": "status", "value": "design phase (as of 3 March 2026)",
                                  "quote": "The build is in the design phase as of 3 March 2026."}]})
    got, drops = F.check(ok, qs, full)
    assert [a["id"] for a in got] == ["status"] and not drops
    undated = "Weekly note. The build is in the design phase. Nothing else."
    bad = json.dumps({"answers": [{"id": "status", "value": "design phase",
                                   "quote": "The build is in the design phase."}]})
    got, drops = F.check(bad, qs, undated)
    assert got == [] and drops["no_date"] == 1
    judg = json.dumps({"answers": [{"id": "status", "value": "on track",
                                    "quote": "The build is in the design phase as of 3 March 2026."}]})
    got, drops = F.check(judg, qs, full)
    assert got == []                                # a judgment is not in the quote


def test_a_group_figure_with_no_scope_gives_way_to_the_companys(S):  # noqa: F811
    from canongraph.overview import build as BD
    from tests.test_cg167_overview import Fake, _ans, _deal, _on
    _on(S)
    _deal(S)
    script = {"Larch information memorandum.md": [
        _ans("revenue", "EUR 120.5m", "The Larch Group as a whole reported revenue of EUR 120.5m in FY2025",
             period="FY2025", basis="actual"),
        _ans("revenue", "EUR 41.2m", "Revenue was EUR 41.2m in FY2025", period="FY2025", basis="actual")],
        "Larch management presentation.md": []}
    ov = BD.build(S, caller=Fake(script=script))
    assert ov["facts"]["revenue"]["value"] == "EUR 41.2m"
