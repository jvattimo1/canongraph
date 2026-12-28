"""cg167 — the timeline and next steps.

TIMELINE: the fact sheet's date answers (deal: `process_dates`; general: `key_dates`), each with
its document and place; sorted by the date when it parses, the rest after in document order. No
date is invented: an item without a stated date is not on the timeline.

NEXT STEPS: the action items of the newest calls (at most NEWEST_CALLS calls, newest first), each
citing its minute. The stored call summary when there is one (Claude's, every minute already
checked against the transcript), else the on-device rules' summary of that call (no model).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

NEWEST_CALLS = 3
MAX_STEPS = 8
MAX_ITEMS = 12
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                       "sep", "oct", "nov", "dec"), 1)}


def parse_precise(t: Any) -> Tuple[Optional[date], Optional[str]]:
    """A stated date and how much of it was stated: (date, "day" | "month") or (None, None). A month
    and a year is the month's first day, marked "month"."""
    s = str(t or "").strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), "day"
        except ValueError:
            return None, None
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)
    if m and m.group(2)[:3].lower() in _MONTHS:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1))), "day"
        except ValueError:
            return None, None
    m = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2))), "day"
        except ValueError:
            return None, None
    m = re.search(r"([A-Za-z]{3,9})\.?\s+(\d{4})", s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        return date(int(m.group(2)), _MONTHS[m.group(1)[:3].lower()], 1), "month"
    return None, None


def parse_date(t: Any) -> Optional[date]:
    """A stated date as a date, when it names a day or a month and a year; else None."""
    return parse_precise(t)[0]


_STOP = frozenset("the a an of and for to in on at by day date".split())


def _label_words(t: Any) -> frozenset:
    ws = re.findall(r"[a-z0-9]+", str(t or "").casefold())
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") else w for w in ws if w not in _STOP)


def same_step(a: Any, b: Any) -> bool:
    """cg213: two labels of one day that differ by a plural or one word say the same step:
    "Management presentation day" / "Management presentations", "Bid deadline" / "Final bid deadline"."""
    x, y = _label_words(a), _label_words(b)
    if not x or not y:
        return x == y
    small, big = (x, y) if len(x) <= len(y) else (y, x)
    return small <= big and len(big) - len(small) <= 1


def items(facts: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for qid in ("process_dates", "key_dates"):
        for i, it in enumerate((facts.get(qid) or {}).get("items") or []):
            if not it.get("date"):
                continue
            d = parse_date(it["date"])
            out.append({"date": it["date"], "what": it.get("value"), "document": it.get("document"),
                        "doc_id": it.get("doc_id"), "where": it.get("where"), "quote": it.get("quote"),
                        "fid": it.get("fid"),
                        "_sort": (0, d.isoformat(), i) if d else (1, "", i)})
    out.sort(key=lambda x: x["_sort"])
    kept: List[Dict[str, Any]] = []
    for x in out:
        d1, p1 = parse_precise(x["date"])
        i = next((i for i, (k, k_d, k_p) in enumerate(kept_meta(kept))
                  if d1 and k_d == d1 and k_p == p1 and same_step(k["what"], x["what"])), None)
        if i is None:
            kept.append(x)
        elif len(_label_words(x["what"])) > len(_label_words(kept[i]["what"])):
            kept[i] = x                               # cg225: of one step said twice, the label that says more
                                                      # stays ("Signing and closing", "Board meeting cancelled")
        # else cg213: one day, one step, said twice
    for x in kept:
        x.pop("_sort")
    return kept[:MAX_ITEMS]


def kept_meta(kept: List[Dict[str, Any]]):
    for k in kept:
        d, p = parse_precise(k["date"])
        yield k, d, p


def _call_steps(S, c: Dict[str, Any]) -> List[Dict[str, Any]]:
    from ..calls import summary as CS
    hit = CS.stored(S, c["doc_id"])
    summ = (hit or {}).get("summary") if hit else None
    if not isinstance(summ, dict):
        text, title = CS._call_text(S, c["doc_id"])
        summ = CS.rules_summary(S, c["doc_id"], text, title, with_documents=False,
                                call_date=c.get("date"))
    out = []
    for a in summ.get("action_items") or []:
        if not a.get("text") or not a.get("ts"):
            continue                        # a step must cite its minute
        out.append({"text": a["text"], "owner": a.get("owner"), "due": a.get("due"),
                    "call": CS.safe_title(c.get("title") or c.get("source")), "doc_id": c["doc_id"],
                    "date": c.get("date"), "where": f"{a['ts']}" + (f" · {a['speaker']}" if a.get("speaker") else "")})
    return out


def next_steps(S, res: Optional[Dict[str, Any]] = None) -> Tuple[List[Dict[str, Any]], int]:
    """(open action items, calls read). cg321: read from the Findings list (`findings.next_steps`), not
    computed here; only when that cannot be read do the newest calls answer as before. `res`: that list, already read."""
    rows = None
    try:
        from .. import findings
        got = findings.next_steps(S, MAX_STEPS, light=True, res=res)
        if got[0]:
            return got
        # Nothing open on the list. The list reads WRITTEN summaries only; a project whose calls have none
        # (no writer chosen, or not written yet) keeps what it showed before: the newest calls' own items.
        from ..calls import service as CSV, summary as SUM
        rows = CSV.list_calls(S, limit=NEWEST_CALLS).get("calls") or []
        for c in rows[:NEWEST_CALLS]:
            rec = SUM.stored(S, c.get("doc_id") or c.get("id"))
            if rec and rec.get("engine") not in (None, "rules"):
                return got                       # a written summary exists and nothing is open: say so
    except Exception:  # noqa: BLE001 - the list is a source; the page never breaks for it
        pass
    try:
        if rows is None:
            from ..calls import service as CSV
            rows = CSV.list_calls(S, limit=NEWEST_CALLS).get("calls") or []
    except Exception:  # noqa: BLE001
        return [], 0
    out: List[Dict[str, Any]] = []
    for c in rows[:NEWEST_CALLS]:
        try:
            out.extend(_call_steps(S, c))
        except Exception:  # noqa: BLE001 — one unreadable call does not hide the others
            continue
        if len(out) >= MAX_STEPS:
            break
    return out[:MAX_STEPS], len(rows[:NEWEST_CALLS])
