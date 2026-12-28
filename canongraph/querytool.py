"""The exact, cited population query (Graph 2.0 F4): ONE typed spec over the memory's table RECORDS,
cell-cited OBSERVATIONS, spine RELATIONS and DOCUMENT nodes.

WHY. "Which bankers sent us healthcare deals and why did we pass?" is a population question: a
filter over many rows, then a list. Assembled by search it costs dozens of calls and still misses
members. The rows already exist as records (B3/L1), figures (A4/A5), relations (D2/L2) and document
nodes (A6); this module reads them EXACTLY, the way a database would, and cites every row.

THE SPEC (a plain object — never SQL, never a string that is parsed as a program):

    {"source": "records" | "observations" | "relations" | "documents",
     "table":  "<fragment of a table's name/title>"          # records; default: the tables that have
                                                             #   every field the spec names
     "where":  [{"field": "Sector", "op": "contains", "value": "health"}, ...]   # or {"Sector": "x"}
     "join":   [{"on": "Source Banker", "type": "person", "path": ["works_at"], "as": "banker_firm"}],
     "group_by": ["Source Banker"],  "agg": ["count", "distinct:Pass/Loss Reason", "sum:EV Guidance ($M)"],
     "select": ["Deal Name", "Source Banker"], "sort": ["-count"], "limit": 50}

ops: = (name-aware: case/punctuation/"&" folded, "P. Juock" = "Pavel Juock") is (strict) != in
contains not_contains > >= < <= between exists missing. A date field takes ".year" / ".month" /
".quarter" ("Date Received.year"). Aggregates: count, count_distinct:F, sum:F, avg:F, min:F, max:F,
distinct:F.

SAFE BY CONSTRUCTION. Every field, operator and aggregate is validated against a closed list; no
value reaches SQL except as a bound parameter; the only SQL is fixed text in this file. Results are
bounded (`limit` <= 500; grouped lists and distinct lists are capped and say so). Read-only: it
opens the store's read connection and never writes.

EXACT. Records are the STANDING ones (a newer member of a document family retires the older one's
rows, an identity filed by several unrelated documents is read once - records.py), observations are
the current ones, relations/entities exclude demoted ones. Counts are counts of those rows; a name
filter reports which spellings it matched so a mis-match is visible.

CITED. Every row (or, for a group, its first rows) carries `cite`: {doc, where, quote?}.
"""
from __future__ import annotations

import functools
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SOURCES = ("records", "observations", "relations", "documents")
OPS = ("=", "is", "!=", "in", "contains", "not_contains", ">", ">=", "<", "<=", "between",
       "exists", "missing")
AGG_FNS = ("count", "count_distinct", "sum", "avg", "min", "max", "distinct")
MAX_LIMIT = 500
DEFAULT_LIMIT = 50
MAX_GROUPS_SCAN = 100000          # rows a spec may aggregate over before it must narrow
MAX_DISTINCT = 100
MAX_JOIN_ROWS = 50000
CITES_PER_GROUP = 3
TRANSFORMS = ("year", "month", "quarter")


class QueryError(ValueError):
    """The spec is not answerable as written; the message says what to change."""


# ── name matching ───────────────────────────────────────────────────────────────────────────

_PUNCT = re.compile(r"[^a-z0-9 ]+")
_WS = re.compile(r"\s+")


_SUFFIX = {"inc", "llc", "ltd", "co", "corp", "plc", "lp", "llp", "sa", "ag", "gmbh", "company",
           "corporation", "limited", "jr", "sr", "ii", "iii"}


def norm(text: Any) -> str:
    return _norm_s(text if isinstance(text, str) else str(text if text is not None else ""))


@functools.lru_cache(maxsize=200000)
def _norm_s(text: str) -> str:
    s = text.casefold().strip()
    if s.count(",") == 1:             # "Dranow, Thomas" is "Thomas Dranow" (not "Acme, Inc.")
        a, b = (x.strip() for x in s.split(","))
        if a and b and len(a.split()) <= 2 and len(b.split()) <= 2 and b.strip(". ") not in _SUFFIX:
            s = f"{b} {a}"
    s = s.replace("&", " and ")
    return _WS.sub(" ", _PUNCT.sub(" ", s)).strip()


def _initial_compatible(a: str, b: str) -> bool:
    """'p juock' ~ 'pavel juock': same last token, and one first token is a single letter that the
    other starts with. Only the initial form is lenient - 'daniel' never matches 'danielle'."""
    ta, tb = a.split(), b.split()
    if len(ta) < 2 or len(tb) < 2 or ta[-1] != tb[-1]:
        return False
    fa, fb = ta[0], tb[0]
    if fa == fb:
        return True
    if len(fa) == 1:
        return fb.startswith(fa)
    if len(fb) == 1:
        return fa.startswith(fb)
    return False


def name_equal(a_norm: str, b_norm: str) -> bool:
    return a_norm == b_norm or _initial_compatible(a_norm, b_norm)


def _field_key(x: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(x or "").casefold())


def _num(x: Any) -> Optional[float]:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        t = x.strip().replace(",", "").lstrip("$£€")
        if t.endswith("%"):
            t = t[:-1]
        try:
            return float(t)
        except ValueError:
            return None
    return None


_DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?")


def _transform(v: Any, tf: Optional[str]) -> Any:
    if not tf or v in (None, ""):
        return v
    s = str(v)
    m = _DATE.match(s)
    if not m:
        return None
    if tf == "year":
        return s[:4]
    if tf == "month":
        return s[:7] if len(s) >= 7 else None
    if tf == "quarter":
        if len(s) < 7:
            return None
        return f"{s[:4]}-Q{(int(s[5:7]) - 1) // 3 + 1}"
    return v


# ── spec parsing ────────────────────────────────────────────────────────────────────────────

def _as_list(x: Any) -> List[Any]:
    if x is None:
        return []
    return list(x) if isinstance(x, (list, tuple)) else [x]


def _split_field(name: str) -> Tuple[str, Optional[str]]:
    name = str(name)
    if "." in name:
        base, _, tf = name.rpartition(".")
        if tf.lower() in TRANSFORMS and base:
            return base, tf.lower()
    return name, None


def _parse_where(where: Any) -> List[Dict[str, Any]]:
    out = []
    if isinstance(where, dict):
        where = [{"field": k, "op": "in" if isinstance(v, list) else "=", "value": v}
                 for k, v in where.items()]
    for w in _as_list(where):
        if isinstance(w, (list, tuple)) and len(w) == 3:
            w = {"field": w[0], "op": w[1], "value": w[2]}
        if not isinstance(w, dict) or not w.get("field"):
            raise QueryError(f"a where filter needs {{field, op, value}}; got {w!r}")
        op = str(w.get("op") or "=").lower()
        if op == "==":
            op = "="
        if op not in OPS:
            raise QueryError(f"unknown op {op!r}; use one of {', '.join(OPS)}")
        val = w.get("value")
        if op in ("in",) and not isinstance(val, (list, tuple)):
            val = [val]
        if op == "between" and not (isinstance(val, (list, tuple)) and len(val) == 2):
            raise QueryError("between takes value [low, high]")
        if op not in ("exists", "missing") and val is None:
            raise QueryError(f"filter on {w['field']!r} ({op}) needs a value")
        out.append({"field": str(w["field"]), "op": op, "value": val})
    return out


def _parse_agg(aggs: Any) -> List[Dict[str, Any]]:
    out = []
    for a in _as_list(aggs):
        if isinstance(a, dict):
            fn, fld, alias = str(a.get("fn", "")).lower(), a.get("field"), a.get("as")
        else:
            s = str(a)
            fn, _, fld = s.partition(":")
            fn, fld, alias = fn.strip().lower(), (fld.strip() or None), None
        if fn not in AGG_FNS:
            raise QueryError(f"unknown aggregate {fn!r}; use one of {', '.join(AGG_FNS)}")
        if fn != "count" and not fld:
            raise QueryError(f"{fn} needs a field, e.g. '{fn}:<field>'")
        out.append({"fn": fn, "field": fld, "as": alias or (fn if fn == "count" else
                                                           f"{fn}_{_field_key(fld)}")})
    return out


def _parse_join(joins: Any) -> List[Dict[str, Any]]:
    out = []
    for j in _as_list(joins):
        if not isinstance(j, dict) or not j.get("on") or not j.get("as"):
            raise QueryError("a join needs {on: <field>, path: [<rel>, ...], as: <name>}")
        path = [str(p) for p in _as_list(j.get("path"))]
        if isinstance(j.get("path"), str):
            path = [p.strip() for p in re.split(r"[>,]", j["path"]) if p.strip()]
        out.append({"on": str(j["on"]), "type": j.get("type"), "path": path, "as": str(j["as"])})
    return out


# ── the generic engine over a list of row dicts ─────────────────────────────────────────────

class _Rows:
    """Rows are dicts column -> value, each with a `_cite` entry. Column lookup is by exact label,
    then by letters-and-digits key (so 'source_banker' finds 'Source Banker')."""

    def __init__(self, rows: List[Dict[str, Any]], columns: Sequence[str]):
        self.rows, self.columns = rows, list(columns)
        self.base_rows: Optional[List[Dict[str, Any]]] = None      # rows before any filter
        self._keys = {_field_key(c): c for c in columns}

    def col(self, name: str) -> Optional[str]:
        base, _ = _split_field(name)
        if base in self.columns:
            return base
        c = self._keys.get(_field_key(base))
        if c:
            return c
        low = base.casefold()
        for x in self.columns:
            if x.casefold() == low:
                return x
        return None

    def need(self, name: str) -> str:
        c = self.col(name)
        if c is None:
            cols = ", ".join(self.columns[:40])
            raise QueryError(f"no field {name!r} here; fields: {cols}")
        return c


_PLAIN_NUM = re.compile(r"\s*[-+$£€]?\s*[\d,]*\.?\d+\s*%?\s*")


def _plain_number(x: Any) -> Optional[float]:
    """A number-typed cell, or a string that is nothing but a number (not a date, not 'Q3')."""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        return _plain_str(x)
    return None


@functools.lru_cache(maxsize=100000)
def _plain_str(x: str) -> Optional[float]:
    return _num(x) if _PLAIN_NUM.fullmatch(x) else None


def _cmp_values(cell: Any, op: str, want: Any, tf: Optional[str]) -> bool:
    v = _transform(cell, tf)
    if op == "exists":
        return v not in (None, "")
    if op == "missing":
        return v in (None, "")
    if v in (None, ""):
        return op in ("!=", "not_contains")
    if op in ("=", "is", "!=", "in"):
        hit = False
        for w in (want if op == "in" else [want]):
            nv, nw = _plain_number(v), _plain_number(w)
            if nv is not None and nw is not None:
                hit = nv == nw
            elif op == "is":
                hit = str(v).casefold().strip() == str(w).casefold().strip()
            else:
                hit = name_equal(norm(v), norm(w))
            if hit:
                break
        return (not hit) if op == "!=" else hit
    if op in ("contains", "not_contains"):
        has = norm(want) in norm(v)
        return has if op == "contains" else not has
    if op in (">", ">=", "<", "<=", "between"):
        out = True
        nv = _plain_number(v)
        for i, b in enumerate(want if op == "between" else [want]):
            this = op if op != "between" else (">=" if i == 0 else "<=")
            nb = _plain_number(b)
            if nv is not None and nb is not None:
                a1, b1 = nv, nb
            else:
                a1, b1 = str(v), str(b)
                if _DATE.match(b1) and len(b1) < len(a1) and this in (">", "<", "<="):
                    a1 = a1[:len(b1)]       # '2024' bounds a whole year: '2024-12-31' <= '2024'
            out = out and {">": a1 > b1, ">=": a1 >= b1, "<": a1 < b1, "<=": a1 <= b1}[this]
        return out
    raise QueryError(f"op {op!r} not applicable")


def _initial_ambiguity(query: Any, matched: Dict[str, int], column: List[Any]) -> Optional[str]:
    """'D. Joett' fits Daniel and Danielle. When a spelling that matched is only an initial and the
    column also holds another full first name with that initial, say so - the caller decides."""
    qn = norm(query).split()
    if len(qn) < 2:
        return None
    initial_spellings = [m for m in matched if len(norm(m).split()) >= 2 and len(norm(m).split()[0]) == 1
                         and norm(m).split()[-1] == qn[-1]]
    if not initial_spellings:
        return None
    others = {norm(v).split()[0] for v in set(str(x) for x in column if x)
              if len(norm(v).split()) >= 2 and norm(v).split()[-1] == qn[-1]
              and len(norm(v).split()[0]) > 1 and norm(v).split()[0] != qn[0]
              and norm(v).split()[0].startswith(initial_spellings[0] and norm(initial_spellings[0]).split()[0])}
    if not others:
        return None
    return (f"{', '.join(sorted(initial_spellings))} matched {query!r} by initial only; the same column also "
            f"has {', '.join(sorted(o.title() + ' ' + qn[-1].title() for o in others))}")


def _apply_where(rs: _Rows, where: List[Dict[str, Any]], resolved: List[Dict[str, Any]],
                 warnings: List[str]) -> None:
    for w in where:
        col = rs.need(w["field"])
        all_rows = list(rs.rows)
        _, tf = _split_field(w["field"])
        seen: Dict[str, int] = {}
        keep = []
        for r in rs.rows:
            if _cmp_values(r.get(col), w["op"], w["value"], tf):
                keep.append(r)
                if w["op"] in ("=", "in", "contains") and r.get(col) not in (None, ""):
                    k = str(_transform(r.get(col), tf))
                    seen[k] = seen.get(k, 0) + 1
        if w["op"] in ("=", "in") and seen:
            for q in (w["value"] if w["op"] == "in" else [w["value"]]):
                warn = _initial_ambiguity(q, seen, [r.get(col) for r in all_rows])
                if warn:
                    warnings.append(warn)
        rs.rows = keep
        info = {"field": col + (f".{tf}" if tf else ""), "op": w["op"], "value": w["value"],
                "kept": len(keep)}
        if seen and (w["op"] in ("=", "in") or len(seen) <= 12):
            top = sorted(seen.items(), key=lambda kv: -kv[1])[:12]
            info["matched_as"] = {k: n for k, n in top}
            if len(seen) > 12:
                info["matched_as_more"] = len(seen) - 12
        resolved.append(info)


def _canon_map(values: Iterable[Any]) -> Dict[str, str]:
    """{spelling -> the one label it is grouped under}. Spellings that normalise equal ('Dranow,
    Thomas' / 'Thomas Dranow') group together; an initial form ('D. Joett') joins a full name only
    when EXACTLY ONE full name in the column fits it ('Daniel Joett' and 'Danielle Joett' both fit:
    it stays on its own). The label is the commonest 'First Last' spelling."""
    counts: Dict[str, int] = {}
    for v in values:
        if isinstance(v, str) and v.strip():
            counts[v] = counts.get(v, 0) + 1
    by_norm: Dict[str, List[str]] = {}
    for v in counts:
        by_norm.setdefault(norm(v), []).append(v)

    def label(spellings: List[str]) -> str:
        best = sorted(spellings, key=lambda x: ("," in x, -counts[x], x))[0]
        if best.count(",") == 1:                       # "Seasard, Anika" is read as "Anika Seasard"
            a, b = (x.strip() for x in best.split(","))
            if norm(best) == norm(f"{b} {a}"):
                return f"{b} {a}"
        return best
    fulls = {n: label(sp) for n, sp in by_norm.items()}
    out: Dict[str, str] = {}
    for n, sp in by_norm.items():
        tgt = n
        toks = n.split()
        if len(toks) >= 2 and len(toks[0]) == 1:
            fits = [m for m in by_norm if m != n and len(m.split()) >= 2 and len(m.split()[0]) > 1
                    and m.split()[-1] == toks[-1] and m.split()[0].startswith(toks[0])]
            if len(fits) == 1:
                tgt = fits[0]
        for x in sp:
            out[x] = fulls[tgt]
    return out


def _group_and_agg(rs: _Rows, group_by: List[str], aggs: List[Dict[str, Any]], sort: List[str],
                   limit: int) -> Dict[str, Any]:
    gcols = []
    for g in group_by:
        c = rs.need(g)
        gcols.append((g, c, _split_field(g)[1]))
    acols = [(a, rs.need(a["field"]) if a["field"] else None) for a in aggs] or []
    if not aggs:
        aggs = [{"fn": "count", "field": None, "as": "count"}]
        acols = [(aggs[0], None)]
    groups: Dict[Tuple, Dict[str, Any]] = {}
    canon: Dict[str, Dict[str, str]] = {}
    merged: Dict[Tuple[str, str], set] = {}
    for _, c, tf in gcols:        # spellings are mapped over the WHOLE column, not only the matches
        if not tf:
            canon[c] = _canon_map(r.get(c) for r in (rs.base_rows or rs.rows))
    for a, c in acols:
        if c and a["fn"] in ("distinct", "count_distinct") and c not in canon:
            canon[c] = _canon_map(r.get(c) for r in (rs.base_rows or rs.rows))
    for r in rs.rows:
        key_parts = []
        for _, c, tf in gcols:
            v = _transform(r.get(c), tf)
            if isinstance(v, str) and c in canon and v in canon[c]:
                if canon[c][v] != v:
                    merged.setdefault((c, canon[c][v]), set()).add(v)
                v = canon[c][v]
            key_parts.append(v if v not in (None, "") else None)
        # a multi-valued cell (list) groups under each member
        combos = [()]
        for v in key_parts:
            vs = v if isinstance(v, list) else [v]
            combos = [c + (x if not isinstance(x, (dict, list)) else json.dumps(x),) for c in combos for x in vs]
        for key in combos:
            g = groups.get(key)
            if g is None:
                g = groups[key] = {"_n": 0, "_cites": [], "_acc": [dict() for _ in acols], "_rids": set()}
            rid = r.get("_rid")
            if rid is not None:             # a join can reach one row several times: it counts once
                if rid in g["_rids"]:
                    continue
                g["_rids"].add(rid)
            g["_n"] += 1
            if len(g["_cites"]) < CITES_PER_GROUP and r.get("_cite"):
                g["_cites"].append(r["_cite"])
            for i, (a, c) in enumerate(acols):
                acc = g["_acc"][i]
                fn = a["fn"]
                if fn == "count":
                    continue
                v = r.get(c)
                if v in (None, ""):
                    continue
                if fn in ("distinct", "count_distinct"):
                    for x in (v if isinstance(v, list) else [v]):
                        x = canon.get(c, {}).get(x, x) if isinstance(x, str) else x
                        acc.setdefault("set", {}).setdefault(str(x), 0)
                        acc["set"][str(x)] += 1
                else:
                    n = _num(v)
                    if n is None:
                        acc["nonnum"] = acc.get("nonnum", 0) + 1
                        continue
                    acc["n"] = acc.get("n", 0) + 1
                    acc["sum"] = acc.get("sum", 0.0) + n
                    acc["min"] = n if "min" not in acc else min(acc["min"], n)
                    acc["max"] = n if "max" not in acc else max(acc["max"], n)
    if not groups and not gcols:
        groups[()] = {"_n": 0, "_cites": [], "_acc": [dict() for _ in acols], "_rids": set()}
    out = []
    warnings = []
    for key, g in groups.items():
        row: Dict[str, Any] = {}
        for (name, _, _), v in zip(gcols, key):
            row[name] = v
        for (a, c), acc in zip(acols, g["_acc"]):
            fn = a["fn"]
            if fn == "count":
                row[a["as"]] = g["_n"]
            elif fn == "count_distinct":
                row[a["as"]] = len(acc.get("set", {}))
            elif fn == "distinct":
                items = sorted(acc.get("set", {}).items(), key=lambda kv: (-kv[1], kv[0]))
                row[a["as"]] = [k for k, _ in items[:MAX_DISTINCT]]
                if len(items) > MAX_DISTINCT:
                    row[a["as"] + "_more"] = len(items) - MAX_DISTINCT
            else:
                n = acc.get("n", 0)
                if acc.get("nonnum"):
                    warnings.append(f"{a['as']}: {acc['nonnum']} non-numeric value(s) skipped")
                row[a["as"]] = (None if not n else
                                {"sum": acc["sum"], "min": acc["min"], "max": acc["max"],
                                 "avg": acc["sum"] / n}[fn])
                if isinstance(row[a["as"]], float) and row[a["as"]] == int(row[a["as"]]) and fn != "avg":
                    row[a["as"]] = int(row[a["as"]])
        row["n_rows"] = g["_n"]
        sp = [sorted(merged[(c, key[i])]) for i, (_, c, tf) in enumerate(gcols)
              if (c, key[i]) in merged]
        if sp:
            row["also_spelled"] = [x for part in sp for x in part]
        row["cite"] = g["_cites"]
        out.append(row)
    if not sort:
        sort = ["-" + (aggs[0]["as"] if aggs else "count")] if gcols else []
    _sort_rows(out, sort)
    total = len(out)
    return {"rows": out[:limit], "total": total, "truncated": total > limit,
            "warnings": sorted(set(warnings))}


def _sort_rows(rows: List[Dict[str, Any]], sort: List[str]) -> None:
    for s in reversed(sort):
        desc = s.startswith("-")
        key = s.lstrip("+-")
        k = key if any(key in r for r in rows[:50]) else None
        if k is None:
            for r in rows[:50]:
                for c in r:
                    if _field_key(c) == _field_key(key):
                        k = c
                        break
                if k:
                    break
        if k is None:
            raise QueryError(f"cannot sort by {key!r}")

        def keyf(r, k=k):
            v = r.get(k)
            if isinstance(v, list):
                v = len(v)
            n = _num(v)
            return (0, n, "") if n is not None and not isinstance(v, str) else (
                (1, 0.0, str(v).casefold()) if v is not None else (2, 0.0, ""))
        rows.sort(key=keyf, reverse=desc)
        if desc:      # None last even when descending
            rows.sort(key=lambda r, k=k: r.get(k) is None)


# ── joins along typed links ─────────────────────────────────────────────────────────────────

class _Graph:
    """Entities by normalised name and relations, read once per call (only when a join is asked)."""

    def __init__(self, conn):
        from .display import display_name
        self.by_name: Dict[str, List[Tuple[str, str]]] = {}
        self.name_of: Dict[str, str] = {}
        self.type_of: Dict[str, str] = {}
        self.out: Dict[Tuple[str, str], List[str]] = {}
        self.inn: Dict[Tuple[str, str], List[str]] = {}
        for eid, et, nk, props in conn.execute(
                "SELECT entity_id, entity_type, natural_key, properties FROM entity WHERE demoted = 0"):
            try:
                p = json.loads(props or "{}")
            except ValueError:
                p = {}
            nm = display_name({"entity_id": eid, "entity_type": et, "natural_key": nk, "properties": p})
            self.name_of[eid], self.type_of[eid] = nm, et
            self.by_name.setdefault(norm(nm), []).append((eid, et))
        for rk, f, t in conn.execute(
                "SELECT rel_key, from_entity_id, to_entity_id FROM relationship WHERE demoted = 0"):
            self.out.setdefault((f, rk), []).append(t)
            self.inn.setdefault((t, rk), []).append(f)
        self._last: Dict[str, List[Tuple[str, str]]] = {}
        for n in self.by_name:
            toks = n.split()
            if toks:
                self._last.setdefault(toks[-1], []).append((n, ""))

    def candidates(self, value: str, etype: Optional[str]) -> List[str]:
        """Entities this cell could name: the exact (normalised) name first, plus the spellings an
        initial allows ('P. Juock' ~ 'Pavel Juock')."""
        n = norm(value)
        ids = [e for e, t in self.by_name.get(n, []) if not etype or t == etype]
        toks = n.split()
        if len(toks) >= 2:
            for nm, _ in self._last.get(toks[-1], []):
                if nm != n and _initial_compatible(n, nm):
                    ids += [e for e, t in self.by_name[nm] if not etype or t == etype]
        return list(dict.fromkeys(ids))

    def walk(self, ids: List[str], path: List[str]) -> List[str]:
        cur = ids
        for hop in path:
            rev = hop.startswith("^")
            rk = hop.lstrip("^")
            nxt: List[str] = []
            for e in cur:
                nxt += (self.inn if rev else self.out).get((e, rk), [])
            cur = list(dict.fromkeys(nxt))
        return cur


def _scalar(conn, sql: str, default: Any = 0) -> Any:
    try:
        row = conn.execute(sql).fetchone()
        return default if row is None or row[0] is None else row[0]
    except sqlite3.Error:
        return default


def _graph_sig(conn) -> Tuple:
    """What the entity/relationship read depends on: the log's head and rewrites, how far the
    projection has caught up, and the size/demotions of the two projected tables (a few ms)."""
    ent = tuple(conn.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(SUM(demoted), 0) "
                             "FROM entity").fetchone())
    rel = tuple(conn.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(SUM(demoted), 0) "
                             "FROM relationship").fetchone())
    return (_scalar(conn, "SELECT COALESCE(MAX(event_id), 0) FROM event_log"),
            _scalar(conn, "SELECT n FROM log_rewrites WHERE id = 1"),
            _scalar(conn, "SELECT last_projected_event_id FROM projection_state WHERE id = 1"), ent, rel)


def _cached(store, name: str, sig: Any, build):
    """`build()` once per `sig`, kept on the store (one slot per `name`)."""
    box = getattr(store, "_cg_query_cache", None)
    if box is None:
        box = {}
        try:
            store._cg_query_cache = box
        except Exception:  # noqa: BLE001 - a store that refuses attributes just does not cache
            return build()
    hit = box.get(name)
    if hit is not None and hit[0] == sig:
        return hit[1]
    val = build()
    box[name] = (sig, val)
    return val


def _apply_joins(store, conn, rs: _Rows, joins: List[Dict[str, Any]], warnings: List[str]
                 ) -> List[Dict[str, Any]]:
    """Add each join's column. A row that reaches several values becomes several rows sharing one
    `_rid`; the report says how many did, so no count or sum is read off the joined rows blindly."""
    fan: List[Dict[str, Any]] = []
    if not joins:
        return fan
    g = _cached(store, "graph", _graph_sig(conn), lambda: _Graph(conn))
    rel_keys = {k for (_, k) in g.out} | {k for (_, k) in g.inn}
    for j in joins:
        col = rs.need(j["on"])
        for hop in j["path"]:
            if hop.lstrip("^") not in rel_keys:
                raise QueryError(f"join: no relation {hop.lstrip('^')!r} in this memory; "
                                 f"relations: {', '.join(sorted(rel_keys))}")
        cache: Dict[str, List[str]] = {}
        new_rows, unresolved = [], set()
        base_rids = {r.get("_rid") for r in rs.rows}
        fanned = set()
        for r in rs.rows:
            v = r.get(col)
            if v in (None, ""):
                new_rows.append({**r, j["as"]: None})
                continue
            if v not in cache:
                cands = g.candidates(str(v), j.get("type"))
                reached = [(c, g.walk([c], j["path"]) if j["path"] else [c]) for c in cands]
                with_hits = [x for x in reached if x[1]]
                # exactly one entity may stand behind the cell; two that both lead somewhere (or,
                # with no path, two that fit the spelling and none spelt out in full) is a guess
                if len(with_hits) > 1 and not j["path"]:
                    exact = [x for x in with_hits if norm(g.name_of[x[0]]) == norm(v)]
                    with_hits = exact[:1] if len(exact) == 1 else with_hits
                chosen = with_hits if len(with_hits) == 1 else []
                names = list(dict.fromkeys(g.name_of[t] for _, ts in chosen for t in ts))
                cache[v] = names
                if not names:
                    unresolved.add(str(v))
            names = cache[v]
            if not names:
                new_rows.append({**r, j["as"]: None})
            else:
                for nm in names:
                    new_rows.append({**r, j["as"]: nm})
                if len(names) > 1:
                    fanned.add(r.get("_rid"))
            if len(new_rows) > MAX_JOIN_ROWS:
                raise QueryError("join expands too many rows; filter first")
        rs.rows = new_rows
        if fanned:
            fan.append({"join": j["as"], "base_rows": len(base_rids), "joined_rows": len(new_rows),
                        "fanned_rows": len(fanned)})
        if j["as"] not in rs.columns:
            rs.columns.append(j["as"])
            rs._keys[_field_key(j["as"])] = j["as"]
        if unresolved:
            warnings.append(f"join {j['as']}: {len(unresolved)} value(s) of {col!r} did not resolve to "
                            f"one {j.get('type') or 'entity'} with that path (e.g. "
                            f"{', '.join(sorted(unresolved)[:3])}) - their {j['as']} is null")
    return fan


# ── sources ─────────────────────────────────────────────────────────────────────────────────

@contextmanager
def _read_conn(store):
    """A read-only handle on the memory's database. NO DDL and no write lock: the tool only reads
    what already exists (a memory without the record tables simply has no records). A store that
    lives in memory shares its one connection, under its lock."""
    from .tabular.service import plain_conn
    with plain_conn(store) as conn:
        yield conn


def _has(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def _has_col(conn, table: str, col: str) -> bool:
    """A read-only handle on a memory whose projection predates the column reads it as NULL."""
    return any(r[1] == col for r in conn.execute(f"PRAGMA table_info({table})"))


class _FamilyResolver:
    """Document families for the record reads, from the CACHED family snapshot (it is keyed on the
    log's signature, so a read after the first costs nothing). The observation resolver recomputes
    a fresh snapshot per call - right while a projection is being built, wasteful for a read."""

    def __init__(self, store):
        from .families import fold as FF
        self._snap = FF.families(store)

    def family(self, doc_id):
        fid = (self._snap.get("of") or {}).get(doc_id)
        return (fid, (self._snap.get("rank") or {}).get(doc_id, 0)) if fid else None


def _records_sig(conn) -> Tuple:
    """Changes whenever the standing records can have: any new event (a re-ingest with the same
    row count included), an in-place rewrite, or a different set/size of filed documents."""
    docs = tuple(conn.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(SUM(n), 0) "
                              "FROM table_record_doc").fetchone())
    return (_scalar(conn, "SELECT COALESCE(MAX(event_id), 0) FROM event_log"),
            _scalar(conn, "SELECT n FROM log_rewrites WHERE id = 1"), docs)


def _record_tables(store, conn) -> List[Dict[str, Any]]:
    return _cached(store, "tables", _records_sig(conn), lambda: _record_tables_scan(conn))


def _contested(store, conn) -> Tuple[set, set]:
    from .tabular import records as R
    return _cached(store, "contested", _records_sig(conn), lambda: R.contested(conn))


def _record_tables_scan(conn) -> List[Dict[str, Any]]:
    cat = "LEFT JOIN table_catalog c ON c.sql_name = r.sql_name " if _has(conn, "table_catalog") else ""
    rows = conn.execute(
        f"SELECT r.sql_name, COUNT(*) n, MIN(r.doc_id) doc, {'c.title, c.columns' if cat else 'NULL, NULL'} "
        f"FROM table_record r {cat}GROUP BY r.sql_name ORDER BY n DESC").fetchall()
    out = []
    for sql_name, n, doc, title, cols in rows:
        try:
            labels = [c.get("label") or c.get("name") for c in json.loads(cols or "[]")]
        except ValueError:
            labels = []
        spell: Dict[str, List[str]] = {}
        for l in labels:                     # every spelling of a field, keyed by its letters-and-digits form
            spell.setdefault(_field_key(l), []).append(l)
        for (fj,) in conn.execute("SELECT fields FROM table_record WHERE sql_name = ? LIMIT 40", (sql_name,)):
            try:
                keys = list(json.loads(fj))
            except ValueError:
                continue
            for k in keys:          # a memory without a catalogue row still names its fields
                fk = _field_key(k)
                if fk not in spell:
                    labels.append(k)
                if k not in spell.setdefault(fk, []):
                    spell[fk].append(k)
        out.append({"sql_name": sql_name, "rows": n, "doc": doc, "title": title or sql_name,
                    "labels": labels, "spell": spell})
    return out


def _pick_tables(tables: List[Dict[str, Any]], spec: Dict[str, Any], referenced: List[str]
                 ) -> List[Dict[str, Any]]:
    frag = spec.get("table")
    pool = tables
    if frag:
        fr = [norm(f) for f in _as_list(frag)]
        pool = [t for t in tables if any(f in norm(t["sql_name"]) or f in norm(t["title"]) or
                                        f in norm(t["doc"]) for f in fr)]
        if not pool:
            raise QueryError(f"no table matches {frag!r}; tables: " +
                             "; ".join(f"{t['sql_name']} ({t['title']})" for t in tables[:12]))
    if referenced:
        need = [_field_key(f) for f in referenced]
        ok = [t for t in pool if all(n in {_field_key(l) for l in t["labels"]} for n in need)]
        if not ok:
            raise QueryError(
                f"no table has all of {referenced}; tables: " +
                "; ".join(f"{t['sql_name']}[{', '.join(t['labels'][:14])}]" for t in pool[:8]))
        pool = ok
    return pool


def _prefilter_token(op: str, v: Any) -> Optional[str]:
    """A lowercase ASCII word that EVERY cell this filter can accept contains - or None, and the
    row is then read and tested exactly. The SQL prefilter must be a strict superset of the exact
    test, so a token is used only when it is certainly spelt out in the raw cell text:

      * words come from `norm(value)` (letters and digits only, "&" read as "and"), and the word
        "and" itself never is one: "R&D", "AT&T", "Smith and Jones" / "Smith & Jones" are cells that
        spell it differently;
      * for = / is / in the match may be an initial form ("P. Juock" ~ "Pavel Juock"), which keeps
        only the LAST word, so that is the only candidate - and a short surname ("Wu") has no token;
      * for contains any word of three or more characters will do (the longest);
      * a number is compared as a number ("1,000" = 1000.0), so no text token."""
    if _plain_number(v) is not None or not isinstance(v, str):
        return None
    toks = norm(v).split()
    if not toks:
        return None
    if op == "contains":
        long_ = [t for t in toks if len(t) >= 3 and t != "and"]
        return max(long_, key=len) if long_ else None
    last = toks[-1]
    return last if len(last) >= 3 and last != "and" else None


def _prefilters(where: List[Dict[str, Any]], spell_by_key: Dict[str, List[str]],
                have_key: Dict[str, bool]) -> List[Dict[str, Any]]:
    out = []
    for w in where:
        if w["op"] not in ("=", "is", "in", "contains") or _split_field(w["field"])[1]:
            continue
        fk = _field_key(w["field"])
        if fk not in spell_by_key:
            continue
        vals = w["value"] if w["op"] == "in" else [w["value"]]
        toks = [_prefilter_token(w["op"], v) for v in vals]
        if toks and all(toks):
            out.append({"field_any_token": spell_by_key[fk], "tokens": toks})
    return out


def _records_rows(store, conn, spec, where, group_by, aggs, select, joins, sort, warnings
                  ) -> Tuple[_Rows, Dict[str, Any]]:
    from .tabular import records as R
    if not R._has_table(conn):
        raise QueryError(_NO_RECORDS)
    tables = _record_tables(store, conn)
    if not tables:
        raise QueryError(_NO_RECORDS)
    join_as = {j["as"] for j in joins}
    referenced = []
    for f in [w["field"] for w in where] + list(group_by) + [a["field"] for a in aggs if a["field"]] + \
            list(select) + [j["on"] for j in joins]:
        base = _split_field(f)[0]
        if base not in join_as and base not in referenced and not base.startswith("_"):
            referenced.append(base)
    picked = _pick_tables(tables, spec, referenced)
    names = [t["sql_name"] for t in picked]
    filters: List[Dict[str, Any]] = [{"sql_names": names}]
    canon_label: Dict[str, str] = {}               # letters-and-digits key -> the label rows are keyed by
    spell_by_key: Dict[str, List[str]] = {}
    for t in picked:
        for l in t["labels"]:
            canon_label.setdefault(_field_key(l), l)
        for fk, sp in t["spell"].items():
            for x in sp:
                if x not in spell_by_key.setdefault(fk, []):
                    spell_by_key[fk].append(x)
    filters += _prefilters(where, spell_by_key, {})
    old = bool(spec.get("include_superseded"))          # earlier exports too: "who moved between lists"
    try:
        rows = R._select(store, conn, filters, old, not old, resolver=_FamilyResolver(store),
                         cols="r.fields, r.cell, r.sheet, r.src_row", cap=MAX_GROUPS_SCAN,
                         contested=None if old else _contested(store, conn))
    except R.TooManyRows as e:
        raise QueryError(f"this reads more than {e.cap} rows; narrow it - add table=<fragment> or a "
                         "where filter (name, status, date range) so fewer rows are scanned") from None
    out, cols = [], ["_doc"]
    seen = {"_doc"}
    for t in picked:                      # the tables' own columns, so an empty result still has them
        for l in t["labels"]:
            if l not in seen:
                seen.add(l)
                cols.append(l)
    kmap: Dict[str, str] = {}
    same: set = set()                     # keys already known to be their own canonical label
    loads = json.loads
    for r in rows:
        try:
            f = loads(r["fields"])
        except ValueError:
            continue
        if same.issuperset(f):
            row = f
        else:
            row = {}
            for k, v in f.items():
                ck = kmap.get(k)
                if ck is None:            # one label per field, whatever each table spelt it as
                    fk = _field_key(k)
                    ck = kmap[k] = canon_label.setdefault(fk, k)
                    if ck not in seen:
                        seen.add(ck)
                        cols.append(ck)
                    if ck == k:
                        same.add(k)
                row.setdefault(ck, v)
        row.setdefault("_doc", r["doc_id"])
        row["_cite"] = {"doc": r["doc_id"], "where": r["cell"] or (f"{r['sheet']}!row {r['src_row']}"
                                                                    if r["sheet"] else None)}
        out.append(row)
    meta = {"tables": [{"table": t["sql_name"], "title": t["title"]} for t in picked],
            "records": len(out)}
    if len(picked) > 1:
        warnings.append("several tables have these fields; rows from all are included "
                        "(pass table=<fragment> to pick one)")
    return _Rows(out, cols), meta


_NO_RECORDS = ("this memory has no table records (spreadsheet rows are not filed as records here), so "
               "there is nothing to count or sum exactly; use search for what the documents say - the "
               "relations, observations and documents sources still work")


def _obs_rows(store, conn, spec, where) -> Tuple[_Rows, Dict[str, Any]]:
    from .display import display_name
    include_old = bool(spec.get("include_superseded"))
    if not _has(conn, "observation"):
        return _Rows([], ["subject", "measure", "period", "basis", "value", "value_base", "unit", "doc",
                          "cell", "quote"]), {"observations": 0}
    sql = ("SELECT o.obs_id, o.subject_id, o.measure, o.period, o.basis, o.value, o.unit, o.scale, "
           "o.currency, o.doc_id, o.cell, o.quote, o.doc_as_of, o.superseded_by, o.measure_label, "
           "o.document_version_id, o.extractor, " + ("o.part " if _has_col(conn, "observation", "part")
                                                      else "NULL ") +
           "FROM observation o" + ("" if include_old else " WHERE o.superseded_by IS NULL")
           + f" LIMIT {MAX_GROUPS_SCAN + 1}")
    rows = conn.execute(sql).fetchall()
    if len(rows) > MAX_GROUPS_SCAN:
        raise QueryError(f"this reads more than {MAX_GROUPS_SCAN} observations; narrow it")
    ents = {}
    ids = list({r[1] for r in rows})
    for i in range(0, len(ids), 800):
        part = ids[i:i + 800]
        for eid, et, nk, props in conn.execute(
                "SELECT entity_id, entity_type, natural_key, properties FROM entity WHERE entity_id IN "
                f"({','.join('?' * len(part))})", part):
            try:
                p = json.loads(props or "{}")
            except ValueError:
                p = {}
            ents[eid] = (display_name({"entity_id": eid, "entity_type": et, "natural_key": nk,
                                       "properties": p}), et)
    # a slot's comparable values: its live READINGS (observations/store.readings) — the sibling
    # lines of one source (`part`s) are one reading, never a conflict among themselves
    from .observations.store import reading_values
    live: Dict[Tuple, List[Dict[str, Any]]] = {}
    for r in rows:
        if r[13] is None:
            live.setdefault((r[1], r[2], r[3], r[4]), []).append(
                {"value": r[5], "doc_id": r[9], "document_version_id": r[15], "extractor": r[16],
                 "part": r[17], "measure": r[2]})
    slot_vals: Dict[Tuple, set] = {k: reading_values(v) for k, v in live.items()}
    klass = _slot_classes(store, [k for k, v in slot_vals.items() if len(v) > 1])
    cols = ["subject", "subject_type", "measure", "period", "basis", "value", "value_base", "unit",
            "scale", "currency", "doc", "cell", "quote", "as_of", "superseded", "conflict",
            "conflict_class", "stands", "part"]
    mult = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
    out = []
    for (obs_id, sid, measure, period, basis, value, unit, scale, cur, doc, cell, quote, as_of,
         sup, _ml, _vid, _ex, part) in rows:
        nm, et = ents.get(sid, (sid, None))
        try:
            vb = value * float(scale) if scale not in (None, "") and _num(scale) is not None else \
                value * mult.get(str(scale).casefold(), 1.0)
        except (TypeError, ValueError):
            vb = value
        out.append({"subject": nm, "subject_type": et, "measure": measure, "period": period,
                    "basis": basis, "value": value, "value_base": vb, "unit": unit, "scale": scale,
                    "currency": cur, "doc": doc, "cell": cell, "quote": quote, "as_of": as_of,
                    "superseded": sup is not None, "part": part,
                    **_slot_flags(klass, (sid, measure, period, basis), obs_id, sup,
                                  len(slot_vals.get((sid, measure, period, basis), ())) > 1),
                    "_cite": {"doc": doc, "where": cell, "quote": (quote or None)}})
    return _Rows(out, cols), {"observations": len(out)}


def _slot_classes(store, slots: List[Tuple]) -> Dict[Tuple, Dict[str, Any]]:
    """K1: the classification of each slot holding two different live values (conflicts/
    records.py, memoised per slot) and a person's decision on it, if any. {} when it cannot be
    read: every such slot is then a plain conflict, as before."""
    if not slots:
        return {}
    try:
        from .conflicts import authority as AU, records as RC, service as CS
        from .docdates import fiscal as FI
        try:
            from . import server as S
            topo = S._topo()
        except Exception:  # noqa: BLE001
            topo = None
        st = AU.setting(store, topo)
        got = RC.classify_all(store, AU.DocInfo(store), st, FI.start_month(store))
        res = CS._resolutions(store)
    except Exception:  # noqa: BLE001 - a decoration: never fail the query on it
        return {}
    out = {}
    for slot in slots:
        hit = got.get(slot)
        if hit is None:
            continue
        k = dict(hit[1])
        r = res.get(RC.slot_id(slot))
        if r is not None:
            k["person"] = r.get("resolution")
            if r.get("resolution") != "reopen":
                gap = float(st.get("material_gap", AU.MATERIAL_GAP))
                vals = [{"obs_id": x["obs_id"], "value": x["value"]} for x in hit[0]]
                if RC.new_values(r, vals, gap):
                    k["person"] = None             # a value the decision never covered: open again
                    k["klass"] = "genuine"
        out[slot] = k
    return out


def _slot_flags(klass: Dict[Tuple, Dict[str, Any]], slot: Tuple, obs_id: str, sup, multi: bool
                ) -> Dict[str, Any]:
    """`conflict` is true only for a live row of a slot whose disagreement is GENUINE (or that a
    person reopened) and not decided by a person; `conflict_class` names the class; `stands` says
    whether this row is the slot's current value."""
    if sup is not None or not multi:
        return {"conflict": False, "conflict_class": None, "stands": sup is None}
    k = klass.get(slot)
    if k is None:
        return {"conflict": True, "conflict_class": None, "stands": None}
    person = k.get("person")
    genuine = k["klass"] == "genuine"
    mine = (k.get("rows") or {}).get(obs_id)
    if genuine:
        stands = None
    elif mine is None or mine["klass"] == "agree":
        stands = True                          # the value that stands (or one equal to it)
    else:
        # valid in its OWN scope (another perimeter, period or edition, or rounding) — or not
        stands = mine.get("klass_code") in ("perimeter", "rounding", "relative", "edition", "advisor_view")
    return {"conflict": (person == "reopen") or (genuine and person is None),
            "conflict_class": ("decided" if person not in (None, "reopen") else k["klass"]),
            "stands": stands}


def _relation_rows(store, conn, spec, where) -> Tuple[_Rows, Dict[str, Any]]:
    from .display import display_name
    sql = ("SELECT r.rel_key, r.properties, f.entity_id, f.entity_type, f.natural_key, f.properties, "
           "t.entity_id, t.entity_type, t.natural_key, t.properties FROM relationship r "
           "JOIN entity f ON f.entity_id = r.from_entity_id JOIN entity t ON t.entity_id = r.to_entity_id "
           "WHERE r.demoted = 0 AND f.demoted = 0 AND t.demoted = 0")
    args: List[Any] = []
    rel_filter = [w for w in where if _field_key(w["field"]) == "rel" and w["op"] in ("=", "is", "in")]
    if rel_filter:
        vals = [str(v) for v in (rel_filter[0]["value"] if rel_filter[0]["op"] == "in"
                                 else [rel_filter[0]["value"]])]
        sql += f" AND r.rel_key IN ({','.join('?' * len(vals))})"
        args += vals
    sql += f" LIMIT {MAX_GROUPS_SCAN + 1}"
    out, cols = [], ["rel", "from", "from_type", "to", "to_type"]
    seen = set(cols)

    def parse(p):
        try:
            return json.loads(p or "{}")
        except ValueError:
            return {}
    for rk, rp, fid, ft, fnk, fp, tid, tt, tnk, tp in conn.execute(sql, args):
        fpd, tpd, rpd = parse(fp), parse(tp), parse(rp)
        row = {"rel": rk, "from": display_name({"entity_id": fid, "entity_type": ft, "natural_key": fnk,
                                                "properties": fpd}), "from_type": ft,
               "to": display_name({"entity_id": tid, "entity_type": tt, "natural_key": tnk,
                                   "properties": tpd}), "to_type": tt,
               "_ids": (rk, fid, tid)}
        for pre, d in (("from.", fpd), ("to.", tpd), ("", rpd)):
            for k, v in d.items():
                if isinstance(v, (str, int, float)) and k != "name":
                    c = pre + k
                    row.setdefault(c, v)
                    if c not in seen:
                        seen.add(c)
                        cols.append(c)
        out.append(row)
    if len(out) > MAX_GROUPS_SCAN:
        raise QueryError(f"this reads more than {MAX_GROUPS_SCAN} relations; filter on rel=<type>")
    return _Rows(out, cols), {"relations": len(out)}


def _attach_relation_cites(conn, rows: List[Dict[str, Any]]) -> None:
    """Evidence (document + the exact words) for the rows that will be shown."""
    for r in rows:
        ids = r.pop("_ids", None)
        if not ids:
            continue
        ev = conn.execute(
            "SELECT a.doc_id, a.char_start, a.char_end, substr(d.text, a.char_start + 1, "
            "MIN(a.char_end - a.char_start, 240)) FROM assertion_evidence a "
            "LEFT JOIN document d ON d.doc_id = a.doc_id WHERE a.rel_key = ? AND a.from_entity_id = ? "
            "AND a.to_entity_id = ? LIMIT 2", ids).fetchall()
        r["_cite"] = [{"doc": d, "where": f"chars {a}-{b}" if a is not None else None, "quote": q}
                      for d, a, b, q in ev] or [{"doc": None, "where": "no evidence recorded for this edge "
                                                 "(it was set by hand or by a rule)", "quote": None}]


def _document_rows(store, spec) -> Tuple[_Rows, Dict[str, Any]]:
    from .doclayer import fold as F
    L = F.layer(store)
    cols = ["doc", "type", "as_of", "period", "period_from", "period_to", "latest", "family",
            "versions", "version_rank", "supersedes", "superseded_by", "covers", "records",
            "observations"]
    out = []
    old = bool(spec.get("include_superseded"))
    for did, n in L["nodes"].items():
        if not old and n.get("superseded_by"):        # an older version stands only when asked for
            continue
        asof = (n.get("as_of") or {}).get("day") or (n.get("as_of") or {}).get("month")
        per = n.get("period") or {}
        cites = n.get("cites") or {}
        out.append({"doc": did, "type": n.get("type"), "as_of": asof, "period": per.get("label"),
                    "period_from": per.get("from"), "period_to": per.get("to"),
                    "latest": bool(n.get("latest")), "family": n.get("family_id"),
                    "versions": n.get("version_count"), "version_rank": n.get("version_rank"),
                    "supersedes": ", ".join(n.get("supersedes") or []) or None,
                    "superseded_by": n.get("superseded_by"), "covers": n.get("covers"),
                    "records": cites.get("records"), "observations": cites.get("observations"),
                    "_cite": {"doc": did, "where": None}})
    return _Rows(out, cols), {"documents": len(out)}


# ── entry points ────────────────────────────────────────────────────────────────────────────

def _execute(store, conn, source, spec, where, joins, group_by, aggs, select, sort, limit, offset,
             warnings, resolved):
    if source == "records":
        rs, meta = _records_rows(store, conn, spec, where, group_by, aggs, select, joins, sort, warnings)
    elif source == "observations":
        rs, meta = _obs_rows(store, conn, spec, where)
    elif source == "relations":
        rs, meta = _relation_rows(store, conn, spec, where)
    else:
        rs, meta = _document_rows(store, spec)
    if joins:
        for i, r in enumerate(rs.rows):
            r["_rid"] = i                         # the row a joined row came from
    fan = _apply_joins(store, conn, rs, joins, warnings)
    rs.base_rows = list(rs.rows)
    _apply_where(rs, where, resolved, warnings)
    meta["matched"] = len(rs.rows)
    if fan:
        meta["fanout"] = fan
        fanned_as = {f["join"] for f in fan}
        grouped_by = [g for g in group_by if _split_field(g)[0] in fanned_as]
        if grouped_by:
            warnings.append(f"grouping by {', '.join(grouped_by)}: a row that reaches several values counts "
                            "once in each of their groups, so the groups overlap and may add up to more "
                            "than the total")
        else:
            warnings.append(f"join {', '.join(sorted(fanned_as))}: {fan[0]['fanned_rows']} row(s) reach "
                            "several values; counts and sums read each row once")
    if group_by or aggs:
        res = _group_and_agg(rs, group_by, aggs, sort, limit + offset)
        warnings += res.pop("warnings")
        rows = res["rows"][offset:]
        res["truncated"] = offset + len(rows) < res["total"]
        return res, rows, meta
    if sort:
        keymap = {s.lstrip("+-"): rs.need(s.lstrip("+-")) for s in sort}
        tmp = [dict(r) for r in rs.rows]
        for t in tmp:
            for k, c in keymap.items():
                t.setdefault(k, t.get(c))
        _sort_rows(tmp, sort)
        rs.rows = tmp
    total = len(rs.rows)
    if fan:
        meta["distinct_rows"] = len({r.get("_rid") for r in rs.rows})
    sel = [rs.need(s) for s in select] if select else [c for c in rs.columns if not c.startswith("_")]
    page = rs.rows[offset:offset + limit]
    if source == "relations":
        _attach_relation_cites(conn, page)
    rows = []
    for r in page:
        o = {c: r.get(c) for c in sel if r.get(c) is not None}
        o["cite"] = r.get("_cite")
        rows.append(o)
    return {"total": total, "truncated": offset + len(page) < total}, rows, meta


def run(store, spec: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.time()
    if not isinstance(spec, dict):
        raise QueryError("spec must be an object")
    unknown = set(spec) - {"source", "table", "where", "join", "group_by", "agg", "select", "sort",
                           "limit", "offset", "include_superseded"}
    if unknown:
        raise QueryError(f"unknown spec key(s) {sorted(unknown)}; keys: source, table, where, join, "
                         "group_by, agg, select, sort, limit, offset")
    source = str(spec.get("source") or "records").lower()
    if source not in SOURCES:
        raise QueryError(f"source must be one of {', '.join(SOURCES)}")
    where = _parse_where(spec.get("where"))
    joins = _parse_join(spec.get("join"))
    group_by = [str(g) for g in _as_list(spec.get("group_by"))]
    aggs = _parse_agg(spec.get("agg"))
    select = [str(s) for s in _as_list(spec.get("select"))]
    sort = [str(s) for s in _as_list(spec.get("sort"))]
    try:
        limit = int(spec.get("limit") or DEFAULT_LIMIT)
        offset = max(0, int(spec.get("offset") or 0))
    except (TypeError, ValueError):
        raise QueryError("limit and offset must be numbers")
    limit = max(1, min(limit, MAX_LIMIT))
    warnings: List[str] = []
    resolved: List[Dict[str, Any]] = []
    with _read_conn(store) as conn:
        prev_factory = conn.row_factory
        conn.row_factory = sqlite3.Row
        try:
            res, rows, meta = _execute(store, conn, source, spec, where, joins, group_by, aggs,
                                       select, sort, limit, offset, warnings, resolved)
        finally:
            conn.row_factory = prev_factory
    out = {"source": source, **meta, "rows": rows, "total": res["total"],
           "truncated": res["truncated"], "ms": int((time.time() - t0) * 1000)}
    if resolved:
        out["filters"] = resolved
    if warnings:
        out["warnings"] = warnings
    if source == "records":
        out["note"] = ("standing records only (newer export versions replace older rows); counts are "
                       "rows of the table(s), not graph nodes")
    return out


def _describe_records(conn, tables) -> Dict[str, Any]:
    groups: Dict[Tuple, Dict[str, Any]] = {}
    for t in tables:                  # tables of one layout (monthly ledgers...) are one entry
        g = groups.setdefault(tuple(t["labels"]), {"labels": t["labels"], "tables": []})
        g["tables"].append(t)
    ordered = sorted(groups.values(), key=lambda g: -sum(t["rows"] for t in g["tables"]))
    recs = []
    for g in ordered[:6]:
        t0_ = g["tables"][0]
        vals: Dict[str, Dict[str, int]] = {}
        n_sampled = 0
        for (fj,) in conn.execute("SELECT fields FROM table_record WHERE sql_name = ? LIMIT 2500",
                                  (t0_["sql_name"],)):
            n_sampled += 1
            try:
                f = json.loads(fj)
            except ValueError:
                continue
            for k, v in f.items():
                if isinstance(v, str) and len(v) <= 32 and not _DATE.match(v):
                    d = vals.setdefault(k, {})
                    if len(d) <= 62:
                        d[v] = d.get(v, 0) + 1
                else:
                    vals.setdefault(k, {})["\0no"] = 1
        parts, enumerated = [], 0
        for lab in g["labels"] or list(vals):
            d = vals.get(lab, {})
            sampled = t0_["rows"] > 2500
            nrows = n_sampled
            cap = 12 if sampled else 60
            if d and "\0no" not in d and 2 <= len(d) <= cap and nrows >= 2 * len(d) \
                    and enumerated < 6:
                enumerated += 1
                parts.append(lab + "{" + "|".join(k for k, _ in sorted(d.items(), key=lambda kv: -kv[1])) + "}")
            else:
                parts.append(lab)
        names = [t["sql_name"] for t in g["tables"]]
        ent = {"table": names[0] if len(names) == 1 else f"{len(names)} tables of one layout, e.g. "
                                                            + ", ".join(names[:2]),
               "title": t0_["title"], "rows": sum(t["rows"] for t in g["tables"]),
               "fields": ", ".join(parts)}
        recs.append(ent)
    out = {"tables": recs}
    if len(ordered) > 6:
        out["more_layouts"] = len(ordered) - 6
    out["note"] = "{a|b} lists the values a small field takes (from the first rows)"
    return out


def describe(store, topology_queries: Optional[Sequence[str]] = None,
             expansion_on: Optional[bool] = None) -> Dict[str, Any]:
    """What can be queried, compactly: sources, fields (with the values of small fields), relation
    types, document types - the one call that lets an agent compose a spec without guessing.
    `expansion_on`: whether this memory's schema files spreadsheet rows as records (None = unknown)."""
    out: Dict[str, Any] = {}
    with _read_conn(store) as conn:
        from .tabular import records as R
        tables = _record_tables(store, conn) if R._has_table(conn) else []
        if not tables:
            why = ("this memory's schema keeps spreadsheet rows out of records (CG_TABLE_EXPAND=off)"
                   if expansion_on is False else "no spreadsheet has been filed as records yet")
            out["records"] = {"available": False,
                              "note": f"no table records: {why}. Do not query source=records; use search "
                                      "for rows in documents. relations, observations and documents "
                                      "below still answer exactly."}
        else:
            def _records_entry():
                prose = [t for t in tables if str(t["sql_name"]).startswith("ev_")]
                main = [t for t in tables if t not in prose] or tables
                ent = _describe_records(conn, main)
                if prose and main is not tables:
                    pd = _describe_records(conn, prose)
                    ent["prose_tables"] = pd["tables"]
                    ent["prose_note"] = (
                        "ev_* tables are facts READ FROM EMAILS, MEETING NOTES AND IC MEMOS (Source Kind = prose), "
                        "not export rows: ev_deal_view = one row per deal (banker, sector, stage, decision, "
                        "normalised Reason + the raw phrase, competitors, In CRM, CRM Status, Conflicts); "
                        "ev_conflict = where the CRM export and the prose disagree (Class: genuine / authority = the "
                        "higher-authority source stands, Current Value / agree = one person spelt two ways; "
                        "Class Reason says why); ev_deal_shown / ev_deal_stage / "
                        "ev_deal_decision / ev_banker_alias / ev_deal_competitor = the events. Pass table=ev_deal_view "
                        "for prose-backed answers; use the export tables for what the CRM says. Never add the two together.")
                return ent
            out["records"] = _cached(store, "describe_records", _records_sig(conn), _records_entry)
        n_obs = conn.execute("SELECT COUNT(*) FROM observation WHERE superseded_by IS NULL").fetchone()[0] \
            if _has(conn, "observation") else 0
        if n_obs:
            ms = conn.execute("SELECT measure, COUNT(*) c FROM observation WHERE superseded_by IS NULL "
                              "GROUP BY 1 ORDER BY c DESC LIMIT 15").fetchall()
            out["observations"] = {"rows": n_obs, "fields": ["subject", "measure", "period", "basis",
                                                             "value", "value_base", "unit", "doc", "cell"],
                                   "measures": [f"{m} ({c})" for m, c in ms]}
        rels = conn.execute(
            "SELECT r.rel_key, f.entity_type, t.entity_type, COUNT(*) FROM relationship r "
            "JOIN entity f ON f.entity_id = r.from_entity_id JOIN entity t ON t.entity_id = r.to_entity_id "
            "WHERE r.demoted = 0 GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 40").fetchall()
        if rels:
            out["relations"] = {"fields": ["rel", "from", "from_type", "to", "to_type"],
                                "types": [f"{r[0]}: {r[1]}->{r[2]} ({r[3]})" for r in rels]}
    try:
        from .doclayer import fold as F
        L = F.layer(store)
        types: Dict[str, int] = {}
        for n in L["nodes"].values():
            types[n.get("type") or "other"] = types.get(n.get("type") or "other", 0) + 1
        out["documents"] = {"n": len(L["nodes"]), "types": types,
                            "fields": ["doc", "type", "as_of", "period", "latest", "family", "versions",
                                       "superseded_by", "records", "observations"]}
    except Exception:  # noqa: BLE001
        pass
    out["spec"] = ("query(spec={source, table?, where:[{field,op,value}], join:[{on,path:[rel],as}], "
                   "group_by:[..], agg:[count|sum:F|avg:F|min:F|max:F|count_distinct:F|distinct:F], "
                   "select:[..], sort:['-count'], limit}); ops = is != in contains > >= < <= between "
                   "exists missing ('=' also matches 'P. Juock' = 'Pavel Juock'); date fields take "
                   ".year/.month/.quarter. Rows carry cite=[{doc, where, quote}].")
    if topology_queries:
        out["named_queries"] = list(topology_queries)
    return out
