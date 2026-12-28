"""cg268 - the PERSON pages: one short page per person of the company the project is about and of its advisers (the
Overview's People tab), built with NO model call. Title, organisation and reports-to only where a document states
them, each cited; the documents that name the person; the calls they attended (date and the call's id, never the
transcript); the person's own notes. Nothing the documents do not state. No page for a person named only in a call.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from ..overview import contracts as CT, people as PE

MAX_DOCS = 25
READ_CHARS = 400_000


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", CT.fold(text)).strip("-")[:60] or "x"


def _adviser_org(org: Any, advisers: List[str]) -> bool:
    o = PE._name_tokens(org)
    return bool(o) and any(o & PE._name_tokens(a) for a in advisers)


def _doc_places(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [pl for pl in p.get("places") or [] if not pl.get("call") and pl.get("doc_id")]


def reports_to(store, skip: Set[str]) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """{(doc_id, sheet, row number): {value, source}} of the "reports to" cell of every row of a table of people.
    Never raises."""
    out: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    try:
        from ..tabular import service as TS
        if not TS.supports_tables(store):
            return out
        tables = [t for t in TS.list_tables(store) if t["doc_id"] not in skip and not t.get("hidden")]
    except Exception:  # noqa: BLE001
        return out
    for t in tables:
        try:
            cl = PE._classify(t["columns"])
            if cl is None or not cl.get("reports"):
                continue
            doc = str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]
            offset = 0
            while offset < 400:
                res = TS.read_rows(store, t["sql_name"], limit=200, offset=offset, cite=True)
                cols = res["columns"]
                for r in res["rows"]:
                    vals = dict(zip(cols, r["values"]))
                    cites = {c["column"]: c for c in r.get("citations") or []}
                    v = " ".join(str(vals.get(cl["reports"]) or "").split())
                    ci = cites.get(cl["reports"])
                    nm = cites.get(cl["name"])
                    if not v or ci is None or nm is None or not nm.get("cell") or "!" not in str(nm["cell"]):
                        continue
                    sheet, cell = str(nm["cell"]).split("!", 1)
                    num = re.sub(r"\D", "", cell)
                    out[(t["doc_id"], sheet, num)] = {"value": v, "source": {
                        "document": doc, "doc_id": t["doc_id"], "where": ci.get("cell"),
                        "quote": str(ci.get("raw") if ci.get("raw") is not None else v),
                        "char_start": ci.get("char_start"), "char_end": ci.get("char_end")}}
                offset += len(res["rows"])
                if not res.get("has_more") or not res["rows"]:
                    break
        except Exception:  # noqa: BLE001
            continue
    return out


def _src(pl: Dict[str, Any]) -> Dict[str, Any]:
    return {"document": pl.get("document") or pl.get("doc_id"), "doc_id": pl["doc_id"], "where": pl.get("where"),
            "quote": str(pl.get("quote") or ""), "char_start": None, "char_end": None}


def _is_table_place(pl: Dict[str, Any]) -> bool:
    return "!" in str(pl.get("where") or "")


def _stated(value: Any, places: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The place whose quote says `value`; None when no place does (then the page does not state it)."""
    v = CT.fold(value)
    if not v:
        return None
    for pl in places:
        if v in CT.fold(pl.get("quote")):
            return pl
    return None


def build(S, ov: Dict[str, Any], store, docs: List[Dict[str, Any]], names_of: Dict[str, str], skip: Set[str],
          notes: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    advisers = list(ov.get("advisers") or [])
    cand = list(ov.get("people") or []) + [p for p in ov.get("people_other") or [] if _adviser_org(p.get("org"), advisers)]
    cand = [p for p in cand if _doc_places(p)]                  # no page for a person only a call names
    if not cand:
        return {}
    have = _existing(store, {pl["doc_id"] for p in cand for pl in _doc_places(p)})
    reps = reports_to(store, skip)
    try:
        calls = PE.from_calls(S)
    except Exception:  # noqa: BLE001
        calls = []
    pages: Dict[str, Dict[str, Any]] = {}
    taken: Set[str] = set()
    entries = []
    for p in cand:
        places = [pl for pl in _doc_places(p) if pl["doc_id"] in have]
        if not places:
            continue
        entries.append((p, places))
    # a written name that belongs to two people (two organisations) names neither
    count: Dict[str, int] = {}
    for p, _pl in entries:
        for k in {CT.fold(n) for n in [p["name"]] + list(p.get("also_written") or [])}:
            count[k] = count.get(k, 0) + 1
    keys_of = []
    for p, _pl in entries:
        names = [p["name"]] + [n for n in p.get("also_written") or [] if n != p["name"]]
        keys_of.append([n for n in names if count[CT.fold(n)] == 1 and len(CT.fold(n).split()) >= 2])
    texts_rx = _compile([k for ks in keys_of for k in ks], entries, keys_of)
    mentions = _mentions(store, [d["doc_id"] for d in docs if d["doc_id"] not in skip and not d.get("call")], texts_rx)
    call_hits: Dict[int, List[int]] = {}
    for ci, c in enumerate(calls):
        who = [i for i, (p, _pl) in enumerate(entries)
               if PE.same_person({"name": p["name"], "org": p.get("org")}, c) or any(PE.same_person({"name": n, "org": p.get("org")}, c) for n in p.get("also_written") or [])]
        if len(who) == 1:
            call_hits.setdefault(who[0], []).append(ci)
    for i, (p, places) in enumerate(entries):
        org = " ".join(str(p.get("org") or "").split())
        pid = "person:" + _slug(p["name"]) + ("-" + _slug(org) if org else "")
        if pid in taken:
            pid += "-" + hashlib.sha1(f"{p['name']}|{org}|{i}".encode()).hexdigest()[:6]
        taken.add(pid)
        facts: List[Dict[str, Any]] = []

        def add(role: str, label: str, value: Any, src: Dict[str, Any], by_model: bool) -> None:
            facts.append({"id": pid + ":" + hashlib.sha1(f"{role}|{value}|{src['doc_id']}|{src.get('where')}".encode()).hexdigest()[:8],
                          "role": role, "label": label, "value": str(value), "source": src, **({"by_model": True} if by_model else {})})
        for k, role in enumerate([p.get("role")] + list(p.get("also_roles") or [])):
            hit = _stated(role, places) if role else None
            if hit:
                add("title", "Title" if k == 0 else "Also titled", role, _src(hit), not _is_table_place(hit))
        if org:
            hit = _stated(org, places)
            if hit:
                add("organisation", "Organisation", org, _src(hit), not _is_table_place(hit))
        for pl in places:
            wh = str(pl.get("where") or "")
            if "!" in wh:
                sheet, cell = wh.split("!", 1)
                r = reps.get((pl["doc_id"], sheet, re.sub(r"\D", "", cell)))
                if r and not any(f["role"] == "reports_to" and f["value"] == r["value"] and f["source"]["where"] == r["source"]["where"] for f in facts):
                    add("reports_to", "Reports to", r["value"], r["source"], False)
        roles = {f["value"] for f in facts if f["role"] == "reports_to"}
        if len(roles) > 1:
            for f in facts:
                if f["role"] == "reports_to":
                    f["differs"] = True
        docs_out: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        mine = mentions.get(i, {})
        for pl in places:
            if pl["doc_id"] not in seen:
                seen.add(pl["doc_id"])
                docs_out.append({"doc_id": pl["doc_id"], "name": names_of.get(pl["doc_id"], pl.get("document") or pl["doc_id"]),
                                 "role": "names them", "places": mine.get(pl["doc_id"], 0)})
        for n, did in sorted(((n, d) for d, n in mine.items() if d not in seen), key=lambda x: (-x[0], x[1]))[:MAX_DOCS]:
            docs_out.append({"doc_id": did, "name": names_of.get(did, did), "role": "mentions", "places": n})
        att, seen_c = [], set()
        for ci in call_hits.get(i, []):
            c = calls[ci]
            pl = (c.get("places") or [{}])[0]
            if pl.get("doc_id") and pl["doc_id"] not in seen_c:
                seen_c.add(pl["doc_id"])
                att.append({"id": pl["doc_id"], "date": str(pl.get("date") or ""), "title": str(pl.get("call") or "")})
        att.sort(key=lambda a: (a["date"], a["id"]))
        keyset = [CT.fold(n) for n in keys_of[i]]
        yours = {}
        mine_notes = [{"id": n["id"], "first_line": n["first_line"]} for n in notes
                      if any(re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", n["folded"]) for k in keyset)]
        if mine_notes:
            yours["notes"] = mine_notes[:10]
        pages[pid] = {"id": pid, "kind": "person", "title": p["name"], "names": sorted({p["name"], *(p.get("also_written") or [])}),
                      "org": org or None, "facts": facts, "differences": [], "documents": docs_out, "calls": att, "quotes": [],
                      "yours": yours, "match_names": keys_of[i], "read_by_model": any(f.get("by_model") for f in facts)}
    return pages


def _compile(keys: List[str], entries, keys_of):
    owner: Dict[str, int] = {}
    for i, ks in enumerate(keys_of):
        for n in ks:
            owner[" ".join(re.findall(r"[^\W_]+", n.casefold()))] = i
    if not owner:
        return None
    parts = [r"[\W_]+".join(re.escape(w) for w in k.split()) for k in sorted(owner, key=len, reverse=True)]
    return re.compile(r"(?<![^\W_])(?:" + "|".join(parts) + r")(?![^\W_])", re.I), owner


def _mentions(store, doc_ids: List[str], compiled) -> Dict[int, Dict[str, int]]:
    out: Dict[int, Dict[str, int]] = {}
    if compiled is None:
        return out
    rx, owner = compiled
    for d in doc_ids:
        try:
            rows = store.query("SELECT text FROM document WHERE doc_id=?", (d,))
        except Exception:  # noqa: BLE001
            continue
        if not rows:
            continue
        for m in rx.finditer(str(rows[0].get("text") or "")[:READ_CHARS]):
            i = owner.get(" ".join(re.findall(r"[^\W_]+", m.group(0).casefold())))
            if i is not None:
                out.setdefault(i, {})[d] = out.setdefault(i, {}).get(d, 0) + 1
    return out


def _existing(store, ids: Set[str]) -> Set[str]:
    out: Set[str] = set()
    ids = sorted(ids)
    for i in range(0, len(ids), 200):
        part = ids[i:i + 200]
        try:
            rows = store.query(f"SELECT doc_id FROM document WHERE doc_id IN ({','.join('?' * len(part))})", tuple(part))
        except Exception:  # noqa: BLE001
            continue
        out |= {r["doc_id"] for r in rows}
    return out
