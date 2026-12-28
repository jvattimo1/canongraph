"""Questions generated from the truth object of tests/eval/connect/gen.py.

Three shapes:

  one_step   the answer is one link away from the named thing
  two_step   the answer is two links away (the middle step is an entity the question does not name)
  counting   the answer is a count or a most-often over everything

Every question carries
  items        the full answer, as a list of canonical strings (a count is len(items))
  item_forms   per item, every written form the project uses for it (canonical and variants), so a
               passage that names the item by a variant still counts as naming it
  gold_docs    the documents that hold the answer (file names; for a question answered by a workbook
               the workbook; the contract register is not listed for a question the contracts
               answer on their own, because the prose contract is the primary source)
  entities     truth entity ids the question touches (subject and answer entities)
  touches_variant  True when one of those entities is written in a variant form in a gold document
  second       (two_step only) the queries of the second look, one per intermediate entity, each
               naming that intermediate entity as truth gives it

Selection is stratified and deterministic: per template, up to `cap` questions, half of them
touching a variant when that many exist (the rest fill from the other side).
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Set

from tests.eval.connect import gen


def index(truth: Dict[str, Any]) -> Dict[str, Any]:
    ents = {e["id"]: e for k in ("vendors", "systems", "people", "sites") for e in truth[k]}
    by_vendor: Dict[str, List[Dict]] = {}
    by_system: Dict[str, List[Dict]] = {}
    for c in truth["contracts"]:
        by_vendor.setdefault(c["vendor"], []).append(c)
        for s in c["covers"]:
            by_system.setdefault(s, []).append(c)
    by_owner: Dict[str, List[str]] = {}
    by_site: Dict[str, List[str]] = {}
    for s in truth["systems"]:
        by_owner.setdefault(s["owner"], []).append(s["id"])
        by_site.setdefault(s["site"], []).append(s["id"])
    return {"ents": ents, "by_vendor": by_vendor, "by_system": by_system, "by_owner": by_owner,
            "by_site": by_site, "contracts": {c["id"]: c for c in truth["contracts"]}}


def forms_of(truth: Dict[str, Any], ix: Dict[str, Any], eid: str) -> List[str]:
    e = ix["ents"][eid]
    return [e["name"]] + [t for _k, t in e["variants"]]


def date_forms(iso: str) -> List[str]:
    d = dt.date.fromisoformat(iso)
    m = gen._MONTHS[d.month - 1]
    return [iso, f"{d.day} {m} {d.year}", f"{m} {d.day}, {d.year}"]


def _touches(truth: Dict[str, Any], entities: Set[str], docs: List[str]) -> bool:
    ds = set(docs)
    return any(m["kind"] and m["entity"] in entities and m["doc"].split("#")[0] in ds
               for m in truth["mentions"])


def _q(truth, ix, qid, shape, template, text, item_ids, item_kind, gold_docs, entities,
       second=None, **extra) -> Dict[str, Any]:
    """item_ids: truth ids (entity ids, contract ids or ISO dates); item_kind says which."""
    items, forms, ids = [], [], []
    for i in item_ids:
        if item_kind == "entity":
            items.append(ix["ents"][i]["name"])
            forms.append(forms_of(truth, ix, i))
        elif item_kind == "contract":
            items.append(i)
            forms.append([i])
        else:                                               # a date
            items.append(i)
            forms.append(date_forms(i))
        ids.append(i)
    q = {"id": qid, "shape": shape, "template": template, "text": text, "items": items,
         "item_ids": ids, "item_forms": forms, "gold_docs": sorted(set(gold_docs)),
         "entities": sorted(entities),
         "touches_variant": _touches(truth, set(entities), gold_docs), "second": second or []}
    q.update(extra)
    return q


def _stratify(cands: List[Dict], cap: int) -> List[Dict]:
    var = [q for q in cands if q["touches_variant"]]
    non = [q for q in cands if not q["touches_variant"]]
    take_v = min(len(var), max(cap // 2, cap - len(non)))
    take_n = min(len(non), cap - take_v)
    return sorted(var[:take_v] + non[:take_n], key=lambda q: q["id"])


def candidates(truth: Dict[str, Any]) -> Dict[str, List[Dict]]:
    ix = index(truth)
    cf = truth["contract_file"]
    inv, reg = truth["inventory_file"], truth["register_file"]
    E = ix["ents"]
    out: Dict[str, List[Dict]] = {}

    def add(template, q):
        out.setdefault(template, []).append(q)

    # ---- one step ------------------------------------------------------------------------
    for v in truth["vendors"]:
        cs = ix["by_vendor"].get(v["id"], [])
        if cs:
            add("1a", _q(truth, ix, f"1a-{v['id']}", "one_step", "1a",
                         f"Which contracts name {v['name']} as the supplier?",
                         [c["id"] for c in cs], "contract", [cf[c["id"]] for c in cs], {v["id"]}))
    for c in truth["contracts"]:
        add("1b", _q(truth, ix, f"1b-{c['id']}", "one_step", "1b",
                     f"Which systems does contract {c['id']} cover?", c["covers"], "entity",
                     [cf[c["id"]]], set(c["covers"])))
        add("1e", _q(truth, ix, f"1e-{c['id']}", "one_step", "1e",
                     f"When does contract {c['id']} renew?", [c["renews"]], "date",
                     [cf[c["id"]]], set()))
    for s in truth["systems"]:
        add("1c", _q(truth, ix, f"1c-{s['id']}", "one_step", "1c", f"Who owns {s['name']}?",
                     [s["owner"]], "entity", [inv], {s["id"], s["owner"]}))
        add("1d", _q(truth, ix, f"1d-{s['id']}", "one_step", "1d",
                     f"Which site is {s['name']} located at?", [s["site"]], "entity", [inv],
                     {s["id"], s["site"]}))

    # ---- two steps -----------------------------------------------------------------------
    for v in truth["vendors"]:
        cs = ix["by_vendor"].get(v["id"], [])
        syss = sorted({s for c in cs for s in c["covers"]})
        if cs and syss:
            add("2a", _q(truth, ix, f"2a-{v['id']}", "two_step", "2a",
                         f"Which systems do the contracts with {v['name']} cover?", syss,
                         "entity", [cf[c["id"]] for c in cs], {v["id"], *syss},
                         second=[f"Which systems does contract {c['id']} cover?" for c in cs]))
    for s in truth["systems"]:
        cs = ix["by_system"].get(s["id"], [])
        vens = sorted({c["vendor"] for c in cs})
        if cs:
            add("2b", _q(truth, ix, f"2b-{s['id']}", "two_step", "2b",
                         f"Which vendors have a contract that covers {s['name']}?", vens, "entity",
                         [cf[c["id"]] for c in cs], {s["id"], *vens},
                         second=[f"Which supplier is named in contract {c['id']}?" for c in cs]))
    for p in truth["people"]:
        owned = ix["by_owner"].get(p["id"], [])
        cs = sorted({c["id"] for s in owned for c in ix["by_system"].get(s, [])})
        if owned and cs:
            add("2c", _q(truth, ix, f"2c-{p['id']}", "two_step", "2c",
                         f"Which contracts cover the systems that {p['name']} owns?", cs,
                         "contract", [inv] + [cf[c] for c in cs], {p["id"], *owned},
                         second=[f"Which contracts cover {E[s]['name']}?" for s in owned]))
    for st in truth["sites"]:
        at = ix["by_site"].get(st["id"], [])
        cs = sorted({c["id"] for s in at for c in ix["by_system"].get(s, [])})
        if at and cs:
            add("2d", _q(truth, ix, f"2d-{st['id']}", "two_step", "2d",
                         f"Which contracts cover the systems located at {st['name']}?", cs,
                         "contract", [inv] + [cf[c] for c in cs], {st["id"], *at},
                         second=[f"Which contracts cover {E[s]['name']}?" for s in at]))

    # ---- counting (items are what is counted; a count is len(items)) ---------------------
    quarters = sorted({c["quarter"] for c in truth["contracts"]})
    for qt in quarters:
        ids = [c["id"] for c in truth["contracts"] if c["quarter"] == qt]
        y, n = qt.split("-Q")
        add("c1", _q(truth, ix, f"c1-{qt}", "counting", "c1",
                     f"How many contracts renew in quarter {n} of {y}?", ids, "contract",
                     [reg] + [cf[i] for i in ids], set(), routes=["table", "prose"], arg=qt))
    for p in truth["people"]:
        owned = ix["by_owner"].get(p["id"], [])
        add("c2", _q(truth, ix, f"c2-{p['id']}", "counting", "c2",
                     f"How many systems does {p['name']} own?", owned, "entity", [inv],
                     {p["id"], *owned}, routes=["table"], arg=p["id"]))
    for v in truth["vendors"]:
        cs = [c["id"] for c in ix["by_vendor"].get(v["id"], [])]
        add("c3", _q(truth, ix, f"c3-{v['id']}", "counting", "c3",
                     f"How many contracts does {v['name']} have?", cs, "contract",
                     [reg] + [cf[i] for i in cs], {v["id"]},
                     routes=["table", "prose", "mentions"], arg=v["id"]))
    for s in truth["systems"]:
        cs = [c["id"] for c in ix["by_system"].get(s["id"], [])]
        add("c4", _q(truth, ix, f"c4-{s['id']}", "counting", "c4",
                     f"How many contracts cover {s['name']}?", cs, "contract",
                     [cf[i] for i in cs], {s["id"]}, routes=["prose", "mentions"], arg=s["id"]))
        co: Dict[str, int] = {}
        for c in ix["by_system"].get(s["id"], []):
            for t in c["covers"]:
                if t != s["id"]:
                    co[t] = co.get(t, 0) + 1
        top = max(co.values()) if co else 0
        best = sorted(t for t, n in co.items() if n == top) if top else []
        add("c5", _q(truth, ix, f"c5-{s['id']}", "counting", "c5",
                     f"Which system is covered together with {s['name']} by the most contracts?",
                     best, "entity", [cf[i] for i in cs], {s["id"], *best},
                     routes=["prose", "mentions"], arg=s["id"]))
    vc = {v["id"]: len(ix["by_vendor"].get(v["id"], [])) for v in truth["vendors"]}
    top = max(vc.values())
    best = sorted(v for v, n in vc.items() if n == top)
    add("c6", _q(truth, ix, "c6-all", "counting", "c6", "Which vendor has the most contracts?",
                 best, "entity", [reg] + [cf[c["id"]] for c in truth["contracts"]], set(best),
                 routes=["table", "prose"], arg=None))
    return out


CAPS = {"1a": 15, "1b": 15, "1c": 15, "1d": 15, "1e": 15, "2a": 15, "2b": 15, "2c": 15, "2d": 15,
        "c1": 15, "c2": 15, "c3": 15, "c4": 15, "c5": 15, "c6": 1}


def build_questions(truth: Dict[str, Any], scale: int = 1) -> List[Dict[str, Any]]:
    """The selected questions, in a fixed order. `scale` multiplies the per-template cap (the large
    run asks more questions of a larger project)."""
    cands = candidates(truth)
    out: List[Dict[str, Any]] = []
    for tpl in sorted(CAPS):
        cap = CAPS[tpl] * (1 if tpl == "c6" else scale)
        out.extend(_stratify(cands.get(tpl, []), cap))
    return out
