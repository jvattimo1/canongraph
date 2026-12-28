"""cg34 — how a stated value is SHOWN. A table cell holds 19869.0218691781 and the findings keep
that exact value (it is what was compared, and the tooltip shows it); a person reads "$19,869".

    currency   $19,869 · $54.8M · $1.2B · £4,200 · CHF 1,250   (symbol by the claim's currency)
    percent    12.3% · 12%
    large      54.8M · 1.2B                                    (≥ 1,000,000, no unit)
    counts     27,352                                          (thousands separators)

Only a BARE number is reformatted. A value that already reads as a person wrote it ("$41.0M",
"12%", "Chief Business Officer", "FY26") is returned unchanged — the document's own wording
is never replaced by ours. The function is pure and the one place both the card sentence
(`questions.sentence`) and the app's value rows read from (`display` on every side and value).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

_BARE = re.compile(r"^\s*([$£€¥]?)\s*(-?\d[\d,]*(?:\.\d+)?)\s*(%?)\s*$")
_SYMBOL = {"USD": "$", "GBP": "£", "EUR": "€", "JPY": "¥"}
_SYM_CUR = {v: k for k, v in _SYMBOL.items()}


def _compact(v: float) -> Optional[str]:
    a = abs(v)
    scales = ((1e6, "M"), (1e9, "B"), (1e12, "T"))
    for i in range(len(scales) - 1, -1, -1):
        scale, suffix = scales[i]
        if a >= scale:
            n = round(v / scale, 1)
            if abs(n) >= 1000 and i < len(scales) - 1:      # 999.96M rounds up to 1B, not 1,000M
                scale, suffix = scales[i + 1]
                n = round(v / scale, 1)
            return f"{n:,.1f}".rstrip("0").rstrip(".") + suffix
    return None


def _plain(v: float, counted: bool = False) -> str:
    a = abs(v)
    if counted or a >= 1000 or float(v).is_integer():
        return f"{round(v):,}"
    return f"{v:,.1f}" if a >= 100 else f"{v:,.2f}"


def format_value(text: Any, claim: Optional[Dict[str, Any]] = None) -> str:
    """The display form of a claim's stated `text` (see the module docstring); `claim` supplies
    the unit class (`unit`), `kind`/`aspect` and the parsed value's currency."""
    raw = "" if text is None else str(text)
    m = _BARE.match(raw)
    if not m:
        return raw
    sym, num, pct = m.group(1), m.group(2), m.group(3)
    try:
        v = float(num.replace(",", ""))
    except ValueError:
        return raw
    c = claim or {}
    parsed = c.get("value") if isinstance(c.get("value"), dict) else {}
    unit = c.get("unit")
    cur = (parsed.get("currency") or _SYM_CUR.get(sym) or
           (None if unit != "currency" else "USD"))
    if pct or unit == "percent" or parsed.get("unit") == "%":
        n = f"{v:,.1f}".rstrip("0").rstrip(".")
        return f"{n}%"
    if cur or unit == "currency" or sym:
        s = _SYMBOL.get(cur or "USD")
        body = _compact(v) or _plain(v)
        neg, body = (True, body[1:]) if body.startswith("-") else (False, body)
        return f"{'-' if neg else ''}{s or str(cur) + ' '}{body}"
    big = _compact(v)
    if big:
        return big
    return _plain(v, counted=unit == "count")


def ensure(c: Dict[str, Any]) -> Dict[str, Any]:
    """`c` with a `display` on every side (and update end) — for findings saved by an engine that
    did not write one (the machine-local findings cache outlives an upgrade). The claim is gone by
    then, so the unit class is read off the measure: money measures are currency, headcount-like
    ones are counts, anything else a plain number. `c` itself when nothing is missing."""
    from . import aspects as AS
    if all("display" in sd for sd in c["sides"]) and \
            all("display" in (c.get("update") or {}).get(k, {"display": 1}) for k in ("from", "to")):
        return c
    aspect = str(c.get("aspect") or "").replace("prop:", "")
    unit = ("currency" if aspect in AS.MONEY_MEASURES else
            "count" if aspect in AS.COUNT_MEASURES else None)
    claim = {"unit": unit}
    out = {**c, "sides": [sd if "display" in sd else {**sd, "display": format_value(sd.get("value"), claim)}
                          for sd in c["sides"]]}
    up = c.get("update")
    if up:
        out["update"] = {**up, **{k: {**up[k], "display": up[k].get("display", format_value(
            up[k].get("value"), claim))} for k in ("from", "to") if isinstance(up.get(k), dict)}}
    return out
