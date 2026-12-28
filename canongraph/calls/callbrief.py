"""cg317 part B — "Before this call": one page about the people you are about to speak to.

Made from stored material only: no model, no network, nothing leaves the Mac. For the named people in ONE
project (never across projects, never an unfiled call):

    brief(S, names)         the page: {people, last_call, open_items, waiting_on_us, questions, contradicted,
                            lines, text}; every line cites its call and minute, or its document
    known_people(S)         the project's known attendees (to pick from), most calls first

WHAT IS ON IT
  * last call        the date and title of the most recent call with any of them
  * open items       action items of earlier calls with them that are not finished: for each item, the later
                     calls with them are read as part A reads one (done / mentioned / not mentioned); the
                     person's own mark (done / open / dropped) and tick win; an item re-listed on a later
                     call is shown once, from the later call. Of the items, those owned by one of them are
                     `theirs`, those with no owner `unassigned`, any other owner `ours`
  * waiting on us    the open items that are `ours`: what they are waiting for from our side
  * questions        the open questions of those calls (the summary's own, each with its minute) and any open
                     question of Re-reading that cites one of those calls
  * contradicted     figures one of them stated that the project's documents contradict (a written summary's
                     `documents_say`, else the built-in digest's differences), naming the document
An item or question without a minute is left out: a line with no source is not shown. A person who has no
earlier call is said so in one line.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from . import digest as D, followup as F, render as R

MAX_NAMES = 10
MAX_NAME = 120
MAX_LINES = 12


def split_names(raw: Any) -> List[str]:
    """"Hazel Birchfield, Rowan Fernley" or a list -> clean names (at most MAX_NAMES, MAX_NAME characters each)."""
    parts = re.split(r"[,;\n]", raw) if isinstance(raw, str) else list(raw or [])
    out: List[str] = []
    for p in parts:
        n = " ".join(str(p).split())[:MAX_NAME]
        if n and n.casefold() not in {x.casefold() for x in out}:
            out.append(n)
    return out[:MAX_NAMES]


def _cite(row: Dict[str, Any], ts: Optional[str]) -> str:
    return f"{row['title']} ({row['day']})" + (f" {ts}" if ts else "")


def _call_ref(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": row["doc_id"], "title": row["title"], "date": row["day"]}


def known_people(S) -> List[Dict[str, Any]]:
    """Everyone the project's calls name (participants and speakers), the most calls first."""
    me = F._me(S)
    count: Dict[str, Dict[str, Any]] = {}
    for r in F.project_calls(S):
        names = list(r["participants"]) + [x["speaker"] for x in R.parse_rendered(F._text_of(S, r["doc_id"])) if x.get("speaker")]
        seen = set()
        for n in names:
            n = " ".join(str(n).split())
            k = n.casefold()
            if not n or F._GENERIC.match(n) or k in me or k in seen:
                continue
            seen.add(k)
            e = count.setdefault(k, {"name": n, "calls": 0, "last": ""})
            e["calls"] += 1
            e["last"] = max(e["last"], r["day"])
    return sorted(count.values(), key=lambda e: (-e["calls"], e["name"].casefold()))


def _side(S, owner: Any, with_keys: set) -> str:
    o = " ".join(str(owner or "").split())
    if not o:
        return "unassigned"
    keys = F._person_keys(S, [o])
    if not keys:                                        # "Me" or the recording person: us
        return "ours"
    return "theirs" if keys & with_keys else "ours"


def _listed(S, involved: List[Dict[str, Any]]):
    """cg321: the Findings list (`findings.collect`), the calls of these people only."""
    from .. import findings
    return findings.collect(S)["items"], {r["doc_id"]: r for r in involved}


def _open_items(S, involved: List[Dict[str, Any]], with_keys: set) -> List[Dict[str, Any]]:
    """The open actions of the Findings list that belong to these calls (the list read them against the later
    calls and the person's marks; see `findings._actions`)."""
    items, ids = _listed(S, involved)
    out: List[Dict[str, Any]] = []
    for it in items:
        if it["kind"] != "action_open" or it["state"] != "open":
            continue
        w = it["where"][0]
        r = ids.get(w.get("call"))
        if r is None:                                     # cg326: said again later on a call they were not on
            w = next((e for e in reversed(it.get("earlier") or []) if e["call"] in ids), None)
            r = ids.get(w["call"]) if w else None
        if r is None:
            continue
        out.append({"text": it["title"], "owner": it.get("owner"), "due": it.get("due"), "due_date": it.get("due_date"),
                    "status": it.get("status") or "new", "side": _side(S, it.get("owner"), with_keys),
                    "call": _call_ref(r), "ts": w["ts"], "cite": _cite(r, w["ts"])})
    out.sort(key=lambda x: (x["call"]["date"], x["ts"]), reverse=True)
    return out


def _questions(S, involved: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The open questions of the list that cite one of these calls (a call's own, then Re-reading's)."""
    items, ids = _listed(S, involved)
    rows: List[Dict[str, Any]] = []
    for it in items:
        if it["kind"] != "open_question" or it["state"] != "open":
            continue
        for w in it["where"]:
            r = ids.get(w.get("call"))
            if r is not None:
                rows.append({"text": it["title"], "source": w.get("from") or "call", "call": _call_ref(r),
                             "ts": w.get("ts"), "cite": _cite(r, w.get("ts"))})
    rows.sort(key=lambda x: (x["source"] != "call", [-ord(c) for c in x["call"]["date"]]))
    return rows[:MAX_LINES]


def _contradicted(S, involved: List[Dict[str, Any]], with_keys: set) -> List[Dict[str, Any]]:
    """Figures one of them stated that the documents contradict (the list's `said_vs_documents`)."""
    items, ids = _listed(S, involved)
    out: List[Dict[str, Any]] = []
    for it in sorted(items, key=lambda i: i["since"] or "", reverse=True):
        if it["kind"] != "said_vs_documents" or it["state"] != "open":
            continue
        f = it.get("figure") or {}
        w = it["where"][0]
        r = ids.get(w.get("call"))
        if r is None or not (F._person_keys(S, [f.get("speaker") or ""]) & with_keys):
            continue
        out.append({"what": f.get("what"), "said": f.get("said"), "period": f.get("period"),
                    "speaker": f.get("speaker"), "documents_say": f.get("documents_say"), "document": f.get("document"),
                    "call": _call_ref(r), "ts": w["ts"], "cite": _cite(r, w["ts"])})
    return out[:MAX_LINES]


def _line_items(x: Dict[str, Any]) -> str:
    who = f"{x['owner']}: " if x.get("owner") else ""
    due = f" (due {x['due_date'] or x['due']})" if x.get("due") else ""
    return f"- {who}{x['text']}{due} [{x['cite']}]"


def brief(S, names: Any) -> Dict[str, Any]:
    """The page for the named people (see the module docstring)."""
    want = split_names(names)
    calls = F.project_calls(S)
    keyed = {n: F._person_keys(S, [n]) for n in want}
    with_keys = set().union(*keyed.values()) if keyed else set()
    seen = {r["doc_id"]: F.names_of(S, r) for r in calls}
    people: List[Dict[str, Any]] = []
    involved_ids = set()
    for n in want:
        mine = [r for r in calls if keyed[n] & seen[r["doc_id"]]]
        involved_ids |= {r["doc_id"] for r in mine}
        last = mine[-1] if mine else None
        people.append({"name": n, "calls": len(mine), "last_call": _call_ref(last) if last else None})
    involved = [r for r in calls if r["doc_id"] in involved_ids]
    last = _call_ref(involved[-1]) if involved else None
    items = _open_items(S, involved, with_keys) if involved else []
    ours = [x for x in items if x["side"] == "ours"]
    rest = [x for x in items if x["side"] != "ours"]
    qs = _questions(S, involved) if involved else []
    contra = _contradicted(S, involved, with_keys) if involved else []
    page: Dict[str, Any] = {"with": want, "people": people, "last_call": last, "open_items": rest[:MAX_LINES],
                            "waiting_on_us": ours[:MAX_LINES], "questions": qs, "contradicted": contra}
    page["lines"] = (len(page["open_items"]) + len(page["waiting_on_us"]) + len(qs) + len(contra))
    page["text"] = render_text(page)
    return page


def render_text(p: Dict[str, Any]) -> str:
    """The page as plain text, to copy: every line ends with where it comes from."""
    out = ["Before this call: " + (", ".join(p["with"]) or "nobody named")]
    for x in p["people"]:
        if not x["calls"]:
            out.append(f"No earlier call with {x['name']} in this project.")
    if p.get("last_call"):
        lc = p["last_call"]
        out.append(f"Last call: {lc['date']}, {lc['title']}")
    if p["open_items"]:
        out += ["", "Open from earlier calls"] + [_line_items(x) for x in p["open_items"]]
    if p["waiting_on_us"]:
        out += ["", "They are waiting on us"] + [_line_items(x) for x in p["waiting_on_us"]]
    if p["questions"]:
        out += ["", "Open questions"] + [f"- {x['text']} [{x['cite']}]" for x in p["questions"]]
    if p["contradicted"]:
        out += ["", "Figures they stated that the documents contradict"]
        for x in p["contradicted"]:
            per = f" ({x['period']})" if x.get("period") else ""
            out.append(f"- {x.get('speaker') or 'They'} said {x.get('what') or 'a figure'}: {x.get('said')}{per}; "
                       f"{x.get('document') or 'a document'} says {x.get('documents_say')} [{x['cite']}]")
    if p.get("last_call") and not (p["open_items"] or p["waiting_on_us"] or p["questions"] or p["contradicted"]):
        out.append("Nothing is open from those calls.")
    return "\n".join(out)
