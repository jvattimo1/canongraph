"""cg318 — "Wrong" on a row of the Overview, and what the project learns from it (no model).

The person says a row is wrong, for one of a few fixed reasons. The event (`row_wrong`) is the person's own
and names the document(s) the row rests on (`doc_ids`), so a redaction or purge of that document removes it
(and with it the rule). A rule is applied when the page is READ (`apply`), so it survives every rebuild and
every new version of a document; undo (`row_wrong_undo`) takes the whole rule away and everything it
removed comes back.

What each reason does, by the page's own name matching (`subject.key_of`: case, accents and legal form
folded):

  other_company  the row's name is added to the project's other-company names: the row, the same name in
                 every other table and any row whose name is the same company is set aside, and (at the
                 next build) documents about that company are set aside like any other company's
  misheard       the row; from a call, also every row of that table from a call with the same name (a
                 written document's spelling stands); from a written document, the same name from any
                 document
  out_of_date    the row; rows of that table from the same document VERSION are marked "from an earlier
                 version" (not removed)
  not_kind / duplicate / other   the row, and the same name in that table from any document

Nothing here calls a model.
"""
from __future__ import annotations

import copy
import secrets
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import factsheet as F, subject as SJ
from .events import KIND

REASONS = ("other_company", "misheard", "out_of_date", "not_kind", "duplicate", "other")
NOTE_MAX = 300
NAME_MAX = 200
DOCS_MAX = 8

# table id -> (the row in words, "Not a ..." wording)
TABLES: Dict[str, Tuple[str, str]] = {
    "products": ("product", "Not a product"),
    "customers": ("customer", "Not a customer"),
    "customer_types": ("customer type", "Not a customer type"),
    "systems": ("system", "Not a system"),
    "vendors": ("vendor", "Not a vendor"),
    "sites": ("site", "Not a site"),
    "people": ("person", "Not a person"),
    "team": ("team row", "Not a team"),
    "measures": ("key measure", "Not a key measure"),
    "timeline": ("date", "Not a date"),
}
NOT_ABOUT_SKIP = ("people", "measures", "timeline")     # a person, a measure and a date are not companies
EARLIER_WORDS = "from an earlier version"               # the wording re-reading uses (rereading.EARLIER_WORDS)


def reason_words(table: str) -> Dict[str, str]:
    return {"other_company": "Not about this company", "misheard": "Misheard or misspelled",
            "out_of_date": "Out of date", "not_kind": TABLES[table][1], "duplicate": "Duplicate of another row",
            "other": "Something else"}


# ── what the person said (events) ─────────────────────────────────────────────────────────

def key_of(name: Any) -> str:
    return SJ.key_of(name) or SJ.fold(name).strip()


def payload(table: str, reason: str, name: str, row_id: str, *, note: Any = None, from_call: bool = False,
            docs: Optional[Dict[str, str]] = None, doc_hash: Optional[str] = None) -> Dict[str, Any]:
    """The record a "Wrong" writes. ValueError on anything outside the fixed choices."""
    if table not in TABLES:
        raise ValueError("table must be one of " + ", ".join(TABLES))
    if reason not in REASONS:
        raise ValueError("reason must be one of " + ", ".join(REASONS))
    name = " ".join(str(name or "").split())[:NAME_MAX]
    if not name:
        raise ValueError("a row to remove needs its name")
    note = " ".join(str(note or "").split())[:NOTE_MAX] or None
    if reason == "other" and not note:
        raise ValueError('"Something else" needs a short note')
    ids = list(docs or {})
    return {"action": "row_wrong", "rid": "w" + secrets.token_hex(5), "table": table, "reason": reason,
            "name": name, "key": key_of(name), "row_id": str(row_id or "")[:120], "note": note,
            "from_call": bool(from_call), "doc_id": ids[0] if ids else None, "doc_hash": doc_hash,
            "doc_ids": ids[:DOCS_MAX]}


def write(S, p: Dict[str, Any]) -> bool:
    from . import personal
    return personal._write(S, p)


def undo(S, rid: str) -> bool:
    """False when there is no such rule."""
    from . import personal
    if not any(r["rid"] == rid for r in rules(S._store())):
        return False
    return personal._write(S, {"action": "row_wrong_undo", "rid": str(rid), "doc_ids": []})


def rules(store) -> List[Dict[str, Any]]:
    """The live rules, oldest first: a rule is live until an undo names it."""
    live: Dict[str, Dict[str, Any]] = {}
    for p in F.payloads(store, ("row_wrong", "row_wrong_undo")):       # one read: their order matters
        if p.get("action") == "row_wrong" and p.get("rid") and p.get("table") in TABLES:
            live[p["rid"]] = p
        elif p.get("action") == "row_wrong_undo":
            live.pop(p.get("rid"), None)
    return list(live.values())


def other_names(store) -> List[str]:
    return other_names_of(rules(store))


def other_names_of(live: List[Dict[str, Any]]) -> List[str]:
    """The company names "Not about this company" added to the project's other-company names."""
    out: List[str] = []
    for r in live:
        if r["reason"] == "other_company" and r["name"] not in out:
            out.append(r["name"])
    return out


# ── the rows of the page ──────────────────────────────────────────────────────────────────

def row_lists(sec: Dict[str, Any], table: str, extra: Optional[Dict[str, Any]] = None) -> List[Tuple[Dict[str, Any], str]]:
    """[(owner, key)]: owner[key] is a list of this table's rows (the page's section, edited in place)."""
    if table == "products":
        return [(g, "items") for g in sec.get("products") or []]
    if table == "measures":
        km = sec.get("key_measures")
        return [(km, "rows")] if km else []
    if table == "timeline":
        return [(extra, "timeline")] if extra is not None and "timeline" in extra else []
    key = {"customers": ("customers",), "customer_types": ("customer_segments",), "systems": ("technology", "technology_closed"),
           "vendors": ("vendors",), "sites": ("locations",), "people": ("people",), "team": ("headcount",)}[table]
    return [(sec, k) for k in key if isinstance(sec.get(k), list)]


def row_id(r: Dict[str, Any]) -> str:
    return str(r.get("id") or r.get("sid") or "")


def row_name(table: str, r: Dict[str, Any]) -> str:
    return str(r.get("label") if table in ("team", "measures", "timeline") else r.get("name") or "")


def _walk_docs(o: Any, out: Dict[str, str]) -> None:
    if isinstance(o, dict):
        d = o.get("doc_id")
        if isinstance(d, str) and d:
            out.setdefault(d, str(o.get("document") or ""))
        for v in o.values():
            _walk_docs(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk_docs(v, out)


def docs_of(r: Dict[str, Any]) -> Dict[str, str]:
    """{doc_id: document name} of every document a row rests on, its own source first."""
    out: Dict[str, str] = {}
    src = r.get("source")
    if isinstance(src, dict):
        _walk_docs(src, out)
    _walk_docs({k: v for k, v in r.items() if k not in ("corrected",)}, out)
    return out


def people_docs(people: Iterable[Dict[str, Any]], prefix: str = "p") -> Dict[str, Dict[str, Any]]:
    """{row id: {docs: {doc_id: name}, call: bool}} of the people rows `page.people_rows` makes, by the
    same positions: a call's place has no source on the row, so what it rests on is kept here."""
    out: Dict[str, Dict[str, Any]] = {}
    for i, p in enumerate(people):
        docs: Dict[str, str] = {}
        calls = written = 0
        for pl in p.get("places") or []:
            if pl.get("call"):
                calls += 1
            else:
                written += 1
            if pl.get("doc_id"):
                docs.setdefault(pl["doc_id"], str(pl.get("document") or pl.get("call") or ""))
        out[f"{prefix}{i}"] = {"docs": docs, "call": bool(calls and not written)}
    return out


def call_ids(plan: Optional[Dict[str, Any]]) -> set:
    return {d for d, r in (plan or {}).items() if (r or {}).get("kind") == "call"}


def info_of(r: Dict[str, Any], rowdocs: Dict[str, Any], calls: set) -> Dict[str, Any]:
    """{docs, call}: the documents a row rests on and whether every one of them is a call."""
    got = rowdocs.get(row_id(r))
    if got is not None:
        return {"docs": dict(got.get("docs") or {}), "call": bool(got.get("call"))}
    from . import keydocs as K
    docs = docs_of(r)
    call = bool(docs) and all(d in calls or K.is_call_document(n) for d, n in docs.items())
    return {"docs": docs, "call": call}


# ── applying the rules ────────────────────────────────────────────────────────────────────

def same_party(name: Any, key: str) -> bool:
    """cg319: is the row named `name` the company whose folded key is `key`: the same name (case, accents and
    legal form folded), or that name with a bracket after it ("Larch Seeds (the Supplier)"). Never a longer
    name that only starts with it ("Larch Seeds Nursery Ltd" is somebody else); `subject.same_company`'s
    prefix match did take those."""
    if not key:
        return False
    if key_of(name) == key:
        return True
    head = str(name or "").split("(", 1)[0].split("[", 1)[0]
    return head != str(name or "") and key_of(head) == key


def apply(sec: Dict[str, Any], live: List[Dict[str, Any]], rowdocs: Dict[str, Any], calls: set,
          hash_of: Callable[[str], Optional[str]], extra: Optional[Dict[str, Any]] = None
          ) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Take the rows the rules remove out of `sec` (and `extra`'s timeline list), in place. Returns
    (removed: [{rid, row_id, table, name, via: row | same | about}], earlier: {row id: rule id}) —
    the rows marked "from an earlier version" are left in."""
    removed: List[Dict[str, Any]] = []
    earlier: Dict[str, str] = {}
    for rule in live:
        T, key, R = rule["table"], rule.get("key") or key_of(rule["name"]), rule["reason"]
        for tbl in TABLES:
            about = R == "other_company" and tbl not in NOT_ABOUT_SKIP and T not in NOT_ABOUT_SKIP
            if tbl != T and not about:
                continue
            for owner, k in row_lists(sec, tbl, extra):
                keep = []
                for r in owner[k]:
                    nm = row_name(tbl, r)
                    via = None
                    if tbl == T and row_id(r) == rule.get("row_id") and key_of(nm) == key:
                        via = "row"
                    elif tbl == T and key_of(nm) == key:
                        if R != "misheard" or not rule.get("from_call") or info_of(r, rowdocs, calls)["call"]:
                            via = "same"
                    if via is None and about and nm and same_party(nm, key):
                        via = "about" if tbl != T else "same"
                    if via:
                        removed.append({"rid": rule["rid"], "row_id": row_id(r), "table": tbl, "name": nm, "via": via})
                    else:
                        keep.append(r)
                owner[k] = keep
        if R == "out_of_date" and rule.get("doc_id") and rule.get("doc_hash") and hash_of(rule["doc_id"]) == rule["doc_hash"]:
            for owner, k in row_lists(sec, T, extra):
                for r in owner[k]:
                    if rule["doc_id"] in info_of(r, rowdocs, calls)["docs"]:
                        earlier.setdefault(row_id(r), rule["rid"])
    return removed, earlier


def listing(live: List[Dict[str, Any]], removed: List[Dict[str, Any]], earlier: Dict[str, str]) -> List[Dict[str, Any]]:
    """"Rows you removed": one entry per live rule, newest first, with the other rows it took out."""
    out = []
    for rule in live:
        T = rule["table"]
        also = [{"table": x["table"], "kind": TABLES[x["table"]][0], "name": x["name"],
                 "how": (f"about {rule['name']}" if x["via"] == "about" else "same name")}
                for x in removed if x["rid"] == rule["rid"] and x["via"] != "row"]
        out.append({"rid": rule["rid"], "table": T, "kind": TABLES[T][0], "name": rule["name"], "reason": rule["reason"],
                    "reason_label": reason_words(T)[rule["reason"]], "note": rule.get("note"), "at": rule.get("at"),
                    "also": also, "earlier": sum(1 for v in earlier.values() if v == rule["rid"])})
    out.reverse()
    return out


def preview(sec: Dict[str, Any], live: List[Dict[str, Any]], new: Dict[str, Any], rowdocs: Dict[str, Any],
            calls: set, hash_of: Callable[[str], Optional[str]], extra: Optional[Dict[str, Any]] = None
            ) -> Dict[str, Any]:
    """What `new` would do on top of `live`, before anything is written: {removes: [{table, kind, name, how}],
    earlier: [name]} (the row itself is not listed)."""
    a = copy.deepcopy(sec)
    b = copy.deepcopy(sec)
    ea, eb = copy.deepcopy(extra), copy.deepcopy(extra)
    r0, m0 = apply(a, live, rowdocs, calls, hash_of, ea)
    r1, m1 = apply(b, live + [new], rowdocs, calls, hash_of, eb)
    before = {(x["table"], x["row_id"]) for x in r0}
    removes = [{"table": x["table"], "kind": TABLES[x["table"]][0], "name": x["name"],
                "how": f"about {new['name']}" if x["via"] == "about" else "same name"}
               for x in r1 if (x["table"], x["row_id"]) not in before and x["via"] != "row"]
    names = {}
    for owner, k in [c for t in TABLES for c in row_lists(b, t, eb)]:
        for r in owner[k]:
            names[row_id(r)] = str(r.get("label") or r.get("name") or "")
    early = [names.get(i, i) for i, v in m1.items() if v == new["rid"] and i not in m0]
    return {"removes": removes, "earlier": early}


def preview_key(pv: Any) -> tuple:
    """cg319: a preview, compared as what the person reads: the rows it also removes, the rows it marks, the warning."""
    pv = pv if isinstance(pv, dict) else {}
    rem = sorted((str(x.get("table")), str(x.get("name")), str(x.get("how"))) for x in pv.get("removes") or [] if isinstance(x, dict))
    return (tuple(rem), tuple(sorted(str(x) for x in pv.get("earlier") or [])), str(pv.get("warning") or ""))


def find_row(sec: Dict[str, Any], table: str, rid: str, extra: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    for owner, k in row_lists(sec, table, extra):
        for r in owner[k]:
            if row_id(r) == rid:
                return r
    return None


# ── resolving a request against the saved page (REST and an AI app's proposal share it) ──────────

class NotOnPage(LookupError):
    """The row the request names is not on the page (any more)."""


def page_of(S, base: Dict[str, Any]):
    """(sections copy, the timeline's own `extra`, live rules, row documents, call ids, hash reader)."""
    from . import build as B, dates as DT
    store = F.store_of(S)
    return (copy.deepcopy(base["sec"]), {"timeline": DT.suggestions(base, store)}, rules(store),
            base.get("row_docs") or {}, call_ids(base.get("plan")), B.hash_reader(S, base))


def other_refusal(name: Any, base: Dict[str, Any]) -> Optional[str]:
    """cg319: why "Not about this company" must not take `name`, in plain words, or None. It adds the name to the
    project's other-company names, which set aside rows in every table and, at the next build, whole documents:
    so never the subject's own name or short name, its group, the parent / seller the documents name, the deal's
    code name, or a name too short or too common to name one company."""
    nm = " ".join(str(name or "").split())
    q = f'"{nm}"'
    toks = SJ.tokens(nm)
    if len("".join(toks)) < 3 or (len(toks) == 1 and toks[0] in SJ._ORDINARY):
        return (f'"Not about this company" cannot take {q}: the name is too short or too common to stand for one '
                'company, and it would set aside rows and documents about other things. Choose another reason.')
    subj = base.get("subject") or {}
    names = [n for n in list(subj.get("names") or []) + [subj.get("name"), base.get("name")] if n]
    if names:
        s = {"name": names[0], "names": names}
        if SJ.same_company(nm, names) or any(SJ.same_company(n, [nm]) for n in names) or SJ.family(nm, s):
            return (f'"Not about this company" cannot take {q}: it is this company\'s own name. Choose another '
                    'reason, or say which company a document is about on the document itself.')
    parent = ((base.get("facts") or {}).get("owner_seller") or {}).get("value")
    if parent and (SJ.same_company(nm, [parent]) or SJ.same_company(parent, [nm])):
        return (f'"Not about this company" cannot take {q}: the documents name it as the owner or seller of this '
                'company. Choose another reason.')
    if SJ.is_code_name(nm, ((base.get("header") or {}).get("project")) or ""):
        return f'"Not about this company" cannot take {q}: it is the name of the deal. Choose another reason.'
    return None


def other_warning(name: str) -> str:
    """cg319: what "Not about this company" does beyond the rows listed, said before it is applied."""
    return (f'{name} is added to this project\'s other companies: its rows leave every table, and at the next '
            f'rebuild documents about {name} are set aside like any other company\'s. Undo takes it back out.')


def resolve(S, base: Dict[str, Any], table: str, rid: str, reason: str, note: Any = None
            ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(the record to write, its preview) for a "Wrong" on one row of the saved page. ValueError for a choice
    outside the fixed ones or a "Not about this company" that would set aside the project's own subject
    (`other_refusal`), NotOnPage when the row is gone."""
    sec, extra, live, rowdocs, calls, hash_of = page_of(S, base)
    cur, cur_extra = copy.deepcopy(sec), copy.deepcopy(extra)
    apply(cur, live, rowdocs, calls, hash_of, cur_extra)
    row = find_row(cur, table, rid, cur_extra) if table in TABLES else None
    if row is None and table in TABLES and reason in REASONS:
        raise NotOnPage("That row is not on the page any more.")
    info = info_of(row, rowdocs, calls) if row is not None else {"docs": {}, "call": False}
    first = next(iter(info["docs"]), None)
    new = payload(table, reason, row_name(table, row) if row is not None else "", rid, note=note,
                  from_call=info["call"], docs=info["docs"],
                  doc_hash=hash_of(first) if first and reason == "out_of_date" else None)
    if reason == "other_company":
        why = other_refusal(new["name"], base)
        if why:
            raise ValueError(why)
    pv = preview(sec, live, new, rowdocs, calls, hash_of, extra)
    if reason == "other_company":
        pv["warning"] = other_warning(new["name"])
    return new, pv


# ── cg318 part B: rows resting on one source ─────────────────────────────────────────────────

ONE_SOURCE_MAX = 400          # names checked in one build (a text check each); rows past it carry no mark


def one_source(sec: Dict[str, Any], rowdocs: Dict[str, Any], calls: set, key_ids: Iterable[str],
               docs_named: Callable[[str], set]) -> Dict[str, Dict[str, Any]]:
    """{row id: {document, doc_id}} of the rows that are "not confirmed": the row's only source is ONE call, or ONE
    document that is not a key document of the project, and its name stands in no other document (the engine's
    own text check, no model). Information, not an error: the row stays. A second source found at a later
    build clears the mark, because this is read again with every build."""
    import os
    keys = set(key_ids)
    out: Dict[str, Dict[str, Any]] = {}
    todo: List[Tuple[str, str, str, Any]] = []
    for t in TABLES:
        if t == "timeline":
            continue
        for owner, k in row_lists(sec, t):
            for r in owner[k]:
                info = info_of(r, rowdocs, calls)
                if len(info["docs"]) != 1:
                    continue
                d, shown = next(iter(info["docs"].items()))
                if not info["call"] and d in keys:
                    continue                       # a key document of the project is the project's own word
                nm = row_name(t, r)
                if not nm or not row_id(r):
                    continue
                if len(todo) < ONE_SOURCE_MAX:
                    todo.append((row_id(r), nm, d, shown))
    pre = getattr(docs_named, "prefetch", None)
    if pre is not None and todo:
        pre([nm for _i, nm, _d, _s in todo])       # cg319: one pass over the texts for every name, not one per name
    for i, nm, d, shown in todo:
        if docs_named(nm) - {d}:
            continue                               # another document names it: a second source
        out[i] = {"document": os.path.basename(str(shown or d)), "doc_id": d}
    return out


def ids_on_page(sec: Dict[str, Any]) -> Dict[str, str]:
    """{row id: table} of every row of the sections now."""
    return {row_id(r): t for t in TABLES if t != "timeline" for owner, k in row_lists(sec, t) for r in owner[k]}


def ids_marked_on_page(sec: Dict[str, Any]) -> set:
    """cg319: the row ids of the tables the page draws with their marks (a DataTable): not the sites (the
    Locations view) nor the closed systems (a closed group), which carry the mark only in the text an AI app
    reads. The tab header's "3 rows rest on one source" counts these, so it matches the rows it filters to."""
    return {i for i, t in ids_on_page(sec).items() if t != "sites"} - {row_id(r) for r in sec.get("technology_closed") or []}
