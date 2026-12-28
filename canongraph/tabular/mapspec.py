"""The table MAPPING SPEC (Graph Build 2.0, B1; Design §2.1): what every column of a table means.

One spec per table signature. It is what the deterministic row expansion (B3) consumes and what the
model mapper (B2) will produce behind the same schema, cached by `signature`. B1 produces it with no
model, from the profile (tabular/profile.py) and the existing heading lexicon (tabular/mapper.py),
so the fallback keeps working offline.

    {"version": 1, "source": "deterministic", "signature": "<16 hex>",
     "kind": record_list | wide_time_series | pivot | key_value | glossary | layout | ignore,
     "headerless": bool,                      # the first row is data; no column has a name
     "basis": "actual" | "budget" | "forecast" | "target" | "pro_forma" | "run_rate" | null,
                                              # the whole table's basis when its caption, sheet
                                              #   name or headings say ONE (A5 normaliser); null
                                              #   when none is said or two are (per column)
     "header_rows": [9],                      # SOURCE row numbers of the heading rows ([] if none)
     "body_starts": 11,                       # source row number of the first body row
     "columns": ["Account", "Owner"],         # the header labels worth listing — labels only,
                                              #   never a period, a placeholder or a data cell
     "skip_rows": ["Total*", "% of Total"],   # body rows that are not records
     "record_column": "Opportunity Name" | null,
     "entity_columns": {"Account": {"type": "organization", "role": "customer",
                                    "rel": "customer_of", "to": "SUBJECT"}},
     "group_columns": {"Segment": "business_unit"},
     "measures": [{"column": "ARR ($)", "measure": "arr", "unit": "USD", "scale": 1}]
                 # wide tables: {"columns": "periods", "measure": ... | null, ...}
     "period": {"axis": "columns", "header_row": 9, "first": "2015-04", "last": "2027-03",
                "count": 144}
               | {"axis": "column", "column": "Close Date"} | {"axis": "sheet", "period": ...}
               | {"axis": "document"},
     "admission": {"all": true} | {"top_n_by": "ARR ($)", "n": 25} | {"only_existing": true},
     "reasons": [str]}                        # why the kind was chosen (reviewable)

`rel` + `to: "SUBJECT"` mean "an edge from this column's entity to the memory's subject along
`rel`" (the subject is the data room's company); B3 checks the relation against the topology and
drops it when the memory does not declare it. Nothing here touches a store or a model.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

from . import mapper as M
from . import profile as P

SPEC_VERSION = 1
BASES = ("actual", "budget", "forecast", "target", "pro_forma", "run_rate")
KINDS = ("record_list", "wide_time_series", "pivot", "key_value", "glossary", "layout", "ignore")
AXES = ("column", "columns", "sheet", "document")
ADMISSION_TOP_N = 25
ADMISSION_ALL_MAX = 60        # a column with at most this many distinct entities admits them all
MAX_COLUMNS = 60

# heading role -> (relation key, direction): an edge from the cell's entity TO the subject
ROLE_REL = {
    "customer": "customer_of", "vendor": "supplier_of", "competitor": "competitor_of",
    "partner": "partner_of", "investor": "investor_in", "owner": "works_at",
    "contact": "works_at", "officer": "works_at",
}
_GLOSSARY_HEADS = {"term", "terms", "definition", "definitions", "glossary", "meaning", "acronym",
                   "abbreviation", "abbreviations", "keyword"}
_KV_HEADS = {"key", "field", "item", "parameter", "property", "attribute", "metric", "label",
             "detail", "details", "value", "values", "description"}
_GROUP_HEADS = {"segment": "business_unit", "business unit": "business_unit",
                "division": "business_unit", "bu": "business_unit"}
_CURRENCY_UNIT = {"$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY"}
_CUR = r"[$£€¥]"
_SCALE_BN = re.compile(r"\bbn\b|\bbillions?\b|" + _CUR + r"\s?bn?\b|\bbn?\s?" + _CUR + r"|\(b\)", re.IGNORECASE)
_SCALE_M = re.compile(r"\bmillions?\b|\bmm\b|\bmn\b|" + _CUR + r"\s?m[mn]?\b|\bm[mn]?\s?" + _CUR
                      + r"|\bin m\b|\(m\)|\b(?:usd|gbp|eur)\s?m\b", re.IGNORECASE)
_SCALE_K = re.compile(r"(?<![\d,.])'?000s?\b|\bthousands?\b|" + _CUR + r"\s?k\b|\bk\s?" + _CUR
                      + r"|\bin k\b|\(k\)|\b(?:usd|gbp|eur)\s?k\b", re.IGNORECASE)
_TOTAL_PAT = re.compile(r"^\s*(grand\s+total|sub-?\s*total|total|totals)\b", re.IGNORECASE)


_UNIT_TOKENS = {"m", "mm", "mn", "k", "000", "000s", "bn", "b", "thousand", "thousands", "million",
                "millions", "billion", "billions", "in", "usd", "gbp", "eur", "jpy", "chf", "aud", "cad",
                "pct", "percent"}


def unit_free(measure: Optional[str]) -> Optional[str]:
    """A measure without a qualifier that only restates the heading's UNIT ("enterprise_value:m",
    "revenue:000", "arr:usd_k" -> the base measure): the unit and scale ride in their own fields,
    and a figure filed under "revenue:000" is in a different slot from the same revenue elsewhere.
    A qualifier that names something ("revenue:software") is kept."""
    if not measure or ":" not in measure:
        return measure
    base, _, qual = measure.partition(":")
    toks = [t for t in qual.split("_") if t]
    return base if toks and all(t in _UNIT_TOKENS for t in toks) else measure


def _permissive_topo():
    """A stand-in topology that holds every type the heading lexicon can name, so the lexicon
    alone decides a column's role when no memory is at hand."""
    keys = set()
    for _role, types in M.ENTITY_HEADERS.values():
        keys.update(types)
    for cands in M.ROW_TYPES.values():
        keys.update(cands)
    return SimpleNamespace(entities=[SimpleNamespace(key=k, retired=False) for k in sorted(keys)],
                           relationships=[])


def _unit_of(label: str, col_unit: Optional[str]) -> Optional[str]:
    if col_unit:
        return _CURRENCY_UNIT.get(col_unit, col_unit if col_unit == "%" else col_unit.upper())
    for sym, code in _CURRENCY_UNIT.items():
        if sym in label:
            return code
    if "%" in label:
        return "%"
    m = re.search(r"\b(usd|gbp|eur|jpy|chf|aud|cad)\b", label, re.IGNORECASE)
    return m.group(1).upper() if m else None


_DURATION = (("months", re.compile(r"\b(?:months?|mths?|mos?)\b", re.IGNORECASE)),
             ("days", re.compile(r"\bdays?\b", re.IGNORECASE)),
             ("years", re.compile(r"\b(?:years?|yrs?)\b", re.IGNORECASE)))


def duration_unit(label: Any) -> Optional[str]:
    """"months" / "days" / "years" when a column heading says its figures are durations in that
    unit ("Duration (months)", "Term - months", "Notice days"); else None. A figure under such a
    heading is a length of time, never a plain count."""
    s = str(label or "")
    if not s.strip():
        return None
    for unit, rx in _DURATION:
        if rx.search(s):
            return unit
    return None


def _scale_of(*texts: Any) -> int:
    """The scale a heading / caption / sheet STATES with a marker ("(k$)", "$m", "($000s)", "'000",
    "in thousands", "bn"), else 1. A bare number ("Top 1000 accounts") is not a marker."""
    s = " ".join(str(x) for x in texts if x)
    if _SCALE_BN.search(s):
        return 1_000_000_000
    if _SCALE_M.search(s):
        return 1_000_000
    if _SCALE_K.search(s):
        return 1000
    return 1


def _entity_by_slash(label: str) -> Optional[tuple]:
    """"Vendor / Agreement", "Client Name - Tag": a heading that names two things or carries a
    suffix; the first part the lexicon knows wins."""
    parts = [p for p in re.split(r"\s*(?:[/&]|\s[-–]\s)\s*", label) if p]
    if len(parts) < 2:
        return None
    for p in parts:
        hit = M._lookup(M.norm_header(p), M.ENTITY_HEADERS)
        if hit is not None:
            return hit
    return None


def _skip_patterns(profile: Dict[str, Any], t_rows: Sequence[Sequence[Any]]) -> List[str]:
    kinds = profile.get("row_kinds") or []
    pats: List[str] = []
    for k, r in zip(kinds, t_rows):
        if k != "total":                  # section labels are not records either; row_kinds says so
            continue
        lab = next((str(v) for v in r[:3] if isinstance(v, str) and v.strip()), None)
        if not lab:
            continue
        lab = " ".join(lab.split())
        pat = "Total*" if _TOTAL_PAT.match(lab) else lab[:40]
        if pat not in pats:
            pats.append(pat)
        if len(pats) >= 10:
            break
    return pats


def table_basis(profile: Dict[str, Any]) -> Optional[str]:
    """The basis (actual / budget / forecast ...) the table as a whole is written on: the cue words
    of its caption, then its sheet name, then its headings — the A5 basis normaliser decides what
    a cue word means. Two different bases among the headings ("Actual | Budget") are a per-column
    matter for B3 and give None."""
    from ..observations.periods import normalise_basis
    for t in (profile.get("caption"), profile.get("sheet")):
        b = normalise_basis(t).basis
        if b:
            return b
    found = set()
    for row in profile.get("header_rows") or []:
        for cell in row:
            if not cell or M._lookup(M.norm_header(cell), M.ENTITY_HEADERS) is not None:
                continue                 # "Target" over a column of companies is not a basis
            b = normalise_basis(cell).basis
            if b:
                found.add(b)
    return next(iter(found)) if len(found) == 1 else None


def build_spec(profile: Dict[str, Any], rows: Optional[Sequence[Sequence[Any]]] = None,
               topo=None, subject_hint: Optional[str] = None) -> Dict[str, Any]:
    """The deterministic mapping spec of one profiled table. `rows` are the table's body rows
    (typed or raw; only the first P.SAMPLE_ROWS are read) — omit them and the spec rests on the
    profile's sample alone."""
    sig = P.header_signature(profile)
    cols = profile["cols"]
    header = [c["label"] for c in cols]
    body = [list(r) for r in (rows if rows is not None else profile["body"])][:P.SAMPLE_ROWS]
    width = len(cols)
    body = [r + [None] * (width - len(r)) for r in body]
    reasons: List[str] = []
    spec: Dict[str, Any] = {
        "version": SPEC_VERSION, "source": "deterministic", "signature": sig,
        "kind": "layout", "headerless": bool(profile["headerless"]),
        "basis": table_basis({**profile, "header_rows": [] if profile["headerless"]
                              else profile.get("header_rows")}),
        "header_rows": [] if profile["headerless"] else list(profile.get("header_src_rows") or []),
        "body_starts": profile.get("body_start"),
        "columns": P.mapped_labels(profile, MAX_COLUMNS),
        "skip_rows": [], "record_column": None, "entity_columns": {}, "group_columns": {},
        "measures": [], "period": {"axis": "document"}, "admission": {"only_existing": True},
        "reasons": reasons}
    if profile["headerless"]:
        reasons.append(profile.get("headerless_reason") or "no header row")
        has_values = any(c["kind"] in ("N", "D") for c in cols)
        spec["kind"] = ("record_list" if has_values else "layout") if width >= 2 and body else "ignore"
        return spec
    if width < 2 or not body:
        spec["kind"] = "ignore"
        reasons.append("fewer than two columns or no body rows")
        return spec
    spec["skip_rows"] = _skip_patterns(profile, body)
    periods = profile.get("periods")
    per_idx = [c["i"] for c in cols if c["period"]]
    label_idx = [c["i"] for c in cols if not c["period"] and not c["derived"]]

    # ── the columns that are not periods: roles from the lexicon ─────────────────────────────
    from .model import infer_columns
    use = [j for j in label_idx if not cols[j]["placeholder"]]
    sub_header = [header[j] for j in use]
    sub_rows = [[r[j] for j in use] for r in body]
    typed_cols, typed_rows = infer_columns(sub_header, sub_rows, None)
    cls = M.classify_columns(typed_cols, typed_rows, topo if topo is not None else _permissive_topo())
    ccols = cls["columns"]
    for k, c in enumerate(ccols):
        if c["kind"] != "attribute" or c["role"]:
            continue
        hit = _entity_by_slash(header[use[k]])
        if hit is None or typed_cols[k]["type"] != "TEXT":
            continue
        role, cands = hit
        vals = [r[k] for r in typed_rows if r[k] not in (None, "")]
        etype = cands[0]
        if vals and sum(1 for v in vals if M.entity_value_ok(v, etype)) >= max(1, int(0.6 * len(vals))):
            c.update(kind="entity", role=role, type=etype)
    # two entity columns holding the same values under one role are one column (a name and its
    # lookup copy): keep the first
    for k, c in enumerate(ccols):
        if c["kind"] != "entity":
            continue
        for k0 in range(k):
            c0 = ccols[k0]
            if c0["kind"] == "entity" and c0["role"] == c["role"] and typed_rows and sum(
                    1 for r in typed_rows if r[k] == r[k0]) >= 0.9 * len(typed_rows):
                c.update(kind="attribute", role=None, type=None, reason="copy of another column")
                break
    entity: Dict[str, Dict[str, Any]] = {}
    for k, c in enumerate(ccols):
        if c["kind"] == "entity":
            ent = {"type": c["type"], "role": c["role"]}
            if c["role"] in ROLE_REL:
                ent.update(rel=ROLE_REL[c["role"]], to="SUBJECT")
            entity[header[use[k]]] = ent
    spec["entity_columns"] = entity
    ident = cls.get("identifier")
    if ident is not None:
        spec["record_column"] = header[use[ident]]

    # ── group columns: low-cardinality text attributes ───────────────────────────────────────
    for k, c in enumerate(ccols):
        if c["kind"] != "attribute" or typed_cols[k]["type"] != "TEXT" or c["role"]:
            continue
        if c["filled"] >= 3 and 2 <= c["distinct"] <= min(30, max(2, int(0.3 * c["filled"]))):
            h = c["header"]
            if h in _GROUP_HEADS or len(body) >= 10 or c["distinct"] <= 12:
                spec["group_columns"][header[use[k]]] = _GROUP_HEADS.get(h, "category")

    # ── measures and periods ─────────────────────────────────────────────────────────────────
    units = profile.get("col_units") or []
    caption = profile.get("caption") or ""
    from ..observations.measures import normalise_measure
    if periods and per_idx:
        spec["kind"] = "wide_time_series"
        reasons.append(f"{periods['count']} period columns ({periods['first']} .. {periods['last']})")
        unit_cell = next((header[j] for j in label_idx if re.search(r"[$£€¥%]|000|thousand|million",
                                                                     header[j], re.IGNORECASE)), "")
        unit = next((u for u in (units[j] for j in per_idx if j < len(units)) if u), None) \
            or _unit_of(unit_cell, None) or _unit_of(caption, None)
        m = normalise_measure(caption) if caption else None
        spec["measures"] = [{"columns": "periods",
                             "measure": unit_free(m.measure) if m and m.resolved else None,
                             "unit": _unit_of("", unit) if unit else None,
                             "scale": _scale_of(unit_cell, caption)}]
        spec["period"] = {"axis": "columns", "header_row": periods.get("header_src_row"),
                          "first": periods["first"], "last": periods["last"],
                          "count": periods["count"]}
        first_label = next((header[j] for j in label_idx if not cols[j]["placeholder"]
                            and cols[j]["kind"] in ("T", "M")), None)
        if first_label and not entity and not P._norm(first_label).startswith(("000", "$", "in ")):
            reasons.append("row labels in the first text column")
        spec["admission"] = {"only_existing": True}
        return spec

    num_cols = [k for k in range(len(ccols)) if typed_cols[k]["type"] in ("INTEGER", "REAL")
                and ccols[k]["kind"] in ("attribute",) and not ccols[k]["role"]]
    for k in num_cols:
        label = header[use[k]]
        m = normalise_measure(label)
        if not m.resolved and any(e.get("type") == "tsa_service" for e in spec["entity_columns"].values()):
            # a TSA schedule's "Monthly Fee (k$)" / "Duration (months)" are the TSA's own figures
            m2 = normalise_measure("TSA " + M.norm_header(label))
            if m2.resolved:
                m = m2
        j = use[k]
        spec["measures"].append({
            "column": label, "measure": unit_free(m.measure) if m.resolved else (m.measure or None),
            "unit": _unit_of(label, units[j] if j < len(units) else None)
            or (duration_unit(label) if m.unit in (None, "count") else None) or m.unit,
            "scale": _scale_of(label, caption, units[j] if j < len(units) else None)})
    if len(spec["measures"]) > 40:
        spec["measures"] = spec["measures"][:40]

    # period: a date/period column, else the sheet's own period, else the document's
    tcol = next((header[use[k]] for k, c in enumerate(ccols)
                 if typed_cols[k]["type"] == "DATE" or c["header"] in M._TIME_FIRST), None)
    if tcol:
        spec["period"] = {"axis": "column", "column": tcol}
    elif profile.get("table_period"):
        spec["period"] = {"axis": "sheet", "period": profile["table_period"]}

    # ── the kind ─────────────────────────────────────────────────────────────────────────────
    texts = [k for k, c in enumerate(ccols) if typed_cols[k]["type"] == "TEXT" and c["kind"] != "skip"]
    n_use = len(use)
    h0 = ccols[0]["header"] if ccols else ""
    first_unique = bool(ccols) and ccols[0]["filled"] and ccols[0]["distinct"] >= 0.9 * ccols[0]["filled"]
    if n_use == 2 and typed_cols[0]["type"] == "TEXT" and first_unique and not entity \
            and not spec["record_column"]:
        heads = {c["header"] for c in ccols}
        if heads & _GLOSSARY_HEADS:
            spec["kind"] = "glossary"
            reasons.append("two columns: a term and its definition")
        else:
            spec["kind"] = "key_value"
            reasons.append("two columns: a label and its value")
        spec["measures"] = []
        return spec
    if n_use >= 4 and len(num_cols) >= 3 and len(num_cols) >= n_use - 1 and first_unique \
            and set(entity) <= {header[use[0]]} and not spec["record_column"] \
            and typed_cols[0]["type"] == "TEXT":
        spec["kind"] = "pivot"
        reasons.append("a label column over a matrix of numbers")
        return spec
    if entity or spec["record_column"] or spec["measures"]:
        spec["kind"] = "record_list"
        reasons.append("one record per row")
        # admission: a short list admits every entity; a long one only the top by size
        if spec["record_column"] or entity:
            keys = [header[use[k]] for k, c in enumerate(ccols) if c["kind"] == "entity"]
            distinct = max((c["distinct"] for c in ccols if c["kind"] == "entity"), default=0)
            n_rows = int(profile["shape"]["rows"] or 0)
            from ..spine import admit_cap       # G1: a topology may raise the cap per type
            if distinct <= admit_cap(topo) and n_rows <= 400:
                spec["admission"] = {"all": True}
            elif spec["measures"]:
                spec["admission"] = {"top_n_by": spec["measures"][0]["column"], "n": ADMISSION_TOP_N}
            else:
                spec["admission"] = {"only_existing": True}
    else:
        spec["kind"] = "layout"
        reasons.append("no column names a kind of thing, a record or a measure")
    return spec


def spec_for_table(t: Dict[str, Any], topo=None) -> Dict[str, Any]:
    """Profile + deterministic spec of one table (RawTable or payload table), in one call:
    `{"profile": ..., "spec": ...}`."""
    prof = P.profile_table(t)
    return {"profile": prof, "spec": build_spec(prof, t.get("rows"), topo)}


def validate_spec(spec: Any) -> List[str]:
    """Problems with a spec (empty when valid). B2's model output is checked with this before it
    is cached; the deterministic spec passes it by construction."""
    errs: List[str] = []
    if not isinstance(spec, dict):
        return ["spec must be an object"]
    if spec.get("kind") not in KINDS:
        errs.append(f"kind must be one of {KINDS}")
    if not isinstance(spec.get("headerless", False), bool):
        errs.append("headerless must be a boolean")
    for k in ("header_rows", "columns", "skip_rows"):
        if not isinstance(spec.get(k, []), list):
            errs.append(f"{k} must be a list")
    hr = spec.get("header_rows") or []
    if any(not isinstance(x, int) or x < 1 for x in hr) or len(hr) > P.MAX_HEADER_ROWS:
        errs.append("header_rows must be at most 6 source row numbers (1-based)")
    bs = spec.get("body_starts")
    if bs is not None and (not isinstance(bs, int) or bs < 1):
        errs.append("body_starts must be a source row number")
    if hr and isinstance(bs, int) and bs <= max(hr):
        errs.append("body_starts must come after the header rows")
    if spec.get("headerless") and (hr or spec.get("columns")):
        errs.append("a headerless table has no header rows and no column names")
    ec = spec.get("entity_columns") or {}
    if not isinstance(ec, dict) or any(not isinstance(v, dict) or not v.get("type") for v in ec.values()):
        errs.append("entity_columns must map a column to {type, ...}")
    if not isinstance(spec.get("group_columns") or {}, dict):
        errs.append("group_columns must be an object")
    for m in spec.get("measures") or []:
        if not isinstance(m, dict) or not (m.get("column") or m.get("columns") == "periods"):
            errs.append("each measure needs a column (or columns: periods)")
        elif not isinstance(m.get("scale", 1), (int, float)) or m.get("scale", 1) <= 0:
            errs.append("a measure's scale must be a positive number")
    per = spec.get("period") or {"axis": "document"}
    if per.get("axis") not in AXES:
        errs.append(f"period.axis must be one of {AXES}")
    adm = spec.get("admission") or {}
    if not (adm.get("all") or adm.get("only_existing")
            or (adm.get("top_n_by") and isinstance(adm.get("n"), int) and adm["n"] > 0)):
        errs.append("admission must be {all} | {top_n_by, n} | {only_existing}")
    if spec.get("basis") is not None and spec.get("basis") not in BASES:
        errs.append(f"basis must be one of {BASES} or null")
    rc = spec.get("record_column")
    if rc is not None and not isinstance(rc, str):
        errs.append("record_column must be a column label")
    return errs


def mapped_columns(spec: Dict[str, Any], cap: int = MAX_COLUMNS) -> List[str]:
    """The dataset node's `columns`: the spec's mapped labels, capped. Never a data cell."""
    return [str(c) for c in (spec.get("columns") or [])][:cap]
