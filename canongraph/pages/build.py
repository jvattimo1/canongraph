"""cg255 - build the subject pages (vendors and contracts) from what the project holds. NO model call.

Inputs: the contract registers (every filled, cited cell of a vendor's row: `overview.contracts.find(detail=True)`),
the documents the reading plan classes as contracts, the documents' text, the person's corrections and notes.
(The session log's "asked" lines are added when a page is read: `serve.py`.)

A page: {id, kind, title, names, facts, differences, documents, contracts|vendor, quotes, yours}. Every fact
and quote carries its source {document, doc_id, where, quote, char_start, char_end}.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..overview import contracts as CT
from . import clauses as CL

MAX_FACTS = 60
MAX_DOCS = 25
MAX_NOTES = 10
HEAD = 3000                       # characters of a contract document read to find its counterparty
READ_CHARS = 400_000              # characters of any document read for mentions

# column roles beyond the register's own name / what / amount / end columns (closed lists, header words)
_NOTICE = {"notice", "kuendigung", "kundigung", "kuendigungsfrist", "preavis", "preaviso"}
_AUTO = {"auto", "automatic", "automatically", "tacit", "tacite", "evergreen", "autorenewal", "automatische"}
_OWNER = {"owner", "responsible", "manager", "sponsor", "lead", "verantwortlich", "propietario"}
_START = {"start", "commencement", "effective", "signed", "inception", "begin", "begins", "beginn"}
_TERM = {"term", "duration", "months", "years", "period", "laufzeit"}
_PARTY = {"vendor", "supplier", "counterparty", "provider", "party", "contractor", "licensor"}
LABELS = {"purpose": "What for", "annual_cost": "Annual cost", "renewal": "Renewal", "notice": "Notice",
          "auto_renewal": "Auto-renewal", "owner": "Owner", "start": "Start", "term": "Term",
          "counterparty": "Counterparty", "other": ""}
DIFFERS = ("purpose", "annual_cost", "renewal", "notice", "auto_renewal", "owner", "start", "term")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", CT.fold(text)).strip("-")[:60] or "x"


def vendor_id(key: str) -> str:
    return "vendor:" + _slug(key)


def contract_id(doc_id: str) -> str:
    return "contract:" + _slug(re.sub(r"\.[a-z0-9]{2,5}$", "", str(doc_id).rsplit("/", 1)[-1], flags=re.I)) + "-" + \
        hashlib.sha1(str(doc_id).encode()).hexdigest()[:6]


def _role(col: Dict[str, Any], roles: Dict[str, Any]) -> str:
    name = col["column"]
    if name == roles.get("name"):
        return "counterparty"
    if name == roles.get("what"):
        return "purpose"
    if name == roles.get("amount"):
        return "annual_cost"
    if name == roles.get("end"):
        return "renewal"
    toks = set(CT.fold(col["label"]).split())
    if toks & _NOTICE:
        return "notice"
    if toks & _AUTO or ("renew" in " ".join(toks) and toks & {"auto", "automatic", "automatically"}):
        return "auto_renewal"
    if toks & _OWNER:
        return "owner"
    if toks & _START:
        return "start"
    if toks & _TERM and not toks & {"end", "expiry", "renewal"}:
        return "term"
    if toks & _PARTY:
        return "counterparty"
    return "other"


def _norm_val(role: str, v: str) -> str:
    t = CT.fold(v)
    if role == "annual_cost":
        t = re.sub(r"[^0-9.]", "", str(v).replace(",", ""))
    return t


def _source(row: Dict[str, Any], c: Dict[str, Any]) -> Dict[str, Any]:
    return {"document": row["document"], "doc_id": row["doc_id"], "where": c.get("cell"),
            "quote": c["quote"], "char_start": c.get("char_start"), "char_end": c.get("char_end")}


def _pkey(name: Any) -> str:
    """cg265: what makes two spellings ONE vendor on a page: equal once legal forms ("Ltd", "GmbH") and the
    word "and" are dropped ("&" is not a letter: `fold` already drops it), so "Elm & Ash" and "Elm and Ash
    Ltd" are one vendor. A shorter name that is only the leading words of a longer one ("Larch" / "Larch
    Services") is NOT: it may be another company. (The Overview keeps its looser rule; a page does not:
    what lands on a page is shown as that vendor's.)"""
    return " ".join(w for w in CT.namekey(name).split() if w != "and")


def _groups(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One group per vendor: the same vendor under two spellings is ONE (`_pkey`).
    cg257 had grouped by the leading-words rule (`CT.same_vendor`), which is not transitive ("Larch" folds
    with "Larch Services" and with "Larch Timber", two vendors) and which joined a short name to a longer
    one on a guess. cg265: exact only. `keys` holds every spelling's folded name (for mentions in documents
    and for the search line); `strict` is always set: a correction or note is a page's only by its own name."""
    def key(r):
        return (len(CT.namekey(r["fields"]["name"]).split()), r["fields"]["name"], r["doc_id"])
    groups: Dict[str, Dict[str, Any]] = {}
    for r in sorted(rows, key=key):
        nm = r["fields"]["name"]
        k = _pkey(nm)
        g = groups.get(k)
        if g is None:
            g = groups[k] = {"key": k, "names": [], "rows": [], "keys": [], "strict": True}
        if nm not in g["names"]:
            g["names"].append(nm)
        nk = CT.namekey(nm)
        if nk not in g["keys"]:
            g["keys"].append(nk)
        g["rows"].append(r)
    return list(groups.values())


def _purpose(r: Dict[str, Any]) -> Optional[str]:
    """The folded "what for" of one register row, or None."""
    for c in r.get("detail") or []:
        if _role(c, r.get("roles") or {}) == "purpose":
            t = CT.fold(c["value"])
            return t or None
    return None


def _facts(pid: str, rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """cg257: two rows of one vendor are compared ("differs") only when they are about the same thing: the
    same "what for", or no row says what for. Two contracts (haulage and warehousing) or a row per invoice
    are different things, not two documents that disagree."""
    purposes = {_purpose(r) for r in rows} - {None}
    facts: List[Dict[str, Any]] = []
    for r in rows:
        bucket = _purpose(r) if len(purposes) > 1 else ""
        for c in r.get("detail") or []:
            role = _role(c, r.get("roles") or {})
            # cg257: the row and column too: a citation without a cell name gave every fact one id
            f = {"id": pid + ":" + hashlib.sha1(f"{r['doc_id']}|{r.get('fid')}|{c.get('column')}|{c.get('cell')}".encode()).hexdigest()[:8],
                 "role": role, "label": c["label"], "value": c["value"], "source": _source(r, c)}
            if role == "annual_cost" and r.get("unit"):
                f["unit"] = r["unit"]
            facts.append((bucket, f))
    facts = facts[:MAX_FACTS * 3]
    diffs = []
    for role in DIFFERS:
        for bucket in sorted({b for b, _f in facts if b is not None}):
            mine = [f for b, f in facts if f["role"] == role and b == bucket]
            vals = {_norm_val(role, f["value"]) for f in mine}
            if len(vals) > 1:
                for f in mine:
                    f["differs"] = True
                diffs.append({"role": role, "label": mine[0]["label"],
                              "values": [{"value": f["value"], "source": f["source"]} for f in mine]})
    return [f for _b, f in facts], diffs


def _rows_of(d: Dict[str, Any], rows: List[Dict[str, Any]], several: bool) -> List[Dict[str, Any]]:
    """cg257: the register rows a contract document's page shows. A vendor with ONE contract document: all
    its rows. With several: only the rows whose "what for" the document's name or opening says (the haulage
    agreement shows the haulage row, never the warehousing one); none when it says none of them."""
    if not several:
        return rows
    text = CT.fold(str(d.get("name") or "") + " " + str(d.get("head") or ""))
    return [r for r in rows if _purpose(r) and re.search(r"(?<![a-z0-9])" + re.escape(_purpose(r)) + r"(?![a-z0-9])", text)]


def _doc_texts(store, ids: Sequence[str]):
    for d in ids:
        try:
            rows = store.query("SELECT text FROM document WHERE doc_id=?", (d,))
        except Exception:  # noqa: BLE001
            rows = []
        if rows:
            yield d, str(rows[0].get("text") or "")


def _mention_counts(store, docs: List[Dict[str, Any]], groups: List[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    """{group key: {doc_id: places}}: how many times each document names each vendor."""
    owner = {k: g["key"] for g in groups for k in (g.get("keys") or [g["key"]]) if len(k) >= 3}
    if not owner:
        return {}
    rx = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(k) for k in sorted(owner, key=len, reverse=True)) + r")(?![a-z0-9])")
    out: Dict[str, Dict[str, int]] = {g["key"]: {} for g in groups if any(len(k) >= 3 for k in (g.get("keys") or [g["key"]]))}
    for d in docs:
        for did, text in _doc_texts(store, [d["doc_id"]]):
            f = CT.fold(text[:READ_CHARS])
            for m in rx.finditer(f):
                gk = owner[m.group(1)]
                out[gk][did] = out[gk].get(did, 0) + 1
    return out


def _counterparty(name: str, head: str, groups: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The vendor a contract document is with: the one named in its file name, else the one named first
    in its opening. None when it names no vendor of the registers."""
    # cg257: a document whose file name (or, failing that, whose opening) names TWO vendors of the
    # registers - a framework with several suppliers, a reseller agreement - is not given to the first
    # one named: its clauses would land on that vendor's page. It gets no vendor (it is still listed
    # where it names one). A name inside a longer vendor's name ("larch" in "larch timber") is not a hit.
    base = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    for text in (CT.fold(base), CT.fold(head)):
        spans = []
        for g in groups:
            for gk in (g.get("keys") or [g["key"]]):
                if len(gk) < 3:
                    continue
                for m in re.finditer(r"(?<![a-z0-9])" + re.escape(gk) + r"(?![a-z0-9])", text):
                    spans.append((m.start(), m.end(), g))
        found = []
        for a, b, g in spans:
            if any(a2 <= a and b <= b2 and (b2 - a2) > (b - a) for a2, b2, _g in spans):
                continue
            if all(g is not x for x in found):
                found.append(g)
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            return None
    return None


def _yours(store, names: List[str], notes: List[Dict[str, Any]], corrections: Dict[str, Dict[str, Any]],
           strict: bool = False, longer: Sequence[str] = ()) -> Dict[str, Any]:
    """cg257 `strict` (an ambiguous short name, `_groups`): a correction is this page's only when its name
    is the same once legal forms are dropped. `longer`: other vendors' keys that begin with this one's
    ("larch timber" for "larch"): a note naming them is theirs, not this page's."""
    out: Dict[str, Any] = {}
    own = {_pkey(n) for n in names}
    cl = []
    for slot, c in sorted(corrections.items()):
        parts = slot.split("|")
        if len(parts) < 3 or parts[0] != "t_vendors":
            continue
        if _pkey(parts[1]) not in own:       # cg265: pages are exact, so a correction is a page's by its own name
            continue
        orig = c.get("original") or {}
        src = orig.get("source") or {}
        cl.append({"label": {"cost": "Annual cost", "renewal": "Renewal"}.get(parts[2], parts[2]),
                   "value": c.get("value"), "was": orig.get("value"),
                   "was_source": {k: src.get(k) for k in ("document", "doc_id", "where", "quote") if src.get(k)} or None,
                   "note": (str(c["note"]).splitlines() or [""])[0][:160] if c.get("note") else None,
                   "at": c.get("at")})
    if cl:
        out["corrections"] = cl
    keys = [CT.namekey(n) for n in names if len(CT.namekey(n)) >= 3]
    mine = []
    drop = [re.compile(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])") for k in sorted(longer, key=len, reverse=True)]
    for n in notes:
        text = n["folded"]
        for rx in drop:
            text = rx.sub(" ", text)
        if any(re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", text) for k in keys):
            mine.append({"id": n["id"], "first_line": n["first_line"]})
    if mine:
        out["notes"] = mine[:MAX_NOTES]
    return out


def _notes(store) -> List[Dict[str, Any]]:
    out = []
    try:
        ids = [r["doc_id"] for r in store.query("SELECT doc_id FROM document WHERE doc_id LIKE 'notes/%' ORDER BY doc_id")]
    except Exception:  # noqa: BLE001
        return out
    for did, text in _doc_texts(store, ids):
        lines = [x.strip() for x in text.split("\n") if x.strip()]
        out.append({"id": did, "first_line": (lines[0] if lines else "")[:160], "folded": CT.fold(text[:20000])})
    return out


def _excluded(S, store, plan) -> set:
    from ..overview import plan as PL
    ex = set(plan.excluded("vendors"))
    try:
        from ..overview import view
        base = view.saved(S) or {}
        for d, r in (base.get("plan") or {}).items():
            if r.get("kind") in PL.NO_FEED or r.get("about") == "parent_group":
                ex.add(d)
    except Exception:  # noqa: BLE001
        pass
    return ex


def build(S) -> Dict[str, Dict[str, Any]]:
    """{page id: page} for the project in hand."""
    from ..overview import keydocs as K, personal as PS, plan as PL
    store = S._store()
    older = K.older_documents(store)
    plan = PL.build(store, None, older=older)
    excluded = _excluded(S, store, plan)
    got = CT.find(store, older_docs=older, excluded_docs=excluded, detail=True)
    groups = _groups(got["vendors"])
    cust = [r["fields"]["name"] for r in got.get("customers") or []]
    docs = [d for d in PL._documents(store) if d["doc_id"] not in excluded and d["doc_id"] not in set(older)]
    names_of = {d["doc_id"]: d["name"] for d in docs}
    # cg257: a register is not a contract document (its own page would repeat one vendor's rows), and
    # a customer's contract (a sale) is never a vendor's, even when the customer is also a supplier
    registers = {r["doc_id"] for r in got["vendors"]} | {r.get("doc_id") for r in got.get("customers") or []}
    contract_docs = [d for d in docs if plan.kind(d["doc_id"]) == "contract" and d["doc_id"] not in registers
                     and not _customer_side(d)]
    mentions = _mention_counts(store, docs, groups)
    notes = _notes(store)
    corrections = PS.corrections(store)

    pages: Dict[str, Dict[str, Any]] = {}
    # contract documents -> their vendor (a document with no vendor of the registers has no page)
    by_vendor: Dict[str, List[Dict[str, Any]]] = {g["key"]: [] for g in groups}
    for d in contract_docs:
        g = _counterparty(d["name"], d["head"], groups)
        if g is not None:
            by_vendor[g["key"]].append(d)
    for g in groups:
        pid = vendor_id(g["key"])
        longer = [o["key"] for o in groups if o is not g and o["key"].startswith(g["key"] + " ")]
        title = max(g["names"], key=lambda n: (len(n), n))
        facts, diffs = _facts(pid, g["rows"])
        cdocs = by_vendor[g["key"]]
        docs_out = []
        seen = set()
        for d in cdocs:
            docs_out.append({"doc_id": d["doc_id"], "name": names_of[d["doc_id"]], "role": "contract",
                             "places": (mentions.get(g["key"]) or {}).get(d["doc_id"], 0)})
            seen.add(d["doc_id"])
        regs = {r["doc_id"] for r in g["rows"]}
        for did in sorted(regs - seen):
            docs_out.append({"doc_id": did, "name": names_of.get(did, did), "role": "register",
                             "places": (mentions.get(g["key"]) or {}).get(did, 0)}) if did in names_of else None
            seen.add(did)
        others = sorted(((n, d) for d, n in (mentions.get(g["key"]) or {}).items() if d not in seen), key=lambda x: (-x[0], x[1]))
        for n, did in others[:MAX_DOCS]:
            docs_out.append({"doc_id": did, "name": names_of.get(did, did), "role": "mentions", "places": n})
        quotes = _quotes(store, pid, cdocs, names_of)
        page = {"id": pid, "kind": "vendor", "title": title, "names": sorted(g["names"]),
                "facts": facts, "differences": diffs, "documents": [x for x in docs_out if x],
                "contracts": [{"id": contract_id(d["doc_id"]), "title": _doc_title(names_of[d["doc_id"]])} for d in cdocs],
                "quotes": quotes, "yours": _yours(store, g["names"], notes, corrections, g.get("strict", False), longer)}
        if _has_content(page):
            pages[pid] = page
        for d in cdocs:                              # one contract page per contract document
            cid = contract_id(d["doc_id"])
            cq = _quotes(store, cid, [d], names_of)
            cdoc = [{"doc_id": d["doc_id"], "name": names_of[d["doc_id"]], "role": "contract",
                     "places": (mentions.get(g["key"]) or {}).get(d["doc_id"], 0)}]
            crows = _rows_of(d, g["rows"], len(cdocs) > 1)
            cregs = {r["doc_id"] for r in crows}
            cdoc += [x for x in docs_out if x["role"] == "register" and x["doc_id"] in cregs]
            cf, cd = _facts(cid, crows)
            cpage = {"id": cid, "kind": "contract", "title": _doc_title(names_of[d["doc_id"]]), "names": sorted(g["names"]),
                     "vendor": {"id": pid, "title": title}, "facts": cf, "differences": cd, "documents": cdoc,
                     "quotes": cq, "yours": _yours(store, g["names"] + [_doc_title(names_of[d["doc_id"]])], notes, corrections,
                                                   g.get("strict", False), longer),
                     "document": d["doc_id"]}
            if _has_content(cpage):
                pages[cid] = cpage
    # a customer's contract is not a vendor's: nothing above was built from a customer row (`find` set those apart)
    _ = cust
    _add_overview_pages(S, store, plan, docs, names_of, excluded, older, groups, pages, notes, corrections)
    return pages


def _add_overview_pages(S, store, plan, docs, names_of, excluded, older, groups, pages, notes, corrections) -> None:
    """cg268: one page per system, and on each vendor page the ids of the systems that vendor makes. A failure
    here never costs the vendor and contract pages."""
    try:
        from . import overview_read as OV, systems as SYS
        ov = OV.read(S)
        vendor_pages = {g["key"]: {"id": vendor_id(g["key"]), "title": pages[vendor_id(g["key"])]["title"]}
                        for g in groups if vendor_id(g["key"]) in pages}
        ex = set(excluded) | set(plan.excluded("systems"))
        got = SYS.build(ov, store, docs, names_of, plan.kind, ex, older, vendor_pages, notes, corrections)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("could not build the system pages", exc_info=True)
        got, ov = {}, locals().get("ov") or {}
    try:
        from . import people as PPL
        got.update(PPL.build(S, ov, store, docs, names_of, set(excluded) | set(older) | set(plan.excluded("people")), notes))
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("could not build the person pages", exc_info=True)
    by_vendor: Dict[str, List[Dict[str, str]]] = {}
    for p in got.values():
        for v in p.get("vendors") or []:
            by_vendor.setdefault(v["id"], []).append({"id": p["id"], "title": p["title"]})
    for vid, systems in by_vendor.items():
        if vid in pages:
            pages[vid]["systems"] = sorted(systems, key=lambda s: (s["title"].casefold(), s["id"]))
    pages.update(got)


_CUST_WORDS = re.compile(r"(?<![a-z0-9])(?:customers?|clients?|kunden?|buyers?|purchasers?|sales contracts?|sales agreements?)(?![a-z0-9])")
_SUP_WORDS = re.compile(r"(?<![a-z0-9])(?:suppliers?|vendors?|providers?|service providers?|licensors?|contractors?|lieferant\w*)(?![a-z0-9])")


def _customer_side(d: Dict[str, Any]) -> bool:
    """cg257: a contract document that is a CUSTOMER's: its file name says customer (or client, sale), or
    its opening says customer and never supplier."""
    base = CT.fold(str(d.get("name") or "").replace("\\", "/").rsplit("/", 1)[-1])
    if _CUST_WORDS.search(base) and not _SUP_WORDS.search(base):
        return True
    head = CT.fold(str(d.get("head") or "")[:800])
    return bool(_CUST_WORDS.search(head)) and not _SUP_WORDS.search(head)


def _doc_title(name: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{2,5}$", "", str(name).replace("\\", "/").rsplit("/", 1)[-1])


def _has_content(page: Dict[str, Any]) -> bool:
    return bool(page["facts"] or page["quotes"] or page["documents"])


def _quotes(store, pid: str, cdocs: List[Dict[str, Any]], names_of: Dict[str, str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for d in sorted(cdocs, key=lambda d: d["doc_id"]):
        for did, text in _doc_texts(store, [d["doc_id"]]):
            for q in CL.pick(text, CL.MAX_QUOTES):
                out.append({"id": pid + ":q" + hashlib.sha1(f"{did}|{q['start']}".encode()).hexdigest()[:8],
                            "clause": q["kind"], "heading": q["heading"], "text": q["text"],
                            "source": {"document": names_of.get(did, did), "doc_id": did,
                                       "where": q["heading"] or f"characters {q['start']}-{q['end']}",
                                       "quote": q["text"], "char_start": q["start"], "char_end": q["end"]}})
    return out[:CL.MAX_QUOTES]
