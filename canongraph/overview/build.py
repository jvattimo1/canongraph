"""cg167/cg170 — the Overview, assembled: `build(S, caller=None) -> dict`, a PAGE of tabs and blocks
the person can change, and its plain-text form.

The top level (names are the page branch's, `desktop/app/src/lib/overview.ts`, where reasonable):

    header        {project, kind: deal|general, state: ready|building|empty, as_of, reading: on|off,
                   progress?}
    one_line      the ONE line under the title: {id, value, facts: [fact ids], source} or null
    at_a_glance   {name, line, headline: [tiles], key_documents, key_dates}
    tiles, key_documents, key_dates, financials {periods, metrics}, technology, locations,
    customers, products, people, headcount (team), vendors     the default tabs' data
    answers       {block id: Answer} for the person's own questions
    analyses      the AI opportunities and risks record, when one was asked for
    page          {tabs: [{id, title, hidden?, custom?, blocks: [{id, kind, title, width, data, mark}]}]}
                  the default page with the person's layout events applied (`layout.apply_layout`)
    layout        the page branch's SavedLayout of those events, or null (the default page)
    kind, needs_reading, counts, facts, metrics, summary, people_text, timeline, next_steps
                  (the first build's names, kept)

A fact is {id, slot, value (digits), unit?, period?, basis?, source{document, doc_id, where, quote,
char_start, char_end}, also?, corrected?}. A person's corrections sit over the documents' values
(`corrected` keeps the original). A table with no rows gives no block.

No REST route here (a later step). Consent and limits are Reading's (factsheet.enabled / Spend); a
build makes at most `max_calls` calls and never writes opportunities or risks.
"""
from __future__ import annotations

import copy
import os
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import account as AC, ask as AK, factsheet as F, keydocs as K, layout as L, page as PG, people as PE
from . import pnl as PNL, contracts as CT, kpi as KM, plan as PL
from . import dates as DT, personal as PS, questions as Q, subject as SJ, summary as SM, timeline as T, wrong as WR, text as TXM
from .. import requestlist as RQ

TEXT_CAP = 6000


def with_contracts(store, tables: Dict[str, Any], other_docs=(), older=None) -> Dict[str, Any]:
    """cg213: the vendor and contract lists the tables hold (no call) merged into `t_vendors`."""
    try:
        # cg239: a register row moves to Customers only on the register's own evidence (its type column) or on
        # a customer LIST table (`find`'s first pass), never on a model answer alone: no model names are passed
        got = CT.find(store, older_docs=older if older is not None else _older_documents(store), excluded_docs=other_docs)
    except Exception:  # noqa: BLE001 - a table that cannot be read must not stop the build
        return tables
    if got["vendors"]:
        tables = {**tables, "t_vendors": CT.merge_vendors(tables.get("t_vendors") or [], got["vendors"])}
    if got.get("customers"):                           # cg238: customer lists of any document, and a register's customer contracts
        tables = {**tables, "t_customers": CT.merge_customers(tables.get("t_customers") or [], got["customers"])}
    from . import names as NM                              # cg294: a status word or a heading is no vendor or customer
    for tid in ("t_vendors", "t_customers"):
        if tables.get(tid):
            tables = {**tables, tid: NM.drop_rows(tables[tid], "name")}
    return tables


def merged_tables(store, keys, recs, drops: Optional[Counter] = None) -> Dict[str, Any]:
    """cg306: `factsheet.merge_tables` with the check of a call's spelling against the written documents."""
    return F.merge_tables(keys, recs, in_written=K.written_name_finder(store), drops=drops)


def facts_and_tables(S, pins: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """What is stored, merged, no call: {chosen, keys, kind, recs, missing, facts, tables}. None when
    Reading is off (no facts are shown then)."""
    store = F.store_of(S)
    if not F.enabled(S):
        return None
    sel = select(S, store, pins)
    chosen, keys, kind, recs, missing = sel["chosen"], sel["keys"], sel["kind"], sel["recs"], sel["missing"]
    return {"chosen": chosen, "keys": keys, "kind": kind, "recs": recs, "missing": missing,
            "facts": F.merge(kind, keys, recs),
            "tables": with_contracts(store, merged_tables(store, keys, recs), sel["plan"].excluded("vendors"))}


SELECT_ROUNDS = 4


def account_why(S) -> Optional[str]:
    """Why this project is laid out as a client account ("person" | "reading" | "description" | "name"), or None.
    The kind the person set decides, whichever it is; then their own description of the project, or its name
    ("Alder-Account"); then the kind reading gave it. Read from the project's own card and description on disk,
    never its store."""
    try:
        from .. import cards, profile
        from . import trackers as TR
        name = own_name(S)
        if not name:
            return None
        card = cards.load(name) or {}
        account = cards.kind_family(card.get("kind")) == "account"
        if card.get("kind") and card.get("kind_by") == "person":
            return "person" if account else None
        return TR.says_account(name, profile.read_about(name)) or ("reading" if account else None)
    except Exception:  # noqa: BLE001 - a card that cannot be read leaves the layout as it was
        return None


def account_kind(S) -> bool:
    """cg374: is this project a client account?"""
    return account_why(S) is not None


def account_moved(S, base: Dict[str, Any]) -> bool:
    """cg374: the saved base was made under another layout than the project's kind asks for (the person set
    or cleared "Client account" since): a rebuild is due. The rebuild may call the model: the key documents are asked
    once under the new layout (answers already stored for that layout are not asked again)."""
    is_now = account_kind(S)
    return (base.get("kind") == "account") != is_now or (is_now and "account_lists" not in base)


def _analyse(store, reg, recs, person_subj, person_docs, project, memo=None):
    """`subject.analyse` and then (cg228) the documents that compare several companies, set aside,
    and (cg242) the published market research. `memo`: {key: found} of one build (the tables are read once)."""
    ctx = SJ.analyse(reg, recs, person_subj, person_docs, project, extra_others=WR.other_names(store))      # cg318
    try:
        from . import compare as CMP
        found = CMP.find(store, reg, ctx.subject, list(ctx.others.values()),
                         skip=[d for d, v in (person_docs or {}).items() if v.get("about") in ("subject", "other")],
                         project=project)
        if found:
            ctx.mark_comparison(found)
    except Exception:  # noqa: BLE001 - a document that cannot be classed stays as it was
        pass
    try:                                       # cg242: published market research is about the market, not the company
        from . import market as MK
        decided = [d for d, v in (person_docs or {}).items() if v.get("about") in ("subject", "other")]
        key = (tuple((ctx.subject or {}).get("names") or ()), tuple(sorted(decided)), tuple(sorted(ctx.other_ids())))
        if memo is not None and key in memo:
            found = memo[key]
        else:
            found = MK.find(store, reg, ctx.subject, skip=list(decided) + sorted(ctx.other_ids()))
            if memo is not None:
                memo[key] = found
        if found:
            ctx.mark_market(found, decided)
    except Exception:  # noqa: BLE001
        pass
    return ctx


def _prior_records(store) -> Dict[str, Dict[str, Any]]:
    """{doc_id: its newest stored `answers` record, at any version}: what is already known about
    which company each document is about, before anything is asked."""
    out: Dict[str, Dict[str, Any]] = {}
    for p in F.payloads(store, "answers"):
        out[p["doc_id"]] = p
    return out


def _qa_scan(store) -> Dict[str, Dict[str, Any]]:
    """cg242: {doc_id: request / response summary} (`qa.scan`); {} when the tables cannot be read."""
    try:
        from . import qa as QA
        return QA.scan(store)
    except Exception:  # noqa: BLE001 - a table that cannot be read must not stop the build
        return {}


def select(S, store, pins: Optional[Dict[str, Any]] = None, spend: Any = None) -> Dict[str, Any]:
    """cg201: choose the key documents of the SUBJECT's documents only. Documents about another
    company are never key. With `spend` (a build) what is not yet asked is asked, a round at a time:
    a key document found to be about another company only after it was asked keeps its stored
    answers, is left out, and its place goes to the next document. Returns {chosen, keys, kind, recs,
    missing, ctx, run, reg, plan}."""
    pins = pins if pins is not None else PS.pins(store)
    project = _project_name(S)
    person_subj, person_docs = PS.subject_word(store), PS.doc_about_words(store)
    reg = K.register(store)
    prior = _prior_records(store)
    memo: Dict[Any, Any] = {}
    qa_info = _qa_scan(store)                         # cg242: the documents whose tables are requests with responses
    ctx = _analyse(store, reg, prior, person_subj, person_docs, project, memo)
    # cg332: what re-reading earned. A value it proved right about another company sets the document aside like
    # the person's own word (theirs wins), at this build only: nothing here asks a model or starts a build.
    from .. import rereading_trust as RT
    earned_other = RT.earned_other(S, (ctx.subject or {}).get("names"))
    earned_other = {d: v for d, v in earned_other.items() if d not in (person_docs or {})}
    earned_held: Dict[str, str] = {}
    if earned_other:                                  # cg334: never the documents the Overview takes its facts from
        earned_other, earned_held = RT.guard_about(S, earned_other, _about_protected(S, store, pins, ctx, qa_info),
                                                   len(reg))
    if earned_other:
        person_docs = {**earned_other, **(person_docs or {})}
        ctx = _analyse(store, reg, prior, person_subj, person_docs, project, memo)
    apart = RT.earned_status(S)
    try:                                              # cg294: the adviser's own template feeds nothing, and is never a key document
        from . import template as TP
        templates = TP.find(store, reg, skip=[d for d, v in (person_docs or {}).items() if v.get("about") == "subject"])
    except Exception:  # noqa: BLE001
        templates = {}
    tpl = set(templates)
    acct = account_kind(S)             # cg374: a client account is never set aside as "about another company"
    aside = (lambda c: tpl) if acct else (lambda c: c.other_ids() | tpl)
    excluded = aside(ctx)
    run: Dict[str, Any] = {"ran": False, "calls": 0}
    on = F.enabled(S)
    chosen: Dict[str, Any] = {}
    recs: Dict[str, Dict[str, Any]] = {}
    missing = 0
    for _round in range(SELECT_ROUNDS):
        named = (set(ctx.named) | K.account_docs(reg)) if acct else ctx.named
        chosen = K.layout_for(K.choose(store, pins, exclude=excluded, named=named, qa=qa_info, apart=apart), acct)
        keys, kind = chosen["key"], chosen["layout"]
        if spend is not None and on and keys:
            run = F.run(S, keys, kind, spend=spend)
            if F.gone(S, store):
                raise F.Stop("switched")           # cg180: what follows would read a project no longer open
        recs, missing = F.current(S, keys, kind) if on else ({}, len(keys))
        ctx2 = _analyse(store, reg, {**_prior_records(store), **recs}, person_subj, person_docs, project, memo)
        stable = aside(ctx2) == excluded and ctx2.named == ctx.named
        ctx, excluded = ctx2, aside(ctx2)
        if stable or (spend is not None and spend.outcome != "finished"):
            break
    keys = [k for k in chosen.get("key", []) if k["doc_id"] not in excluded]
    if len(keys) != len(chosen.get("key", [])):
        recs, missing = F.current(S, keys, chosen["layout"]) if on else ({}, len(keys))
    chosen = {**chosen, "key": keys}
    recs = restrict_group(recs, ctx.group)           # cg238: the parent group's figures are not the company's
    try:                                              # cg282: a document about the market never feeds the page, whoever read it
        from . import market as MK
        decided = [d for d, v in (person_docs or {}).items() if v.get("about") in ("subject", "other")]
        about_market = MK.find_any(store, reg, ctx.subject, skip=list(decided) + sorted(ctx.other_ids()))
    except Exception:  # noqa: BLE001
        about_market = {}
    plan = PL.build(store, ctx, market=about_market, older=K.older_documents(store), key_ids=[k["doc_id"] for k in keys], qa=qa_info,
                   templates=templates)   # cg242: one plan per document
    return {"chosen": chosen, "keys": keys, "kind": chosen.get("layout", "general"), "recs": recs,
            "missing": missing, "ctx": ctx, "run": run, "reg": reg, "plan": plan, "earned_held": earned_held}


def _about_protected(S, store, pins: Optional[Dict[str, Any]], ctx, qa_info) -> Dict[str, str]:
    """cg334: {doc: why} for the documents an earned `about` (not confirmed by the person) may never set aside:
    the pinned ones, the key documents and fact sources of the saved Overview, and the documents this build would
    take as key documents without the earned values. No model call."""
    out: Dict[str, str] = {}
    try:
        from . import view as V
        base = V.saved(S) or {}
    except Exception:  # noqa: BLE001
        base = {}
    for d in (base.get("fact_docs") or {}).values():
        out.setdefault(str(d), "kept: the Overview takes its facts from it")
    for d in base.get("key_ids") or []:
        out.setdefault(str(d), "kept: it is a key document of the Overview")
    try:
        would = K.choose(store, pins, exclude=ctx.other_ids(), named=ctx.named, qa=qa_info)["key"]
    except Exception:  # noqa: BLE001
        would = []
    for k in would:
        out.setdefault(k["doc_id"], "kept: it is a key document of the Overview")
    for d in (pins or {}).get("add") or []:
        out[str(d)] = "kept: you pinned it as a key document"
    return out


def restrict_group(recs: Dict[str, Dict[str, Any]], group: set) -> Dict[str, Dict[str, Any]]:
    """cg238: from a document about the parent group only what is true of the DEAL stays (the seller, advisers,
    dates, people, the one-line description): its numbers with a period (tiles) and its tables of figures,
    sites, systems, team, customers and products are the group's or another division's, never the company's."""
    if not group or not recs:
        return recs
    drop = set(Q.TABLE_IDS) - {"t_vendors"}
    numeric = {q["id"] for k in Q.LAYOUTS for q in Q.questions(k) if q["kind"] == "number"}
    out = dict(recs)
    for d in group:
        rec = recs.get(d)
        if rec and rec.get("answers"):
            out[d] = {**rec, "answers": [a for a in rec["answers"] if a.get("id") not in drop and a.get("id") not in numeric]}
    return out


def table_sections(facts: Dict[str, Any], tables: Dict[str, Any], on: bool,
                   found: Optional[Dict[str, Any]] = None, pnl: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The sections made from facts and tables alone (no people, no timeline). `found`: the places
    the tables name (`sites.find`, cg186)."""
    sites = PG.locations(tables.get("t_sites") or [], found)
    return {"tiles": PG.tiles(facts, tables, on, found, pnl), "location_more": PG.location_more(sites, found, tables.get("t_sites_closed")),
            "technology_closed": PG.technology_closed(tables.get("t_systems_closed") or []),
            "financials": PG.financials(tables.get("t_financials") or []),
            "technology": PG.technology(tables.get("t_systems") or []),
            "locations": sites,
            "customers": PG.customers(tables.get("t_customers") or []),
            "customer_segments": PG.customer_segments(tables.get("customer_segments") or []),
            "products": PG.products(tables.get("t_products") or []),
            "headcount": PG.headcount(tables.get("t_team") or []),
            "vendors": PG.vendors(tables.get("t_vendors") or [])}


def fact_index(S, pins: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """{fact id: {slot, value, source, doc_id}} of every Fact on the page: what a correction names."""
    ft = facts_and_tables(S, pins)
    if ft and ft["kind"] == "account":                       # cg374: every cell of the account's three tables
        asec = AC.section(ft["keys"], ft["recs"], ft["facts"])
        idx = PG.cell_index({"account": asec})
        filed = AC.filed_slots(asec, PS.corrections(F.store_of(S)))   # a correction filed under the key the row had then
        for f in idx.values():
            if f["slot"] in filed:
                f["filed"] = filed[f["slot"]]
        return idx
    return PG.cell_index(table_sections(ft["facts"], ft["tables"], True)) if ft else {}


def _project_name(S) -> str:
    """The name of the project `S` has open; the active project's only when it has none. An AI app's
    connector and the background worker open a project without making it the active one, and the text
    every session starts with then read "Overview of the project ''"."""
    own = own_name(S)
    if own:
        return own
    try:
        from .. import profile as P
        return str(P.read_active_profile() or "")
    except Exception:  # noqa: BLE001
        return ""


def own_name(S) -> str:
    """cg374: the explicit name of the project `S` has open (its card is `cards.load(name)`), "" when unknown."""
    try:
        return str(S._resolved().name or "")
    except Exception:  # noqa: BLE001
        return ""                      # never "the active project": another project's card must not be read


def _analyses(S, index) -> List[Dict[str, Any]]:
    from . import opportunities as OP
    rec = OP.current(F.store_of(S))
    if rec is None:
        return []
    # the page's names are the contract (cg173 item 6): `text` and `rests_on`
    pts = [{"id": p["id"], "kind": p["kind"], "title": p["title"], "text": p.get("why") or "",
            "rests_on": [i for i in p["fact_ids"] if i in index], "mark": p.get("mark") or "view"}
           for p in rec["points"]]
    return [{"id": "ai-opportunities", "kind": "ai-opportunities", "title": "AI opportunities and risks",
             "state": "kept" if rec.get("kept") else "draft", "written_at": rec["at"],
             "mark": "yours" if rec["edited"] else "view", "points": pts}]


BASE_VERSION = 10          # cg306: 8 - a base saved before written documents led the name tables (a call's products drawn alone) is rebuilt from the stored answers, no model call
                          # cg318: 10 - a base saved before rows were checked for resting on one source
                          # cg318: 9 - a base saved before the people rows kept the documents they rest on (a "Wrong" on a call's person)
                          # cg294: 7 - a base saved with a template's rows, mixed-year tiles or an unlisted second company's document is rebuilt
                          # (cg293: 6 - the subject's own short name counted as another company)
                          # cg201: the base holds the subject, which company each document is about; cg282: 5 - a base saved before
                          # the reading plan and the share-table check (cg242) is rebuilt, never served with a market report's table


def collect(S, caller: Optional[Callable] = None, *, pins: Optional[Dict[str, Any]] = None,
            max_calls: int = F.BUILD_CALLS) -> Dict[str, Any]:
    """The expensive half (cg174): choose the key documents, ask what is not yet asked, merge. Returns
    the BASE: everything that comes from the documents, as plain JSON (it is saved beside the
    project). What the person did to the page (layout, corrections, pins, notes, analyses, answers
    to their questions) is not in it: `present` lays it over the base at read time."""
    t0 = time.monotonic()
    store = F.store_of(S)
    if pins is None:
        pins = PS.pins(store)
    on = F.enabled(S)
    spend = None
    if on:
        try:
            from .. import reading
            model = reading.settings(S)["read_model"]
        except Exception:  # noqa: BLE001
            model = "sonnet"
        spend = F.Spend(S, caller, model, max_calls)
    sel = select(S, store, pins, spend)
    chosen, ctx, run, plan = sel["chosen"], sel["ctx"], sel["run"], sel["plan"]
    kind, keys = chosen["layout"], chosen["key"]
    qs = Q.questions(kind)
    if not keys:
        spend = None
    recs, missing = sel["recs"], sel["missing"]
    facts = F.merge(kind, keys, recs) if on else {}
    merge_drops: Counter = Counter()
    tables = with_contracts(store, merged_tables(store, keys, recs, merge_drops), plan.excluded("vendors"), plan.older_ids()) if on else {}
    pn = _pnl(store, keys, S, facts, plan.excluded("statement"), plan.older_ids())                # cg185: read from the tables' cells, once per build, no call
    pn = _corrected_pnl(pn, recs, keys)                               # cg238: a later document's correction wins
    km_tables = _key_measures(store, keys, S, plan.excluded("measures"), plan.older_ids())          # cg227: from the tables, no call
    km = KM.combine(km_tables, recs, keys) if on else None
    if km and tables.get("t_financials"):             # a measure the key measures list is not also a P&L line quoted from a passage
        kept = KM.without_measures(tables["t_financials"], km, PS.measures_hidden(store))
        tables = {**tables, **({"t_financials": kept} if kept else {})}
        if not kept:
            tables.pop("t_financials", None)
    cur = _anchor_currency(pn)
    if on and cur:                                                    # cg228: the tiles are in the statement's currency
        facts = F.merge(kind, keys, recs, currency=cur)
    ev_layout = PS.layout_events(store)

    # the person's own questions are asked (or re-asked, only where a document they read changed)
    # before the page is made; their blocks are found by applying the layout to an empty default
    qblocks = _question_blocks(ev_layout)
    if spend is not None and qblocks and not F.gone(S, store):
        before = spend.calls
        AK.refresh(S, spend, keys, qblocks)
        if spend.calls > before:
            F._record_run(S, store, spend, spend.outcome == "switched")

    head = PG.headline_facts(facts, pn) if on else {}          # cg294: revenue and EBITDA of ONE year, for the line too
    line_facts = {**facts, **{k: {kk: vv for kk, vv in v.items() if kk != "_tile"} for k, v in head.items()
                              if not v.get("not_stated")}}
    if head:
        for k, v in head.items():
            if v.get("not_stated"):
                line_facts.pop(k, None)
    index = PG.index_facts(facts, tables)
    line_index = PG.index_facts(line_facts, tables) if head else index
    summ = {"sentences": [], "kept": 0, "dropped": {}, "called": False}
    if on and facts and kind != "account" and not F.gone(S, store):      # cg374: an account has no one-line summary (no extra call)
        before = spend.calls if spend else 0
        summ = SM.write(S, spend, line_facts)
        if spend is not None and spend.calls > before:
            F._record_run(S, store, spend, False)
    line = PG.one_line(summ, line_index) if on else None
    people, people_other = _people(S, store, facts, ctx, plan)
    steps, calls_read = T.next_steps(S)
    timeline = T.items(facts)
    found = _table_sites(S, store, tables, plan.excluded("sites"))
    ts = table_sections(facts, tables, on, found, pn)
    if pn is not None:
        ts["financials"] = PG.financials(tables.get("t_financials") or [], pn, facts)
    elif not ts["financials"]:
        ts["financials"] = PG.financials([], None, facts)
    sec = {"tiles": ts["tiles"], "location_more": ts["location_more"],
           "key_documents": [{"doc_id": k["doc_id"], "name": k["name"], "covers": k.get("covers") or "",
                              "pinned": bool(k.get("pinned")), "role": k.get("role"), "why": k.get("why"),
                              "priority": k.get("priority"),
                              "company": SJ.company_of(recs.get(k["doc_id"]))} for k in keys],
           "key_dates": [], "financials": ts["financials"],
           "technology": ts["technology"], "technology_closed": ts["technology_closed"], "locations": ts["locations"], "customers": ts["customers"],
           "customer_segments": ts["customer_segments"],
           "products": ts["products"], "people": PG.people_rows(people), "people_other": PG.people_rows(people_other, "o"), "headcount": ts["headcount"],
           "vendors": ts["vendors"], "key_measures": km if on else KM.combine(km_tables, {}, keys)}
    acct_sec = acct_lists = None
    if kind == "account":                    # cg374: its cells are corrected like any fact
        from . import trackers as TR         # the account's own lists and plan: no model, so they stay with Reading off
        kept = TR.read(store, own_name(S))
        acct_sec = AC.section(keys, recs, facts, kept)
        acct_lists = {"sec": AC.section(keys, {}, {}, kept) if on else acct_sec, "tiles": kept["tiles"]}
        sec["account"], sec["tiles"] = acct_sec, kept["tiles"]
    cells = PG.cell_index(sec)               # what a correction is made against (before any correction)
    km_docs: Dict[str, int] = {}
    for row in ((km_tables or {}).get("rows") or []):
        for c in (row.get("cells") or {}).values():
            d = ((c or {}).get("source") or {}).get("doc_id")
            if d:
                km_docs[d] = km_docs.get(d, 0) + 1
    PL.fill_coverage(plan, {**index, **cells}, recs, [k["doc_id"] for k in keys], getattr(spend, "qa", None), km_docs,
                     PL.row_sources(sec))     # cg242: what was read
    hashes: Dict[str, str] = {}
    for k in keys:
        d = F.document(S, k["doc_id"])
        if d is not None:
            hashes[k["doc_id"]] = d["hash"]
    metrics = [f for f in facts.values() if f["kind"] == "number"]
    asked = len(Q.asked_ids(kind)) if on and keys else 0
    nrows = sum(len(r) for r in tables.values())
    if acct_sec is not None:
        nrows += sum(AC.counts(acct_sec).values())
    answered = len(facts) + nrows
    drops: Counter = Counter()
    for r in recs.values():
        drops.update(r.get("dropped") or {})
    drops.update(merge_drops)                          # cg306: names only heard on a call, left out of a table
    name = ((facts.get("company_name") or facts.get("project_what") or facts.get("account_name") or {}).get("value")) or None
    row_docs = {**WR.people_docs(people), **WR.people_docs(people_other, "o")}
    plan_json = plan.to_json()
    try:                                                                  # cg318 B: rows resting on one source (a text check each, no model)
        one_src = WR.one_source(sec, row_docs, WR.call_ids(plan_json), [k["doc_id"] for k in keys], K.name_docs_finder(store)) if on else {}
    except Exception:  # noqa: BLE001 - a check that cannot be made leaves the rows unmarked
        one_src = {}
    listed = bool(acct_lists and (acct_lists["tiles"] or any(acct_lists["sec"].get(k) for k in ("people", "companies", "opps"))))
    state = ("ready" if listed else "empty") if not keys else ("building" if on and missing and not answered else "ready")
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "v": BASE_VERSION, "state": state, "kind": kind, "on": on, "as_of": now,
        "name": name, "line": line, "sec": sec, "cells": cells,
        "subject": _subject_json(ctx), "doc_about": SJ.stored_about(ctx), "earned_held": sel.get("earned_held") or {},
        "other_companies": SJ.other_companies(ctx, {d["doc_id"]: d["name"] for d in sel["reg"]}), "index_ids": sorted(index),
        "fact_docs": {i: v.get("doc_id") for i, v in index.items() if v.get("doc_id")},
        "row_docs": row_docs, "one_source": one_src,      # cg318: what a person's row rests on; the rows with one source
        "left_out": {"older_version_only": K.older_version_only(store, ctx.other_ids())},
        "plan": plan_json, "site_tables": found, "hashes": hashes, "key_ids": [k["doc_id"] for k in keys],
        "summary": {"sentences": summ["sentences"], "kept": summ["kept"],
                    "dropped": summ.get("dropped") or {}},
        "metrics": metrics, "facts": facts, "tables": tables, "pnl": pn,
        **({"account_lists": acct_lists} if acct_lists else {}),
        "km_tables": KM.combine(km_tables, {}, keys),
        "timeline": timeline, "next_steps": steps,
        "counts": {"asked": asked, "answered": answered, "blank": max(0, asked - answered),
                   "tables": {k: len(v) for k, v in tables.items()},
                   "key_documents": len(keys), "documents_not_yet_read": missing,
                   "considered": chosen["considered"], "calls": spend.calls if spend else 0,
                   "dropped": dict(drops), "two_values": sum(1 for m in metrics if m.get("values")),
                   "calls_read": calls_read, "other_documents": len(ctx.other_ids()), "outcome": run.get("outcome") or run.get("reason"),
                   "stop_reasons": dict(spend.reasons) if spend else {},
                   "last_error": spend.last_error if spend else None,
                   "seconds": round(time.monotonic() - t0, 1)},
    }


def _corrected_pnl(pn, recs, keys):
    try:
        names = {k["doc_id"]: k["name"] for k in keys}
        ans = [{**a, "doc_id": d, "document": names.get(d, d)} for d, rec in recs.items() if d in names
               for a in rec.get("answers") or [] if a.get("id") == "t_financials"]
        return PNL.apply_corrections(pn, ans)
    except Exception:  # noqa: BLE001 - a correction that cannot be applied leaves the P&L as read
        return pn


def _people(S, store, facts, ctx, plan=None):
    """cg238: the company's people (the model's and those a management or organisation table names, from
    every document) and, apart, the people named who are not its own (a parent's executive, an adviser's
    or vendor's staff, an expert). Never stops a build."""
    others: List[Dict[str, Any]] = []
    try:
        subj = (ctx.subject or {}) if ctx is not None else {}
        cn = PE.company_names((facts.get("company_name") or {}).get("value"), subj.get("name"), list(subj.get("names") or []))
        seller = (facts.get("owner_seller") or {}).get("value")
        rows = PE.table_people(store, plan.older_ids() if plan is not None else _older_documents(store),
                               plan.excluded("people") if plan is not None else (ctx.table_excluded() if ctx is not None else ()), cn,
                               avoid=[seller] if seller else [])
        return PE.key_people(S, facts, rows=rows, company=cn, others=others), others
    except Exception:  # noqa: BLE001
        return PE.key_people(S, facts), []


def _key_measures(store, keys, S, other_docs=(), older=None) -> Optional[Dict[str, Any]]:
    """cg227: the key measures the project's tables state (no model), or None; never stops a build."""
    if F.gone(S, store):
        return None
    try:
        return KM.measures(store, keys, other_docs=other_docs, older_docs=older if older is not None else _older_documents(store))
    except Exception:  # noqa: BLE001
        return None


def _anchor_currency(pn: Optional[Dict[str, Any]]) -> Optional[str]:
    """cg228: the reporting currency of the anchor statement (the net sales line's unit), or None."""
    for ln in (pn or {}).get("lines") or []:
        if ln.get("id") == "net_sales":
            for c in (ln.get("cells") or {}).values():
                if c and PNL._currency_of(c.get("unit")):
                    return PNL._currency_of(c.get("unit"))
    return None


def _subject_json(ctx) -> Optional[Dict[str, Any]]:
    s = ctx.subject
    if not s:
        return None
    return {"name": s["name"], "by": s["by"], "names": list(s["names"]),
            **({"source": s["source"]} if s.get("source") else {})}


def _table_sites(S, store, tables: Dict[str, Any], other_docs=()) -> Dict[str, Any]:
    """The places the tables name (cg186): read once per build, no model, also with Reading off."""
    from . import geo, sites as ST
    known = {geo.country_code((r["fields"] or {}).get("country")) for r in tables.get("t_sites") or []}
    try:
        return ST.find(store, known_iso=[k for k in known if k], excluded=PS.sites_excluded(store),
                       excluded_docs=other_docs)
    except Exception:  # noqa: BLE001 - a table that cannot be read must not stop the build
        return {"sites": [], "countries": [], "unplaced": [], "unplaced_more": 0, "named": [], "closed": [],
                "columns": 0, "left_out": {"other_parties": 0, "excluded": [], "other_company_tables": 0}}


def _revenue_facts(facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The revenue the key documents state, as plain {value, unit, year, fid, document}: what a
    statement's net sales is matched against (`pnl.pnl(facts=...)`). A group figure is not one."""
    f = facts.get("revenue") if facts else None
    if not f:
        return []
    out = []
    for a in [f] + list(f.get("values") or []) + list(f.get("also") or []):
        if str(a.get("scope") or "").casefold() == "group" or not a.get("value"):
            continue
        num, unit = PG.split_value(a.get("value"), a.get("unit"))
        try:
            val = float(num.replace(",", ""))
        except ValueError:
            continue
        y = F._year(a.get("period"))
        if y:
            out.append({"value": val, "unit": unit, "year": y, "fid": a.get("fid") or f.get("fid"),
                        "document": a.get("document") or f.get("document")})
    return out


def _older_documents(store) -> List[str]:
    """Documents that are an older version of another one (the engine's families): never the
    statement the P&L is read from. [] when families cannot be told."""
    return K.older_documents(store)


def _pnl(store, keys, S, facts=None, other_docs=(), older=None) -> Optional[Dict[str, Any]]:
    """The P&L of ONE statement of the project's tables (cg185), or None: nothing qualifies, or it
    could not be read (the tab is then what it was)."""
    if F.gone(S, store):
        return None
    older_ids = older if older is not None else _older_documents(store)
    try:
        got = PNL.pnl(store, keys, facts=_revenue_facts(facts or {}), choice=PS.pnl_source(store),
                      older_docs=older_ids, excluded_docs=other_docs)
    except Exception:  # noqa: BLE001
        got = None
    if got is not None:
        return got
    try:                                       # cg282: no table qualifies: the company's own small summary in running text
        from . import summary_table as ST
        return ST.read(store, keys, excluded_docs=other_docs, older_docs=older_ids)
    except Exception:  # noqa: BLE001
        return None


def pending_base(S, state: str, project: Optional[str] = None) -> Dict[str, Any]:
    """A base with nothing in it: `building` (a build is on its way) or `empty` (no documents)."""
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    sec = {"tiles": [], "key_documents": [], "key_dates": [], "financials": None, "technology": [], "technology_closed": [],
           "location_more": {"countries": [], "unplaced": [], "unplaced_more": 0, "columns": 0, "left_out": {"other_parties": 0, "excluded": []}},
           "locations": [], "customers": [], "customer_segments": [], "products": [], "people": [], "people_other": [], "headcount": [], "vendors": [], "key_measures": None}
    return {"v": BASE_VERSION, "state": state, "kind": "general", "on": F.enabled(S), "as_of": now,
            "name": None, "line": None, "sec": sec, "cells": {}, "index_ids": [], "hashes": {},
            "key_ids": [], "fact_docs": {}, "summary": {"sentences": [], "kept": 0, "dropped": {}}, "metrics": [],
            "facts": {}, "tables": {}, "timeline": [], "next_steps": [],
            "counts": {"asked": 0, "answered": 0, "blank": 0, "tables": {}, "key_documents": 0,
                       "documents_not_yet_read": 0, "calls": 0, "dropped": {}}}


def _reading_word(S, on: bool) -> str:
    """The header's `reading`: "on" or "off" as the setting stands; "sample" for the sample project, whose
    facts are replayed from the bundle while Reading itself stays off (cg265: it never says "on")."""
    from .. import sample
    return "sample" if sample.is_sample(S) else ("on" if on else "off")


def _change_to(S) -> Dict[str, Any]:
    """cg311: who a "Change this page" request would go to ({id, label} of the project's Reading provider),
    so the box can say so before anything is sent; absent when nothing can be sent."""
    try:
        from .. import providers, reading, sample
        from . import request as _RQ
        if not _RQ.enabled():
            return {}
        if sample.is_sample(S):
            return {}
        pid = reading.provider_of(S)
        if pid is None:
            return {"change_on": True}
        d = _RQ.disclosure(S) or {}
        return {"change_on": True, "change_to": {"id": str(pid), "label": str(providers.get(pid).label or pid)},
                # cg313: the box's own agreement: the wording, its version, and whether it is still to be agreed
                "change_agreement": {"text": d.get("text", ""), "version": d.get("version", ""),
                                     "needs_agreement": bool(d.get("needs_agreement", True))}}
    except Exception:  # noqa: BLE001
        return {}


def _sample_header(S) -> Dict[str, Any]:
    """cg249: the sample project says so (the page prints the line under the title)."""
    from .. import sample
    return {"sample": True, "sample_note": sample.LABEL} if sample.is_sample(S) else {}


def present(S, base: Dict[str, Any], *, live: Optional[Dict[str, str]] = None,
            working: Optional[Dict[str, Any]] = None, project: Optional[str] = None,
            today: Optional[Any] = None, lists: str = "exact") -> Dict[str, Any]:
    """The Overview as the page gets it: the base with the person's layout, pins, corrections,
    notes, questions' answers and analysis laid over it. Cheap and pure of any call: reads only the
    project's own `overview_fact` events. `working`: {"asking": [block ids], "analysing": bool}.
    `lists`: where the findings and next steps come from - "exact"; "screen" (the app's page: the last answer,
    `updating` when it is behind, never computed here); "none" (a caller that reads the tabs only)."""
    store = F.store_of(S)
    working = working or {}
    on = F.enabled(S)
    sec = copy.deepcopy(base["sec"])
    sec.setdefault("location_more", {"countries": [], "unplaced": [], "unplaced_more": 0, "columns": 0})
    sec.setdefault("technology_closed", [])
    sec.setdefault("people_other", [])
    state = base["state"]
    if not on:                               # Reading was switched off since: no facts are shown
        found = base.get("site_tables")           # cg186: what the tables name needs no model
        locs = PG.locations([], found)
        more = PG.location_more(locs, found)
        st = PG.site_tile(locs, more)
        fin = sec.get("financials")          # cg185b: the P&L is read from the tables, no model: it stays
        if fin and fin.get("pnl"):           # cg187: ... but not the lines a model quoted from passages
            fin = dict(fin, metrics=[m for m in fin.get("metrics") or [] if m.get("from") == "table"])
        sec.update(tiles=[st] if st else [], financials=fin if fin and fin.get("pnl") else None,
                   technology=[], technology_closed=[], locations=locs, location_more=more, customers=[], products=[],
                   headcount=[], vendors=[], key_measures=base.get("km_tables"))
        if "account" in sec:                 # cg374: what a model read of an account goes; what its own lists hold stays
            kept = copy.deepcopy(base.get("account_lists") or {})
            sec["account"], sec["tiles"] = kept.get("sec") or AC.empty_section(), kept.get("tiles") or []
            sec["people"], sec["people_other"] = [], []     # our leads, read from the documents by the model, were listed here too
    elif not base.get("on") and state == "ready":
        state = "building"                   # switched on since the base was built: a build is due
    # cg188: the timeline is the person's, read from their events (no rebuild); what the documents
    # state is only offered, and only while Reading is on (it is model-made)
    sec["key_dates"] = DT.serve(store, live, today)
    suggestions = DT.suggestions(base, store, live) if on else []
    # pins: the person's word over the chosen list, at read time (a build follows)
    pins = PS.pins(store)
    kd = []
    for d in sec["key_documents"]:
        if d["doc_id"] in pins["remove"]:
            continue
        kd.append({**d, "pinned": d["doc_id"] in pins["add"] or bool(d.get("pinned"))})
    have = {d["doc_id"] for d in kd}
    set_aside = {d for d, v in (base.get("doc_about") or {}).items() if v.get("about") == "other"}
    for did in pins["add"]:
        if did not in have and did not in set_aside and (live is None or did in live):
            nm = os.path.basename(str((live or {}).get(did) or did))
            kd.append({"doc_id": did, "name": nm, "covers": "", "pinned": True, "role": None,
                       "why": "pinned", "priority": 9})
    plan_rec = base.get("plan") or {}
    for d in kd:                                   # cg242: on a key document's own row, what was read in one short phrase
        cov = (plan_rec.get(d["doc_id"]) or {}).get("coverage") or {}
        if cov.get("phrase"):
            d["coverage"] = cov["phrase"]
    sec["key_documents"] = kd
    sec["key_measures"] = PG.hide_measures(sec.get("key_measures"), PS.measures_hidden(store))     # cg227
    corr = PS.corrections(store)
    if base.get("kind") == "account":                     # cg374: an account cell follows the row it was made on
        corr, sec.setdefault("account", AC.empty_section())["unplaced"] = AC.apply_identity_corrections(
            sec.get("account"), corr, count=on or bool(base.get("account_lists")))
    PG.apply_corrections(sec, corr)
    PG.drop_stale_yoy(sec.get("financials"))
    # cg318: "Wrong" on a row: the rows the person's rules take out, read from their events each time (so a
    # rebuild or a new version of a document never brings one back); rows marked "from an earlier version"
    live_rules = WR.rules(store)
    removed_rows: List[Dict[str, Any]] = []
    row_marks: Dict[str, Dict[str, Any]] = {}
    if live_rules:
        extra = {"timeline": suggestions}
        removed, earlier = WR.apply(sec, live_rules, base.get("row_docs") or {}, WR.call_ids(base.get("plan")),
                                    hash_reader(S, base), extra)
        suggestions = extra["timeline"]
        removed_rows = WR.listing(live_rules, removed, earlier)
        row_marks.update({i: {"earlier": WR.EARLIER_WORDS} for i in earlier})
    one = base.get("one_source") or {}          # cg318 B: rows resting on one source (read again with every build)
    n_one = 0
    if one and on:
        shown = WR.ids_marked_on_page(sec)     # cg319: the header counts the rows the page shows the mark on
        for i in WR.ids_on_page(sec):
            if i in one:
                row_marks.setdefault(i, {})["one_source"] = one[i]
                n_one += i in shown
    ev_layout = PS.layout_events(store)
    analyses = _analyses(S, set(base.get("index_ids") or []))
    if working.get("analysing") and not analyses:
        analyses = [{"id": "ai-opportunities", "kind": "ai-opportunities", "title": "AI opportunities and risks",
                     "state": "working", "written_at": None, "mark": "view", "points": []}]
    ai_button = bool(on and state == "ready" and not analyses and any(t.get("fact") for t in sec["tiles"]))
    decided = decisions(store)
    fnote = financials_note(sec.get("financials"), plan_rec, live)
    is_account = base.get("kind") == "account"
    if is_account:             # cg374: a client account's five tabs (no requests, no "This week"; no calls, no notes)
        acct = AC.derive(sec.get("account"), AC.work_items(project if project else own_name(S)))
        default = AC.default_tabs(acct, sec, reading_off=not on)
    else:
        default = PG.default_tabs(sec, reading_off=not on, ai_button=ai_button, decisions=decided,
                                  financials_note=fnote if state == "ready" else None)
    # cg320: the Requests tab, only when the project has a request list. cg341: never waited for; while it is
    # made behind there is no tab yet and the page is told to ask again
    requests_view, requests_pending = RQ.for_page_state(S)
    if not is_account:
        default = RQ.add_tab(default, requests_view)
        from .. import week as WK                  # cg338: "This week", a quiet tab the page fills from its own read
        default = WK.add_tab(default)
    default, unplaced = _panels_tab(store, default, ev_layout)  # cg324: saved panels that are on no tab
    tabs = L.apply_layout(default, ev_layout)
    _annotate_content(S, store, tabs, base)                    # cg324: written sections and diagrams: as of, changed, forgotten
    from . import direct as DR                                 # cg328: what an AI app added without asking, and may be undone
    dmarks = DR.marks(store)
    if dmarks:
        for t in tabs:
            for b in t["blocks"]:
                if b["id"] in dmarks:
                    b["direct"] = dmarks[b["id"]]
    keys = [{"doc_id": d["doc_id"], "name": d["name"], "priority": d.get("priority") or 9}
            for d in kd if d["doc_id"] in (base.get("hashes") or {})]
    answers: Dict[str, Any] = {}
    asking = set(working.get("asking") or [])
    for t in tabs:
        for b in t["blocks"]:
            if b["kind"] == "question":
                a = AK.answer_for(S, b, keys, on, hashes=base.get("hashes") or {})
                if a["state"] == "asked" and b["id"] in asking:
                    a = {**a, "state": "working"}
                answers[b["id"]] = b["data"] = a
            elif b["kind"] == "analysis":
                b["data"] = next((a for a in analyses if a["id"] == (b.get("analysis") or a["id"])), None)
    steps_now, findings_now = base["next_steps"], None        # cg321: read live from the one list
    lists_behind = False
    if base.get("state") == "ready" and lists != "none":
        try:
            from .. import findings as FD
            if lists == "screen":
                res, steps, lists_behind = FD.for_overview(S)
                steps_now = steps_now if steps is None else steps
            else:
                res = FD.collect(S, quiet=True)
                steps_now = T.next_steps(S)[0]       # the list's open actions; a project with no written summary keeps its own
            findings_now = {"counts": res["counts"], "lines": FD.text_lines(res)} if res is not None else None
        except Exception:  # noqa: BLE001 - a decoration never breaks the page
            pass
    c = dict(base["counts"])
    c["key_documents"] = len(kd)
    if not on:
        c.update(answered=0, blank=0)
    line = base["line"] if on else None
    asked, answered = c.get("asked", 0), c.get("answered", 0)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    state = "empty" if state == "empty" else state
    sections = {k: sec.get(k) for k in ("tiles", "key_documents", "key_dates", "financials", "technology",
                                    "technology_closed", "locations", "location_more", "customers", "customer_segments", "products", "people", "people_other", "headcount", "vendors", "key_measures")}
    page = {
        "header": {**({"account_why": account_why(S)} if is_account else {}), "project": project if project is not None else _project_name(S), "kind": base["kind"],
                   "subject": _subject_now(store, base),
                   "state": state, "as_of": base["as_of"], "reading": _reading_word(S, on),
                   **_sample_header(S), **_change_to(S),
                   "progress": {"answered": answered, "of": asked} if state == "building" else None},
        "kind": base["kind"], "as_of": base["as_of"], "read_at": now, "needs_reading": not on,
        "one_line": line,
        "at_a_glance": {"name": base.get("name"), "line": line["value"] if line else None,
                        "headline": sec["tiles"], "key_documents": kd, "key_dates": sec["key_dates"]},
        **sections, "date_suggestions": suggestions, "removed_rows": removed_rows, "row_marks": row_marks, "one_source_count": n_one, "requests": requests_view,
        "left_out": base.get("left_out") or {"older_version_only": []},
        "read_for_page": read_for_page(plan_rec, live, sec.get("financials")),
        "financials_note": fnote,
        "other_companies": [g for g in (base.get("other_companies") or [])
                            if live is None or any(x["doc_id"] in live for x in g["documents"])],
        "answers": answers, "analyses": analyses, "proposals": _proposals(S, store, tabs),
        "recent_changes": DR.recent(store),
        "decisions": decided,
        "understanding": _understanding(S),        # cg297: re-reading's own; no fact of the page rests on it
        "page": {"tabs": tabs}, "layout": L.saved_form(tabs, default), "unplaced_panels": unplaced,
        "carried": _carried(S, store),              # cg373: "Set up like your last project of this kind", while in force
        "summary": base["summary"] if on else {"sentences": [], "kept": 0, "dropped": {}},
        "metrics": base["metrics"] if on else [], "facts": base["facts"] if on else {},
        "tables": base["tables"] if on else {},
        # cg195: the dates the documents state are model-made, like `date_suggestions`: off with Reading
        "timeline": base["timeline"] if on else [], "next_steps": steps_now, "findings": findings_now, "counts": c,
    }
    if requests_pending or lists_behind:
        page["updating"] = True
    if is_account:                           # no block of an account draws these: hundreds of rows sent for nothing
        page["requests"] = None
    return page


def _carried(S, store) -> Optional[Dict[str, Any]]:
    from . import carry
    return carry.carried(store, S)


PANELS_TAB = "panels"


def _panels_tab(store, default: List[Dict[str, Any]], events: List[Dict[str, Any]]):
    """cg324: the Panels screen is part of the Overview. Every saved panel that is on no tab (a block of kind
    panel the person or an approval put there) is a block of the app's own tab "Panels", drawn like a panel
    block; the tab is there only while there is one. The person can hide, move or rename them like any app
    block. Returns (the default tabs, [{name, title}] of the panels on it). Never raises: a project without
    panels has no such tab."""
    try:
        from .. import panels as PN
        allp = PN.fold(store)
    except Exception:  # noqa: BLE001
        return default, []
    if not allp:
        return default, []
    placed = {b.get("panel") for t in L.apply_layout(default, events) for b in t["blocks"] if b["kind"] == "panel"}
    rest = [(n, p) for n, p in sorted(allp.items()) if n not in placed]
    if not rest:
        return default, []
    return default + [{"id": PANELS_TAB, "title": "Panels",
                       "blocks": [{"id": f"b:panel:{n}"[:80], "kind": "panel", "panel": n, "title": str(p.get("title") or n),
                                   "width": "full", "data": {"panel": n}, "mark": "documents"} for n, p in rest]}], \
        [{"name": n, "title": str(p.get("title") or n)} for n, p in rest]


def _annotate_content(S, store, tabs: List[Dict[str, Any]], base: Dict[str, Any]) -> None:
    """cg324: what a written section or a diagram shows: its content with each citation's document name, a
    citation to a forgotten document taken out and the gap marked, "as of" and the documents cited that have
    changed since (the existing fingerprints, `hash_reader`)."""
    blocks = [b for t in tabs for b in t["blocks"] if b["kind"] in L.CONTENT_KINDS]
    if not blocks:
        return
    from . import workspace as W
    live = W.names_of(store)
    now: Dict[str, Optional[str]] = {}

    def hr(d: str) -> Optional[str]:
        # the fingerprint the document has NOW (not the build's: a new version is noticed at once); only for a
        # document a block cites, once per read
        if d not in now:
            doc = F.document(S, d) if d in live else None
            now[d] = doc["hash"] if doc else None
        return now[d]
    for b in blocks:
        got = W.annotate(b["kind"], b.get("content") or {}, hr, live, b.get("at"))
        b["data"] = {**got, "by": b.get("by"), "line": W.changed_line(got["changed"])}


def hash_reader(S, base: Dict[str, Any]) -> Callable[[str], Optional[str]]:
    """cg318: the version (hash) a document has now: the base's for a key document, else read."""
    known = base.get("hashes") or {}

    def f(d: str) -> Optional[str]:
        if d in known:
            return known[d]
        doc = F.document(S, d)
        return doc["hash"] if doc else None
    return f


READ_ROWS = 400
_KIND_LABEL = {"company_narrative": "Company document", "dd_report": "Due diligence report", "statement_workbook": "Statement workbook",
               "register": "Register or list", "qa_document": "Request list with responses", "contract": "Contract or letter",
               "call": "Call", "market_research": "Market research", "comparison": "Comparison study",
               "other_company": "Another company's document", "older_version": "Older version", "template": "Template",
               "other": "Other"}


def financials_note(fin: Optional[Dict[str, Any]], plan: Dict[str, Dict[str, Any]], live: Optional[Dict[str, str]] = None) -> Optional[str]:
    """cg282: when Financials has nothing to show, ONE sentence saying so (and, where a document about the market was
    set aside, that it was); None when the tab has a statement."""
    if fin and (fin.get("metrics") or fin.get("pnl")):
        return None
    aside = sorted(os.path.basename(str(r.get("name") or d)) for d, r in (plan or {}).items()
                   if r.get("kind") == "market_research" and (live is None or d in live))
    s = "No statement of the company's own figures was found in its documents, so nothing is shown here"
    if aside:
        s += f" (the report about the market, {aside[0]}, was set aside" + (f", with {len(aside) - 1} more" if len(aside) > 1 else "") + ")"
    return s + "."


WHY_ASIDE = {"market_research": "about the market", "comparison": "compares several companies",
             "other_company": "about another company", "older_version": "an older version of another document",
             "template": "a template (placeholders, not facts)"}
_TAB_ROLE = {"spine": "the statement", "agrees": "states the same figures", "alternative": "states other figures (shown as another document's)",
             "filled": "fills lines the statement lacks", "forecast": "gives the forecast", "other_costs": "gives cost lines apart"}


def financials_read(plan: Dict[str, Dict[str, Any]], fin: Optional[Dict[str, Any]], live: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """cg282: of "What was read for this page", the Financials part: the documents that fed the tab (the statement's own
    document first, with its role) and the ones set aside from it, each with why ("about the market")."""
    fed: List[Dict[str, Any]] = []
    for t in ((fin or {}).get("pnl") or {}).get("tables") or []:
        did = t.get("doc_id")
        if live is not None and did not in live:
            continue
        if any(x["doc_id"] == did for x in fed):
            continue
        fed.append({"doc_id": did, "name": os.path.basename(str(t.get("document") or did)), "role": _TAB_ROLE.get(t.get("role"), t.get("role") or "")})
    aside = []
    for did, r in (plan or {}).items():
        if r.get("kind") in ("market_research", "older_version") and (live is None or did in live):     # another company's document is never named on the page
            aside.append({"doc_id": did, "name": os.path.basename(str(r.get("name") or did)), "why": WHY_ASIDE[r["kind"]]})
    aside.sort(key=lambda x: x["name"].casefold())
    shares = int((((fin or {}).get("pnl") or {}).get("common_size_tables")) or 0)
    return {"fed": fed, "set_aside": aside, "share_tables_left_out": shares}


def read_for_page(plan: Dict[str, Dict[str, Any]], live: Optional[Dict[str, str]] = None,
                  fin: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """cg242: the closed line "What was read for this page" and its table: per document its kind, what was read
    ("6 of 6 sheets · 212 of 240 answered rows"), the facts it gave by section and, for one that fed nothing, why."""
    rows = []
    aside = 0
    for did, r in plan.items():
        if live is not None and did not in live:
            continue
        if r.get("kind") in ("other_company", "comparison"):
            aside += 1                             # a document about another company is never named on the page (set-aside list has it)
            continue
        cov = r.get("coverage") or {}
        rows.append({"doc_id": did, "name": os.path.basename(str(r.get("name") or did)), "kind": r.get("kind"),
                     "kind_label": _KIND_LABEL.get(r.get("kind"), "Other"), "read": cov.get("phrase") or "",
                     "facts": dict(cov.get("facts") or {}), "n_facts": sum((cov.get("facts") or {}).values()),
                     "reason": cov.get("skipped"), "why": WHY_ASIDE.get(r.get("kind")) if cov.get("skipped") else None,
                     "key": bool(r.get("key"))})
    rows.sort(key=lambda x: (-x["n_facts"], 0 if x["key"] else 1, x["name"].casefold()))
    fed = sum(1 for x in rows if x["n_facts"])
    return {"label": "What was read for this page", "documents": len(rows), "fed": fed, "rows": rows[:READ_ROWS],
            "more": max(0, len(rows) - READ_ROWS), "set_aside": aside, "financials": financials_read(plan, fin, live)}


def _subject_now(store, base: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The header's `subject`: {name, by: "you" | "documents", source?, names?}. The person's word is
    shown at once (the rebuild behind it follows); the documents' answer is the base's."""
    b = base.get("subject")
    pw = PS.subject_word(store)
    if pw and (not b or b.get("by") != "you" or b.get("name") != pw["name"]):
        return {"name": pw["name"], "by": "you", "names": [pw["name"]] + list(pw.get("aliases") or [])}
    return b


_WORDS = {"history": "Both were true, at different times", "both_valid": "Both are right",
          "not_a_conflict": "Not a disagreement"}


def decisions(store, limit: int = 20) -> List[Dict[str, Any]]:
    """The disagreements the person settled, newest first: what they decided, the reason they typed
    and the id Undo takes (the Conflicts screen that listed them is hidden). One indexed read."""
    try:
        from ..conflicts import service as CS
        res = CS._resolutions(store)
    except Exception:  # noqa: BLE001
        return []
    if not res:
        return []
    try:                                     # cg175: a decision outlives a redaction (it holds a
        live = {r["doc_id"] for r in store.query("SELECT doc_id FROM document")}   # reliability);
    except Exception:  # noqa: BLE001        # its sides quote the documents: one that names a
        return []                            # removed document is not shown
    out = []
    for cid, p in res.items():
        r = p.get("resolution")
        if r in (None, "reopen"):
            continue
        sides = p.get("sides") or []
        if any(d not in live for sd in sides if isinstance(sd, dict) for d in (sd.get("doc_ids") or [])):
            continue
        try:
            if r == "pick":
                ans = str(sides[int(p.get("pick"))]["value"])
            elif r == "source_outdated":
                ans = str(sides[1 - int(p.get("outdated"))]["value"]) + " (the other source is outdated)"
            else:
                ans = _WORDS.get(r, str(r))
        except (IndexError, KeyError, TypeError, ValueError):
            ans = _WORDS.get(r, str(r))
        out.append({"id": cid, "question": str(p.get("question") or p.get("aspect") or "A disagreement"),
                    "answer": ans, "reason": str(p.get("note") or ""), "at": str(p.get("at") or ""),
                    "_e": p.get("event_id") or 0})
    out.sort(key=lambda d: -d["_e"])
    for d in out:
        d.pop("_e")
    return out[:limit]


def _understanding(S) -> Optional[Dict[str, Any]]:
    try:
        from .. import rereading
        return rereading.view(S)
    except Exception:  # noqa: BLE001
        return None


def _proposals(S, store, tabs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The proposals waiting for the person. cg199: each says whether it still `applies` (its target
    is still on the page) and carries what the card needs to say in plain words: the tab's title, the
    note's current text."""
    from . import agent
    out = []
    for p in PS.proposals(store):
        ops = [dict(o) for o in PS.ops_of(p)]
        op = ops[0]
        row: Dict[str, Any] = {"id": p["pid"], "by": p.get("by"), "at": p.get("at"),
                               "summary": p.get("summary") or "", "op": op, "ops": ops,
                               "steps": agent.explain_all(S, tabs, ops),
                               "applies": agent.applies(S, tabs, ops),
                               **({"drafted": True} if p.get("drafted") else {}),
                               **({"held": list(p["held"])} if p.get("held") else {})}
        if len(ops) == 1 and op.get("type") in ("add_block", "rename_tab"):
            t = L._find_tab(tabs, op.get("tab_id"))
            row["tab_title"] = t.get("title") if t else None
        if len(ops) == 1 and op.get("type") == "edit_note":
            got = L._find_block(tabs, op.get("block_id"))
            if got:
                row["note_title"] = got[2].get("title")
                row["current_text"] = got[2].get("text") or ""
        out.append(row)
    return out


def build(S, caller: Optional[Callable] = None, *, pins: Optional[Dict[str, Any]] = None,
          max_calls: int = F.BUILD_CALLS) -> Dict[str, Any]:
    """collect + present, in this thread (the gate, the tests, the draft). Never on a request."""
    return present(S, collect(S, caller, pins=pins, max_calls=max_calls))


def saved_view(S, *, fresh: bool = False) -> Dict[str, Any]:
    """The saved Overview (a later REST route reads this; never computed on a request that has a
    value): the build WITHOUT any call, kept by `lastgood` -- the ONE place a redaction, a purge and a
    restore drop saved derived values (`forgetting`), here, in memory and on disk, in every process."""
    from .. import lastgood
    store = F.store_of(S)
    value, _stale = lastgood.serve(store, "overview", "view", lambda: build(S, None, max_calls=0),
                                   fresh=fresh)
    return value


def _question_blocks(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The person's question blocks as the layout events leave them (a removed block is gone)."""
    start = [{"id": "q", "title": "q", "blocks": []}]
    probe = [{"op": "tab_add", "tab": {"id": "_all", "title": "_"}}]
    out: List[Dict[str, Any]] = []
    for ev in events:                       # any tab: add the block to a scratch tab of that id
        for op in ev.get("ops") or []:
            if op.get("op") == "block_add":
                probe.append({**op, "tab": "_all"})
            elif op.get("op") in ("block_edit", "block_remove", "restore_default"):
                probe.append(op)
    tabs = L.apply_layout(start, [{"ops": probe}])
    for t in tabs:
        out += [b for b in t["blocks"] if b["kind"] == "question" and b.get("question")]
    return out


# ── plain text ────────────────────────────────────────────────────────────────────────────

def _src(x: Dict[str, Any]) -> str:
    doc = x.get("document") or x.get("call") or ""
    where = x.get("where")
    return f"{doc}, {where}" if doc and where else doc or (where or "")


def _val(x: Dict[str, Any]) -> str:
    v = str(x.get("value") or "")
    if x.get("period") and str(x["period"]) not in v:
        v += f" ({x['period']})"
    return v


def lines(ov: Dict[str, Any], markdown: bool = False) -> List[str]:
    h = (lambda t: f"## {t}") if markdown else (lambda t: t.upper())
    b = "- " if markdown else "  "
    out: List[str] = []
    if ov.get("needs_reading"):
        out.append("The summary and key metrics need Reading switched on for this project.")
    sents = [s["text"] for s in (ov.get("summary") or {}).get("sentences") or []]
    if sents:
        out += [h("What this is"), " ".join(sents), ""]
    facts = ov.get("facts") or {}
    if ov.get("metrics"):
        out.append(h("Key metrics"))
        for m in ov["metrics"]:
            if m.get("items"):
                for it in m["items"]:
                    out.append(f"{b}{m['label']}: {_val(it)} — {_src(it)}")
                continue
            line = f"{b}{m['label']}: {_val(m)} — {_src(m)}"
            for v in m.get("values") or []:
                line += f"; {v.get('document')} says {_val(v)} ({v.get('where') or ''})"
            out.append(line)
            for a in m.get("also") or []:
                out.append(f"{b}  also stated: {_val(a)} — {_src(a)}")
        out.append("")
    other = [f for f in facts.values() if f["kind"] not in ("number", "people")
             and f["id"] not in ("process_dates", "key_dates")]
    if other:
        out.append(h("Facts"))
        for f in other:
            if f.get("items"):
                vals = "; ".join(f"{it['value']} ({_src(it)})" for it in f["items"][:12])
                out.append(f"{b}{f['label']}: {vals}")
            else:
                out.append(f"{b}{f['label']}: {f['value']} — {_src(f)}")
        out.append("")
    km = ov.get("key_measures") or {}
    if km.get("rows"):
        out.append(h("Key measures"))
        pids = [p["id"] for p in km.get("periods") or []]
        for r in km["rows"]:
            cells = [f"{p} {c['value']}" + (f" ({c['basis']})" if c.get("basis") not in (None, "actual") else "")
                     for p in pids for c in [r["cells"].get(p)] if c]
            out.append(f"{b}{r['label']}" + (f" ({r['unit']})" if r.get("unit") else "") + ": " + "; ".join(cells))
        out.append("")
    if ov.get("key_documents"):
        out.append(h("Key documents"))
        for d in ov["key_documents"]:
            out.append(f"{b}{d['name']} — {d.get('covers') or '(no headings)'} [why: {d['why']}]")
        out.append("")
    if ov.get("people"):
        out.append(h("Key people"))
        for p in ov["people"]:
            who = ", ".join(x for x in (p.get("role"), p.get("organisation")) if x)
            places = " · ".join(a["label"] for a in p.get("appears") or [])
            aw = f" (also written {', '.join(p['also_written'])})" if p.get("also_written") else ""
            out.append(f"{b}{p['name']}{aw}" + (f" — {who}" if who else "") + f" — {places}" + TXM.row_mark(ov, p))
        out.append("")
    # cg188: the timeline is the person's own; the dates found in documents are suggestions on the
    # page and are not written out as the project's timeline
    mine = ov.get("key_dates") or []
    steps = ov.get("next_steps") or []         # cg321: the Overview's block, now read from the Findings list
    if mine or steps:
        out.append(h("Timeline and next steps"))
        for t in mine:
            note = f" ({t['note']})" if t.get("note") else ""
            out.append(f"{b}{t['date']}: {t['label']}{note} — set by the user")
        for s in steps:
            out.append(f"{b}Next: {s['text']} — call {s.get('call') or ''} {s.get('date') or ''}, {s['where']}")
        out.append("")
    c = ov.get("counts") or {}
    out.append(f"Answered {c.get('answered', 0)} of {c.get('asked', 0)} questions from "
               f"{c.get('key_documents', 0)} key documents.")
    return out


def render_text(ov: Dict[str, Any], cap: int = TEXT_CAP) -> str:
    """The plain-text overview (an AI app's session start; the draft), cut at a line to `cap`."""
    out, n = [], 0
    for ln in lines(ov):
        if n + len(ln) + 1 > cap:
            out.append("…")
            break
        out.append(ln)
        n += len(ln) + 1
    return "\n".join(out)


def render_markdown(ov: Dict[str, Any], title: str = "Overview") -> str:
    return "\n".join([f"# {title}", "", f"As of {ov.get('as_of')}, layout: {ov.get('layout')}", ""]
                     + lines(ov, markdown=True)) + "\n"
