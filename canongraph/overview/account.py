"""cg374 — the Overview of a CLIENT ACCOUNT: a project that holds account information (an account plan,
contact lists, opportunity lists) and that engagement projects link to.

It is about people, the client's portfolio companies, opportunities and the work under way. It is chosen by
the project's KIND (`build.account_kind`: family `account`), asks `questions.ACCOUNT` and three tables of its
own (`questions.ACCOUNT_TABLES`) through the same fact-sheet mechanism (one fixed list per key document, every
row with a quote found in the document), and is drawn from two halves:

  section(keys, recs, facts)   BASE half, saved with the base. Plain JSON: the rows of the three tables with
                               each cell a FACT ({id, slot, value, source}) so the person's correction path
                               (`personal.correct`, slot-keyed, survives every rebuild) works on any cell.
  derive(section, work)        READ half, no model, run after the person's corrections are laid over the base:
                               people tied to portfolio companies, stakeholders, the reporting tree, sentiment
                               counts, opportunities tied to companies, "working with", and Work.

Sentiment is a judgment about a named person: it is the document's own words (`sentiment_as_written`) mapped
to one of five values by the model, `unknown` when no words are written (`factsheet._sentiment_checked`). It is
never given to an AI app unless it asks for the people (`people_for_apps`), and then with where it comes from.
Nothing here calls a model, and Work is read from the project CARDS only (never a project's store).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import page as PG, people as PE, questions as Q
from .. import cards

PEOPLE_COLS = tuple(c["name"] for c in Q.table_by_id("account")["acct_people"]["columns"])
COMPANY_COLS = tuple(c["name"] for c in Q.table_by_id("account")["acct_companies"]["columns"])
OPP_COLS = tuple(c["name"] for c in Q.table_by_id("account")["acct_opps"]["columns"])
COLS = {"acct_people": PEOPLE_COLS, "acct_companies": COMPANY_COLS, "acct_opps": OPP_COLS}
PREFIX = {"acct_people": "ap", "acct_companies": "ac", "acct_opps": "ao"}
SENTIMENTS = Q.SENTIMENTS
SENTIMENT_LABELS = {"positive": "Positive", "neutral": "Neutral", "negative": "Negative", "mixed": "Mixed",
                    "unknown": "Not stated"}
STAKEHOLDERS_MAX = 20
PEOPLE_CAP = 60          # people an AI app that asks for them is given (the rest is counted)
FIELD_CAP = 160
OPP_CAP = 8              # opportunities listed per person (with a count of the rest)
PEOPLE_CHARS = 20000     # the people block, as JSON, never exceeds this many characters
TAB_IDS = ("glance", "people", "companies", "opportunities", "work")
FOCUS_ROWS = 6           # opportunities and companies on the first tab
BLOCK_KINDS = ("account_facts", "account_focus", "people_tree", "sentiment_chart", "companies", "account_opps", "linked_work")
FACT_IDS = ("account_name", "account_what", "relationship", "plan_period")


def _fold(kind: str, name: Any) -> str:
    """The engine's own name folding (`identity.fold_key`: legal forms, case, punctuation); the plain folded
    text when a name is too short to fold."""
    from ..identity import fold_key
    fk = fold_key(kind, str(name or ""))
    return (fk[0] if fk else " ".join(str(name or "").casefold().split())).replace("|", " ").replace("~", " ")


def person_key(name: Any) -> str:
    return _fold("person", name)


def org_key(name: Any) -> str:
    return _fold("organization", name)


def is_sentiment_slot(slot: Any) -> bool:
    """A slot that holds a person's sentiment (or the words it rests on)."""
    s = str(slot or "")
    return s.startswith("acct_people|") and s.endswith(("|sentiment", "|sentiment_as_written"))


# ── the base half ─────────────────────────────────────────────────────────────────────────

def _cell(a: Dict[str, Any], tid: str, key: str, col: str, value: Any) -> Dict[str, Any]:
    return {"id": f"{a['fid']}#{col}", "slot": f"{tid}|{key}|{col}", "value": str(value or ""),
            "source": PG.source(a), "label": col}


def _groups(tid: str, answers: List[Dict[str, Any]]) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """[(row key, its answers)]. A company is one row per folded name. A person is keyed on the folded name alone, and on
    folded name AND organisation only when two rows of that name name two different organisations (`~` cannot occur in a
    folded name). The same for an opportunity (name, company). Two rows of one name with two different organisations are
    two rows; a blank one beside several stays its own row (`name~`). So a document that later adds an organisation to
    a person does not move the person's key, and a sentiment never moves to a row of another organisation."""
    namekey = person_key if tid == "acct_people" else org_key
    second = {"acct_people": "organisation", "acct_opps": "company"}.get(tid)
    names: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, a in enumerate(answers):
        n = namekey((a.get("fields") or {}).get("name"))
        if n:
            names.setdefault(n, []).append((i, a))
    out: List[Tuple[int, str, List[Dict[str, Any]]]] = []
    for n, items in names.items():
        if second is None:
            out.append((items[0][0], n, [a for _i, a in items]))
            continue
        subs: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
        blank: List[Tuple[int, Dict[str, Any]]] = []
        for i, a in items:
            v = ((a.get("fields") or {}).get(second) or "").strip()
            (subs.setdefault(org_key(v), []) if v and org_key(v) else blank).append((i, a))
        if len(subs) <= 1:                       # one person / opportunity of this name: the key is the name alone,
            out.append((items[0][0], n, [a for _i, a in items]))      # so a later document naming an organisation keeps it
            continue
        for o, its in subs.items():
            out.append((its[0][0], f"{n}~{o}", [a for _i, a in its]))
        if blank:                                # a blank one beside several stays its own row
            out.append((blank[0][0], f"{n}~", [a for _i, a in blank]))
    out.sort(key=lambda t: t[0])
    return [(k, ans) for _i, k, ans in out]


def _rows(tid: str, answers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per thing (folded name), by document priority: a cell is the first document's non-empty one, with
    that document's own source, so a row may rest on several documents and each cell cites its own."""
    out = []
    for k, ans in _groups(tid, answers):
        cells: Dict[str, Dict[str, Any]] = {}
        for col in COLS[tid]:
            if col in ("sentiment", "sentiment_as_written"):
                continue
            hit = next((a for a in ans if (a["fields"].get(col) or "").strip()), ans[0])
            cells[col] = _cell(hit, tid, k, col, hit["fields"].get(col))
        if tid == "acct_people":
            hit = next((a for a in ans if (a["fields"].get("sentiment") or "unknown") != "unknown"
                        and (a["fields"].get("sentiment_as_written") or "").strip()), ans[0])
            sent = hit["fields"].get("sentiment") or "unknown"
            cells["sentiment"] = _cell(hit, tid, k, "sentiment", sent if sent in SENTIMENTS else "unknown")
            cells["sentiment_as_written"] = _cell(hit, tid, k, "sentiment_as_written",
                                                  hit["fields"].get("sentiment_as_written"))
        seen, sources = set(), []
        for a in ans:
            s = PG.source(a)
            if (s["doc_id"], s["char_start"]) not in seen:
                seen.add((s["doc_id"], s["char_start"]))
                sources.append(s)
        first = (cells.get("name") or {}).get("value") or ""
        second = ""
        if tid == "acct_people":
            second = org_key((cells.get("organisation") or {}).get("value") or "")
        elif tid == "acct_opps":
            second = org_key((cells.get("company") or {}).get("value") or "")
        ident = {"t": tid, "n": person_key(first) if tid == "acct_people" else org_key(first), "s": second}
        out.append({"id": f"{PREFIX[tid]}:{k}", "key": k, "ident": ident, "cells": cells, "sources": sources[:6]})
    return out


def merge_rows(keys: List[Dict[str, Any]], recs: Dict[str, Dict[str, Any]],
               lists: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{table id: rows} of the three account tables across the key documents (document priority first). `lists`:
    the rows of the account's own trackers (`trackers.read`), which come first; what a model quoted of the
    companies or opportunities of a document that a tracker row came from is the same row in other words, left out."""
    order = {k["doc_id"]: (k.get("priority", 9), i) for i, k in enumerate(keys)}
    names = {k["doc_id"]: k["name"] for k in keys}
    got: Dict[str, List[Dict[str, Any]]] = {t: [] for t in Q.ACCOUNT_TABLE_IDS}
    from . import factsheet as F
    held, org = set(), {}
    for did, answers in (lists or {}).items():
        for a in answers:
            if a["id"] == "acct_people":
                org.setdefault(person_key(a["fields"].get("name")), str(a["fields"].get("organisation") or ""))
            got[a["id"]].append({**a, "fid": F.fid(did, a)})
            held.add((did, a["id"]))
    for did, rec in sorted(recs.items(), key=lambda kv: order.get(kv[0], (99, 99))):
        for a in sorted(rec.get("answers") or [], key=lambda x: int(x.get("start") or 0)):
            if a.get("id") in got and isinstance(a.get("fields"), dict) and (
                    a["id"] == "acct_people" or (did, a["id"]) not in held):
                mine = org.get(person_key(a["fields"].get("name"))) if a["id"] == "acct_people" else None
                o, m = org_key(a["fields"].get("organisation") or ""), org_key(mine or "")
                if m and o and o != m and (o.startswith(m) or m.startswith(o)):      # "Larch Capital" is the list's Larch
                    a = {**a, "fields": {**a["fields"], "organisation": mine}}
                got[a["id"]].append({**a, "doc_id": did, "document": names.get(did, did), "fid": F.fid(did, a)})
    return {tid: _rows(tid, rows) for tid, rows in got.items()}


def _fact(f: Dict[str, Any], slot: str) -> Dict[str, Any]:
    return PG._text_fact(f, slot)


def section(keys: List[Dict[str, Any]], recs: Dict[str, Dict[str, Any]], facts: Dict[str, Dict[str, Any]],
            trackers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The BASE half: {people, companies, opps: rows; facts: {account_name, account_what, relationship,
    plan_period: Fact | None; our_leads, goals: [Fact]}}."""
    rows = merge_rows(keys, recs, (trackers or {}).get("answers"))
    mine = (trackers or {}).get("facts") or {}
    facts = {**{k: f for k, f in mine.items() if f.get("guess")}, **(facts or {}), **{k: f for k, f in mine.items() if not f.get("guess")}}
    fx: Dict[str, Any] = {}
    for qid in FACT_IDS:
        f = (facts or {}).get(qid)
        fx[qid] = _fact(f, qid) if f else None
    leads = []
    for it in ((facts or {}).get("our_leads") or {}).get("items") or []:
        v = str(it.get("name") or it.get("value") or "")
        lead = _fact({**it, "value": v, "fid": it.get("fid")}, f"our_leads|{' '.join(v.casefold().split())}")
        if it.get("role"):
            lead["role"] = it["role"]
        if it.get("org"):
            lead["organisation"] = it["org"]
        leads.append(lead)
    fx["our_leads"] = leads
    fx["goals"] = [_fact(it, f"goals|{' '.join(str(it.get('value') or '').casefold().split())}")
                   for it in ((facts or {}).get("goals") or {}).get("items") or []]
    return {"people": rows["acct_people"], "companies": rows["acct_companies"], "opps": rows["acct_opps"],
            "facts": fx}


def empty_section() -> Dict[str, Any]:
    return {"people": [], "companies": [], "opps": [], "facts": {
        **{q: None for q in FACT_IDS}, "our_leads": [], "goals": []}}


def counts(sec: Dict[str, Any]) -> Dict[str, int]:
    return {"acct_people": len(sec.get("people") or []), "acct_companies": len(sec.get("companies") or []),
            "acct_opps": len(sec.get("opps") or [])}


# ── Work: from the cards only ─────────────────────────────────────────────────────────────

TIE_MIN = 4          # characters a card's subject needs before it can tie a project to a company


def _card_subject(card: Dict[str, Any]) -> str:
    """What the project is about, by its OWN card: the card's `subject` (else its `company`). Never the other
    names on the card (those are everything the project's documents mention)."""
    for k in ("subject", "company"):
        v = card.get(k)
        if isinstance(v, str) and len(" ".join(v.split())) >= TIE_MIN:
            return " ".join(v.split())
    return ""


def work_items(project: Optional[str]) -> List[Dict[str, Any]]:
    """The projects linked to `project` (a link either card names, and projects that READ it, in force on both
    cards): {name, kind, status, how: linked | reads, subject}. From the cards on disk
    only: no project's store is opened, and a project set to "off" (walled), the sample and the project itself
    never appear (`cards.may_open`)."""
    if not project:
        return []
    from .. import sample
    cs = cards.all_cards()
    mine = cs.get(project)
    if mine is None:
        return []
    out = []
    for name, c in cs.items():
        if name == project or sample.is_sample_name(name) or not cards.may_open(mine, c, True):
            continue
        linked = name in (mine.get("linked") or []) or project in (c.get("linked") or [])
        reads = cards.reads_in_force(name, c, project, mine)
        if not (linked or reads):
            continue
        out.append({"name": name, "kind": c.get("kind") or None, "status": cards.status_of(c),
                    "how": "linked" if linked else "reads", "subject": _card_subject(c)})
    out.sort(key=lambda w: w["name"].casefold())
    return out


# ── the read half ─────────────────────────────────────────────────────────────────────────

def _v(cell: Optional[Dict[str, Any]]) -> str:
    return str((cell or {}).get("value") or "")


def _sentiment(cells: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    sc, wc = cells.get("sentiment") or {}, cells.get("sentiment_as_written") or {}
    value = _v(sc).casefold().strip()
    if value not in SENTIMENTS:
        value = "unknown"
    written = _v(wc)
    by_person = bool(sc.get("corrected"))      # the VALUE was set by the person; edited words alone do not relabel it
    cited = value != "unknown" or bool(written)
    out: Dict[str, Any] = {"value": value, "label": SENTIMENT_LABELS[value], "written": written,
                           "by": "person" if by_person else "documents",
                           "written_by": "person" if wc.get("corrected") else "documents",
                           "mark": "yours" if by_person else "documents",
                           "fact_id": sc.get("id"), "written_fact_id": wc.get("id"),
                           "source": sc.get("source") if cited and not by_person else
                           (wc.get("source") if written and not by_person else None)}
    if by_person:
        orig = (sc.get("corrected") or {}).get("original") or {}
        out["original"] = {"value": orig.get("value"), "source": orig.get("source")}
        out["source"] = None
    return out


def _seniority_order(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Seniority as `people.select` orders it (chief, head / director, anyone else), then first appearance."""
    idx = {id(r): i for i, r in enumerate(rows)}
    return sorted(rows, key=lambda r: (PE.seniority(r["role"]), idx[id(r)]))


def _managers(group: List[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """{person id: manager id | None} within ONE organisation: the person named in reports_to when that is
    another row of the same organisation; a self-reference, a name that is not there and every member of a
    reporting cycle fall back to None (directly under the organisation)."""
    by_name: Dict[str, List[Dict[str, Any]]] = {}
    for r in group:
        by_name.setdefault(person_key(r["name"]), []).append(r)
    mgr: Dict[str, Optional[str]] = {}
    for r in group:
        ms = by_name.get(person_key(r["reports_to"]), []) if r["reports_to"] else []
        # a name that two people of the organisation share is ambiguous: directly under the organisation
        m = ms[0] if len(ms) == 1 else None
        mgr[r["id"]] = m["id"] if m is not None and m["id"] != r["id"] else None
    cyc = set()
    for r in group:
        seen, cur = [], r["id"]
        while cur is not None and cur not in seen:
            seen.append(cur)
            cur = mgr.get(cur)
        if cur is not None:
            cyc.update(seen[seen.index(cur):])
    for pid in cyc:
        mgr[pid] = None
    return mgr


def _node(r: Dict[str, Any], kids: Dict[Optional[str], List[Dict[str, Any]]]) -> Dict[str, Any]:
    return {"id": r["id"], "name": r["name"], "role": r["role"], "sentiment": r["sentiment"]["value"],
            "reports": [_node(k, kids) for k in kids.get(r["id"], [])]}


def derive(sec: Optional[Dict[str, Any]], work: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The READ half over the account section AFTER the person's corrections: {facts, people, tree, chart,
    companies, opportunities, work}. Pure: no store, no model."""
    sec = sec or empty_section()
    fx = sec.get("facts") or {}
    firm = org_key(_v(fx.get("account_name"))) if fx.get("account_name") else ""
    comps: List[Dict[str, Any]] = []
    for r in sec.get("companies") or []:
        c = {"id": r["id"], "key": r["key"], "name": _v(r["cells"].get("name")) or r["key"],
             "what_it_is": _v(r["cells"].get("what_it_is")), "work": _v(r["cells"].get("work")),
             "working_with": (_v(r["cells"].get("working_with")).casefold() or "unknown"),
             "cells": r["cells"], "sources": r["sources"]}
        if c["working_with"] not in Q.WORKING_WITH:
            c["working_with"] = "unknown"
        c["ckey"] = org_key(c["name"])
        comps.append(c)
    cid = {c["ckey"]: c["id"] for c in comps}
    by_id = {c["id"]: c for c in comps}
    people = []
    for r in sec.get("people") or []:
        cells = r["cells"]
        org = _v(cells.get("organisation"))
        ok = org_key(org) if org else ""
        people.append({"id": r["id"], "key": r["key"], "name": _v(cells.get("name")) or r["key"],
                       "role": _v(cells.get("role")), "organisation": org,
                       "company_id": cid.get(ok) if ok else None, "is_firm": bool(ok and firm and ok == firm),
                       "okey": ok, "reports_to": _v(cells.get("reports_to")), "known": _v(cells.get("known")),
                       "our_contact": _v(cells.get("our_contact")), "sentiment": _sentiment(cells),
                       "cells": cells, "sources": r["sources"]})
    opps = []
    for r in sec.get("opps") or []:
        cells = r["cells"]
        co = _v(cells.get("company"))
        opps.append({"id": r["id"], "key": r["key"], "name": _v(cells.get("name")) or r["key"], "company": co,
                     "company_id": cid.get(org_key(co)) if co else None, "owner": _v(cells.get("owner")),
                     "stage": _v(cells.get("stage")), "notes": _v(cells.get("notes")),
                     "next_step": _v(cells.get("next_step")), "cells": cells, "sources": r["sources"]})
    # the work under way, tied to a company when a card's own name is that company
    items = []
    used: Dict[str, int] = {}
    for w in work or []:
        from ..identity import fold_key as _fk
        _f = _fk("organization", str(w.get("subject") or ""))
        sk = _f[0] if _f else ""
        sk = sk if len(sk) >= TIE_MIN else ""                  # the minimum is checked AFTER folding (legal forms removed)
        tied = cid.get(sk) if sk else None
        base_id = "w:" + _fold("project", w["name"])
        used[base_id] = used.get(base_id, 0) + 1                 # two names that fold alike keep distinct ids
        wid = base_id if used[base_id] == 1 else f"{base_id}~{used[base_id]}"
        items.append({"id": wid, "name": w["name"], "kind": w.get("kind"),
                      "status": w.get("status"), "how": w.get("how"),
                      "company_id": tied,
                      "company": next((c["name"] for c in comps if c["id"] == tied), None) if tied else None})
    # people tied to companies: each company's stakeholders, seniority first
    for c in comps:
        mine = _seniority_order([p for p in people if p["company_id"] == c["id"]])
        c["stakeholders"] = [{"id": p["id"], "name": p["name"], "role": p["role"]} for p in mine[:STAKEHOLDERS_MAX]]
        c["stakeholders_more"] = max(0, len(mine) - STAKEHOLDERS_MAX)
        c["opportunities"] = [{"id": o["id"], "name": o["name"], "stage": o["stage"], "owner": o["owner"]}
                              for o in opps if o["company_id"] == c["id"]]
        c["engagements"] = [{"id": w["id"], "name": w["name"], "kind": w["kind"], "status": w["status"]}
                            for w in items if w["company_id"] == c["id"]]
        c["working"] = c["working_with"] == "yes" or bool(c["engagements"])
        c["working_reason"] = "stated" if c["working_with"] == "yes" else "engagement" if c["engagements"] else None
    for p in people:
        co = by_id.get(p["company_id"])
        p["company"] = co["name"] if co else None
        p["opportunities"] = [{"id": o["id"], "name": o["name"], "stage": o["stage"]}
                              for o in opps if p["company_id"] and o["company_id"] == p["company_id"]]
    # the reporting tree: organisation -> people
    orgs: Dict[str, Dict[str, Any]] = {}
    for p in people:
        oid = "org:" + (p["okey"] or "none")
        o = orgs.setdefault(oid, {"id": oid, "name": p["organisation"] or "", "okey": p["okey"],
                                  "company_id": p["company_id"], "is_firm": p["is_firm"], "members": []})
        o["members"].append(p)
    ranked = sorted(orgs.values(), key=lambda o: (0 if o["is_firm"] else 1 if o["company_id"] else
                                                  2 if o["okey"] else 3,
                                                  next((i for i, c in enumerate(comps) if c["id"] == o["company_id"]), 0)))
    tree = []
    for o in ranked:
        mgr = _managers(o["members"])
        for p in o["members"]:
            p["manager_id"] = mgr[p["id"]]
        kids: Dict[Optional[str], List[Dict[str, Any]]] = {}
        for p in _seniority_order(o["members"]):
            kids.setdefault(mgr[p["id"]], []).append(p)
        tree.append({"id": o["id"], "name": o["name"], "company_id": o["company_id"], "is_firm": o["is_firm"],
                     "count": len(o["members"]), "people": [_node(p, kids) for p in kids.get(None, [])]})
    # sentiment counts for the chart
    def tally(ps):
        n = {s: 0 for s in SENTIMENTS}
        for p in ps:
            n[p["sentiment"]["value"]] += 1
        return n
    total = tally(people)
    chart = {"order": list(SENTIMENTS), "total": len(people), "stated": len(people) - total["unknown"],
             "counts": [{"value": s, "label": SENTIMENT_LABELS[s], "count": total[s]} for s in SENTIMENTS],
             "by_organisation": [{"id": o["id"], "organisation": o["name"], "company_id": o["company_id"],
                                  "counts": tally(o["members"])} for o in ranked]}
    return {"facts": fx, "people": people, "tree": tree, "chart": chart, "companies": comps,
            "opportunities": opps, "work": items,
            "unplaced": {t: int((sec.get("unplaced") or {}).get(t) or 0) for t in Q.ACCOUNT_TABLE_IDS}}


# ── the page model ────────────────────────────────────────────────────────────────────────

def _slim_cells(cells: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {k: dict(v) for k, v in cells.items()}


def _clean(rec: Dict[str, Any], drop: Tuple[str, ...]) -> Dict[str, Any]:
    out = {k: v for k, v in rec.items() if k not in drop}
    if "cells" in out:
        out["cells"] = _slim_cells(out["cells"])
    return out


def _blk(kind: str, title: str, data: Any, width: str = "full", mark: str = "documents") -> Dict[str, Any]:
    return {"id": "b:" + kind, "kind": kind, "key": kind, "title": title, "width": width, "data": data,
            "mark": mark}


def _b(key: str, title: str, data: Any, width: str = "full", mark: str = "documents") -> Dict[str, Any]:
    return {"id": "b:" + key, "kind": "builtin", "key": key, "title": title, "width": width, "data": data,
            "mark": mark}


def default_tabs(v: Dict[str, Any], sec: Dict[str, Any], *, reading_off: bool = False) -> List[Dict[str, Any]]:
    """The five default tabs of an account, from `derive`'s view and the page's sections (`sec`: key documents
    and the person's timeline). Every tab is always there (an empty one says so on the page).

    block kinds and data (see the report for the exact shapes):
      account_facts    {account_name, account_what, relationship, plan_period: Fact|None, our_leads, goals: [Fact]}
      sentiment_chart  {order, total, stated, counts: [{value, label, count}], by_organisation: [...]}
      people_tree      {organisations: [org node], people: [person record], count}
      companies        {items: [company record], count, working}
      account_opps     {items: [opportunity record], count}
      linked_work      {items: [work item], count}
    """
    drop = ("key", "okey", "ckey", "sources")
    fx = v["facts"]
    people = [_clean({**p, "source": (p["sources"] or [None])[0]}, ("key", "okey")) for p in v["people"]]
    comps = [_clean({**c, "source": (c["sources"] or [None])[0]}, ("key", "ckey")) for c in v["companies"]]
    opps = [_clean({**o, "source": (o["sources"] or [None])[0]}, ("key",)) for o in v["opportunities"]]
    for rec in people + comps + opps:
        rec.pop("sources", None)
    facts_block = _blk("account_facts", "The account", {k: fx.get(k) for k in FACT_IDS}
                       | {"our_leads": fx.get("our_leads") or [], "goals": fx.get("goals") or []})
    tiles = sec.get("tiles") or []
    focus = {"opportunities": [{k: o[k] for k in ("id", "name", "company", "stage", "next_step", "notes", "source")} for o in opps[:FOCUS_ROWS]],
             "opportunities_more": max(0, len(opps) - FOCUS_ROWS)}
    active = [c for c in comps if c["working"]]
    focus.update(companies=[{k: c[k] for k in ("id", "name", "work", "source")} for c in active[:FOCUS_ROWS]],
                 companies_more=max(0, len(active) - FOCUS_ROWS))
    goals = [(p, m.group(1)) for p in people for m in [re.search(r"\bGoal: (.+?)(?:;|$)", p["known"])] if m]
    focus["people"] = [{"id": p["id"], "name": p["name"], "role": p["role"], "goal": g, "source": p["source"]} for p, g in goals[:FOCUS_ROWS]]
    focus["people_more"] = max(0, len(goals) - FOCUS_ROWS)
    glance = [
        _b("tiles", "Headline numbers", tiles) if tiles else None,
        _b("reading", "Reading is off", None) if reading_off and not (opps or comps or people) else None,
        _blk("account_focus", "What to work on", focus) if focus["opportunities"] or focus["companies"] or goals else None,
        facts_block,
        _blk("sentiment_chart", "Where people stand", v["chart"], "half") if v["chart"]["stated"] or not (people or opps or comps) else None,
        _b("keydocs", "Key documents", sec.get("key_documents") or [], "half") if sec.get("key_documents") else None,
        _b("keydates", "Timeline", sec.get("key_dates") or [], "half", mark="yours"),
        _b("newsince", "New since you last looked", None),
    ]
    return [
        {"id": "glance", "title": "At a glance", "blocks": [b for b in glance if b]},
        {"id": "people", "title": "People", "blocks": [_blk("people_tree", "People", {
            "organisations": v["tree"], "people": people, "count": len(people),
            "unplaced_corrections": v["unplaced"]["acct_people"]})]},
        {"id": "companies", "title": "Portfolio companies", "blocks": [_blk("companies", "Portfolio companies", {
            "items": comps, "count": len(comps), "working": sum(1 for c in comps if c["working"]),
            "unplaced_corrections": v["unplaced"]["acct_companies"]})]},
        {"id": "opportunities", "title": "Opportunities", "blocks": [_blk("account_opps", "Opportunities", {
            "items": opps, "count": len(opps), "unplaced_corrections": v["unplaced"]["acct_opps"]})]},
        {"id": "work", "title": "Work", "blocks": [_blk("linked_work", "Work under way", {
            "items": v["work"], "count": len(v["work"])}, mark="yours")]},
    ]


# ── what an AI app is given ───────────────────────────────────────────────────────────────

def _blocks(tabs: List[Dict[str, Any]], kind: str, hidden_ok: bool = False) -> List[Dict[str, Any]]:
    return [b for t in tabs if hidden_ok or not t.get("hidden") for b in t["blocks"]
            if b.get("kind") == kind and (hidden_ok or not b.get("hidden"))]


def text_lines(tabs: List[Dict[str, Any]]) -> List[str]:
    """The lines the session-start text carries for an account: its name, our leads, the people, portfolio
    companies and opportunities, as facts. NEVER a person's sentiment (or the words it rests on): that goes
    only to an AI app that asks for the people (`people_for_apps`)."""
    out: List[str] = []
    for b in _blocks(tabs, "account_facts")[:1]:
        d = b.get("data") or {}
        head = " - ".join(x for x in (_v(d.get("account_name")), _v(d.get("account_what"))) if x)
        if head:
            out.append("Client account: " + head + (f" (plan period {_v(d['plan_period'])})" if d.get("plan_period") else ""))
        if d.get("our_leads"):
            out.append("Our leads: " + "; ".join(_v(x) for x in d["our_leads"][:6]))
        if d.get("goals"):
            out.append("Account goals: " + "; ".join(_v(x) for x in d["goals"][:5]))
    for b in _blocks(tabs, "people_tree")[:1]:
        ps = (b.get("data") or {}).get("people") or []
        if ps:
            out.append("Account people: " + "; ".join(
                p["name"] + (f" ({', '.join(x for x in (p.get('role'), p.get('organisation')) if x)})"
                             if p.get("role") or p.get("organisation") else "") for p in ps[:12]))
    for b in _blocks(tabs, "companies")[:1]:
        cs = (b.get("data") or {}).get("items") or []
        if cs:
            out.append("Portfolio companies: " + "; ".join(
                c["name"] + (" (working with)" if c.get("working") else "") for c in cs[:12]))
    for b in _blocks(tabs, "account_opps")[:1]:
        os_ = (b.get("data") or {}).get("items") or []
        if os_:
            out.append("Opportunities: " + "; ".join(
                o["name"] + (f" ({', '.join(x for x in (o.get('company'), o.get('stage')) if x)})"
                             if o.get("company") or o.get("stage") else "") for o in os_[:10]))
    return out


def _origin(cell: Any) -> Optional[str]:
    """Where a free-text cell's words come from, as an AI app is told: set by the person, or as written in a document."""
    c = cell or {}
    if not _v(c):
        return None
    if c.get("corrected"):
        return "set by the person"
    src = c.get("source") or {}
    return "as written in " + str(src.get("document") or "a document") if src else None


def people_for_apps(tabs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The account's people for an AI app that ASKED for them: each with its sentiment, the document's own words
    and where they come from ("as written in <document>" or "set by the person")."""
    out = []
    more = 0
    for b in _blocks(tabs, "people_tree")[:1]:               # a hidden tab or block gives nothing
        data = b.get("data") or {}
        by_id = {p["id"]: p for p in data.get("people") or []}
        ordered: List[Dict[str, Any]] = []

        def walk(nodes):
            for n in nodes:
                if n["id"] in by_id:
                    ordered.append(by_id[n["id"]])
                walk(n.get("reports") or [])
        for o in data.get("organisations") or []:            # in the order the page draws them
            walk(o.get("people") or [])
        more = max(0, len(ordered) - PEOPLE_CAP)
        for p in ordered[:PEOPLE_CAP]:
            s = p.get("sentiment") or {}
            if s.get("by") == "person":
                note = "set by the person"
            elif s.get("written") and s.get("source"):
                note = "as written in " + str(s["source"].get("document") or "a document")
                if s.get("written_by") == "person":
                    note += " (the words were edited by the person)"
            else:
                note = None
            out.append({"name": p["name"], "role": p.get("role") or "", "organisation": p.get("organisation") or "",
                        "company": p.get("company"), "reports_to": p.get("reports_to") or "",
                        "known": p.get("known") or "", "our_contact": p.get("our_contact") or "",
                        "known_source": _origin((p.get("cells") or {}).get("known")),
                        "our_contact_source": _origin((p.get("cells") or {}).get("our_contact")),
                        "opportunities": [o["name"] for o in p.get("opportunities") or []],
                        "sentiment": s.get("value", "unknown"), "sentiment_words": s.get("written") or "",
                        "sentiment_source": note})
    for r in out:                                             # every string is short: the reply stays small
        opps = r["opportunities"]
        r["opportunities"] = [str(o)[:FIELD_CAP] for o in opps[:OPP_CAP]]
        r["opportunities_more"] = max(0, len(opps) - OPP_CAP)
        for k in ("name", "known", "our_contact", "sentiment_words", "role", "organisation", "reports_to"):
            r[k] = str(r[k])[:FIELD_CAP]
        r["company"] = str(r["company"])[:FIELD_CAP] if r.get("company") else r.get("company")
        if r.get("sentiment_source"):
            r["sentiment_source"] = str(r["sentiment_source"])[:FIELD_CAP]
    import json as _json
    while out and len(_json.dumps(out, ensure_ascii=False, separators=(",", ":"))) > PEOPLE_CHARS:
        out.pop()                                             # drop from the end; the count says how many
        more += 1
    return {"people": out, "more": more}


def people_text(tabs: List[Dict[str, Any]], cap: int = 6000) -> str:
    got = people_for_apps(tabs)
    rows = got["people"]
    if not rows:
        return "The account has no people on its page yet."
    lines = ["People of the account (sentiment is the document's own words mapped to a value, or set by the person):"]
    for r in rows:
        who = ", ".join(x for x in (r["role"], r["organisation"]) if x)
        s = f"sentiment {r['sentiment']}" + (f" ({r['sentiment_source']}" + (f': "{r["sentiment_words"]}"' if r["sentiment_words"] else "") + ")"
                                             if r["sentiment_source"] else "")
        lines.append(f"- {r['name']}" + (f" ({who})" if who else "") + f": {s}"
                     + (f"; reports to {r['reports_to']}" if r["reports_to"] else "")
                     + (f"; known ({str(r.get('known_source') or 'as written')[:FIELD_CAP]}): {r['known']}" if r["known"] else "")
                     + (f"; our contact ({str(r.get('our_contact_source') or 'as written')[:FIELD_CAP]}): {r['our_contact']}"
                        if r.get("our_contact") else ""))
    body = "\n".join(lines)
    if len(body) > cap:                                      # whole lines only, inside the Overview read's own cap
        keep = body[:cap].rsplit("\n", 1)[0]
        got["more"] += len(rows) - (keep.count("\n"))
        body = keep
    return body + (f"\n(and {got['more']} more people)" if got["more"] else "")


def is_judgment_slot(slot: Any) -> bool:
    """A slot of free text about a named person (`known`, `our_contact`): given to an AI app only by the people flag."""
    s = str(slot or "")
    return s.startswith("acct_people|") and s.endswith(("|known", "|our_contact"))


_SECTION_OF = {"acct_people": "people", "acct_companies": "companies", "acct_opps": "opps"}


def _identity_table(slot: Any, c: Any) -> Optional[str]:
    ident = c.get("identity") if isinstance(c, dict) else None
    tid = (ident or {}).get("t")
    return tid if isinstance(ident, dict) and tid in _SECTION_OF and str(slot).startswith(tid + "|") else None


def _row_of(asec: Optional[Dict[str, Any]], tid: str, ident: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The row a correction with this identity belongs to today, or None (see apply_identity_corrections)."""
    rows = [r for r in (asec or {}).get(_SECTION_OF[tid]) or [] if (r.get("ident") or {}).get("n") == ident.get("n")]
    cs = ident.get("s") or ""
    if cs:
        hit = next((r for r in rows if (r["ident"].get("s") or "") == cs), None)
    else:                                   # made on the row that names no organisation: that row first
        blank = [r for r in rows if not (r["ident"].get("s") or "")]
        hit = blank[0] if len(blank) == 1 else None
    if hit is None and len(rows) == 1 and (not cs or not (rows[0]["ident"].get("s") or "")):
        hit = rows[0]
    return hit


def filed_slots(asec: Optional[Dict[str, Any]], corrections: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    """{a cell's slot today: the slot its live correction is filed under}, only where the two differ (the row's key
    moved since the correction was made). An undo, or a new correction, of that cell acts on the filed record."""
    out: Dict[str, str] = {}
    for slot, c in corrections.items():
        tid = _identity_table(slot, c)
        hit = _row_of(asec, tid, c["identity"]) if tid else None
        cell = (hit or {}).get("cells", {}).get(str(slot).rsplit("|", 1)[-1]) if hit else None
        if cell is not None and cell.get("slot") != slot:
            out[cell["slot"]] = slot
    return out


def cells_with_filed(S, base: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The saved page's cell index as a correction or an undo must see it: for an account, each cell whose live
    correction is filed under the key its row had THEN carries `filed` (the saved cells are indexed before any
    correction is laid, so they cannot know). Every route that corrects or undoes goes through this."""
    cells = base.get("cells") or {}
    if base.get("kind") != "account":
        return cells
    from . import factsheet as F, personal as PS
    filed = filed_slots((base.get("sec") or {}).get("account"), PS.corrections(F.store_of(S)))
    if not filed:
        return cells
    return {fid: (dict(f, filed=filed[f["slot"]]) if f.get("slot") in filed else f) for fid, f in cells.items()}


def apply_identity_corrections(asec: Optional[Dict[str, Any]], corrections: Dict[str, Dict[str, Any]],
                               count: bool = True) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, int]]:
    """Lay the person's corrections of account table cells over the rows they were MADE on. A correction whose event
    carries `identity` ({t: table, n: folded name, s: folded organisation | company | ""}) is placed by that, not by
    the row key (which changes when a second row of the name appears): same name AND (the second parts fold equal,
    OR the correction's is empty and exactly one row has the name, OR the row's is empty and exactly one row has the
    name). A non-empty second part never lands on a row with a DIFFERENT non-empty one. A correction that matches no
    row is not applied and is counted per table (`unplaced`; when `count` is false, as with Reading off, it is
    only left out). Corrections without an identity (older ones) stay for the slot match. Returns (the corrections
    still to be laid by slot, {table id: unplaced count})."""
    rest: Dict[str, Dict[str, Any]] = {}
    unplaced = {t: 0 for t in Q.ACCOUNT_TABLE_IDS}
    for slot, c in corrections.items():
        tid = _identity_table(slot, c)
        if tid is None:
            rest[slot] = c
            continue
        hit = _row_of(asec, tid, c["identity"])
        cell = (hit or {}).get("cells", {}).get(str(slot).rsplit("|", 1)[-1]) if hit else None
        if cell is None:
            if count:
                unplaced[tid] += 1
            continue
        PG.apply_corrections({"cell": cell}, {cell["slot"]: c})
        if slot != cell["slot"] and isinstance(cell.get("corrected"), dict):
            # the row's key moved since (a second row of the name appeared): where the correction is FILED, so an
            # undo or a new correction of this cell acts on that record and not beside it
            cell["corrected"]["filed"] = slot
    return rest, unplaced
