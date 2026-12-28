"""What the memory has done for you, from the local question log and the answer cache.

Everything here is counted on this Mac and shown only to the person. Tokens are characters over
four, an estimate. `tokens_saved` is the replies not sent: answers given from the cache times the
size of a typical search reply here. It says nothing about reading the documents by hand, which
cannot be measured, and it is zero until there is something to count.
"""
from __future__ import annotations

import datetime
import statistics
import time
from typing import Any, Dict, List

SEARCH_TOOLS = ("search", "answer")
CHARS_PER_TOKEN = 4


def _percentile(values: List[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def summary(S, days: int = 30, now: float = None) -> Dict[str, Any]:
    from . import answer_cache, question_log
    now = now or time.time()
    since = now - days * 86400
    rows = [r for r in question_log.rows(50_000) if r["at"] >= since]
    asked = [r for r in rows if r["tool"] in SEARCH_TOOLS]
    ms = [r["ms"] for r in asked if r["ok"]]
    # the median, so a few short cached replies do not move what one reply typically costs
    sizes = [r["reply_chars"] for r in asked if r["ok"] and r["reply_chars"] > 0]
    typical = int(statistics.median(sizes)) // CHARS_PER_TOKEN if sizes else 0
    cache = answer_cache.stats()
    trend: Dict[str, Dict[str, int]] = {}
    # calendar days, not multiples of 24 hours: a clock change makes one local day 25 hours long,
    # and late that evening two steps of 86,400 s land on the same date
    today = datetime.date.fromtimestamp(now)
    for i in range(days - 1, -1, -1):
        day = (today - datetime.timedelta(days=i)).isoformat()
        trend[day] = {"questions": 0, "tokens": 0}
    for r in asked:
        day = time.strftime("%Y-%m-%d", time.localtime(r["at"]))
        if day in trend:
            trend[day]["questions"] += 1
            trend[day]["tokens"] += r["reply_chars"] // CHARS_PER_TOKEN
    tools: Dict[str, int] = {}
    for r in rows:
        tools[r["tool"]] = tools.get(r["tool"], 0) + 1
    store = S._store()
    docs = store.query("SELECT doc_id FROM document")
    notes = sum(1 for d in docs if str(d["doc_id"]).startswith("notes/"))
    return {
        "days": days,
        "questions": len(asked),
        "tools": tools,
        "response_ms": {"typical": round(_percentile(ms, .5)), "slowest": round(_percentile(ms, .95))} if ms else None,
        "tokens_sent": sum(r["reply_chars"] for r in asked) // CHARS_PER_TOKEN,
        "tokens_saved": cache["hits"] * typical,
        "repeats_answered": cache["hits"],
        "answers_kept": cache["kept"],
        "coverage": {"documents": len(docs) - notes, "notes": notes},
        "trend": [{"day": k, **v} for k, v in trend.items()],
    }


async def rest_usage(request):
    import asyncio

    from starlette.responses import JSONResponse

    from . import server as S
    days = max(1, min(S._qp_int(request, "days", 30), 365))
    return JSONResponse(await asyncio.to_thread(summary, S, days))
