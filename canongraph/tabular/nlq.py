"""Question -> SQL over the extracted tables, DETERMINISTICALLY. Results are computed by SQLite.

This is deliberately a small, legible mapper, not a text-to-SQL model. It recognises the shapes a
person actually asks of a table —

    "total ARR by segment"                 SUM(measure) GROUP BY group
    "which month had the highest churn"    ORDER BY measure DESC LIMIT 1 (argmax)
    "average deal size for Enterprise"     AVG(measure) WHERE <text column> = 'Enterprise'
    "how many customers are in EMEA"       COUNT(*) WHERE region = 'EMEA'

— by matching the question's words against column names and cell VALUES of the memory's own
tables. When it cannot map a question confidently it returns None rather than a guess: a wrong
SQL query returns a precise-looking wrong number, which is worse than no table result at all.

The local model MAY propose SQL when the mapper declines (`model_sql`), but only through the same
safe path (tabular/sql.py): it proposes the query, SQLite computes the answer, and the model never
sees or states a number that SQLite did not return.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

_WORD = re.compile(r"[A-Za-z0-9]+")

SUM_WORDS = {"total", "sum", "overall", "combined", "aggregate", "cumulative"}
AVG_WORDS = {"average", "avg", "mean", "typical"}
MAX_WORDS = {"highest", "most", "max", "maximum", "largest", "biggest", "top", "peak", "greatest",
             "best", "higher"}
MIN_WORDS = {"lowest", "least", "min", "minimum", "smallest", "fewest", "worst", "lower"}
COUNT_PHRASES = ("how many", "number of", "count of", "count the")
GROUP_MARKERS = ("by", "per", "each", "which", "what", "every", "across")
_STOP = {"the", "a", "an", "of", "in", "for", "and", "or", "to", "is", "was", "were", "are", "did",
         "do", "does", "what", "which", "who", "how", "much", "many", "had", "has", "have", "with",
         "by", "per", "each", "our", "their", "its", "at", "on", "from", "this", "that", "there",
         "be", "been", "me", "show", "tell", "give", "list", "all", "across", "every"}


def _stem(w: str) -> str:
    w = w.casefold()
    for suf in ("ies", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def words(text: str) -> List[str]:
    return [m.group(0).casefold() for m in _WORD.finditer(text or "")]


def _col_words(col: Dict[str, Any]) -> set:
    ws = set(words(col.get("label") or "")) | set(col["name"].split("_"))
    return {_stem(w) for w in ws if w and w not in _STOP}


def is_numeric_question(q: str) -> bool:
    ws = set(words(q))
    ql = (q or "").casefold()
    return bool(ws & (SUM_WORDS | AVG_WORDS | MAX_WORDS | MIN_WORDS)) or \
        any(p in ql for p in COUNT_PHRASES) or "how much" in ql


def _op(q: str) -> Optional[str]:
    ws = set(words(q))
    ql = (q or "").casefold()
    if ws & MAX_WORDS:
        return "max"
    if ws & MIN_WORDS:
        return "min"
    if ws & AVG_WORDS:
        return "avg"
    if any(p in ql for p in COUNT_PHRASES):
        return "count"
    if ws & SUM_WORDS or "how much" in ql:
        return "sum"
    return None


def _group_candidates(q: str) -> List[str]:
    """Stemmed words that follow a grouping marker — "by segment", "which month", "per region"."""
    ws = words(q)
    out = []
    for i, w in enumerate(ws[:-1]):
        if w in GROUP_MARKERS:
            nxt = ws[i + 1]
            if nxt in ("the", "a", "an") and i + 2 < len(ws):
                nxt = ws[i + 2]
            out.append(_stem(nxt))
    return out


def _quote(v: str) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def _values_in_question(q: str, values: Sequence[str]) -> List[str]:
    ql = f" {' '.join(words(q))} "
    hits = []
    for v in values:
        vw = words(v)
        if not vw or len("".join(vw)) < 3:
            continue
        if f" {' '.join(vw)} " in ql:
            hits.append(v)
    # Longest first, so "North America" wins over "America".
    return sorted(hits, key=lambda v: -len(v))


_OP_WORDS = SUM_WORDS | AVG_WORDS | MAX_WORDS | MIN_WORDS | {"number", "count"}


def _explains(question: str, t: Dict[str, Any], measure, group, filters, labels) -> bool:
    """Whether the chosen table accounts for at least half of what the question asks about. One
    shared word ("year", "digital") is enough to score a table, and a figure from such a table reads
    as an answer to a question it has nothing to do with. Counted as explained: the words of the
    measure, the group, the filter values and their columns, the table's title, and (for a count)
    the label column that names what is counted. Numbers and the operation's own words ("total",
    "how many") are not held against the table."""
    asked = {_stem(w) for w in words(question)
             if w not in _STOP and w not in _OP_WORDS and not w.isdigit()}
    if not asked:
        return True
    have = {_stem(w) for w in words(t.get("title") or "") if w not in _STOP}
    for c in ([measure] if measure else []) + ([group] if group else []):
        have |= _col_words(c)
    for c, v in filters:
        have |= _col_words(c) | {_stem(w) for w in words(v)}
    for c in labels:
        cw = _col_words(c)
        if cw & asked:
            have |= cw
    return 2 * len(asked & have) >= len(asked)


def plan(question: str, tables: Sequence[Dict[str, Any]], values_of) -> Optional[Dict[str, Any]]:
    """Map `question` to one SQL query over one table, or None.

    `tables` is the catalog (tabular.project.catalog); `values_of(sql_name, column)` returns the
    distinct TEXT values of a column (bounded), used to recognise filters and group keys."""
    op = _op(question)
    if op is None:
        return None
    qw = {_stem(w) for w in words(question) if w not in _STOP}
    groups = _group_candidates(question)
    best = None
    for t in tables:
        cols = t["columns"]
        numeric = [c for c in cols if c["type"] in ("INTEGER", "REAL")]
        labels = [c for c in cols if c["type"] in ("TEXT", "DATE")]
        # the measure: a numeric column the question names
        scored = sorted(((len(_col_words(c) & qw), i, c) for i, c in enumerate(numeric)),
                        key=lambda x: (-x[0], x[1]))
        measure = scored[0][2] if scored and scored[0][0] > 0 else None
        if measure is None and op != "count":
            continue
        # the group: a label column named after a grouping marker
        group = None
        for g in groups:
            group = next((c for c in labels if g in _col_words(c)), None)
            if group is not None:
                break
        # filters: cell values the question quotes (not in the group column)
        filters: List[Tuple[Dict[str, Any], str]] = []
        for c in labels:
            if group is not None and c["name"] == group["name"]:
                continue
            vals = values_of(t["sql_name"], c["name"])
            hit = _values_in_question(question, vals)
            if hit:
                filters.append((c, hit[0]))
        title_w = {_stem(w) for w in words(t.get("title") or "") if w not in _STOP}
        # "how many customers": the counted noun names a label column (or the table itself).
        counted = 2 if op == "count" and any(_col_words(c) & qw for c in labels) else 0
        score = (3 * (scored[0][0] if measure is not None else 0) + (2 if group else 0)
                 + 2 * len(filters) + len(title_w & qw) + counted)
        if best is None or score > best[0]:
            best = (score, t, measure, group, filters, labels)
    if best is None or best[0] < 3:
        return None
    _score, t, measure, group, filters, labels = best
    if not _explains(question, t, measure, group, filters, labels):
        return None
    name = t["sql_name"]
    conds = [f'"{c["name"]}" = {_quote(v)}' for c, v in filters]
    if t.get("has_kind"):
        # CG 3.0: the sheet's own total/subtotal and section rows are not data — summing them with
        # the rows they total would double-count
        conds.append('"_kind" IS NULL')
    where = " AND ".join(conds)
    wsql = f" WHERE {where}" if where else ""
    m = f'"{measure["name"]}"' if measure else None
    if op in ("max", "min"):
        order = "DESC" if op == "max" else "ASC"
        label = group or (labels[0] if labels else None)
        if measure is None:
            return None
        if label is None:
            sql = f'SELECT {m} FROM "{name}"{wsql} ORDER BY {m} {order} LIMIT 1'
        else:
            g = f'"{label["name"]}"'
            distinct = values_of(name, label["name"], full=True)
            if len(distinct) == len(set(distinct)):     # one row per label: plain argmax
                sql = f'SELECT {g}, {m} FROM "{name}"{wsql} AND {m} IS NOT NULL ORDER BY {m} {order} LIMIT 1' \
                    if where else f'SELECT {g}, {m} FROM "{name}" WHERE {m} IS NOT NULL ORDER BY {m} {order} LIMIT 1'
            else:                                        # several rows per label: sum, then argmax
                alias = f'total_{measure["name"]}'
                sql = (f'SELECT {g}, SUM({m}) AS "{alias}" FROM "{name}"{wsql} GROUP BY {g} '
                       f'ORDER BY "{alias}" {order} LIMIT 1')
        kind = "argmax" if op == "max" else "argmin"
    elif op in ("sum", "avg"):
        fn = "SUM" if op == "sum" else "AVG"
        alias = f'{"total" if op == "sum" else "average"}_{measure["name"]}'
        if group:
            g = f'"{group["name"]}"'
            sql = (f'SELECT {g}, {fn}({m}) AS "{alias}" FROM "{name}"{wsql} GROUP BY {g} '
                   f'ORDER BY "{alias}" DESC')
        else:
            sql = f'SELECT {fn}({m}) AS "{alias}" FROM "{name}"{wsql}'
        kind = op
    else:   # count
        if group:
            g = f'"{group["name"]}"'
            sql = f'SELECT {g}, COUNT(*) AS "n" FROM "{name}"{wsql} GROUP BY {g} ORDER BY "n" DESC'
        else:
            sql = f'SELECT COUNT(*) AS "n" FROM "{name}"{wsql}'
        kind = "count"
    return {"sql": sql, "table": name, "title": t.get("title"), "kind": kind,
            "measure": measure, "group": group, "filters": [(c["name"], v) for c, v in filters],
            "score": _score}


# ── rendering the SQLite result as a sentence (the deterministic "answer") ──────────────────

def fmt(v: Any, unit: Optional[str] = None) -> str:
    if isinstance(v, bool) or v is None:
        return "—" if v is None else str(v)
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer() and abs(v) >= 1000):
        s = f"{int(round(v)):,}"
    elif isinstance(v, float):
        s = f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) >= 1 else f"{v:.4g}"
    else:
        return str(v)
    if unit == "%":
        return f"{s}%"
    if unit and unit in "$€£¥":
        return f"{unit}{s}"
    return s


def render(p: Dict[str, Any], result: Dict[str, Any]) -> str:
    """One deterministic sentence stating exactly what SQLite returned (and nothing else)."""
    rows = result.get("rows") or []
    measure = p.get("measure") or {}
    unit = measure.get("unit")
    mlabel = measure.get("label") or measure.get("name") or "rows"
    where = "".join(f" where {c} = {v}" for c, v in p.get("filters") or [])
    src = f" (table: {p.get('title')})"
    if not rows:
        return f"No rows matched{where}{src}."
    if p["kind"] in ("argmax", "argmin"):
        vals = rows[0]["values"]
        word = "Highest" if p["kind"] == "argmax" else "Lowest"
        if len(vals) == 1:
            return f"{word} {mlabel}{where}: {fmt(vals[0], unit)}{src}."
        return f"{word} {mlabel}{where}: {vals[0]} ({fmt(vals[1], unit)}){src}."
    if p["kind"] in ("sum", "avg"):
        word = "Total" if p["kind"] == "sum" else "Average"
        if p.get("group"):
            parts = "; ".join(f"{r['values'][0]}: {fmt(r['values'][1], unit)}" for r in rows[:25])
            return f"{word} {mlabel} by {p['group'].get('label') or p['group']['name']}{where}: {parts}{src}."
        return f"{word} {mlabel}{where}: {fmt(rows[0]['values'][0], unit)}{src}."
    if p.get("group"):
        parts = "; ".join(f"{r['values'][0]}: {fmt(r['values'][1])}" for r in rows[:25])
        return f"Row count by {p['group'].get('label') or p['group']['name']}{where}: {parts}{src}."
    return f"Row count{where}: {fmt(rows[0]['values'][0])}{src}."


# ── the optional local-model mapper ─────────────────────────────────────────────────────────

MODEL_PROMPT = (
    "Write ONE SQLite SELECT statement that answers the QUESTION from these tables. Use only the "
    "tables and columns listed; quote identifiers with double quotes. Do not compute anything "
    "yourself — the database will run your query. If no table can answer it, return an empty "
    "string.\n\nTABLES:\n{tables}\n\nQUESTION: {q}")


def model_sql(question: str, tables: Sequence[Dict[str, Any]]) -> Optional[str]:
    """Ask the local model (when one is configured) for SQL. Returns the SQL text or None. The
    caller runs it through tabular/sql.py, which is what makes a model-written query safe."""
    try:
        from .. import llm
        if not llm.configured():
            return None
        desc = "\n".join(
            f'"{t["sql_name"]}" ({t.get("title")}): ' + ", ".join(
                f'"{c["name"]}" {c["type"]}' + (f' [{c["label"]}]' if c.get("label") else "")
                for c in t["columns"]) for t in tables[:12])
        d = llm.decide("tables.sql", {"type": "object", "properties": {"sql": {"type": "string"}},
                                      "required": ["sql"], "additionalProperties": False},
                       MODEL_PROMPT.format(tables=desc, q=question), [], max_tokens=300,
                       timeout=30.0)
        sql = ((d or {}).get("output") or {}).get("sql") or ""
        return sql.strip() or None
    except Exception:
        return None
