"""Calibration of the memory's resolved predictions — deterministic, from the ledger alone.

Scored on the forecast in force when the prediction resolved (`resolution.p`). Reported:
Brier (mean (p - outcome)^2), a reliability table (five bins), and over/under-confidence =
mean confidence (max(p, 1-p)) minus the share called right (the side of 0.5 that happened; a 0.5
forecast calls nothing). A verdict sentence needs MIN_N resolved forecasts in the group and a gap of
at least GAP; the same is computed per #tag and per project, so "you were overconfident on #renewal
calls" is a sentence the numbers back, never a guess.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MIN_N = 4
GAP = 0.10
BINS = ((0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0001))


def resolved(entries) -> List[Dict[str, Any]]:
    out = []
    for e in entries:
        r = e.get("resolution") if e.get("type") == "prediction" else None
        if r and r.get("p") is not None and r.get("outcome") in (0, 1):
            head = e["versions"][-1]
            out.append({"id": e["id"], "p": float(r["p"]), "o": int(r["outcome"]),
                        "tags": list(head.get("tags") or []), "project": e.get("project")})
    return out


def score(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rows:
        return None
    n = len(rows)
    brier = sum((r["p"] - r["o"]) ** 2 for r in rows) / n
    called = [r for r in rows if r["p"] != 0.5]
    conf = sum(max(r["p"], 1 - r["p"]) for r in called) / len(called) if called else 0.5
    right = sum(1 for r in called if (r["p"] > 0.5) == bool(r["o"])) / len(called) if called else 0.0
    table = []
    for lo, hi in BINS:
        b = [r for r in rows if lo <= r["p"] < hi]
        if b:
            table.append({"bin": f"{lo:.1f}-{min(hi, 1.0):.1f}", "n": len(b),
                          "mean_p": round(sum(r["p"] for r in b) / len(b), 3),
                          "happened": round(sum(r["o"] for r in b) / len(b), 3)})
    gap = conf - right
    verdict = None
    if len(called) >= MIN_N and abs(gap) >= GAP:
        verdict = "overconfident" if gap > 0 else "underconfident"
    return {"n": n, "brier": round(brier, 4), "confidence": round(conf, 3),
            "called_right": round(right, 3), "gap": round(gap, 3), "verdict": verdict,
            "table": table}


def summary(entries) -> Dict[str, Any]:
    rows = resolved(entries)
    out: Dict[str, Any] = {"all": score(rows), "tags": {}, "projects": {}}
    for key, pick in (("tags", lambda r: r["tags"]), ("projects", lambda r: [r["project"]] if r["project"] else [])):
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            for g in pick(r):
                groups.setdefault(g, []).append(r)
        for g in sorted(groups):
            s = score(groups[g])
            if s:
                out[key][g] = s
    return out


def sentences(summ: Dict[str, Any]) -> List[str]:
    """Plain lines for the ledger: the overall score, then each group with a verdict."""
    a = summ.get("all")
    if not a:
        return []
    lines = [f"{a['n']} resolved forecast(s): Brier {a['brier']:.3f}; said {a['confidence']:.0%} sure "
             f"on average, called {a['called_right']:.0%} right"
             + (f" — {a['verdict']}" if a["verdict"] else "") + "."]
    for key, label in (("tags", "#"), ("projects", "project ")):
        for g, s in summ[key].items():
            if s["verdict"]:
                lines.append(f"{s['verdict'].capitalize()} on {label}{g}: said {s['confidence']:.0%} "
                             f"sure, right {s['called_right']:.0%} ({s['n']} resolved).")
    return lines
