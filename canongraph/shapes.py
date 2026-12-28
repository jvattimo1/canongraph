"""Shape validation before write (Graph Build 2.0, G3) — SHACL-like, in plain Python.

The topology declares the SHAPE of what may enter the graph:

    entities:
      - key: business_unit
        required: [owner]                     # every finding of the type carries these
        value_types: {pct: percent}           # property -> text | number | integer | percent |
                                              #   year | date | url | email | money | identifier
    relationships:
      - key: works_at
        from: person                          # domain   (enforced at append, re-checked here)
        to: organization                      # range
        max_per_from: 3                       # a person works at <= 3 organizations at once
      - key: unit_of
        max_per_from: 1                       # a unit belongs to ONE organization

`violation(topology, change, store)` returns the first reason a proposed fact breaks its shape, or
None. The policy treats a reason like any failed gate (`autonomy/policy.gates_pass`): the finding is
never written automatically; it waits in the curator's doubts queue (the person's queue when the
curator is off) with the reason, where an agent or a person decides. A person's accept still wins.

Cardinality counts the CURRENT edges of the key already in the graph (not demoted, not ended), the
proposed one excluded — so a re-sighting of an existing edge is never a violation. A minimum
("exactly one") cannot be checked at write time in an open world; only maxima are.

Known limits (M4, documented): the count is over every live edge of the key in the projection —
weak (tentative prose) edges and edges between mentions included — and it does not see sibling
findings of the same batch (four new `works_at` findings for one person filed together each see
the graph before the batch). Both err toward ADMITTING an edge, never toward holding one wrongly.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

_NUM = re.compile(r"^[-+]?\(?[$€£¥]?\s*\d[\d,]*(\.\d+)?\s*(k|m|bn|mm|b|thousand|million|billion)?\)?$",
                  re.IGNORECASE)
_INT = re.compile(r"^[-+]?\d[\d,]*$")
_PCT = re.compile(r"^[-+]?\d+(\.\d+)?\s*%$|^0?\.\d+$|^1(\.0+)?$")
_YEAR = re.compile(r"^(?:FY\s?)?(1[89]\d\d|20\d\d|21\d\d)$", re.IGNORECASE)
_DATE = re.compile(r"\b(1[89]\d\d|20\d\d)\b|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b")
_URL = re.compile(r"^(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?$", re.IGNORECASE)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.IGNORECASE)
_MONEY = re.compile(r"^[-+]?\(?([$€£¥]|usd|gbp|eur)?\s*\d[\d,]*(\.\d+)?\s*(k|m|bn|mm|b|thousand|million|"
                    r"billion)?\s*(usd|gbp|eur)?\)?$", re.IGNORECASE)
_IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ./_-]{1,40}$")
_ENDED = ("until", "ended", "end_date", "former")


def value_ok(kind: str, value: Any) -> bool:
    """Does `value` read as a value of `kind`? Empty values are not checked here."""
    if isinstance(value, bool):
        return kind == "text"
    if isinstance(value, (int, float)):
        return kind in ("number", "money", "percent", "text", "identifier") or (
            kind == "integer" and float(value).is_integer()) or (
            kind == "year" and float(value).is_integer() and 1800 <= value <= 2199)
    v = " ".join(str(value).split())
    if kind == "text":
        return True
    if kind == "number":
        return bool(_NUM.match(v))
    if kind == "integer":
        return bool(_INT.match(v))
    if kind == "percent":
        return bool(_PCT.match(v))
    if kind == "year":
        return bool(_YEAR.match(v))
    if kind == "date":
        return bool(_DATE.search(v))
    if kind == "url":
        return bool(_URL.match(v))
    if kind == "email":
        return bool(_EMAIL.match(v))
    if kind == "money":
        return bool(_MONEY.match(v))
    if kind == "identifier":
        return bool(_IDENT.match(v))
    return True


def _empty(v: Any) -> bool:
    return v in (None, "", [], {})


_FALSY = frozenset({"false", "no", "0", "n", "none", "current", "present"})


def _ended(props: Dict[str, Any], this_year: Optional[int] = None) -> bool:
    """Is an edge with these properties OVER (M4)? `former: true`, or an end date / `until` that is
    not in the future. `former: false` / "no" and `until: 2099` are current."""
    import datetime as _dt
    year = this_year or _dt.date.today().year
    for k in _ENDED:
        v = props.get(k)
        if _empty(v) or v is False:
            continue
        if isinstance(v, str) and v.strip().casefold() in _FALSY:
            continue
        if k in ("until", "end_date", "ended") and not isinstance(v, bool):
            years = [int(y) for y in re.findall(r"\b(1[89]\d\d|20\d\d|21\d\d)\b", str(v))]
            if years and max(years) > year:
                continue                      # ends in the future: current today
        return True
    return False


def _props(raw) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        p = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return p if isinstance(p, dict) else {}


def _current_edges(store, rel_key: str, col: str, eid: str, other_col: str,
                   other: Optional[str]) -> int:
    try:
        rows = store.query(f"SELECT {other_col} AS o, properties FROM relationship WHERE rel_key = %s "
                           f"AND {col} = %s AND demoted = 0", (rel_key, eid))
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    for r in rows:
        if other is not None and r["o"] == other:
            continue
        if _ended(_props(r.get("properties"))):
            continue
        n += 1
    return n


def violation(topology, change: Dict[str, Any], store=None,
              existing_props: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The first way `change` (an entity or relationship finding) breaks the topology's shapes,
    or None. `existing_props`: what the graph already holds for the entity (a required property
    the graph has is satisfied)."""
    if topology is None or not isinstance(change, dict):
        return None
    kind = change.get("kind")
    if kind == "entity":
        et = topology.entity(change.get("entity_type") or "")
        if et is None:
            return None
        props = change.get("properties") or {}
        have = dict(existing_props or {})
        for p in getattr(et, "required", []) or []:
            if _empty(props.get(p)) and _empty(have.get(p)):
                return f"shape: a {et.key} needs its {p!r} (required by the topology)"
        for p, vt in (getattr(et, "value_types", {}) or {}).items():
            v = props.get(p)
            if not _empty(v) and not value_ok(vt, v):
                return f"shape: {et.key}.{p} should be a {vt}, the finding says {str(v)[:40]!r}"
        return None
    if kind != "relationship":
        return None
    rd = topology.relationship(change.get("rel_key") or "")
    if rd is None:
        return None
    # M3: a finding filed under a type the schema has since renamed (`type_renamed`,
    # `rel_retargeted`) is translated by the replay plan and its pair enforced at append; only a
    # type the CURRENT topology has can break the domain / range here
    if change.get("from_type") and change.get("from_type") != rd.from_ and \
            topology.entity(change.get("from_type")) is not None:
        return (f"shape: {rd.key} starts at a {rd.from_}, not a {change.get('from_type')} "
                "(domain)")
    if change.get("to_type") and change.get("to_type") != rd.to and \
            topology.entity(change.get("to_type")) is not None:
        return f"shape: {rd.key} ends at a {rd.to}, not a {change.get('to_type')} (range)"
    props = change.get("properties") or {}
    if _ended(props):
        return None                           # a past edge never counts against a maximum
    if store is None or not (rd.max_per_from or rd.max_per_to):
        return None
    try:
        a = store.find_endpoint_id(rd.from_, change.get("from_key"))
        b = store.find_endpoint_id(rd.to, change.get("to_key"))
    except Exception:  # noqa: BLE001
        a = b = None
    if rd.max_per_from and a:
        n = _current_edges(store, rd.key, "from_entity_id", a, "to_entity_id", b)
        if n + 1 > rd.max_per_from:
            return (f"shape: {rd.key} allows at most {rd.max_per_from} per {rd.from_}; "
                    f"this one already has {n}")
    if rd.max_per_to and b:
        n = _current_edges(store, rd.key, "to_entity_id", b, "from_entity_id", a)
        if n + 1 > rd.max_per_to:
            return (f"shape: {rd.key} allows at most {rd.max_per_to} per {rd.to}; "
                    f"this one already has {n}")
    return None
