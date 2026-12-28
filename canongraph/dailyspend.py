"""cg174 — ONE account of what was spent today on Claude, per project.

Reading, the Briefing judge and the Overview each keep their own run records, and each used to check
the person's daily limit (`daily_usd`, Reading's setting) against only some of them, so together
they could go past it. Every one of them now asks here, before each call, how much of the day is
left; the day is the UTC day Reading has always used, in Reading's units (not money).

    spent_today(S)  -> {"reading", "judge", "overview", "total"}
    headroom(S)     -> daily_usd - total   (negative once the limit is passed)
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict

_log = logging.getLogger("canongraph")


def utc_day() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# cg181: every part is read from the store of the job running on this thread (the Overview's
# worker), else the open project's: a worker never resolves (or opens) the project open now.

def _reading(S) -> float:
    from . import reading
    from .overview import factsheet as F
    st = F.job_store()
    return float(reading._spent_today(S) if st is None else reading._spent_today(S, st))


def _judge(S) -> float:
    from .briefing import judge
    from .overview import factsheet as F
    st = F.job_store()
    return float(judge.spent_today(S) if st is None else judge.spent_today(S, st))


def _overview(S) -> float:
    from .overview import factsheet as F
    day = utc_day()
    return sum(float(p.get("cost") or 0) for p in F.payloads(F.store_of(S), "run")
               if str(p.get("at") or "").startswith(day))


def spent_today(S) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for name, fn in (("reading", _reading), ("judge", _judge), ("overview", _overview)):
        try:
            out[name] = fn(S)
        except Exception:  # noqa: BLE001 - a record that cannot be read counts as nothing
            _log.debug("could not read today's %s spend", name, exc_info=True)
            out[name] = 0.0
    out["total"] = out["reading"] + out["judge"] + out["overview"]
    return out


def daily_limit(S) -> float:
    from . import reading
    return float(reading.settings(S)["daily_usd"])


def headroom(S) -> float:
    """What is left of today's limit after Reading, the judge and the Overview together."""
    return daily_limit(S) - spent_today(S)["total"]
